"""Versioned confirmation and one-step execution for gate-workflow."""
import argparse
from contextlib import closing, contextmanager
import fcntl
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
import uuid

sys.dont_write_bytecode = True
import privacy


class Stop(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise Stop(reason)


def text(value):
    require(isinstance(value, str) and value.strip(), "missing_text")
    return value.replace("\r\n", "\n")


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True,
                                   stderr=subprocess.PIPE).strip()


def repository(root):
    require(root.resolve() == Path(git(root, "rev-parse", "--show-toplevel")).resolve(),
            "not_worktree_root")
    remote = git(root, "remote", "get-url", "origin").removesuffix(".git")
    match = re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
                         r"([\w.-]+/[\w.-]+)", remote)
    require(match, "unsupported_origin")
    return match[1].lower()


AGENTS = {
    "claude": "claude", "claude code": "claude", "codex": "codex", "codex cli": "codex",
    "gemini": "gemini", "gemini cli": "gemini", "antigravity": "antigravity",
    "agy": "antigravity", "grok": "grok",
}


def normalize(value):
    return " ".join(text(value).casefold().split())


def actors(roles, families):
    require(isinstance(roles, dict) and isinstance(families, dict)
            and set(roles) == {"A", "B"} == set(families), "missing_role")
    types = {key: AGENTS.get(normalize(name)) for key, name in roles.items()}
    models = {key: normalize(name) for key, name in families.items()}
    require(all(types.values()) and types["A"] != types["B"], "invalid_agents")
    require(set(models.values()) <= {"gpt", "claude", "gemini", "grok"}
            and models["A"] != models["B"], "invalid_families")
    return dict(roles=types, families=models)


def present(repo, draft, identity, version, existing=None):
    fields = {"summary", "preview", "delivery", "permissions", "roles", "issues",
              "cadence", "push", "exceptions"}
    if "scheduling" in draft:
        require(draft["scheduling"] in ("parallel", "serial"), "invalid_scheduling")
        fields.add("scheduling")
    extended = fields | {"families"}
    require(set(draft) in (fields, extended), "draft_fields")
    issues = draft["issues"]
    require(isinstance(issues, list) and issues, "missing_issues")
    items, order = [], []
    for i, issue in enumerate(issues, 1):
        if len(issues) == 1:
            require(set(issue) == {"title", "body"}, "issue_fields")
            issue = dict(issue, number=1, depends=[], method="single")
        else:
            require(set(issue) == {"title", "body", "number", "depends", "method"}
                    and issue["method"] in ("merge", "pr"), "issue_fields")
        deps = issue["depends"]
        require(type(issue["number"]) is int and issue["number"] == i
                and isinstance(deps, list) and all(type(d) is int and 0 < d < i for d in deps)
                and len(set(deps)) == len(deps), "invalid_order")
        require(len(text(issue["title"]).splitlines()) == 1, "invalid_title")
        original = (existing or {}).get(i)
        marker = f"計畫 {identity} / v{original or version} / {i}"
        body = text(issue["body"])
        require(not re.search(r"(?m)^計畫 [a-f0-9-]{36} / v\d+ / \d+", body), "duplicate_marker")
        if not original:
            # Only issues that are not created yet; recovering an old body must still work.
            import comparison
            errors = comparison.lint(body)
            require(not errors, dict(stop="invalid_layout", issue=i, errors=errors))
        items.append(dict(issue, body=body + "\n" + marker))
        label = f"{i}. {issue['title']}"
        if len(issues) > 1:
            label += f"（前置 {', '.join(map(str, deps)) or '無'}，{issue['method']}）"
        if original:
            label += f"［已建 v{original}］"
        order.append(label)
    if draft.get("scheduling") == "parallel":
        require(all(item["method"] == "merge" for item in items), "parallel_merge_only")
        order.append("平行開發，直接合併。")
    elif "scheduling" in draft:
        order.append("依序開發。")
    roles = draft["roles"]
    modes = ["create"]
    options = []
    if set(draft) == extended:
        draft = dict(draft, **actors(roles, draft["families"]))
        roles = draft["roles"]
        modes.append("start")
        options.append("確認這版並派工：核對建單後開始，由新的 A 開發、B 獨立驗收。")
    else:
        require(isinstance(roles, dict) and set(roles) == {"A"}, "roles")
        roles = {key: AGENTS[normalize(value)] for key, value in roles.items()}
    summary = "\n".join([
        f"{repo} · {identity} / v{version} · 示範 {text(draft['preview'])}",
        text(draft["summary"]), *order,
        f"交付：{text(draft['delivery'])}。外部操作：{text(draft['permissions'])}。",
        f"A：{roles.get('A', '未指定')}。B：{roles.get('B', '未指定')}。",
        f"驗收：{text(draft['cadence'])}。推送效果：{text(draft['push'])}。"
        f"例外：{text(draft['exceptions'])}。",
        *options,
        "只建單：建立並核對後停止。",
    ])
    return dict(draft, roles=roles, repo=repo, id=identity, version=version, display=uuid.uuid4().hex,
                summary=summary, issues=items, modes=modes)


