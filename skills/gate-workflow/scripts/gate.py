"""Serial issue workflow. The work owns the review, the worker owns the next action."""
import argparse
from contextlib import closing, contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import unicodedata
import uuid
from urllib.parse import quote

import privacy


class Stop(Exception):
    pass


def require(ok, reason):
    if not ok:
        raise Stop(reason)


def text(value):
    require(isinstance(value, str) and value.strip(), "missing_text")
    return value.strip()


def git(root, *args):
    return privacy.git(root, *args).decode().strip()


def repository(root):
    require(Path(git(root, "rev-parse", "--show-toplevel")).resolve() == root, "not_worktree_root")
    url = git(root, "remote", "get-url", "origin").removesuffix(".git")
    match = re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([\w.-]+/[\w.-]+)", url)
    require(match and all(part not in (".", "..") for part in match[1].split("/")), "unsupported_origin")
    return match[1].lower()


def read(root, repo, path=""):
    return privacy.gh_read(root, "repos/" + repo + ("/" + path if path else ""))


def positive_id(value):
    return type(value) is int and value > 0


def source_id(root, repo, designated):
    meta = read(root, repo)
    require(meta["full_name"].lower() == repo, "wrong_repository")
    owner = meta.get("owner") or {}
    require(positive_id(owner.get("id")), "untrusted_owner")
    if owner.get("type") == "Organization":
        require(positive_id(designated), "trusted_user_required")
        return designated
    require(owner.get("type") == "User", "untrusted_owner")
    require(designated is None or (positive_id(designated) and designated == owner["id"]), "untrusted_author")
    return owner["id"]


def trusted(user, expected):
    return (isinstance(user, dict) and user.get("type") == "User"
            and positive_id(user.get("id")) and user["id"] == expected)


HISTORY_QUERY = """query($ids:[ID!]!) {
  nodes(ids:$ids) {
    __typename id
    ... on Comment {
      body lastEditedAt editor { ...Identity }
      userContentEdits(first:100) { totalCount nodes { deletedAt editor { ...Identity } } }
    }
    ... on Issue {
      title
      timelineItems(first:100, itemTypes:[RENAMED_TITLE_EVENT]) {
        totalCount nodes { ... on RenamedTitleEvent { actor { ...Identity } } }
      }
    }
  }
}
fragment Identity on Actor { __typename ... on User { databaseId } }
"""


def verified_edits(node, expected):
    def matches(actor):
        return (isinstance(actor, dict) and actor.get("__typename") == "User"
                and positive_id(actor.get("databaseId")) and actor["databaseId"] == expected)

    def complete(history):
        return (isinstance(history, dict) and isinstance(history.get("nodes"), list)
                and type(history.get("totalCount")) is int and history["totalCount"] == len(history["nodes"]))

    if node["__typename"] == "Issue":
        titles = node.get("timelineItems")
        if not complete(titles) or not all(t and matches(t.get("actor")) for t in titles["nodes"]):
            return False
    edits = node.get("userContentEdits")
    if not complete(edits) or "lastEditedAt" not in node or "editor" not in node:
        return False
    if not edits["nodes"]:
        return node["lastEditedAt"] is None and node["editor"] is None
    return (node["lastEditedAt"] and matches(node["editor"]) and
            all(e and e.get("deletedAt", True) is None and matches(e.get("editor")) for e in edits["nodes"]))


def verified_comments(root, issue, candidates, expected):
    # Fetch edit history only for matching accounts. Bind it to the same REST content.
    rows = [issue, *candidates]
    for start in range(0, len(rows), 40):
        batch = rows[start:start+40]
        args = [arg for row in batch for arg in ("-f", "ids[]=" + row["node_id"])]
        response = privacy.gh_read(root, "graphql", "-f", "query=" + HISTORY_QUERY, *args)
        require(not response.get("errors"), "unverified_history")
        nodes = response["data"]["nodes"]
        require(len(nodes) == len(batch), "unverified_history")
        for row, node in zip(batch, nodes):
            if node is None and row is not issue:
                continue
            require(node and node["id"] == row["node_id"]
                    and node["__typename"] == ("Issue" if row is issue else "IssueComment"), "unverified_history")
            require(node["body"] == row["body"], "issue_changed")
            if row is issue:
                require(node["title"] == row["title"], "issue_changed")
                require(verified_edits(node, expected), "untrusted_edit")
            elif verified_edits(node, expected):
                yield row


