"""Check publication inputs locally. Never print a match or a private path."""
from contextlib import contextmanager, nullcontext
from functools import partial
import html
import json
from pathlib import Path
import re
import subprocess
import sys
import unicodedata
from urllib.parse import unquote


class Blocked(Exception):
    pass


def git(root, *args):
    return subprocess.check_output(["git", "--no-replace-objects", "-C", str(root), *args],
                                   stderr=subprocess.DEVNULL)


def normalize(s):
    s = html.unescape(unquote(s)).replace("\\/", "/")
    return unicodedata.normalize("NFKC", s).casefold().translate(
        dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff")))


def local_lines(root, name):
    common = root / git(root, "rev-parse", "--git-common-dir").decode().strip()
    path = common / "gate-workflow" / name
    if path.is_symlink():
        raise Blocked("unsafe_configuration")
    try:
        return [s.strip() for s in path.read_text(encoding="utf-8").splitlines() if s.strip()]
    except FileNotFoundError:
        return []


def terms(root):
    names = set(local_lines(root, "private-terms.txt"))
    local = Path.home().name
    if local and local.lower() not in ("root", "user", "runner"):
        names.add(local)
    return [re.compile(r"(?<![a-z0-9])" + re.escape(normalize(n.strip())) + r"(?![a-z0-9])")
            for n in names if n.strip()]


PATTERNS = {
    "local_path": r"(?<![a-z0-9_.])(?:/(?:users|home|private/tmp|var/folders|tmp)/|[a-z]:[\\/]users[\\/])"
                  r"(?!<|你的名字)[^/\s\\]+",
    "session": r"\b(?:structworker_|term_|ctx_|task_|orca_session_id:|dispatch:)[a-f0-9-]{8,}",
    "credential": r"(?:gh[pousr]_|github_pat_|(?<![a-z0-9])sk-|sk_live_|rk_live_|xox[bpars]-|glpat-|npm_|"
                  r"(?:akia|asia)(?=[a-z0-9])|aiza|ya29\.)[\w-]{12,}|-----begin (?:[a-z0-9 ]+ )?private key-----"
                  r"|https?://[^/\s@]+:[^/\s@]+@|eyj[\w-]{10,}\.[\w-]{10,}\.[\w-]+"
                  r"|(?:password|passwd|secret|api[_-]?key|access[_-]?token|authorization)"
                  r"""["']?\s*[:=]\s*["']?(?:bearer\s+)?[a-z0-9_/+=.-]{12,}""",
}
# Only try the start of each word, even on long unbroken lines.
EMAIL = re.compile(r"(?<![a-z0-9_.+-])[a-z0-9_.+-]+@[a-z0-9.-]+\.[a-z]{2,}")


def check(data, private):
    value = normalize(data)
    for key, pattern in PATTERNS.items():
        if re.search(pattern, value):
            raise Blocked(key)
    for address in EMAIL.findall(value):
        if not (address.endswith(("@users.noreply.github.com", ".invalid"))
                or address in ("noreply@github.com", "noreply@anthropic.com", "git@github.com")):
            raise Blocked("email")
    if any(p.search(value) for p in private):
        raise Blocked("private_term")


def check_issues(root, issues):
    private = terms(root)
    for item in issues:
        check(item["title"], private)
        check(item["body"], private)


ROUTES = {
    "issue": ("POST", "issues", {"title", "body"}),
    "edit": ("PATCH", "issues/{}", {"body", "title", "state"}),
    "comment": ("POST", "issues/{}/comments", {"body"}),
    "edit-comment": ("PATCH", "issues/comments/{}", {"body"}),
    "pr": ("POST", "pulls", {"title", "body", "head", "base"}),
    "edit-pr": ("PATCH", "pulls/{}", {"title", "body"}),
}


def github(root, repo, data, private, guard):
    action = data.pop("action")
    number = None
    method, route, fields = ROUTES[action]
    if "{}" in route:
        number = data.pop("number")
        if type(number) is not int or number < 1:
            raise Blocked("invalid_target")
        route = route.format(number)
    if (not data or not set(data) <= fields or method == "POST" and set(data) != fields
            or data.get("state", "open") not in ("open", "closed")):
        raise Blocked("invalid_fields")
    for value in data.values():
        if not isinstance(value, str) or not value.strip():
            raise Blocked("invalid_input")
        check(value, private)
    # No second read of a mutable message file between checking and sending.
    command = ["gh", "api", "--hostname", "github.com", "repos/" + repo + "/" + route,
               "--method", method, "--input", "-"]
    with guard(root, repo, action, data, number):
        response = json.loads(subprocess.check_output(command, cwd=root, input=json.dumps(data).encode(),
                                                      stderr=subprocess.DEVNULL, timeout=60))
    return {k: response[k] for k in ("number", "id") if type(response.get(k)) is int}


def filename(name, private):
    check(name, private)
    if re.search(r"(?i)(?:^|/)(?:\.env(?:\.(?!example$|sample$)[^/]*)?|(?:private-terms|removed-commits)\.txt|"
                 r"id_rsa|id_ed25519|credentials\.json|[^/]+\.(?:p12|pfx|key|sqlite3))$", name):
        raise Blocked("restricted_filename")


def payload(raw, private):
    if b"\0" in raw:
        raise Blocked("binary_needs_review")
    check(raw.decode("utf-8"), private)


def staged(root, message, private):
    check(message, private)
    for identity in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
        payload(git(root, "var", identity), private)
    paths = git(root, "diff", "--cached", "--name-only", "-z", "--no-renames", "--diff-filter=ACMRT")
    for name in paths.decode().split("\0")[:-1]:
        filename(name, private)
        payload(git(root, "show", ":" + name), private)
    return {"ok": True}


def changed_objects(root, base, head, private):
    if git(root, "merge-base", base, head).strip().decode() != base:
        raise Blocked("non_fast_forward")
    ids = {}
    for line in git(root, "rev-list", "--parents", base+".."+head).splitlines():
        commit, *parents = line.split()
        ids[commit] = None
        revisions = [parents[0], commit] if parents else ["--root", commit]
        changes = git(root, "diff-tree", "--no-commit-id", "-r", "--raw", "-z", "--no-abbrev",
                      "--no-renames", "--ignore-submodules=none", "--diff-filter=ACMRT", *revisions)
        entries = changes.split(b"\0")[:-1]
        for i in range(0, len(entries), 2):
            _, mode, _, oid, _ = entries[i].split()
            if mode == b"160000":
                raise Blocked("unverified_object")
            path = entries[i+1].decode()
            for name in path.split("/"):
                filename(name, private)
            filename(path, private)
            ids[oid] = None
    return ids


def history(root, head, private, base=None):
    if not re.fullmatch("[0-9a-f]{40}", head) or git(root, "cat-file", "-t", head) != b"commit\n":
        raise Blocked("invalid_head")
    if git(root, "rev-parse", "--is-shallow-repository").strip() != b"false":
        raise Blocked("incomplete_history")
    ids = (changed_objects(root, base, head, private) if base else
           git(root, "rev-list", "--objects", "--no-object-names", head).splitlines())
    counts = {"commits": 0, "blobs": 0}
    with subprocess.Popen(["git", "--no-replace-objects", "-C", str(root), "cat-file", "--batch"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as proc:
        for oid in ids:
            proc.stdin.write(oid + b"\n")
            proc.stdin.flush()
            actual, kind, size = proc.stdout.readline().split()
            if actual != oid or int(size) > 16 * 1024 * 1024:
                raise Blocked("unverified_object")
            raw = proc.stdout.read(int(size))
            if proc.stdout.read(1) != b"\n":
                raise Blocked("incomplete_history")
            if kind == b"tree":
                # Git trees store each filename followed by NUL and 20 bytes of object id.
                pos = 0
                while pos < len(raw):
                    end = raw.index(b"\0", pos)
                    filename(raw[pos:end].split(b" ", 1)[1].decode(), private)
                    pos = end + 21
            else:
                try:
                    payload(raw, private)
                except Blocked as error:
                    if str(error) == "credential" and re.fullmatch(b"[0-9a-f]{40}", oid):
                        error.object_id = oid.decode()
                    raise
                counts[kind.decode()+"s"] += 1
    if proc.returncode:
        raise Blocked("incomplete_history")
    return counts


def gh_read(root, *args):
    return json.loads(subprocess.check_output(["gh", "api", "--hostname", "github.com", *args],
                                              cwd=root, stderr=subprocess.DEVNULL, timeout=60))


def fields(doc):
    if isinstance(doc, dict):
        for k, v in doc.items():
            if k in ("title", "body", "name", "message", "description", "email", "homepage",
                     "path", "tag_name", "ref", "label", "from", "to") and isinstance(v, str):
                yield v
            elif isinstance(v, (dict, list)):
                yield from fields(v)
    elif isinstance(doc, list):
        for entry in doc:
            yield from fields(entry)


def removed_commits(root, repo):
    owner, name = repo.split("/")
    ids = local_lines(root, "removed-commits.txt")
    if not all(re.fullmatch("[0-9a-f]{40}", s) for s in ids):
        raise Blocked("invalid_old_commit")
    for start in range(0, len(ids), 80):
        chunk = ids[start:start+80]
        fields = " ".join('old%d:object(oid:"%s"){oid}' % pair for pair in enumerate(chunk))
        query = '{repository(owner:"%s",name:"%s"){%s}}' % (owner, name, fields)
        result = gh_read(root, "graphql", "-f", "query="+query)
        objects = result["data"]["repository"]
        if result.get("errors") or len(objects) != len(chunk):
            raise Blocked("incomplete_history")
        if any(obj is not None for obj in objects.values()):
            raise Blocked("old_commit_accessible")
    return len(ids)


def audit(root, repo, private, incremental=False):
    prefix = "repos/" + repo
    meta = gh_read(root, prefix)
    if meta["full_name"].lower() != repo:
        raise Blocked("wrong_repository")
    for field in fields(meta):
        check(field, private)
    counts = {"unresolved_old_commits": removed_commits(root, repo)}
    nodes = []
    endpoints = ("issues?state=all", "issues/comments", "comments", "pulls/comments",
                 "releases", "events", "branches", "tags", "labels")
    for endpoint in (() if incremental else endpoints):
        separator = "&" if "?" in endpoint else "?"
        seen = set()
        page = 1
        while True:
            rows = gh_read(root, f"{prefix}/{endpoint}{separator}per_page=100&page={page}")
            if not isinstance(rows, list):
                raise Blocked("incomplete_page")
            for row in rows:
                key = row.get("id", row.get("name"))
                if key is not None and key in seen:
                    raise Blocked("unstable_page")
                seen.add(key)
                for field in fields(row):
                    check(field, private)
                if endpoint.startswith(("issues", "pulls/comments")) or endpoint == "comments":
                    nodes.append(row["node_id"])
            if len(rows) < 100:
                break
            page += 1
        counts[endpoint.split("?")[0]] = (page-1)*100 + len(rows)
    counts["edits"] = 0
    for i in range(0, len(nodes), 40):
        chunk = nodes[i:i+40]
        query = ("{nodes(ids:" + json.dumps(chunk) + "){... on Comment {"
                 "userContentEdits(first:100){totalCount nodes{deletedAt diff}}}}}")
        response = gh_read(root, "graphql", "-f", "query=" + query)
        entries = response["data"]["nodes"]
        if response.get("errors") or len(entries) != len(chunk):
            raise Blocked("incomplete_edits")
        for node in entries:
            edits = node["userContentEdits"]
            if edits["totalCount"] != len(edits["nodes"]):
                raise Blocked("incomplete_edits")
            for edit in edits["nodes"]:
                if not edit["deletedAt"]:
                    check(edit["diff"] or "", private)
                    counts["edits"] += 1
    try:
        alerts = gh_read(root, prefix + "/secret-scanning/alerts?state=open&per_page=1")
    except subprocess.CalledProcessError:
        # Some repositories do not have GitHub secret scanning or grant access to alerts.
        counts["alerts"] = "unavailable"
    else:
        if alerts != []:
            raise Blocked("secret_alert")
        counts["alerts"] = 0
    return counts


def remote_base(root, repo, target, new_branch_base=None):
    try:
        value = git(root, "config", "--local", "--no-includes", "--get-all", "gateworkflow.incrementalRepo")
    except subprocess.CalledProcessError as error:
        if error.returncode == 1:
            return None
        raise
    if value.decode().splitlines() != [repo]:
        raise Blocked("wrong_repository")
    rows = git(root, "ls-remote", "--refs", "origin", target).decode().splitlines()
    if not rows and new_branch_base:
        return new_branch_base
    if len(rows) != 1 or not re.fullmatch(r"[0-9a-f]{40}\t"+re.escape(target), rows[0]):
        raise Blocked("unknown_remote_base")
    return rows[0].split("\t")[0]


def push(root, repo, data, private, repository, guard, *, before_head=None, new_branch_base=None):
    if set(data) != {"branch", "head"}:
        raise Blocked("invalid_fields")
    head, branch = data["head"], data["branch"]
    check(branch, private)
    target = "refs/heads/" + branch

    def verify(expected):
        remotes = git(root, "remote", "get-url", "--push", "--all", "origin").splitlines()
        if (repository(root) != repo or remotes != git(root, "remote", "get-url", "origin").splitlines()
                or git(root, "symbolic-ref", "HEAD").decode().strip() != target
                or git(root, "rev-parse", "HEAD").decode().strip() != expected
                or git(root, "status", "--porcelain")):
            raise Blocked("target_changed")

    verify(before_head or head)
    base = remote_base(root, repo, target, new_branch_base)
    counts = history(root, head, private, base)
    counts.update(audit(root, repo, private, incremental=bool(base)))
    if base:
        counts["base"] = base
        if remote_base(root, repo, target, new_branch_base) != base:
            raise Blocked("target_changed")
    verify(before_head or head)
    # A guard may return a context, such as the Gate lock, that must cover the push itself.
    with guard(root, repo, data) or nullcontext():
        verify(head)
        git(root, "push", "--no-follow-tags", "--recurse-submodules=no", "origin", head+":"+target)
    return counts


@contextmanager
def gate_ledger(root):
    # Share the lock and ledgers with gate.py. An empty ledger is not an authorization by itself.
    import gate
    try:
        with gate.workspace(root) as folder:
            gate.check_legacy(folder)
            yield gate, folder
    except gate.Stop as error:
        raise Blocked(str(error))


def comment_text(body):
    # GitHub may return other line endings or drop outer whitespace.
    return (body or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def has_comment(root, repo, number, author, body, count=None):
    # A match is proof by itself. Absence is only known after reading every expected comment.
    seen, page = set(), 1
    while True:
        rows = gh_read(root, f"repos/{repo}/issues/{number}/comments?per_page=100&page={page}")
        for row in rows:
            if (row.get("user") or {}).get("id") == author and comment_text(row["body"]) == comment_text(body):
                return True
            seen.add(row["id"])
        if len(rows) < 100:
            break
        page += 1
    if len(seen) != count:
        raise Blocked("comments_unverified")
    return False


def ensure_comment(root, repo, number, body, count, private):
    author = gh_read(root, "user")["id"]
    if type(author) is not int:
        raise Blocked("comments_unverified")
    if has_comment(root, repo, number, author, body, count):
        return
    try:
        github(root, repo, dict(action="comment", number=number, body=body), private,
               lambda *_: nullcontext())
    except Exception:
        pass  # The reply may be lost after the comment landed. Only reading it back decides.
    try:
        confirmed = has_comment(root, repo, number, author, body)
    except Exception:
        confirmed = False
    if not confirmed:
        raise Blocked("comment_unconfirmed")


def github_with_comment(root, repo, data, private, guard):
    # Only the installed entry accepts this field. Every check on the text runs before any write.
    if "comment" in data:
        body = data.pop("comment")
        if not isinstance(body, str) or not body.strip():
            raise Blocked("invalid_input")
        check(body, private)
        guard = partial(guard, comment=body, private=private)
    return github(root, repo, data, private, guard)


@contextmanager
def gate_github(root, repo, action, data, number, comment=None, private=()):
    # Closing an issue without its own active record, optionally after one comment, is the only
    # standalone GitHub write.
    if action != "edit" or data != {"state": "closed"}:
        raise Blocked("use_gate_workflow")
    with gate_ledger(root) as (_, folder):
        record = folder / f"{number}.json"
        if record.exists() and json.loads(record.read_text())["phase"] not in ("done", "cancelled"):
            raise Blocked("use_gate_workflow")
        item = gh_read(root, f"repos/{repo}/issues/{number}")
        if item["number"] != number or "pull_request" in item or item["state"] != "open":
            raise Blocked("issue_not_open")
        if comment is not None:
            ensure_comment(root, repo, number, comment, item["comments"], private)
        try:
            yield
            item = gh_read(root, f"repos/{repo}/issues/{number}")
            confirmed = item["number"] == number and item["state"] == "closed"
        except Exception:
            confirmed = False
        if not confirmed:
            # The write may have landed. The caller reads the remote state before trying again.
            raise Blocked("close_unconfirmed")


def require_commit(root, sha, reason):
    try:
        git(root, "cat-file", "-e", sha)
    except subprocess.CalledProcessError as error:
        if error.returncode == 1:
            raise Blocked(reason)
        raise


def issue_tips(root):
    # Local branches may be gone while the remote or its last fetched copy still holds the work.
    known = git(root, "for-each-ref", "--format=%(objectname)", "refs/heads/issue/", "refs/remotes/origin/issue/")
    live = git(root, "ls-remote", "--refs", "origin", "refs/heads/issue/*")
    return sorted({line.split()[0].decode() for line in (known+live).splitlines() if line.strip()})


@contextmanager
def gate_push(root, repo, data):
    if data["branch"].startswith("issue/"):
        raise Blocked("use_gate_workflow")
    with gate_ledger(root) as (gate, folder):
        gate.idle(folder, "use_gate_workflow")
        # An ordinary branch must not carry commits that an issue branch has not delivered.
        tips = issue_tips(root)
        if tips:
            _, base = gate.target(root, repo)
            require_commit(root, base, "fetch_target")
            for tip in tips:
                require_commit(root, tip, "fetch_issue_branches")
            pending = git(root, "rev-list", *tips, "--not", base).splitlines()
            proposed = git(root, "rev-list", data["head"], "--not", base).splitlines()
            if set(pending).intersection(proposed):
                raise Blocked("unreleased_issue")
        yield


def gate_repository(root):
    from gate import repository
    return repository(root)


def run(repository, guard_github, guard_push, send):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("action")
    args = parser.parse_args()
    root = args.root.resolve()
    repo = repository(root)
    private = terms(root)
    data = json.load(sys.stdin)
    if args.action == "staged" and isinstance(data, str) and data.strip():
        return staged(root, data, private)
    if args.action == "history":
        return history(root, data, private)
    if args.action == "audit":
        return {**history(root, data, private), **audit(root, repo, private)}
    if args.action == "push":
        return push(root, repo, data, private, repository, guard_push)
    if args.action == "github":
        return send(root, repo, data, private, guard_github)
    if args.action == "check" and isinstance(data, str) and data.strip():
        check(data, private)
        return {"ok": True}
    raise Blocked("invalid_input")


def main(repository, guard_github, guard_push, send=github):
    sys.dont_write_bytecode = True
    try:
        print(json.dumps(run(repository, guard_github, guard_push, send)))
    except Exception as e:
        reason = str(e) if isinstance(e, Blocked) else "check_or_operation_failed"
        result = dict(stop="privacy_blocked", category=reason)
        if isinstance(e, Blocked) and hasattr(e, "object_id"):
            result["object_id"] = e.object_id
        print(json.dumps(result))
        return 1
    except KeyboardInterrupt:
        # A traceback would show private paths. A write in progress may have landed.
        print(json.dumps(dict(stop="privacy_blocked", category="interrupted")))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(gate_repository, gate_github, gate_push, github_with_comment))