@contextmanager
def ledger(root, wait):
    common = root / git(root, "rev-parse", "--git-common-dir")
    directory = common / "gate-workflow"
    directory.mkdir(mode=0o700, exist_ok=True)
    with (directory / "lock").open("ab") as lock:
        # A POST inherits the lock: loss of the driver cannot release a live send.
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                require(time.monotonic() < deadline, "busy")
                time.sleep(0.1)
        require((directory / "operations.sqlite3").exists() or not (directory / "bound-v2").exists(),
                "missing_ledger")
        with closing(sqlite3.connect(directory / "operations.sqlite3")) as db:
            db.row_factory = sqlite3.Row
            db.execute("""CREATE TABLE IF NOT EXISTS plans (
                id TEXT PRIMARY KEY, repo TEXT NOT NULL, version INTEGER NOT NULL,
                fingerprint TEXT NOT NULL, mode TEXT, reply TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS attempts (
                seq INTEGER PRIMARY KEY, plan TEXT NOT NULL, ordinal INTEGER NOT NULL,
                action TEXT NOT NULL, token TEXT UNIQUE NOT NULL, fingerprint TEXT NOT NULL,
                ended INTEGER DEFAULT 0, receipt INTEGER, verified INTEGER DEFAULT 0,
                decision TEXT UNIQUE, risk TEXT, original TEXT, checked TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS bindings (
                repo TEXT, issue INTEGER, plan TEXT, ordinal INTEGER, content TEXT NOT NULL,
                PRIMARY KEY(repo, issue), UNIQUE(plan, ordinal))""")
            db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                seq INTEGER PRIMARY KEY, repo TEXT, issue INTEGER, token TEXT UNIQUE,
                targets TEXT, source TEXT, approval TEXT, state TEXT, worker TEXT,
                claimed INTEGER, receipt TEXT, previous TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS slots (
                plan TEXT, ordinal INTEGER, method TEXT, deps TEXT, version INTEGER,
                PRIMARY KEY(plan,ordinal))""")
            db.execute("""CREATE TABLE IF NOT EXISTS deliveries (
                token TEXT PRIMARY KEY, head TEXT, merged TEXT, pr INTEGER, source TEXT)""")
            db.execute("CREATE TABLE IF NOT EXISTS parallel_plans (plan TEXT PRIMARY KEY)")
            db.execute("""CREATE TABLE IF NOT EXISTS resources (
                seq INTEGER PRIMARY KEY, wait TEXT UNIQUE, token TEXT, session TEXT,
                request TEXT, keys TEXT, state TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS landings (
                seq INTEGER PRIMARY KEY, wait TEXT UNIQUE, token TEXT, request TEXT,
                session TEXT, source TEXT, checkout TEXT, branch TEXT, target TEXT, head TEXT, tree TEXT,
                state TEXT, result TEXT, attempt TEXT)""")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                require(not (directory / "bound-v2").exists(), "missing_version")
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    db.execute("ALTER TABLE jobs ADD COLUMN flow INTEGER")
                    db.execute("UPDATE jobs SET flow=1 WHERE claimed=1")
                    for field in ("checkout TEXT", "topic TEXT", "seal TEXT", "pull INTEGER"):
                        db.execute("ALTER TABLE jobs ADD COLUMN " + field)
                    db.execute("ALTER TABLE landings ADD COLUMN proof TEXT")
                    db.execute("ALTER TABLE landings ADD COLUMN retried INTEGER DEFAULT 0")
                    db.execute("PRAGMA user_version=2")
            else:
                require(version == 2, "unknown_schema")
            require(not db.execute("SELECT 1 FROM jobs WHERE claimed=1 AND (flow IS NULL OR flow NOT IN (1,2))").fetchone(),
                    "unknown_flow")
            yield db, lock


def current(db, repo, plan):
    row = db.execute("SELECT * FROM plans WHERE id=?", (plan["id"],)).fetchone()
    require(row, "recover_only")
    require(row["repo"] == repo and row["fingerprint"] == digest(plan), "stale_display")
    return row


def save(db, plan):
    with db:
        db.execute("""INSERT INTO plans VALUES (?, ?, ?, ?, NULL, NULL)
            ON CONFLICT(id) DO UPDATE SET version=excluded.version,
            fingerprint=excluded.fingerprint, mode=NULL, reply=NULL""",
                   (plan["id"], plan["repo"], plan["version"], digest(plan)))
        db.execute("DELETE FROM parallel_plans WHERE plan=?", (plan["id"],))
        if plan.get("scheduling") == "parallel":
            db.execute("INSERT INTO parallel_plans VALUES (?)", (plan["id"],))
        db.execute("DELETE FROM slots WHERE plan=?", (plan["id"],))
        db.executemany("INSERT INTO slots VALUES (?,?,?,?,?)", [
            (plan["id"], item["number"], item["method"], json.dumps(item["depends"]),
             int(item["body"].rsplit(" / v", 1)[1].split(" / ")[0]))
            for item in plan["issues"]])
    return plan


def api(repo, resource):
    return ["gh", "api", "--hostname", "github.com", f"repos/{repo}/{resource}".rstrip("/")]


def read(repo, resource):
    return json.loads(subprocess.check_output(api(repo, resource), timeout=30,
                                              stderr=subprocess.DEVNULL))


def issue_number(item):
    require(isinstance(item, dict) and type(item.get("number")) is int and item["number"] > 0,
            "invalid_issue")
    return item["number"]


# Only these author associations are collaborators; any other value or a missing field is external.
COLLABORATORS = ("OWNER", "MEMBER", "COLLABORATOR")


def author(item):
    user = item.get("user")
    login = user.get("login") if isinstance(user, dict) else None
    association = item.get("author_association")
    return dict(login=login if isinstance(login, str) and login else None,
                association=association if isinstance(association, str) else None)


def discussion(repo, data):
    """Every comment as (updated_at, body), plus each author, from the same page reads."""
    number = data["issue"]
    require(data["role"] == "A" and type(number) is int and number > 0, "invalid_reader")
    path = f"issues/{number}"
    issue = read(repo, path)
    count = issue["comments"]
    require(issue_number(issue) == number and "pull_request" not in issue
            and type(count) is int and count >= 0 and text(issue["body"]) == text(data["body"]),
            "check_issue")
    rows, authors = {}, {}
    page = 1
    while True:
        items = read(repo, f"{path}/comments?per_page=100&page={page}")
        require(isinstance(items, list) and len(items) <= 100, "invalid_page")
        for item in items:
            key = item["id"]
            require(type(key) is int and key > 0 and key not in rows, "unstable_page")
            rows[key] = (text(item["updated_at"]), text(item["body"]))
            authors[key] = author(item)
        require(len(rows) <= count, "unstable_page")
        if len(items) < 100:
            break
        page += 1
    latest = read(repo, path)
    require(len(rows) == count and issue_number(latest) == number
            and latest["comments"] == count and latest["body"] == issue["body"]
            and latest.get("updated_at") == issue.get("updated_at"), "unstable_page")
    return rows, authors


def comments(repo, data):
    return discussion(repo, data)[0]


def outsiders(authors):
    return [key for key, who in authors.items() if who["association"] not in COLLABORATORS]


def reading_context(data):
    return digest([text(data["body"]), data["completed"]])


def register_comments(root, repo, data, rows, authors, timeout):
    require(data["full_read"] is True and data["completed"] is not None, "full_read_required")
    labels = data["comments"]
    external = outsiders(authors)
    require(isinstance(labels, list), "check_comments")
    require(not any(isinstance(label, dict) and type(label.get("id")) is int and label["id"] in external
                    for label in labels),
            "external_comment")
    trusted = [(key, row) for key, row in rows.items() if key not in external]
    require(len(labels) == len(trusted), "check_comments")
    records = []
    context = reading_context(data)
    for (key, (updated, body)), label in zip(trusted, labels):
        require(type(label["gate"]) is int and label["gate"] > 0
                and label["scope"] in ("gate", "integration", "issue")
                and label["kind"] in ("handoff", "self", "pass", "other")
                and type(label["pending"]) is bool, "invalid_classification")
        require(type(label["id"]) is int and label["id"] == key and label["updated_at"] == updated
                and text(label["body"]) == body, "check_comments")
        records.append((repo, data["issue"], key, updated, digest(body), label["gate"],
                        label["scope"], label["kind"], label["pending"], context))
    with ledger(root, timeout) as (db, _), db:
        db.execute("""CREATE TABLE IF NOT EXISTS comment_notes (
            repo TEXT, issue INTEGER, id INTEGER, updated TEXT, fingerprint TEXT,
            gate INTEGER, scope TEXT, kind TEXT, pending INTEGER, context TEXT, PRIMARY KEY(repo,issue,id))""")
        saved = db.execute("SELECT id FROM comment_notes WHERE repo=? AND issue=?",
                           (repo, data["issue"]))
        require(all(row["id"] in rows for row in saved), "missing_comment")
        # Notes of comments whose author is no longer a collaborator are dropped, so deleting them later is fine.
        db.executemany("DELETE FROM comment_notes WHERE repo=? AND issue=? AND id=?",
                       [(repo, data["issue"], key) for key in external])
        db.executemany("INSERT OR REPLACE INTO comment_notes VALUES (?,?,?,?,?,?,?,?,?,?)", records)
    return dict(registered=len(records))


def comment_notes(root, repo, number):
    path = root / git(root, "rev-parse", "--git-common-dir") / "gate-workflow/operations.sqlite3"
    if not path.exists():
        return {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='comment_notes'").fetchone():
            return {}
        db.row_factory = sqlite3.Row
        return {r["id"]: r for r in db.execute(
            "SELECT * FROM comment_notes WHERE repo=? AND issue=?", (repo, number))}


def comment_index(root, repo, data, rows, authors):
    notes = comment_notes(root, repo, data["issue"])
    require(notes.keys() <= rows.keys(), "missing_comment")
    context = reading_context(data)
    previous = len(data["completed"] or [])
    external = outsiders(authors)
    index, needed = [], []
    for key, (updated, body) in rows.items():
        note = notes.get(key)
        if key in external:
            index.append([key, len(body), "external", None])
            continue
        if not note:
            state = "new"
        elif note["updated"] != updated or note["fingerprint"] != digest(body):
            state = "changed"
        elif note["context"] != context:
            state = "stale"
        else:
            state = "same"
        kind = note["kind"] if state == "same" else None
        index.append([key, len(body), state, kind])
        if kind in ("handoff", "self", "pass") and note["scope"] == "gate" and not note["pending"]:
            if note["gate"] < previous or (note["gate"] == previous and kind == "handoff"):
                continue
        needed.append(key)
    return dict(index=index, read=needed, external=[dict(id=key, **authors[key]) for key in external])


def inventory(plan):
    page = 1
    found = {}
    seen = set()
    marker = f"計畫 {plan['id']} / v"
    while True:
        items = read(plan["repo"], f"issues?state=all&per_page=100&page={page}")
        require(isinstance(items, list) and len(items) <= 100, "invalid_page")
        for item in items:
            number = issue_number(item)
            require(number not in seen, "unstable_page")
            seen.add(number)
            if "pull_request" in item:
                continue
            body = item["body"]
            require(body is None or isinstance(body, str), "invalid_body")
            if not body or marker not in body:
                continue
            marks = re.findall(re.escape(marker) + r"([1-9]\d*) / ([1-9]\d*)", body)
            require(len(marks) == body.count(marker) == 1, "ambiguous_marker")
            version, index = map(int, marks[0])
            require(index not in found, "duplicate_marker")
            found[index] = (number, version)
        if len(items) < 100:
            return found
        page += 1


def content(item):
    return digest([text(item["title"]), text(item["body"])])


def check_unmarked(item):
    body = item["body"] or ""
    # A UUID alone is suspicious even if the version or ordinal was lost.
    marker = r"計畫\s+[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}"
    require(not re.search(marker, body, re.I), "recover_only")
    return body


def unmarked(item):
    body = check_unmarked(item)
    return digest([text(item["title"]), body.replace("\r\n", "\n")])


def check_issue(repo, number, expected, started=None, *, legacy=False):
    remote = read(repo, f"issues/{number}")
    require(issue_number(remote) == number and "pull_request" not in remote
            and remote["state"] == "open", "issue_mismatch")
    if legacy:
        actual = unmarked(remote)
        require(started or expected == actual, "issue_mismatch")
    elif started:
        marker = rf"^計畫 {started['plan']} / v[1-9]\d* / {started['ordinal']}$"
        require(re.search(marker, text(remote["body"]), re.M), "marker_missing")
    else:
        require(content(remote) == expected, "issue_mismatch")
    return remote


def record_early_push(db, link, remote):
    """Keep the early push Gates and verification branches the start approved.
    Later edits, resumes and seals never change them."""
    import comparison
    body = text(remote["body"]) if link["plan"] else check_unmarked(remote)
    gates, branches, errors = comparison.early_push(body)
    db.execute("""CREATE TABLE IF NOT EXISTS early_pushes (
        repo TEXT, issue INTEGER, gates TEXT, branches TEXT, PRIMARY KEY(repo, issue))""")
    if "branches" not in [column["name"] for column in db.execute("PRAGMA table_info(early_pushes)")]:
        # A ledger from before verification branches: its rows read as declaring none.
        db.execute("ALTER TABLE early_pushes ADD COLUMN branches TEXT")
    db.execute("INSERT OR IGNORE INTO early_pushes(repo, issue, gates, branches) VALUES (?, ?, ?, ?)",
               (link["repo"], link["issue"], json.dumps([] if errors else gates),
                json.dumps([] if errors else branches)))


def early_record(db, repo, number):
    """The recorded (gates, branches). Read only: an old table without branches declares none."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='early_pushes'").fetchone():
        return [], []
    row = db.execute("SELECT * FROM early_pushes WHERE repo=? AND issue=?", (repo, number)).fetchone()
    if not row:
        return [], []
    branches = row["branches"] if "branches" in row.keys() else None
    return json.loads(row["gates"]), json.loads(branches) if branches else []


def bind(db, plan, item, number):
    db.execute("INSERT OR IGNORE INTO bindings VALUES (?, ?, ?, ?, ?)",
               (plan["repo"], number, plan["id"], item["number"], content(item)))
    link = binding(db, plan["repo"], number)
    require(link["plan"] == plan["id"] and link["ordinal"] == item["number"]
            and link["content"] == content(item), "binding_conflict")


def binding(db, repo, number, *, allow_old=False):
    require(type(number) is int and number > 0, "bad_issue")
    row = db.execute("SELECT * FROM bindings WHERE repo=? AND issue=?", (repo, number)).fetchone()
    if not row and allow_old:
        require(not job(db, repo, number) and not db.execute(
            """SELECT 1 FROM attempts a JOIN plans p ON a.plan=p.id
               WHERE p.repo=? AND a.receipt=?""", (repo, number)).fetchone(), "recover_only")
        remote = read(repo, f"issues/{number}")
        require(issue_number(remote) == number and remote["state"] == "open"
                and "pull_request" not in remote, "issue_mismatch")
        return dict(repo=repo, issue=number, plan=None, ordinal=None, content=unmarked(remote))
    require(row, "recover_only")
    return row