def manual_pending(body):
    # Only the dedicated section and explicitly labelled manual tasks block delivery.
    depth = 0
    for line in unicodedata.normalize("NFKC", body).splitlines():
        line = "".join(c for c in line if unicodedata.category(c) != "Cf").strip().lstrip("> ")
        heading = re.match(r"^(#{1,6})\s", line)
        if heading and len(heading[1]) <= depth:
            depth = 0
        if re.search(r"人工\s*確認|manual\s+confirmation", line, re.I) and not depth:
            depth = len(heading[1]) if heading else 6
        if depth and re.search(r"\[\s*\]|☐", line):
            return True
    return False


def digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n"
    return hashlib.sha256(raw.encode()).hexdigest()


def checklist(content):
    # Bind all content except the marks of task boxes under a 人工確認 heading.
    # Unusual markup leaves boxes bound, so ticking them still needs a new review.
    body = content["body"]
    lines = [] if re.search(r"<!--|<h[1-6]", body, re.I) else body.split("\n")
    rest, marks, start, offset, depth, fence = [], "", 0, 0, 0, ""
    for line in lines:
        code = re.match(r"[\s>]*(?:(?:[-*+]|\d+[.)])\s+)*(`{3,}(?=[^`]*$)|~{3,})(.*)", line)
        heading = re.match(r" {0,3}(#{1,6})\s(.*)", line)
        box = re.match(r"\s*(?:[-*+]|\d+[.)])\s+\[([ xX])\]\s", line)
        if fence:
            if code and code[1].startswith(fence) and not code[2].strip():
                fence = ""
        elif code:
            fence = code[1]
        elif heading:
            if len(heading[1]) <= depth:
                depth = 0
            if not depth and re.fullmatch(r"人工\s*確認|manual\s+confirmation", heading[2].strip(" \t\r#"), re.I):
                depth = len(heading[1])
        elif re.match(r" {0,3}(?:=+|-+)\s*$", line):
            depth = 0
        elif depth and box:
            at = offset + box.start(1)
            rest.append(body[start:at])
            marks += body[at]
            start = at + 1
        offset += len(line) + 1
    rest.append(body[start:])
    return dict(rest=digest(dict(content, body=rest)), marks=marks)