def job(db, repo, number):
    return db.execute("""SELECT * FROM jobs WHERE repo=? AND issue=?
                       ORDER BY seq DESC LIMIT 1""", (repo, number)).fetchone()


def progress(db, link, row, *, send=False, begin=False):
    ticket = dict(repo=link["repo"], issue=link["issue"], fingerprint=link["content"])
    if link["plan"]:
        ticket.update(plan=link["plan"], ordinal=link["ordinal"])
    if row:
        ticket["attempt"] = row["token"]
        required = dependencies(db, link) if link["plan"] else []
        if required:
            ticket["requires"] = required
    result = dict(state=row["state"] if row else "idle", ticket=ticket, send=send, begin=begin)
    if row and row["claimed"]:
        require(row["flow"] in (1, 2), "unknown_flow")
        result["flow"] = row["flow"]
    return result


def target_types(data):
    target = data["targets"]
    require(set(target) == {"roles", "families"}, "target_fields")
    return actors(target["roles"], target["families"])


def slot(db, link):
    return db.execute("SELECT * FROM slots WHERE plan=? AND ordinal=?",
                      (link["plan"], link["ordinal"])).fetchone()


def dependencies(db, link):
    result = []
    for ordinal in json.loads(slot(db, link)["deps"]):
        item = db.execute("""SELECT issue FROM bindings WHERE plan=? AND ordinal=?""",
                          (link["plan"], ordinal)).fetchone()
        require(item, "missing_dependency")
        prior = job(db, link["repo"], item["issue"])
        require(prior and prior["state"] == "delivered", "unverified_dependency")
        merge = db.execute("SELECT merged FROM deliveries WHERE token=?",
                           (prior["token"],)).fetchone()
        require(merge and merge["merged"], "missing_delivery")
        result.append(dict(ordinal=ordinal, issue=item["issue"], merge=merge["merged"]))
    return result


def primary(root, repo):
    first = git(root, "worktree", "list", "--porcelain", "-z").split("\0", 1)[0]
    main = Path(first.removeprefix("worktree "))
    require(repository(main) == repo, "wrong_repository")
    return main


def candidate(root, repo, data):
    require(set(data) <= {"path"} and not git(root, "status", "--porcelain"), "check_issue_tree")
    head = git(root, "rev-parse", "HEAD")
    branch = read(repo, "")["default_branch"]
    target = read(repo, "commits/" + branch)["sha"]
    require(re.fullmatch(r"[0-9a-f]{40}", target), "full_sha_required")
    result = dict(branch=branch, target=target, head=head)
    try:
        tree = git(root, "merge-tree", "--write-tree", target, head)
    except subprocess.CalledProcessError as error:
        if error.returncode != 1:
            raise
        raise Stop(dict(result, stop="merge_conflict", tree=error.output.splitlines()[0]))
    require(re.fullmatch(r"[0-9a-f]{40}", tree), "invalid_tree")
    if "path" in data:
        path = Path(text(data["path"]))
        require(path.is_absolute(), "absolute_path_required")
        path.mkdir(mode=0o700)
        git(root, "worktree", "add", "--detach", "--no-checkout", str(path), target)
        git(path, "read-tree", "-m", "-u", tree)
        require(git(path, "write-tree") == tree, "candidate_mismatch")
    return dict(result, tree=tree)


def main_version(root, repo):
    branch = read(repo, "")["default_branch"]
    require(git(root, "symbolic-ref", "--short", "HEAD") == branch
            and not git(root, "status", "--porcelain"), "main_not_ready")
    tip = read(repo, "commits/" + branch)["sha"]
    require(git(root, "rev-parse", "HEAD") == tip, "main_not_current")
    return branch, tip


def check_pr(repo, branch, number, head, merged):
    require(type(number) is int and number > 0, "pr_required")
    pr = read(repo, f"pulls/{number}")
    require(pr["number"] == number and pr["head"]["sha"] == head
            and pr["base"]["ref"] == branch and pr["base"]["repo"]["full_name"].lower() == repo,
            "pr_mismatch")
    if merged is None:
        require(pr["state"] == "open" and not pr["merged_at"], "check_pr")
    else:
        require(pr["state"] == "closed" and pr["merged_at"]
                and pr["merge_commit_sha"] == merged, "not_merged")
    return pr


def verify_delivery(root, main, link, head, merged, pr):
    repo = link["repo"]
    branch, tip = main
    require(all(isinstance(s, str) and re.fullmatch("[a-f0-9]{40}", s)
                for s in [head, merged]), "full_sha_required")
    git(root, "merge-base", "--is-ancestor", merged, tip)
    if pr is not None:
        check_pr(repo, branch, pr, head, merged)
    else:
        require(head == merged or git(root, "rev-parse", merged+"^2") == head, "merge_mismatch")
    remote = read(repo, f"issues/{link['issue']}")
    require(issue_number(remote) == link["issue"] and "pull_request" not in remote, "not_issue")
    if link["plan"]:
        body = text(remote["body"])
    else:
        body = check_unmarked(remote)
    sections = re.split(r"(?m)^#{1,6} +", body)
    manual = any(s.split("\n", 1)[0].strip() == "人工確認"
                 and re.search(r"(?m)^ *[-*] +\[ \] +\S", s) for s in sections[1:])
    require(remote["state"] == ("open" if manual else "closed"), "closure_mismatch")


def parallel(db, identity):
    return db.execute("SELECT 1 FROM parallel_plans WHERE plan=?", (identity,)).fetchone() is not None


def batch_gate(db, root, link, *, delivery=False):
    if not link["plan"]:
        return main_version(root, link["repo"])
    if not delivery and slot(db, link)["method"] == "single":
        return
    identity, repo = link["plan"], link["repo"]
    main = main_version(root, repo)
    concurrent = parallel(db, identity)
    required = json.loads(slot(db, link)["deps"])
    matches = inventory(dict(id=identity, repo=repo))
    others = db.execute("SELECT * FROM bindings WHERE plan=?", (identity,)).fetchall()
    require(len(others) == len(matches), "missing_mapping")
    for other in others:
        ordinal = other["ordinal"]
        number = other["issue"]
        attempt = latest(db, dict(id=identity), ordinal)
        require(matches.get(ordinal) == (number, slot(db, other)["version"])
                and attempt and attempt["verified"] and attempt["receipt"] == number,
                "missing_mapping")
        if concurrent and ordinal not in required:
            continue
        if ordinal > link["ordinal"]:
            check_issue(repo, number, other["content"])
        if ordinal < link["ordinal"]:
            prior = job(db, repo, number)
            require(prior and prior["state"] == "delivered", "wait")
            done = db.execute("SELECT * FROM deliveries WHERE token=?", (prior["token"],)).fetchone()
            require(done, "missing_delivery")
            verify_delivery(root, main, other, done["head"], done["merged"], done["pr"])
    return main


def deliver(db, root, repo, data):
    ticket = data["ticket"]
    link = binding(db, repo, ticket["issue"])
    row = job(db, repo, link["issue"])
    require(row and row["state"] in ("claimed", "waiting_pr")
            and ticket == progress(db, link, row)["ticket"]
            and digest(text(data["worker"])) == row["worker"], "wrong_attempt")
    method = slot(db, link)["method"] if link["plan"] else "single"
    head = text(data["head"])
    source = digest(text(data["source"]))
    pr = data.get("pr")
    require(method in ("single", "pr" if pr is not None else "merge"), "wrong_method")
    require(not active_resources(db, row["token"]), "resources_in_use")
    landing_row = db.execute("SELECT * FROM landings WHERE token=? ORDER BY seq DESC LIMIT 1",
                             (row["token"],)).fetchone()
    if landing_row:
        require(landing_row["state"] == "synced" and head == landing_row["head"]
                and (pr or data.get("merge") == landing_row["result"]), "unconfirmed_delivery")
    if row["flow"] == 2:
        if data["result"] == "waiting_pr":
            review = confirm_pass(root, row, "pr", live=True)["review"]
            require(review["head"] == head, "wrong_head")
            check_pull(row, review, pr)
        else:
            review = verify_landing(root, row, landing_row, "pr" if pr else "merge")["review"]
            if pr:
                check_pull(row, review, pr, data["merge"])
                require(git(root, "rev-parse", data["merge"]+"^{tree}") == review["tree"], "wrong_tree")
    main = batch_gate(db, root, link, delivery=True)
    if row["state"] == "waiting_pr":
        earlier = db.execute("SELECT * FROM deliveries WHERE token=?", (row["token"],)).fetchone()
        require(earlier and earlier["pr"] == pr and earlier["head"] == head,
                "changed_handoff")
    if data["result"] == "waiting_pr":
        require(not data.get("merge") and pr is not None, "invalid_pending")
        check_pr(repo, main[0], pr, head, None)
        state, merged = "waiting_pr", None
    else:
        require(data["result"] == "closed", "not_closed")
        merged = data["merge"]
        verify_delivery(root, main, link, head, merged, pr)
        state = "delivered"
    with db:
        if pr and row["flow"] == 2:
            db.execute("UPDATE jobs SET pull=? WHERE token=?", (pr, row["token"]))
        db.execute("INSERT OR REPLACE INTO deliveries VALUES (?,?,?,?,?)",
                   (row["token"], head, merged, pr, source))
        db.execute("UPDATE jobs SET state=? WHERE token=?", (state, row["token"]))
        result = progress(db, link, job(db, repo, link["issue"]))
        if state == "delivered":
            watchers = db.execute("""SELECT session,wait FROM resources
                                     WHERE token=? AND state='watching' ORDER BY seq""",
                                  (row["token"],)).fetchall()
            if watchers:
                result["notify"] = [dict(w) for w in watchers]
                db.execute("UPDATE resources SET state='released' WHERE token=? AND state='watching'",
                           (row["token"],))
    return result


def sequence(db, repo, identity, requested=None):
    rows = db.execute("""SELECT s.*, b.issue, b.content FROM slots s LEFT JOIN bindings b
                       USING(plan,ordinal) WHERE s.plan=? ORDER BY ordinal""", (identity,)).fetchall()
    require(rows, "recover_only")
    for row in rows:
        if not row["issue"]:
            return dict(action="check_or_create", ordinal=row["ordinal"])
    if parallel(db, identity):
        states = {}
        blocked = []
        waiting = None
        for row in rows:
            current_job = job(db, repo, row["issue"])
            state = current_job["state"] if current_job else "idle"
            states[row["ordinal"]] = state
            if state == "delivered" or requested not in (None, row["issue"]):
                continue
            item = dict(issue=row["issue"], ordinal=row["ordinal"], blocked=blocked)
            if state == "idle" and all(states[i] == "delivered" for i in json.loads(row["deps"])):
                try:
                    check_issue(repo, row["issue"], row["content"])
                except Stop as error:
                    if error.args[0] != "issue_mismatch":
                        raise
                    blocked.append(row["issue"])
                else:
                    return dict(action="dispatch", **item)
            if not waiting or state == "ended":
                waiting = dict(action="resume" if state == "ended" else "wait", **item)
        return waiting or dict(action="complete")
    for row in rows:
        current_job = job(db, repo, row["issue"])
        state = current_job["state"] if current_job else "idle"
        if state != "delivered":
            action = {"idle": "dispatch", "ended": "resume"}.get(state, "wait")
            return dict(action=action, issue=row["issue"], ordinal=row["ordinal"])
    return dict(action="complete")


def preflight(db, repo, numbers):
    require(isinstance(numbers, list) and numbers and len(set(numbers)) == len(numbers),
            "invalid_order")
    for n in numbers:
        require(type(n) is int and n > 0, "bad_issue")
        require(not job(db, repo, n), "check_original")
        remote = read(repo, f"issues/{n}")
        require(issue_number(remote) == n and "pull_request" not in remote
                and remote["state"] == "open", "issue_mismatch")
        link = db.execute("SELECT * FROM bindings WHERE repo=? AND issue=?", (repo, n)).fetchone()
        if link:
            require(link["content"] == content(remote), "recover_only")
        else:
            check_unmarked(remote)
    return dict(checked=numbers)


def delivery_owner(db):
    return db.execute("SELECT * FROM landings WHERE state IN ('merging','pushing','updating')").fetchone()