def read_issue(root, repo, number, expected, allow_closed):
    path = f"issues/{number}"
    item = read(root, repo, path)
    # A concurrent comment can change the count without changing the accepted scope.
    for _ in range(2):
        require(item["number"] == number and "pull_request" not in item and
                (item["state"] == "open" or (allow_closed and item["state"] == "closed")), "issue_not_open")
        require(trusted(item.get("user"), expected), "untrusted_author")
        text(item["title"])
        text(item["body"])
        count = item["comments"]
        require(type(count) is int and count >= 0, "comment_count_changed")
        seen, candidates = set(), []
        for page in range(1, (count + 99)//100 + 1):
            for row in read(root, repo, f"{path}/comments?per_page=100&page={page}"):
                key = row["id"]
                require(positive_id(key) and key not in seen, "comment_count_changed")
                seen.add(key)
                if trusted(row.get("user"), expected) and row.get("node_id"):
                    candidates.append(row)
        comments = list(verified_comments(root, item, candidates, expected))
        latest = read(root, repo, path)
        require(trusted(latest.get("user"), expected) and
                all(latest[k] == item[k] for k in ("id", "title", "body", "state")),
                "issue_changed")
        if len(seen) == count == latest["comments"] and item.get("updated_at") == latest.get("updated_at"):
            return item, comments
        item = latest
    raise Stop("unstable_issue")


def issue_version(root, repo, options, *, allow_closed=False, delivery=False, inspect=False):
    number = options["issue"]
    expected = source_id(root, repo, options.get("trusted_user_id"))
    item, comments = read_issue(root, repo, number, expected, allow_closed)
    manual = manual_pending(item["body"])
    require(not delivery or not manual, "manual_pending")
    content = dict(id=item["id"], author=expected, title=item["title"], body=item["body"])
    requirements = digest(content)
    content["comments"] = [dict(id=row["id"], author=expected, body=row["body"])
                           for row in sorted(comments, key=lambda row: row["id"])]
    result = dict(scope=digest(content), requirements=requirements, manual=manual)
    if options.get("trusted_user_id") is not None:
        result["trusted_user_id"] = expected
    if inspect:
        result.update(repo=repo, issue=number, state=item["state"], state_reason=item.get("state_reason"),
                      untrusted_data=content)
    else:
        result["checklist"] = checklist(content)
    return result


def check_scope(root, job, *, delivery=False, allow_closed=False):
    live = issue_version(root, job["repo"], job, delivery=delivery, allow_closed=allow_closed)
    if delivery and "close_approval" in job:
        approval = job["close_approval"]
        require(approval["scope"] == live["scope"], "issue_changed")
        require(approval == close_approval(job, live, approval["source"]), "wrong_approval")
        return
    require(live["scope"] == job["scope"] and live["manual"] == job["manual"], "issue_changed")


def target(root, repo):
    meta = read(root, repo)
    require(meta["full_name"].lower() == repo, "wrong_repository")
    branch = text(meta["default_branch"])
    sha = read(root, repo, "commits/" + quote(branch, safe=""))["sha"]
    require(re.fullmatch("[0-9a-f]{40}", sha), "invalid_target")
    return branch, sha


@contextmanager
def workspace(root):
    common = root / git(root, "rev-parse", "--git-common-dir")
    folder = common / "gate-workflow-v2"
    folder.mkdir(mode=0o700, exist_ok=True)
    with (folder/"lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Stop("busy")
        yield folder


def check_legacy(folder):
    # Read only. Never migrate a live ticket or mark it delivered.
    legacy = folder.parent / "gate-workflow"
    db = legacy / "operations.sqlite3"
    if not db.exists():
        require(not (legacy/"bound-v2").exists(), "legacy_work")
        return
    with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro", uri=True)) as conn:
        active = conn.execute("""SELECT 1 FROM jobs WHERE seq IN
            (SELECT MAX(seq) FROM jobs GROUP BY repo,issue) AND state!='delivered'""").fetchone()
        require(not active, "legacy_work")


def idle(folder, reason):
    check_legacy(folder)
    yielded(folder, reason)


def idle_v2(folder, reason):
    for path in folder.glob("*.json"):
        require(json.loads(path.read_text())["phase"] in ("done", "cancelled"), reason)


def at_rest(job):
    # Paused work gives up its turn unless it may have remote effects to reconcile.
    return (job["phase"] in ("done", "cancelled") or
            ("hold" in job and not any(k in job for k in ("pending", "pr", "merged"))))


def yielded(folder, reason, own=None):
    for path in folder.glob("*.json"):
        job = json.loads(path.read_text())
        require(path == own or at_rest(job), reason)


def legacy_evidence(root, repo, data):
    n, head, merged = data["issue"], data["head"], data["merged"]
    require(all(re.fullmatch("[0-9a-f]{40}", sha) for sha in (head, merged)), "wrong_merge")
    branch, tip = target(root, repo)
    require(git(root, "symbolic-ref", "--short", "HEAD") == branch
            and git(root, "rev-parse", "HEAD") == tip, "wrong_merge")
    git(root, "merge-base", "--is-ancestor", merged, tip)
    parents = git(root, "show", "-s", "--format=%P", merged).split()
    tree = git(root, "rev-parse", merged+"^{tree}")
    require(len(parents) == 2 and parents[1] == head
            and git(root, "rev-parse", head+"^{tree}") == tree, "wrong_merge")
    live = issue_version(root, repo, data, inspect=True, allow_closed=True)
    require(live["scope"] == data["scope"], "issue_changed")
    require(live["state"] == ("open" if live["manual"] else "closed")
            and live["state_reason"] != "not_planned", "closure_mismatch")
    content = live["untrusted_data"]
    comments = content["comments"]
    require(len(comments) >= 2, "legacy_evidence")
    review, report = (row["body"] for row in comments[-2:])
    gate = re.match(rf"## 驗收結論：PASS（issue #{n} Gate ([1-9]\d*)，最終整合）\r?\n", review)
    gates = re.findall(r"^- \[([ xX])\] Gate (\d+)\b(.*)$", content["body"], re.M)
    require(gate and gates and all(mark.lower() == "x" for mark, _, _ in gates)
            and gates[-1][1] == gate[1] and f"PASS commit：`{head}`" in gates[-1][2]
            and f"受驗 head `{head}`" in review and f"目標 `{branch}` `{parents[0]}`" in review
            and f"候選 tree `{tree}`" in review and report.startswith("## 收尾：已合併並推送")
            and f"- 最終受驗 SHA：`{head}`" in report and f"- 合併結果 SHA：`{merged}`" in report,
            "legacy_evidence")
    return live["manual"]


def reconcile_legacy(root, repo, folder, data):
    # Only an explicit, evidence-bound repair of a finished standalone merge.
    idle_v2(folder, "another_active_issue")
    legacy = folder.parent / "gate-workflow"
    n, seq = data["issue"], data["seq"]
    require(positive_id(seq), "wrong_attempt")
    source = digest(dict(action="reconcile_legacy", repo=repo, issue=n, seq=seq,
                         approval=text(data["approval"]), scope=data["scope"],
                         head=data["head"], merged=data["merged"]))
    db = legacy / "operations.sqlite3"
    require(db.is_file() and not db.is_symlink() and not legacy.is_symlink(), "missing_ledger")
    with (legacy/"lock").open() as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Stop("busy")
        with closing(sqlite3.connect(db.as_uri()+"?mode=rw", uri=True)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE")
            job = conn.execute("""SELECT * FROM jobs WHERE repo=? AND issue=?
                               ORDER BY seq DESC LIMIT 1""", (repo, n)).fetchone()
            require(job and job["seq"] == seq and job["flow"] == 2 and job["claimed"] == 1
                    and job["state"] in ("claimed", "delivered"), "wrong_attempt")
            token = text(job["token"])
            binding = conn.execute("SELECT plan FROM bindings WHERE repo=? AND issue=?", (repo, n)).fetchone()
            require(binding and binding["plan"] is None and job["pull"] is None and job["seal"] is None
                    and not conn.execute("SELECT 1 FROM landings WHERE token=?", (token,)).fetchone()
                    and not conn.execute("SELECT 1 FROM resources WHERE token=? AND state!='released'",
                                         (token,)).fetchone(), "legacy_pending")
            topic = text(job["topic"])
            checkout = Path(text(job["checkout"]))
            require(re.fullmatch(f"issue/{n}(-[a-zA-Z0-9._-]+)?", topic)
                    and checkout.is_absolute() and not checkout.exists()
                    and not git(root, "branch", "--list", topic), "legacy_pending")
            manual = legacy_evidence(root, repo, data)
            record = (token, data["head"], data["merged"], None, source)
            if job["state"] == "delivered":
                saved = conn.execute("SELECT token,head,merged,pr,source FROM deliveries WHERE token=?",
                                     (token,)).fetchone()
                require(saved and tuple(saved) == record, "delivery_conflict")
            else:
                conn.execute("INSERT INTO deliveries(token,head,merged,pr,source) VALUES(?,?,?,?,?)", record)
                conn.execute("UPDATE jobs SET state='delivered' WHERE seq=?", (seq,))
    return dict(issue=n, state="delivered", head=data["head"], merged=data["merged"], manual=manual,
                source=source)


def create_issue(root, repo, data):
    payload = dict(action="issue", title=text(data["title"]), body=text(data["body"]))
    message = dict(action="create", repo=repo, approval=text(data.get("approval")), payload=payload)
    private = privacy.outgoing(root, repo)
    for value in (payload["title"], payload["body"]):
        privacy.check(value, private)
    with workspace(root) as folder:
        check_legacy(folder)
        marker = folder / ("create-" + digest(message))
        require(not marker.exists(), "check_previous_create")

        @contextmanager
        def before_create(*_):
            expected = source_id(root, repo, data.get("trusted_user_id"))
            require(trusted(privacy.gh_read(root, "user"), expected), "wrong_github_user")
            marker.touch(mode=0o600, exist_ok=False)
            yield

        return privacy.github(root, repo, payload, private, before_create)


def save(path, job):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        json.dump(job, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def view(job):
    result = {k: job[k] for k in ("issue", "phase", "method", "author", "reviewer", "branch", "default")}
    if job["reviews"]:
        last = job["reviews"][-1]
        result.update({k: last[k] for k in ("round", "head", "base", "verdict", "invalidated") if k in last})
    for key in ("hold", "pr", "pending", "merged", "trusted_user_id", "unread_files"):
        if key in job:
            result[key] = job[key]
    return result


def start(root, repo, n, worker, data):
    author, reviewer = text(data["author"]), text(data["reviewer"])
    require(author in AGENTS and reviewer in AGENTS and author != reviewer, "not_independent")
    require(data["method"] in ("merge", "pr"), "wrong_method")
    branch = git(root, "symbolic-ref", "--short", "HEAD")
    require(re.fullmatch(f"issue/{n}(-[a-zA-Z0-9._-]+)?", branch), "wrong_branch")
    default, base = target(root, repo)
    require(branch != default and git(root, "rev-parse", "HEAD") == base, "start_from_target")
    require(not git(root, "status", "--porcelain"), "dirty")
    return dict(repo=repo, issue=n, phase="develop", checkout=str(root), branch=branch,
                default=default, method=data["method"], effects=text(data.get("effects")),
                approval=text(data.get("approval")),
                **issue_version(root, repo, data), author=author, reviewer=reviewer,
                workers=[worker], reviews=[], decisions=[])


AGENTS = {"codex", "claude", "gemini", "agy", "grok"}


def snapshot(root, job):
    require(not git(root, "status", "--porcelain"), "dirty")
    default, base = target(root, job["repo"])
    require(default == job["default"], "default_changed")
    return git(root, "rev-parse", "HEAD"), base


def invalidate(job, reason):
    if job["reviews"]:
        job["reviews"][-1]["invalidated"] = reason
    job["phase"] = "develop"


def close_approval(job, live, source):
    require(live["requirements"] == job["requirements"] and not live["manual"], "merged_scope_changed")
    return dict(scope=live["scope"], merged=job["merged"], round=job["reviews"][-1]["round"],
                source=text(source))


def review_digest(job, review):
    # Detect accidental edits between review and delivery. A checks the actual source.
    context = {k: job[k] for k in ("repo", "issue", "branch", "default", "method", "effects",
                                    "author", "reviewer", "scope", "requirements", "manual", "approval")}
    context.update({k: job[k] for k in ("trusted_user_id", "checklist") if k in job})
    return digest([context, {k: v for k, v in review.items() if k != "digest"}])


def verified_pass(job):
    last = job["reviews"][-1]
    require(last["verdict"] == "PASS" and "invalidated" not in last, "missing_pass")
    require(last.get("digest") == review_digest(job, last), "review_changed")
    require(last["reviewer"] == job["reviewer"] != job["author"], "not_independent")


def only_ticked(root, job, scope):
    # Compare the stored and live issue. The caller's description of the change is never used.
    old, new = job.get("checklist"), scope["checklist"]
    if job["phase"] != "deliver" or not old or old["rest"] != new["rest"] or not all(
            a == b or (a == " " and b in "xX") for a, b in zip(old["marks"], new["marks"])):
        return False
    last = job["reviews"][-1]
    try:
        verified_pass(job)
        return (snapshot(root, job) == (last["head"], last["base"])
                and ("pr" not in job or checked_pr(root, job)["state"] == "open"))
    except Stop:
        return False


def transition(root, job, action, data):
    phase = job["phase"]
    if action == "pause":
        require("hold" not in job, "paused")
        job["hold"] = text(data["reason"])
        return
    if action == "continue":
        require("hold" in job, "not_paused")
        record = dict(reason=job["hold"], decision=text(data.get("decision")))
        job["decisions"].append(record)
        del job["hold"]
        return
    require("hold" not in job, "paused")
    if action == "reapprove":
        require(job.get("pending") in (None, "close"), "reconcile_delivery")
        if "pr" in job and "merged" not in job:
            pr = checked_pr(root, job, allow_update=True)
            if pr["merged"]:
                job["merged"] = pr["merge_commit_sha"]
        if "merged" in job:
            require(phase == "deliver", "wrong_phase")
            verified_pass(job)
            confirm_merge(root, job)
            live = issue_version(root, job["repo"], job, allow_closed=True, delivery=True)
            job["close_approval"] = close_approval(job, live, data.get("approval"))
            return
        scope = issue_version(root, job["repo"], job)
        require(scope["scope"] != job["scope"], "unchanged_scope")
        approval = text(data.get("approval"))
        require(approval != job["approval"], "new_approval_required")
        keep = only_ticked(root, job, scope)
        job["decisions"].append(dict(approval=job["approval"], scope=job["scope"]))
        job.update(scope, approval=approval)
        if keep:
            job["reviews"][-1]["digest"] = review_digest(job, job["reviews"][-1])
        else:
            invalidate(job, "scope_changed")
        return
    check_scope(root, job)
    head, base = snapshot(root, job)
    if action == "submit":
        require(phase == "develop", "wrong_phase")
        try:
            ancestor = git(root, "merge-base", base, head)
        except subprocess.CalledProcessError:
            raise Stop("fetch_target")
        require(head != base and ancestor == base, "integrate_target")
        job["reviews"].append(dict(round=uuid.uuid4().hex, head=head, base=base,
                                   checks=text(data["checks"]), verdict=None))
        job["phase"] = "review"
        return
    require(action == "review" and phase == "review", "wrong_phase")
    last = job["reviews"][-1]
    require(data["round"] == last["round"], "wrong_round")
    require(data["reviewer"] == job["reviewer"], "not_independent")
    verdict, evidence = data["verdict"], data.get("evidence")
    require(verdict in ("PASS", "REWORK", "BLOCKED"), "wrong_verdict")
    require(isinstance(evidence, list) and evidence and all(
        isinstance(row, dict) and set(row) == {"item", "observed", "source"}
        and all(isinstance(v, str) and v.strip() for v in row.values()) for row in evidence), "invalid_evidence")
    dispatch, reply = text(data.get("dispatch")), text(data.get("reply"))
    require(dispatch not in job["workers"] and reply not in job["workers"], "not_independent")
    require(not any(r.get("dispatch") == dispatch or r.get("reply") == reply
                    for r in job["reviews"][:-1]), "reused_review")
    last.update(verdict=verdict, evidence=evidence, reviewer=job["reviewer"], dispatch=dispatch, reply=reply)
    last["digest"] = review_digest(job, last)
    job["phase"] = "deliver" if verdict == "PASS" else "develop"
    if (head, base) != (last["head"], last["base"]):
        invalidate(job, "version_changed")
    if verdict == "BLOCKED":
        job["hold"] = "review_blocked"
    if verdict == "REWORK" and sum(r["verdict"] == "REWORK" for r in job["reviews"]) >= 3:
        job["hold"] = "rework_limit"


def exact_review(root, job):
    last = job["reviews"][-1]
    verified_pass(job)
    require(snapshot(root, job) == (last["head"], last["base"]), "version_changed")
    check_scope(root, job, delivery=True)


def intend(path, job, action):
    # Persist the send boundary. A lost response must be reconciled before another write.
    job["pending"] = action
    save(path, job)


def publish(root, job, path):
    last = job["reviews"][-1]
    checkout, branch = root, job["branch"]
    direct = job["method"] == "merge"
    if direct:
        checkout = Path(git(root, "worktree", "list", "--porcelain").splitlines()[0].removeprefix("worktree "))
        branch = job["default"]
        require(git(checkout, "branch", "--show-current") == branch
                and not git(checkout, "status", "--porcelain")
                and git(checkout, "rev-parse", "HEAD") in (last["base"], last["head"]), "main_not_ready")

    def before_push(*_):
        exact_review(root, job)
        if direct:
            git(checkout, "merge", "--ff-only", last["head"])
        intend(path, job, "push")

    counts = privacy.push(checkout, job["repo"], dict(head=last["head"], branch=branch),
                          privacy.outgoing(checkout, job["repo"]), repository, before_push,
                          before_head=git(checkout, "rev-parse", "HEAD") if direct else None)
    job["unread_files"] = counts["unread_files"]


def pull_request(root, job, path):
    repo, branch, default = job["repo"], job["branch"], job["default"]
    last = job["reviews"][-1]
    if "pr" not in job:
        query = "pulls?state=all&head=" + quote(repo.split("/")[0]+":"+branch, safe="")
        rows = read(root, repo, query)
        if not rows:
            require(job.get("pending") != "pr", "verify_pr_before_retry")
            payload = dict(action="pr", base=default, head=branch, title=f"Review issue {job['issue']}",
                           body="Reviewed commit " + last["head"])

            @contextmanager
            def before_pr(*_):
                exact_review(root, job)
                remote = read(root, repo, "commits/" + quote(branch, safe=""))
                require(remote["sha"] == last["head"], "wrong_pr")
                intend(path, job, "pr")
                yield

            created = privacy.github(root, repo, payload, privacy.outgoing(root, repo), before_pr)
            job["pr"] = created["number"]
        else:
            require(len(rows) == 1, "ambiguous_pr")
            job["pr"] = rows[0]["number"]
    pr = checked_pr(root, job, allow_update=True)
    job.pop("pending", None)
    if not pr["merged"]:
        require(pr["state"] == "open", "pr_closed")
        if pr["head"]["sha"] != last["head"] or snapshot(root, job) != (last["head"], last["base"]):
            invalidate(job, "version_changed")
        return
    job["merged"] = pr["merge_commit_sha"]


def checked_pr(root, job, *, allow_update=False):
    repo, branch, default = job["repo"], job["branch"], job["default"]
    last = job["reviews"][-1]
    pr = read(root, repo, f"pulls/{job['pr']}")
    require(pr["number"] == job["pr"] and pr["head"]["repo"]["full_name"].lower() == repo
            and pr["head"]["ref"] == branch
            and (pr["head"]["sha"] == last["head"] or
                 (allow_update and not pr["merged"] and pr["state"] == "open"))
            and pr["base"]["ref"] == default, "wrong_pr")
    return pr


def confirm_merge(root, job):
    last, merged = job["reviews"][-1], job["merged"]
    require(re.fullmatch("[0-9a-f]{40}", merged), "wrong_merge")
    default, tip = target(root, job["repo"])
    require(default == job["default"], "default_changed")
    if job["method"] == "pr":
        pr = checked_pr(root, job)
        require(pr["merged"] and pr["merge_commit_sha"] == merged, "wrong_pr")
    else:
        require(merged == last["head"], "wrong_merge")
    try:
        if merged != last["head"]:
            require(merged != last["base"] and git(root, "rev-parse", merged+"^1") == last["base"]
                    and git(root, "rev-parse", merged+"^{tree}") == git(root, "rev-parse", last["head"]+"^{tree}"),
                    "wrong_merge")
        require(merged == tip or git(root, "merge-base", merged, tip) == merged, "wrong_merge")
    except subprocess.CalledProcessError:
        raise Stop("fetch_target")


def close_issue(root, job, path):
    repo, number = job["repo"], job["issue"]
    item = read(root, repo, f"issues/{number}")
    require(item["number"] == number and "pull_request" not in item, "wrong_issue")
    if item["state"] == "open":
        require(job.get("pending") != "close", "verify_close_before_retry")
        check_scope(root, job, delivery=True)

        @contextmanager
        def before_close(*_):
            intend(path, job, "close")
            yield

        privacy.github(root, repo, dict(action="edit", number=number, state="closed"),
                       privacy.outgoing(root, repo), before_close)
        item = read(root, repo, f"issues/{number}")
    require(item["number"] == number and item["state"] == "closed", "close_unconfirmed")
    check_scope(root, job, delivery=True, allow_closed=True)
    job.pop("pending", None)
    job["phase"] = "done"


def deliver(root, job, path, data):
    require(job["phase"] == "deliver", "wrong_phase")
    require("hold" not in job, "paused")
    last = job["reviews"][-1]
    verified_pass(job)
    check_scope(root, job, delivery=True, allow_closed=bool(job.get("merged") or job.get("pr")
                                                          or job.get("pending")))
    if "retry" in data:
        require(data["retry"] == job.get("pending") and job.get("pending"), "wrong_retry")
        job["decisions"].append(dict(retry=job.pop("pending"), proof=text(data["proof"])))
    if "merged" not in job:
        head, base = snapshot(root, job)
        require(head == last["head"] or "pending" not in job, "reconcile_delivery")
        direct = job["method"] == "merge"
        if job.get("pending") == "push":
            try:
                remote = base if direct else read(root, job["repo"], "commits/"+quote(job["branch"], safe=""))["sha"]
            except subprocess.CalledProcessError:
                raise Stop("verify_push_before_retry")
            require(remote == last["head"], "verify_push_before_retry")
        elif job.get("published") != last["head"]:
            if (head, base) != (last["head"], last["base"]):
                invalidate(job, "version_changed")
                return
            exact_review(root, job)
            publish(root, job, path)
            remote = target(root, job["repo"])[1] if direct else read(
                root, job["repo"], "commits/"+quote(job["branch"], safe=""))["sha"]
            require(remote == head, "push_unconfirmed")
        if job.get("pending") == "push":
            del job["pending"]
        job["published"] = last["head"]
        if direct:
            job["merged"] = last["head"]
        else:
            pull_request(root, job, path)
    if "merged" in job:
        verified_pass(job)
        confirm_merge(root, job)
        save(path, job)
        close_issue(root, job, path)


def run(root, action, data):
    repo = repository(root)
    if action == "create":
        return create_issue(root, repo, data)
    n = data["issue"]
    require(type(n) is int and n > 0, "invalid_issue")
    if action == "inspect":
        return issue_version(root, repo, data, inspect=True, allow_closed=True)
    with workspace(root) as directory:
        if action == "reconcile_legacy":
            return reconcile_legacy(root, repo, directory, data)
        path = directory / f"{n}.json"
        if action in ("start", "restart"):
            prior = json.loads(path.read_text()) if path.exists() else None
            if action == "restart":
                require(prior and prior["phase"] == "cancelled" and prior["repo"] == repo
                        and data["worker"] not in prior["workers"],
                        "restart_not_approved")
            else:
                require(prior is None, "already_started")
            idle(directory, "another_active_issue")
            job = start(root, repo, n, text(data["worker"]), data)
            if prior:
                require(all(old["branch"] != job["branch"] for old in [prior, *prior.get("archive", [])]
                            if "pr" in old), "reuse_pr_branch")
                require(job["approval"] != prior.get("approval"), "new_approval_required")
                job["archive"] = prior.pop("archive", []) + [prior]
        else:
            require(path.exists(), "not_started")
            job = json.loads(path.read_text())
            require(job["repo"] == repo and job["issue"] == n, "wrong_repository")
            require(job["phase"] in ("done", "cancelled") or
                    ("requirements" in job and "approval" in job), "legacy_work")
            if action == "status":
                return view(job)
            require(job["phase"] not in ("done", "cancelled"), "already_done")
            worker = text(data["worker"])
            if action == "cancel":
                require(worker == job["workers"][-1], "not_owner")
                record = dict(cancel=text(data.get("decision")), worker=worker,
                              exit_proof=text(data["exit_proof"]))
                if "pending" in job or "merged" in job:
                    require(data.get("resolution"), "reconcile_delivery")
                    record["resolution"] = text(data["resolution"])
                if "pr" in job:
                    pr = read(root, repo, f"pulls/{job['pr']}")
                    require(pr["state"] == "closed", "pr_active")
                    if pr["merged"]:
                        require(data.get("resolution"), "reconcile_delivery")
                        record["resolution"] = text(data["resolution"])
                job["decisions"].append(record)
                job["phase"] = "cancelled"
                save(path, job)
                return view(job)
            require((action == "resume" or job["checkout"] == str(root))
                    and git(root, "symbolic-ref", "--short", "HEAD") == job["branch"], "wrong_worktree")
            if action == "resume":
                require(data.get("previous") == job["workers"][-1] and worker not in job["workers"]
                        and data.get("exit_proof"), "exit_unverified")
                job["workers"].append(worker)
                job["checkout"] = str(root)
                job["decisions"].append(dict(exit_proof=text(data["exit_proof"])))
                if job["phase"] in ("review", "deliver") and not any(k in job for k in ("pending", "pr", "merged")):
                    last = job["reviews"][-1]
                    if git(root, "status", "--porcelain"):
                        invalidate(job, "worktree_changed")
                    elif snapshot(root, job) != (last["head"], last["base"]):
                        invalidate(job, "version_changed")
            else:
                require(worker == job["workers"][-1], "not_owner")
                if action == "deliver":
                    deliver(root, job, path, data)
                    save(path, job)
                    return view(job)
                require(action in ("submit", "review", "pause", "continue", "reapprove"), "unknown_action")
                if action == "continue":
                    yielded(directory, "another_active_issue", path)
                transition(root, job, action, data)
        save(path, job)
        return view(job)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("action")
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.root.resolve(), args.action, json.load(sys.stdin))))
    except (Stop, privacy.Blocked, sqlite3.Error, OSError, ValueError, LookupError,
            AttributeError, TypeError, subprocess.SubprocessError) as e:
        reason = str(e) if isinstance(e, (Stop, privacy.Blocked)) else "check_failed"
        result = dict(stop=reason)
        if isinstance(e, privacy.Blocked) and hasattr(e, "object_id"):
            result["object_id"] = e.object_id
        print(json.dumps(result))
        sys.exit(1)
    except KeyboardInterrupt:
        # Keep the pending record and hide the traceback, which shows private paths.
        print(json.dumps(dict(stop="interrupted")))
        sys.exit(1)