def dispatch(db, root, repo, action, data):
    fields = {"dispatch": {"issue", "plan"}, "direct": {"issue", "reply", "worker"},
              "enqueue": {"issue", "reply"}, "resume": {"ticket"}}
    if action == "resume" and "worker" in data:
        fields[action].add("worker")
    require(set(data) == fields[action] | {"targets", "source"}, "dispatch_fields")
    resume = action == "resume"
    number = data["ticket"]["issue"] if resume else data["issue"]
    link = binding(db, repo, number, allow_old=action in ("direct", "enqueue"))
    targets = target_types(data)
    source = digest(text(data["source"]))
    prior = job(db, repo, link["issue"])
    direct = action == "direct" or (resume and "worker" in data)
    worker = digest(text(data["worker"])) if direct else None
    continuing = False
    if resume:
        require(prior and prior["state"] == "ended"
                and data["ticket"] == progress(db, link, prior)["ticket"]
                and prior["targets"] == digest(targets) and prior["worker"] != worker,
                "cannot_resume")
        if direct:
            check_worker(db, link, worker)
        reply = prior["approval"]
        continuing = bool(prior["claimed"])
    elif action == "dispatch":
        plan = data["plan"]
        approved = current(db, repo, plan)
        require(approved["mode"] == "start" and link["plan"] == plan["id"], "not_authorized")
        item = plan["issues"][link["ordinal"] - 1]
        require(content(item) == link["content"] and targets == actors(plan["roles"], plan["families"]),
                "dispatch_mismatch")
        reply = approved["reply"]
    else:
        # Separate, explicit "start issue" never upgrades the original create-only choice.
        approved = db.execute("SELECT * FROM plans WHERE id=?", (link["plan"],)).fetchone()
        reply = digest(text(data["reply"]))
        if link["plan"]:
            require(approved and approved["mode"] and reply != approved["reply"],
                    "separate_start_required")
    if prior and not resume:
        return progress(db, link, prior)
    require(not delivery_owner(db), "delivery_in_progress")
    if link["plan"]:
        selected = sequence(db, repo, link["plan"], None if action == "dispatch" else number)
        require(selected.get("issue") == number and
                selected["action"] == ("resume" if resume else "dispatch"), "out_of_order")
    batch_gate(db, root, link)
    remote = check_issue(repo, number, link["content"], link if continuing else None,
                         legacy=not link["plan"])
    with db:
        db.execute("BEGIN IMMEDIATE")
        require(job(db, repo, number) == prior, "stale_dispatch")
        if not link["plan"] and not prior:
            db.execute("INSERT INTO bindings VALUES (?, ?, NULL, NULL, ?)",
                       (repo, number, link["content"]))
        if not continuing:
            record_early_push(db, link, remote)
        db.execute("""INSERT INTO jobs(repo,issue,token,targets,source,approval,state,
                   claimed,worker,receipt,previous,flow) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (repo, number, uuid.uuid4().hex, digest(targets), source, reply,
                    "claimed" if direct else "pending", direct or continuing, worker,
                    source if direct else None, prior["token"] if prior else None,
                    prior["flow"] if continuing else 2 if direct else None))
        if continuing:
            db.execute("UPDATE jobs SET checkout=?,topic=?,pull=? WHERE previous=?",
                       (prior["checkout"], prior["topic"], prior["pull"], prior["token"]))
        if resume:
            db.execute("UPDATE resources SET token=? WHERE token=? AND state='watching'",
                       (job(db, repo, number)["token"], prior["token"]))
    return progress(db, link, job(db, repo, number), send=not direct, begin=direct)


def check_worker(db, link, worker):
    require(not db.execute("""SELECT 1 FROM jobs WHERE repo=? AND issue=?
            AND state='ended' AND worker=?""", (link["repo"], link["issue"], worker)).fetchone(),
            "wrong_worker")


def active_resources(db, token):
    return [r["wait"] for r in db.execute("""SELECT wait FROM resources
            WHERE token=? AND state IN ('held','waiting') ORDER BY wait""", (token,))]


def retire(db, root, repo, row, check):
    token = row["token"]
    require(row["state"] != "waiting_pr" and check and check["exited"] is True
            and check["waits"] == active_resources(db, token) and text(check["remote"])
            and main_version(root, repo)[1] == check["main"], "check_original")
    require(not db.execute("""SELECT 1 FROM landings WHERE token=?
            AND state NOT IN ('waiting','stale')""", (token,)).fetchone(), "check_delivery")
    before = {r["wait"] for r in eligible(db)}
    db.execute("""UPDATE resources SET state='released'
               WHERE token=? AND state IN ('held','waiting')""", (token,))
    notify = [dict(session=r["session"], wait=r["wait"])
              for r in eligible(db) if r["wait"] not in before]
    front = db.execute("SELECT token FROM landings WHERE state='waiting' ORDER BY seq LIMIT 1").fetchone()
    db.execute("UPDATE landings SET state='stale' WHERE token=? AND state='waiting'", (token,))
    if front and front["token"] == token and not delivery_owner(db):
        following = db.execute("SELECT session,wait FROM landings WHERE state='waiting' ORDER BY seq LIMIT 1").fetchone()
        if following:
            notify.append(dict(following))
    return notify


def receive(db, root, repo, action, data):
    check = data.pop("check", None) if action == "receipt" and data.get("state") == "ended_unavailable" else None
    extra = "state" if action == "receipt" else "targets"
    require(set(data) == {"worker", "source", "ticket", extra}, "receipt_fields")
    ticket = data["ticket"]
    link = binding(db, repo, ticket["issue"])
    row = job(db, repo, link["issue"])
    require(row and ticket == progress(db, link, row)["ticket"], "wrong_attempt")
    worker = digest(text(data["worker"]))
    if (action == "receipt" and data["state"] == "ended_unavailable"
            and row["state"] == "ended" and row["worker"] == worker):
        # The original worker resending an end already recorded only reports it; nothing is retired again.
        text(data["source"])
        return dict(progress(db, link, row), notify=[])
    check_worker(db, link, worker)
    require(row["worker"] in (None, worker) and row["state"] not in ("ended", "delivered"), "wrong_worker")
    source = digest(text(data["source"]))
    if action == "receipt":
        state = data["state"]
        require(state in ("ready", "ended_unavailable"), "unknown_state")
        if state == "ended_unavailable":
            require(row["worker"] == worker and row["receipt"] != source, "unknown_worker")
            state = "ended"
        elif row["state"] in ("claimed", "waiting_pr"):
            return progress(db, link, row)
        with db:
            notify = retire(db, root, repo, row, check) if state == "ended" and row["claimed"] else []
            db.execute("UPDATE jobs SET state=?, worker=?, receipt=? WHERE token=?",
                       (state, worker, source, row["token"]))
        return dict(progress(db, link, job(db, repo, link["issue"])), notify=notify)
    require(row["targets"] == digest(target_types(data)), "wrong_agents")
    if row["state"] in ("claimed", "waiting_pr"):
        return progress(db, link, row)
    require(not delivery_owner(db), "delivery_in_progress")
    batch_gate(db, root, link)
    remote = check_issue(repo, link["issue"], link["content"], link if row["claimed"] else None,
                         legacy=not link["plan"])
    with db:
        db.execute("BEGIN IMMEDIATE")
        require(job(db, repo, link["issue"]) == row, "stale_dispatch")
        if not row["claimed"]:
            record_early_push(db, link, remote)
        db.execute("UPDATE jobs SET state='claimed', claimed=1, flow=COALESCE(flow,2), worker=?, receipt=? WHERE token=?",
                   (worker, source, row["token"]))
    return progress(db, link, job(db, repo, link["issue"]), begin=True)


def latest(db, plan, ordinal, action="create"):
    return db.execute("""SELECT * FROM attempts WHERE plan=? AND ordinal=? AND action=?
                       ORDER BY seq DESC LIMIT 1""", (plan["id"], ordinal, action)).fetchone()


def reserve(db, plan, ordinal, prior, **extra):
    with db:
        db.execute("BEGIN IMMEDIATE")
        require(current(db, plan["repo"], plan)["mode"], "not_confirmed")
        require(latest(db, plan, ordinal) == prior, "stale_attempt")
        token = uuid.uuid4().hex
        db.execute("""INSERT INTO attempts(plan, ordinal, action, token, fingerprint,
                   decision, risk, original) VALUES (?, ?, 'create', ?, ?, ?, ?, ?)""",
                   (plan["id"], ordinal, token, digest(plan), extra.get("decision"),
                    extra.get("risk"), extra.get("original")))
    return token


def record(db, plan, ordinal, token, **updates):
    with db:
        db.execute("BEGIN IMMEDIATE")
        require(latest(db, plan, ordinal)["token"] == token, "stale_attempt")
        columns = ", ".join(f"{key}=?" for key in updates)
        db.execute(f"UPDATE attempts SET {columns} WHERE token=?", (*updates.values(), token))


def send(db, lock, plan, item, token, timeout):
    args = api(plan["repo"], "issues") + ["--method", "POST", "--input", "-"]
    body = json.dumps(dict(title=item["title"], body=item["body"])).encode()
    process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, pass_fds=(lock.fileno(),))
    try:
        out, _ = process.communicate(body, timeout=timeout)
    except subprocess.TimeoutExpired:
        process.terminate()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)
        process.stdout.close()
        out = None
    record(db, plan, item["number"], token, ended=1)
    require(out and not process.returncode, "check_remote")
    number = issue_number(json.loads(out))
    record(db, plan, item["number"], token, receipt=number)
    return number


def risk_report(plan, ordinal, attempt):
    return dict(stop="pending", repo=plan["repo"], plan=plan["id"], ordinal=ordinal,
                fingerprint=digest(plan), attempt=attempt["token"],
                original=attempt["original"] if attempt["original"] == "unknown" else None,
                process="ended" if attempt["ended"] else "unknown",
                risk="late_remote" if attempt["ended"] else "unknown_sender_and_late_remote",
                scope="all_open_and_closed_issues", matches=0)


def create(db, lock, root, plan, item, timeout, retry=None):
    ordinal = item["number"]
    attempt = latest(db, plan, ordinal)
    if attempt and attempt["verified"] and job(db, plan["repo"], attempt["receipt"]):
        require(not retry, "no_pending_attempt")
        return status(db, plan)
    extra = {}
    if retry is not None:
        require(attempt and not attempt["receipt"], "no_pending_attempt")
        report = risk_report(plan, ordinal, attempt)
        require(attempt["checked"] == digest(report) and report == retry["permit"]
                and retry["accept"] == report["risk"], "invalid_permit")
        decision = digest(text(retry["reply"]))
        require(decision != current(db, plan["repo"], plan)["reply"], "separate_decision")
        extra = dict(decision=decision, risk=report["risk"], original=attempt["token"])
    matches = inventory(plan)
    require(all(i <= len(plan["issues"]) for i in matches), "unexpected_marker")
    for other in plan["issues"]:
        i = other["number"]
        if i == ordinal:
            continue
        prior = latest(db, plan, i)
        if prior and prior["receipt"]:
            require(i in matches and matches[i][0] == prior["receipt"], "receipt_mismatch")
        if i in matches:
            check_issue(plan["repo"], matches[i][0], content(other))
    match = matches.get(ordinal)
    require(repository(root) == plan["repo"], "repo_changed")
    if attempt and attempt["receipt"]:
        require(match and match[0] == attempt["receipt"], "receipt_mismatch")
    if match:
        number = match[0]
        check_issue(plan["repo"], number, content(item))
        token = attempt["token"] if attempt else reserve(db, plan, ordinal, None)
    else:
        if attempt and retry is None:
            report = risk_report(plan, ordinal, attempt)
            record(db, plan, ordinal, attempt["token"], checked=digest(report))
            raise Stop(report)
        try:
            privacy.check_issues(root, plan["issues"])
        except privacy.Blocked as e:
            raise Stop(dict(stop="privacy_blocked", category=str(e)))
        token = reserve(db, plan, ordinal, attempt, **extra)
        number = send(db, lock, plan, item, token, timeout)
        check_issue(plan["repo"], number, content(item))
    record(db, plan, ordinal, token, receipt=number, verified=1)
    with db:
        bind(db, plan, item, number)
    return status(db, plan)


def recover(db, repo, old, draft):
    identity = old["id"]
    require(isinstance(identity, str) and str(uuid.UUID(identity)) == identity
            and old["repo"] == repo, "bad_locator")
    require(type(old["version"]) is int and old["version"] >= 1, "bad_version")
    local = db.execute("SELECT * FROM plans WHERE id=?", (identity,)).fetchone()
    require(not local or local["repo"] == repo, "wrong_repository")
    matches = inventory(old)
    size = len(draft["issues"])
    require(all(i <= size for i in matches), "unexpected_marker")
    slots = db.execute("SELECT * FROM slots WHERE plan=? ORDER BY ordinal", (identity,)).fetchall()
    if slots:
        require(len(slots) == size, "changed_layout")
    versions = {i: match[1] for i, match in matches.items()}
    version = max(old["version"], local["version"] if local else 0, *versions.values()) + 1
    new = present(repo, draft, identity, version, versions)
    for item in new["issues"]:
        i = item["number"]
        if slots:
            slot = slots[i-1]
            require(slot["method"] == item["method"]
                    and json.loads(slot["deps"]) == item["depends"], "changed_layout")
        prior = latest(db, old, i)
        if prior and prior["receipt"]:
            require(i in matches and matches[i][0] == prior["receipt"], "receipt_mismatch")
        if i in matches:
            check_issue(repo, matches[i][0], content(item))
    # With no ledger, a missing remote issue is not proof that it was never sent.
    with db:
        for item in new["issues"]:
            i = item["number"]
            if not latest(db, old, i) and (not local or i in matches):
                db.execute("""INSERT INTO attempts(plan, ordinal, action, token, fingerprint, original)
                           VALUES (?, ?, 'create', ?, ?, 'unknown')""",
                           (identity, i, uuid.uuid4().hex, digest(new)))
            if i in matches:
                number = matches[i][0]
                bind(db, new, item, number)
                db.execute("UPDATE attempts SET receipt=?, verified=1 WHERE token=?",
                           (number, latest(db, old, i)["token"]))
        return save(db, new)


def status(db, plan):
    row = current(db, plan["repo"], plan)
    result = dict(mode=row["mode"], fingerprint=row["fingerprint"])
    if len(plan["issues"]) > 1:
        items = []
        for item in plan["issues"]:
            i = item["number"]
            attempt = latest(db, plan, i)
            state = dict(number=i, state="unsent")
            if attempt:
                state.update(attempt=attempt["token"], state="pending")
                if attempt["verified"]:
                    number = attempt["receipt"]
                    row = job(db, plan["repo"], number)
                    state.update(issue=number, state=row["state"] if row else "verified")
            items.append(state)
        return dict(result, items=items, verified=all("issue" in x for x in items))
    attempt = latest(db, plan, 1)
    if attempt:
        result.update(attempt=attempt["token"], verified=bool(attempt["verified"]))
        if attempt["verified"]:
            result["issue"] = attempt["receipt"]
            row = job(db, plan["repo"], attempt["receipt"])
            if row:
                result["state"] = row["state"]
    return result


def pending_item(db, plan):
    for item in plan["issues"]:
        attempt = latest(db, plan, item["number"])
        if not attempt or not attempt["verified"]:
            return item
    return None


def bind_work(db, root, repo, data):
    ticket = data["ticket"]
    link = binding(db, repo, ticket["issue"])
    row = job(db, repo, ticket["issue"])
    require(row and row["state"] in ("claimed", "waiting_pr") and row["flow"] == 2
            and data["role"] == "A" and ticket == progress(db, link, row)["ticket"], "wrong_attempt")
    checkout = str(root.resolve())
    topic = git(root, "symbolic-ref", "--short", "HEAD")
    require(root.resolve() != primary(root, repo).resolve()
            and topic != read(repo, "")["default_branch"], "wrong_checkout")
    common = root / git(root, "rev-parse", "--git-common-dir")
    (common / "gate-workflow/bound-v2").touch(mode=0o600, exist_ok=True)
    if row["checkout"]:
        require((row["checkout"], row["topic"]) == (checkout, topic), "changed_checkout")
    else:
        require(not db.execute("""SELECT 1 FROM jobs WHERE state IN ('claimed','waiting_pr','ready','pending')
                                  AND (checkout=? OR topic=?)""", (checkout, topic)).fetchone(), "already_bound")
        with db:
            db.execute("UPDATE jobs SET checkout=?,topic=? WHERE token=?", (checkout, topic, row["token"]))
    db.execute("""CREATE TABLE IF NOT EXISTS origins (
        repo TEXT, issue INTEGER, sha TEXT, PRIMARY KEY(repo, issue))""")
    saved = db.execute("SELECT sha FROM origins WHERE repo=? AND issue=?",
                       (repo, ticket["issue"])).fetchone()
    if not saved:
        branch = read(repo, "")["default_branch"]
        tip = read(repo, "commits/"+branch)["sha"]
        origin = data.get("origin") or git(root, "merge-base", tip, "HEAD")
        require(re.fullmatch("[a-f0-9]{40}", origin), "invalid_origin")
        for ref in ("HEAD", tip):
            git(root, "merge-base", "--is-ancestor", origin, ref)
        with db:
            db.execute("INSERT INTO origins VALUES (?,?,?)", (repo, ticket["issue"], origin))
    else:
        require(data.get("origin", saved["sha"]) == saved["sha"], "changed_origin")
    return dict(state="bound")


def discussion_proof(repo, issue, body):
    rows, authors = discussion(repo, dict(role="A", issue=issue, body=body))
    external = outsiders(authors)
    return digest({key: row for key, row in rows.items() if key not in external})


def reject_outsiders(repo, issue, rows, body=None):
    """Stop when A lists an external comment as checked."""
    if body is None:
        body = read(repo, f"issues/{issue}")["body"]
    _, authors = discussion(repo, dict(role="A", issue=issue, body=body))
    require(not set(rows) & set(outsiders(authors)), "external_comment")


def rounds_proof(root, repo, issue):
    import reviews
    path = root / git(root, "rev-parse", "--git-common-dir") / "gate-workflow/reviews.sqlite3"
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        import rulings
        key = digest([repo, issue])
        rows = reviews.snapshot(db, key)
        require(set(rulings.status(db, key, rows)["held"]) <= {"review"}, "delivery_held")
    require(rows and rows[-1]["effect"] == "reset", "missing_pass")
    return rows[-1], digest(rows)


def checked_comments(data):
    checked = data["checked_comments"]
    rows = {item["id"]: (text(item["updated_at"]), text(item["body"])) for item in checked}
    require(len(rows) == len(checked) and all(type(i) is int and i > 0 for i in rows), "invalid_comment")
    return rows


def acknowledge(db, root, repo, data):
    ticket = data["ticket"]
    issue = ticket["issue"]
    row = job(db, repo, issue)
    require(row and row["state"] in ("claimed", "waiting_pr") and row["flow"] == 2
            and data["role"] == "A" and ticket == progress(db, binding(db, repo, issue), row)["ticket"],
            "wrong_attempt")
    seal = json.loads(row["seal"])
    rows = checked_comments(data)
    reject_outsiders(repo, issue, rows)
    last, history = rounds_proof(root, repo, issue)
    require(history == seal["history"] and last["token"] == data["round"], "changed_round")
    require(digest({i: rows[i] for i in seal["ids"]}) == seal["comments"], "changed_comment")
    seal.update(ids=sorted(rows), comments=digest(rows), checked=digest(text(data["source"])))
    confirm_pass(root, dict(row, seal=json.dumps(seal)), seal["method"])
    with db:
        db.execute("UPDATE jobs SET seal=? WHERE token=?", (json.dumps(seal), row["token"]))
    return dict(state="checked")


def seal_pass(root, repo, data, timeout):
    import comparison
    ticket = data["ticket"]
    review = data["review"]
    context = review["context"]
    with ledger(root, timeout) as (db, lock):
        bind_work(db, root, repo, data)
    rows = checked_comments(data)
    reject_outsiders(repo, ticket["issue"], rows, data["body"])
    result = comparison.run(sys.modules[__name__], root, repo, data, timeout, formal=True)
    require(result["step"] in ("deliver", "open_pr", "wait_merge", "merged"), "missing_pass")
    with ledger(root, timeout) as (db, lock):
        bind_work(db, root, repo, data)
        last, history = rounds_proof(root, repo, ticket["issue"])
        require(last["token"] == review["round"] and last["owner"] == digest(ticket)
                and last["source"] == digest([rows[last["handoff"]], rows[last["comment"]]]),
                "changed_round")
        seal = dict(ids=sorted(rows), history=history, body=digest(text(data["body"])), comments=digest(rows),
                    method=data["plan"]["method"], review={k: context[k]
                    for k in ("branch", "target", "tree", "head")})
        row = job(db, repo, ticket["issue"])
        link = binding(db, repo, ticket["issue"])
        if link["plan"]:
            require(slot(db, link)["method"] in ("single", seal["method"]), "wrong_method")
        if "merged" in context:
            seal.update(merged=context["merged"], pr=context["pr"])
            check_pull(row, context, context["pr"], context["merged"])
        confirm_pass(root, dict(row, seal=json.dumps(seal)), seal["method"], live="merged" not in context)
        with db:
            db.execute("UPDATE jobs SET seal=? WHERE token=?", (json.dumps(seal), row["token"]))
    return dict(state="sealed")


def confirm_pass(root, row, method, *, live=False, review=None, proof=None):
    require(row["flow"] == 2 and row["seal"], "missing_pass")
    seal = json.loads(row["seal"])
    repo, issue = row["repo"], row["issue"]
    require(method == seal["method"] and (review is None or review == seal["review"])
            and (proof is None or proof == seal["history"]), "changed_pass")
    require(rounds_proof(root, repo, issue)[1] == seal["history"], "changed_round")
    body = text(read(repo, f"issues/{issue}")["body"])
    require(digest(body) == seal["body"] and discussion_proof(repo, issue, body) == seal["comments"],
            "check_comments")
    if live:
        require("merged" not in seal, "already_merged")
        checkout = Path(row["checkout"])
        require(repository(checkout) == repo and git(checkout, "symbolic-ref", "--short", "HEAD") == row["topic"]
                and candidate(checkout, repo, {}) == seal["review"], "changed_checkout")
    return seal


def matching_work(db, root, repo, topic, pull=None):
    rows = db.execute("""SELECT * FROM jobs WHERE flow=2 AND state IN ('claimed','waiting_pr','pending','ready')
                         AND (checkout=? OR topic=? OR (repo=? AND pull=?))""",
                      (str(root.resolve()), topic, repo, pull)).fetchall()
    if not rows:
        return None
    row = rows[0]
    require(len(rows) == 1 and row["repo"] == repo and row["topic"] == topic, "wrong_branch")
    return row


def check_pull(row, review, number, merged=None):
    require(row["pull"] in (None, number), "wrong_pr")
    remote = check_pr(row["repo"], review["branch"], number, review["head"], merged)
    require(remote["head"]["ref"] == row["topic"]
            and remote["head"]["repo"]["full_name"].lower() == row["repo"], "wrong_pr_branch")


@contextmanager
def guard_pr(root, repo, data, number):
    common = root / git(root, "rev-parse", "--git-common-dir")
    if not (common / "gate-workflow/operations.sqlite3").exists():
        require(not (common / "gate-workflow/bound-v2").exists(), "missing_ledger")
        yield
        return
    with ledger(root, 0) as (db, lock):
        if not db.execute("SELECT 1 FROM jobs WHERE flow=2 AND checkout IS NOT NULL AND state!='delivered'").fetchone():
            yield
            return
        if number:
            topic = read(repo, f"pulls/{number}")["head"]["ref"]
        else:
            topic = data["head"].split(":")[-1].removeprefix("refs/heads/")
        row = matching_work(db, root, repo, topic, number)
        if row:
            review = confirm_pass(root, row, "pr", live=True)["review"]
            if number:
                check_pull(row, review, number)
            else:
                require(row["pull"] is None and data["base"] == review["branch"]
                        and data["head"] in (topic, repo.split("/")[0]+":"+topic)
                        and read(repo, "commits/"+topic)["sha"] == review["head"], "wrong_pr")
        response = {}
        yield response
        if row:
            actual = response["number"]
            require(number in (None, actual), "wrong_pr")
            check_pull(row, review, actual)
            with db:
                db.execute("UPDATE jobs SET pull=? WHERE token=?", (actual, row["token"]))


def guard_push(root, repo, data):
    # Called after privacy checks. Persist uncertainty before Git can send anything.
    common = root / git(root, "rev-parse", "--git-common-dir")
    if not (common / "gate-workflow/operations.sqlite3").exists():
        require(not (common / "gate-workflow/bound-v2").exists(), "missing_ledger")
        require("delivery" not in data, "missing_delivery")
        return
    with ledger(root, 0) as (db, lock):
        owner = delivery_owner(db)
        if not owner or owner["branch"] != data["branch"]:
            require("delivery" not in data, "wrong_delivery")
            row = matching_work(db, root, repo, data["branch"])
            if row:
                require(row["checkout"] == str(root.resolve()), "wrong_head")
                if row["seal"]:
                    try:
                        require(confirm_pass(root, row, "pr", live=True)["review"]["head"] == data["head"],
                                "wrong_head")
                    except Stop:
                        # A sealed PASS that no longer holds still allows a push the start declared.
                        if not early_release(db, row):
                            raise
                else:
                    require(early_record(db, row["repo"], row["issue"])[0], "missing_pass")
                    require(early_release(db, row), "undeclared_push")
            if db.execute("SELECT 1 FROM jobs WHERE repo=? AND state!='delivered'", (repo,)).fetchone():
                require(data["branch"] != read(repo, "")["default_branch"], "missing_delivery")
            if not row:
                # Only reached for a branch other than the default: active work above already stopped it.
                guard_commits(db, root, repo, data)
            return
        require(owner["state"] == "merging" and owner["wait"] == data.get("delivery")
                and root.resolve() == primary(root, repo).resolve(), "wrong_delivery")
        row = db.execute("SELECT * FROM jobs WHERE token=?", (owner["token"],)).fetchone()
        require(row and row["repo"] == repo and row["flow"] in (1, 2), "wrong_owner")
        if row["flow"] == 2:
            verify_landing(root, row, owner, "merge", live=True)
        checkout = Path(owner["checkout"])
        require(git(checkout, "rev-parse", "HEAD") == owner["head"]
                and not git(checkout, "status", "--porcelain"), "check_issue_tree")
        head, target = data["head"], owner["target"]
        require(git(root, "rev-parse", "HEAD^{tree}") == owner["tree"], "wrong_tree")
        require(not owner["result"] or head == owner["result"], "changed_result")
        if head == owner["head"]:
            git(root, "merge-base", "--is-ancestor", target, head)
        else:
            require(git(root, "show", "-s", "--format=%P", head).split() ==
                    [target, owner["head"]], "wrong_parents")
        require(read(repo, "")["default_branch"] == owner["branch"]
                and read(repo, "commits/" + owner["branch"])["sha"] == target, "target_changed")
        require(git(root, "rev-parse", "HEAD") == head and not git(root, "status", "--porcelain"),
                "main_not_ready")
        with db:
            db.execute("UPDATE landings SET state='pushing',result=?,attempt=? WHERE wait=?",
                       (head, uuid.uuid4().hex, owner["wait"]))


def early_release(db, row, branch=None):
    """A push before the final PASS: the current Gate is within the declaration the start recorded,
    and the live declaration still matches it. branch names a verification branch; None is the issue branch."""
    import comparison
    gates, branches = early_record(db, row["repo"], row["issue"])
    if not gates or (branch is not None and branch not in branches):
        return False
    body = read(row["repo"], f"issues/{row['issue']}")["body"] or ""
    found, errors = comparison.layout(body)
    if errors:
        return False
    current = next((gate["number"] for gate in found if not gate["checked"]), len(found))
    declared, named, errors = comparison.early_push(body)
    return current >= min(gates) and not errors and declared == gates and named == branches


def has_ref(root, name):
    return subprocess.run(["git", "-C", str(root), "show-ref", "--verify", "--quiet", "refs/heads/" + name],
                          capture_output=True).returncode == 0


def guard_commits(db, root, repo, data):
    """A push that matched no work may not carry another active issue's undelivered commits,
    except to a verification branch that issue declared."""
    rows = [row for row in db.execute(
        """SELECT * FROM jobs WHERE seq IN (SELECT MAX(seq) FROM jobs WHERE repo=? GROUP BY issue)
           AND repo=? AND flow=2 AND state!='delivered' AND topic IS NOT NULL""", (repo, repo))
        if has_ref(root, row["topic"])]
    if not rows:
        return
    tip = read(repo, "commits/" + read(repo, "")["default_branch"])["sha"]
    require(subprocess.run(["git", "-C", str(root), "cat-file", "-e", tip + "^{commit}"],
                           capture_output=True).returncode == 0, "stale_default_branch")
    pushed = set(git(root, "rev-list", data["head"], "--not", tip).split())
    hits = [row for row in rows
            if pushed & set(git(root, "rev-list", "refs/heads/" + row["topic"], "--not", tip).split())]
    if not hits:
        return
    owner = hits[0]
    require(len(hits) == 1 and owner["state"] in ("claimed", "waiting_pr")
            and early_release(db, owner, data["branch"]), "unbound_issue_commits")


def verify_landing(root, row, step, method, *, live=False):
    require(step and step["proof"] and step["checkout"] == row["checkout"], "missing_landing")
    review = {k: step[k] for k in ("head", "branch", "target", "tree")}
    return confirm_pass(root, row, method, review=review, proof=step["proof"], live=live)


def leave_line(db, wait, state, *, restored=False):
    with db:
        db.execute("UPDATE landings SET state=? WHERE wait=?", (state, wait))
        front = db.execute("""SELECT session,wait FROM landings
                            WHERE state='waiting' ORDER BY seq LIMIT 1""").fetchone()
        notify = [dict(front)] if front else []
        if state == "synced" or restored:
            notify.extend(dict(r) for r in db.execute(
                "SELECT session,wait FROM resources WHERE state='paused' ORDER BY seq"))
            db.execute("UPDATE resources SET state='released' WHERE state='paused'")
    return dict(state=state, run=False, notify=notify)


def landing(db, root, repo, action, data):
    recovering = action in ("retry_push", "withdraw_land")
    if recovering:
        data, proof = data["request"], data["proof"]
    ticket, review = data["ticket"], data["review"]
    link = binding(db, repo, ticket["issue"])
    row = job(db, repo, link["issue"])
    pr = data.get("pr")
    require(row and row["state"] in (("claimed", "waiting_pr") if pr else ("claimed",))
            and ticket == progress(db, link, row)["ticket"]
            and digest(text(data["worker"])) == row["worker"], "wrong_attempt")
    method = slot(db, link)["method"] if link["plan"] else "single"
    require(method in ("single", "pr" if pr else "merge"), "wrong_method")
    if row["state"] == "waiting_pr":
        pending = db.execute("SELECT * FROM deliveries WHERE token=?", (row["token"],)).fetchone()
        require(pending and pending["pr"] == pr and pending["head"] == review["head"],
                "changed_handoff")
    wait, session = text(data["wait"]), text(data["session"])
    require(re.fullmatch("[a-zA-Z0-9_-]{1,80}", wait), "invalid_wait")
    source = digest(text(data["source"]))
    key = digest([data, str(root.resolve())])
    step = db.execute("SELECT * FROM landings WHERE wait=?", (wait,)).fetchone()
    require(not step or step["request"] == key, "wrong_step")
    if recovering:
        if action == "withdraw_land" and row["flow"] == 2 and step and step["state"] == "waiting":
            require(proof["exited"] is True and proof["attempt"] is None and text(proof["failed"]),
                    "check_original")
            return leave_line(db, wait, "stale")
        require(step and step["state"] in ("merging", "pushing") and proof["exited"] is True
                and text(proof["failed"]) and proof["attempt"] == step["attempt"], "check_original")
        main = primary(root, repo)
        branch = step["branch"]
        if action == "withdraw_land":
            require(main_version(main, repo) == (branch, step["target"]), "check_original")
            return leave_line(db, wait, "stale", restored=True)
        require(step["state"] == "pushing", "check_original")
        require(read(repo, "")["default_branch"] == branch
                and read(repo, "commits/" + branch)["sha"] == step["target"]
                and git(main, "symbolic-ref", "--short", "HEAD") == branch
                and git(main, "rev-parse", "HEAD") == step["result"]
                and not git(main, "status", "--porcelain"), "check_original")
        if row["flow"] == 2:
            require(not step["retried"] and text(proof["verified"]), "retry_denied")
            verify_landing(root, row, step, "merge", live=True)
        with db:
            db.execute("UPDATE landings SET state='merging',retried=1 WHERE wait=?", (wait,))
        return dict(state="merging", run=True, head=step["result"])
    if action == "reconcile":
        require(step and step["state"] in ("pushing", "updating"), "unconfirmed_delivery")
        require(main_version(primary(root, repo), repo) == (step["branch"], step["result"]),
                "unconfirmed_delivery")
        return leave_line(db, wait, "synced")
    if step and step["state"] != "waiting":
        return dict(state=step["state"], run=False, attempt=step["attempt"])
    history = None
    if row["flow"] == 2:
        require(row["checkout"] == str(root.resolve()), "wrong_checkout")
        seal = confirm_pass(root, row, "pr" if pr else "merge", review=review,
                            proof=step["proof"] if step else None)
        if "merged" in seal:
            require(pr == seal["pr"] and data["merge"] == seal["merged"], "wrong_merge")
        history = seal["history"]
    if not step:
        require(not db.execute("""SELECT 1 FROM landings WHERE token=? AND
                (source=? OR state!='stale')""", (row["token"], source)).fetchone(), "check_original")
        require(set(review) == {"head", "tree", "target", "branch"}, "review_fields")
        require(all(re.fullmatch("[0-9a-f]{40}", review[k]) for k in ("target", "head", "tree")),
                "full_sha_required")
        require(git(root, "rev-parse", "HEAD") == review["head"]
                and not git(root, "status", "--porcelain"), "check_issue_tree")
        with db:
            db.execute("""INSERT INTO landings(wait,token,request,session,source,checkout,branch,target,head,tree,state,proof)
                       VALUES (?,?,?,?,?,?,?,?,?,?,'waiting',?)""", (wait, row["token"], key, session,
                       source, str(root.resolve()), review["branch"], review["target"], review["head"], review["tree"], history))
    front = db.execute("SELECT wait FROM landings WHERE state='waiting' ORDER BY seq LIMIT 1").fetchone()
    if delivery_owner(db) or front["wait"] != wait:
        return dict(state="waiting", run=False)
    main = primary(root, repo)
    try:
        branch = read(repo, "")["default_branch"]
        if pr:
            merged = data["merge"]
            require(re.fullmatch("[0-9a-f]{40}", merged), "full_sha_required")
            if row["flow"] == 2:
                check_pull(row, review, pr, merged)
                require(git(root, "symbolic-ref", "--short", "HEAD") == row["topic"]
                        and (merged == review["head"] or git(main, "rev-parse", merged+"^1") == review["target"]),
                        "changed_target")
            check_pr(repo, branch, pr, review["head"], merged)
            tip = read(repo, "commits/" + branch)["sha"]
            require(branch == review["branch"] and git(main, "symbolic-ref", "--short", "HEAD") == branch
                    and not git(main, "status", "--porcelain"), "main_not_ready")
            require(git(root, "rev-parse", "HEAD") == review["head"]
                    and not git(root, "status", "--porcelain"), "check_issue_tree")
            git(main, "merge-base", "--is-ancestor", "HEAD", tip)
            git(main, "merge-base", "--is-ancestor", merged, tip)
            git(main, "merge-base", "--is-ancestor", review["target"], merged)
            require(git(main, "rev-parse", merged+"^{tree}") == review["tree"]
                    == git(main, "merge-tree", "--write-tree", review["target"], review["head"]),
                    "candidate_mismatch")
            with db:
                db.execute("UPDATE landings SET state='updating',result=? WHERE wait=?", (tip, wait))
            return dict(state="updating", run=True, tip=tip)
        if branch != review["branch"] or read(repo, "commits/" + branch)["sha"] != review["target"]:
            return leave_line(db, wait, "stale")
        if row["flow"] == 2:
            require(git(root, "symbolic-ref", "--short", "HEAD") == row["topic"], "changed_branch")
        require(candidate(root, repo, {}) == review, "candidate_mismatch")
        require(git(main, "symbolic-ref", "--short", "HEAD") == branch
                and not git(main, "status", "--porcelain"), "main_not_ready")
        git(main, "merge-base", "--is-ancestor", "HEAD", review["target"])
    except Exception:
        if not step:
            with db:
                db.execute("DELETE FROM landings WHERE wait=?", (wait,))
        raise
    with db:
        db.execute("UPDATE landings SET state='merging' WHERE wait=?", (wait,))
    return dict(state="merging", run=True, align=review["target"])


CATEGORIES = {"port", "database", "browser", "simulator", "reviewer"}


def resource_keys(root, needs):
    require(isinstance(needs, list) and needs and set(needs) <= CATEGORIES | {"unknown"},
            "invalid_needs")
    names = {}
    rules = root / "AGENTS.md"
    if rules.exists():
        for line in rules.read_text(encoding="utf-8").splitlines():
            if not re.match(r"^\s*gate-resource\b", line):
                continue
            match = re.fullmatch(r"gate-resource\s+([a-z]+)=([a-z0-9-]+)", line.strip())
            require(match and match[1] in CATEGORIES, "invalid_declaration")
            kind, name = match.groups()
            require(names.setdefault(kind, name) == name, "conflicting_declaration")
    return [[kind, names.get(kind)] for kind in sorted(set(needs))]


def overlap(kind, name, prior, other):
    if "unknown" in (kind, prior):
        # The reviewer reservation spans B's work, including B's own test-environment lock.
        return "reviewer" not in (kind, prior)
    if name and other:
        return name == other
    return kind == prior


def eligible(db):
    # Earlier waiters keep their place on every requested resource without holding any.
    earlier = []
    for row in db.execute("SELECT * FROM resources WHERE state IN ('held','waiting') ORDER BY seq"):
        keys = json.loads(row["keys"])
        if row["state"] == "waiting" and not any(
                overlap(kind, name, prior, other) for kind, name in keys for prior, other in earlier):
            yield row
        earlier.extend(keys)


def resource(db, root, repo, action, data):
    session, wait = text(data["session"]), text(data["wait"])
    require(re.fullmatch("[a-zA-Z0-9_-]{1,80}", wait), "invalid_wait")
    request = digest(data)
    step = db.execute("SELECT * FROM resources WHERE wait=?", (wait,)).fetchone()
    require(not step or step["request"] == request, "wrong_step")
    if action == "watch_main":
        require(set(data) == {"session", "wait"}, "watch_fields")
        if not delivery_owner(db):
            return dict(state="ready")
        with db:
            db.execute("""INSERT INTO resources(wait,session,request,state) VALUES (?,?,?,'paused')
                       ON CONFLICT(wait) DO UPDATE SET state='paused'""", (wait, session, request))
        return dict(state="waiting")
    ticket = data["ticket"]
    link = binding(db, repo, ticket["issue"])
    row = job(db, repo, link["issue"])
    if action == "watch" and step:
        require(row and step["token"] == row["token"], "wrong_attempt")
        return dict(state="delivered" if row["state"] == "delivered" else "waiting")
    require(row and ticket == progress(db, link, row)["ticket"], "wrong_attempt")
    if action == "watch":
        require(set(data) == {"ticket", "session", "wait"}, "watch_fields")
        if row["state"] == "delivered":
            return dict(state="delivered")
        with db:
            db.execute("""INSERT INTO resources(wait,token,session,request,state)
                       VALUES (?,?,?,?,'watching')""", (wait, row["token"], session, request))
        return dict(state="waiting")
    require(row["state"] == "claimed", "wrong_attempt")
    require(data["role"] in ("A", "B"), "invalid_role")
    if action == "release":
        require(step and step["state"] in ("held", "waiting", "released"), "not_held")
        if step["state"] == "released":
            return dict(state="released", notify=[])
        with db:
            before = {r["wait"] for r in eligible(db)}
            db.execute("UPDATE resources SET state='released' WHERE wait=?", (wait,))
            notify = [dict(session=r["session"], wait=r["wait"])
                      for r in eligible(db) if r["wait"] not in before]
        return dict(state="released", notify=notify)
    if step and step["state"] != "waiting":
        return dict(state=step["state"], run=False)
    resources = resource_keys(root, data["needs"])
    require("reviewer" not in data["needs"] or data["needs"] == ["reviewer"], "separate_reviewer")
    if "reviewer" in data:
        require("reviewer" in data["needs"], "missing_reviewer")
        resources.append(["reviewer", "target:" + digest(text(data["reviewer"]))])
    keys = json.dumps(resources)
    with db:
        if not step:
            db.execute("""INSERT INTO resources(wait,token,session,request,keys,state)
                       VALUES (?,?,?,?,?,'waiting')""", (wait, row["token"], session, request, keys))
        else:
            require(step["keys"] == keys, "resources_changed")
        if not any(r["wait"] == wait for r in eligible(db)):
            return dict(state="waiting", run=False)
        db.execute("UPDATE resources SET state='held' WHERE wait=?", (wait,))
    return dict(state="held", run=True)


def run(root, action, data, timeout):
    if action == "lint_body":
        require(isinstance(data, dict) and set(data) == {"body"}, "unexpected_fields")
        import comparison
        body = text(data["body"])
        errors = comparison.lint(body)
        require(not errors, dict(stop="invalid_layout", errors=errors))
        gates = comparison.sections(body)[0]
        result = dict(state="ok", gates=[{k: g[k] for k in ("number", "checked", "cases")} for g in gates])
        early, branches, _ = comparison.early_push(body)
        if early:
            result["early_push"] = early
        if branches:
            result["verify_branches"] = branches
        return result
    routed = ("review_next", "review_prompt", "review_open", "register_snapshot", "ruling_status", "review_ruling")
    if action in routed or action in ("review_ready", "review_record", "review_compare"):
        try:
            if action in routed:
                import routing
                return routing.run(sys.modules[__name__], root, repository(root), action, data, timeout)
            if action == "review_compare":
                import comparison
                return comparison.run(sys.modules[__name__], root, repository(root), data, timeout)
            import reviews
            return reviews.run(sys.modules[__name__], root, repository(root), action, data, timeout)
        except Exception:
            # Advisory for comparisons, a mandatory stop for formal actions.
            return {"state": "pending"}
    repo = repository(root)
    if action == "seal_pass":
        return seal_pass(root, repo, data, timeout)
    if action == "ack_comments":
        with ledger(root, timeout) as (db, lock):
            return acknowledge(db, root, repo, data)
    if action == "bind_work":
        with ledger(root, timeout) as (db, lock):
            return bind_work(db, root, repo, data)
    if action in ("comment_index", "register_comments"):
        heads = data["completed"]
        require(heads is None or (isinstance(heads, list) and all(
            isinstance(h, str) and re.fullmatch("[a-f0-9]{40}", h) for h in heads)), "invalid_heads")
        rows, authors = discussion(repo, data)
        if action == "register_comments":
            return register_comments(root, repo, data, rows, authors, timeout)
        return comment_index(root, repo, data, rows, authors)
    if action == "candidate":
        return candidate(root, repo, data)
    if action in ("land", "reconcile", "retry_push", "withdraw_land"):
        with ledger(root, timeout) as (db, lock):
            return landing(db, root, repo, action, data)
    if action in ("acquire", "release", "watch", "watch_main"):
        for delay in (1, 2, 4, None):
            try:
                with ledger(root, 0) as (db, lock):
                    return resource(db, root, repo, action, data)
            except Stop as error:
                if error.args[0] != "busy":
                    raise
            except sqlite3.OperationalError as error:
                if "locked" not in str(error):
                    raise
            require(delay, "busy")
            time.sleep(delay)
    scheduling = action in {"dispatch", "direct", "enqueue", "resume", "claim", "receipt",
                            "next", "preflight", "lookup", "deliver"}
    with ledger(root, timeout if scheduling else 0) as (db, lock):
        if scheduling and action != "deliver":
            # A scheduler in a linked checkout must still verify the shared main checkout.
            root = primary(root, repo)
        if action == "show":
            return save(db, present(repo, data, str(uuid.uuid4()), 1))
        if action == "deliver":
            return deliver(db, root, repo, data)
        if action == "preflight":
            return preflight(db, repo, data["issues"])
        if action == "lookup":
            link = binding(db, repo, data["issue"], allow_old=True)
            return progress(db, link, job(db, repo, data["issue"]))
        if action in ("dispatch", "direct", "enqueue", "resume"):
            return dispatch(db, root, repo, action, data)
        if action in ("receipt", "claim"):
            return receive(db, root, repo, action, data)
        plan = data["plan"]
        if action in ("recover", "revise"):
            require(not db.execute("""SELECT 1 FROM jobs JOIN bindings USING(repo,issue)
                                   WHERE plan=?""", (plan["id"],)).fetchone(), "already_started")
        if action == "recover":
            return recover(db, repo, plan, data["draft"])
        record = current(db, repo, plan)
        if action == "revise":
            if latest(db, plan, 1):
                return recover(db, repo, plan, data["draft"])
            return save(db, present(repo, data["draft"], plan["id"], record["version"] + 1))
        if action == "confirm":
            require(set(data) == {"plan", "mode", "reply"}, "confirm_fields")
            mode = data["mode"]
            reply = digest(text(data["reply"]))
            require(mode in plan["modes"] and record["mode"] in (None, mode), "invalid_mode")
            if not record["mode"]:
                with db:
                    db.execute("UPDATE plans SET mode=?, reply=? WHERE id=?",
                               (mode, reply, plan["id"]))
            return status(db, plan)
        if action == "retry":
            require(set(data) == {"plan", "permit", "accept", "reply"}, "retry_fields")
            require(record["mode"], "not_confirmed")
            item = pending_item(db, plan)
            require(item, "no_pending_attempt")
            return create(db, lock, root, plan, item, timeout, data)
        require(set(data) == {"plan"}, "unexpected_fields")
        if action == "status":
            return status(db, plan)
        require(record["mode"], "not_confirmed")
        if action == "next":
            selected = sequence(db, repo, plan["id"])
            if record["mode"] == "create" and selected["action"] != "check_or_create":
                return dict(action="stop")
            if selected["action"] in ("dispatch", "resume", "wait") and delivery_owner(db):
                return dict(selected, action="wait", reason="delivery_in_progress")
            if selected["action"] in ("dispatch", "resume"):
                batch_gate(db, root, binding(db, repo, selected["issue"]))
            return selected
        if action == "step":
            item = pending_item(db, plan)
            if not item and len(plan["issues"]) > 1:
                return status(db, plan)
            return create(db, lock, root, plan, item or plan["issues"][0], timeout)
        raise Stop("unknown_action")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=30)
    parser.add_argument("action")
    args = parser.parse_args()
    try:
        require(0 < args.timeout <= 120, "timeout")
        result = run(args.root, args.action, json.load(sys.stdin), args.timeout)
    except Stop as e:
        reason = e.args[0]
        print(json.dumps(reason if isinstance(reason, dict) else {"stop": reason}))
        return 1
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, subprocess.SubprocessError) as e:
        print(json.dumps({"stop": type(e).__name__}))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
