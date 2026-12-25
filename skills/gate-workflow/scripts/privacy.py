"""Check outgoing content locally. Never print a match or a machine path."""
from collections import namedtuple
from contextlib import contextmanager, nullcontext
from functools import partial
import html
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unicodedata
import uuid
from urllib.parse import unquote


class Blocked(Exception):
    pass


def git(root, *args):
    # Neither replacements nor grafts may rewrite the history being checked.
    return subprocess.check_output(["git", "--no-replace-objects", "-C", str(root), *args],
                                   stderr=subprocess.DEVNULL, env={**os.environ, "GIT_GRAFT_FILE": os.devnull})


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


# Personal data rules. A private repository uses None instead: only secrets are checked there.
Personal = namedtuple("Personal", "blocked allowed")


def is_private(root, repo):
    # Anything but a confirmed private repository gets the stricter public rules.
    try:
        meta = gh_read(root, "repos/" + repo)
        return meta["full_name"].lower() == repo and meta["visibility"] == "private"
    except (subprocess.SubprocessError, OSError, ValueError, LookupError):
        return False


def outgoing(root, repo):
    return None if is_private(root, repo) else terms(root)


def terms(root):
    names = set(local_lines(root, "private-terms.txt"))
    local = Path.home().name
    if local and local.lower() not in ("root", "user", "runner"):
        names.add(local)
    return Personal(*([re.compile(r"(?<![a-z0-9])" + re.escape(n) + r"(?![a-z0-9])")
                       for n in map(normalize, group) if n]
                      for group in (names, local_lines(root, "allowed-public.txt"))))


LOCAL_PATH = re.compile(r"(?<![a-z0-9_.])(?:/(?:users|home)/|[a-z]:[\\/]users[\\/])(?!<|你的名字)[^/\s\\]+")
# Only these complete expressions are exempt. Anything after them, such as a fallback, keeps the general rule.
READS_SECRET = (
    r"""(?:os\.environ\[["'][\w.-]+["']\]|os\.(?:environ\.get|getenv)\(["'][\w.-]+["'](?:, ?(?:""|''|none))?\)"""
    r"""|(?:process|import\.meta)\.env(?:\.\w+|\[["'][\w.-]+["']\])!?|[a-z_.]+\([\w., ]*\))"""
    r"""[ \t]*(?:[;,)}\]"']|(?:(?:#|//)[^\n]*)?(?:\Z|\r?\n(?!\s*(?:[|?.+]|(?:or|if|else)\b))))""")
CREDENTIAL = re.compile(
    r"(?:gh[pousr]_|github_pat_|(?<![a-z0-9])sk-|sk_live_|rk_live_|xox[bpars]-|glpat-|npm_|"
    r"(?:akia|asia)(?=[a-z0-9])|aiza|ya29\.)[\w-]{12,}|-----begin (?:[a-z0-9 ]+ )?private key-----"
    r"|https?://[^/\s@]+:[^/\s@]+@|eyj[\w-]{10,}\.[\w-]{10,}\.[\w-]+"
    r"|(?:password|passwd|secret|api[_-]?key|access[_-]?token|authorization)"
    r"""["']?\s*[:=]\s*(?:(?!""" + READS_SECRET + r""")["']?(?:bearer\s+)?[a-z0-9_/+=.-]{12,}"""
    # A literal fallback next to a short lookup, which the length above does not reach.
    r"""|(?:os\.getenv|[\w.]+\.get)\(\s*["'][^"'\n]{1,80}["'],\s*(?:default\s*=\s*)?b?["'`][^\s"'`]{12,}["'`]"""
    r"""|(?:os\.|process\.env|import\.meta\.env)(?:[^()\n;,]|\([^)\n]{0,80}\)){0,80}\s*(?:\|\||\?\?|\?:|\bor\b|\belse\b)\s*"""
    r"""\(?b?["'`](?:bearer\s+)?[^\s"'`]{12,}["'`])""")
# Visa, Mastercard, JCB, Discover, UnionPay and Amex, written together or in their usual groups.
CARD = re.compile(r"(?<![a-z0-9])(?<!\d\.)(?:(?:4\d{3}|5[1-5]\d\d|2(?:22[1-9]|2[3-9]\d|[3-6]\d\d|7[01]\d|720)|35\d\d"
                  r"|6(?:011|4[4-9]\d|5\d\d|2\d\d))([ -]?)\d{4}\1\d{4}\1\d{4}|3[47]\d\d([ -]?)\d{6}\2\d{5})(?![a-z0-9])")
# Published by payment providers for testing.
TEST_CARDS = {"4111111111111111", "4242424242424242", "4000056655665556", "5555555555554444", "5105105105105100",
              "6011111111111117", "378282246310005", "371449635398431"}
# Only try the start of each word, even on long unbroken lines.
EMAIL = re.compile(r"(?<![a-z0-9_.+-])[a-z0-9_.+-]+@[a-z0-9.-]+\.[a-z]{2,}")
SAFE_EMAIL = re.compile(r".*(?:@users\.noreply\.github\.com|[@.]example\.(?:com|net|org)|\.invalid)"
                        r"|noreply@(?:github|anthropic)\.com|git@github\.com")


def is_card(text):
    digits = re.sub(r"\D", "", text)
    doubled = (int(d) * (1 + i % 2) for i, d in enumerate(reversed(digits)))
    return digits not in TEST_CARDS and sum(n - 9 * (n > 9) for n in doubled) % 10 == 0


def check(data, private):
    value = normalize(data)
    if CREDENTIAL.search(value):
        raise Blocked("credential")
    if any(is_card(m.group()) for m in CARD.finditer(value)):
        raise Blocked("card_number")
    if private is None:
        return
    allowed = [m.span() for p in private.allowed for m in p.finditer(value)]

    def found(pattern):
        # An allowed value only covers matches that lie entirely inside it.
        return [m.group() for m in pattern.finditer(value)
                if not any(start <= m.start() and m.end() <= end for start, end in allowed)]

    if found(LOCAL_PATH):
        raise Blocked("local_path")
    if any(not SAFE_EMAIL.fullmatch(address) for address in found(EMAIL)):
        raise Blocked("email")
    if any(found(p) for p in private.blocked):
        raise Blocked("private_term")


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
    """Return whether the content could be read in full. The caller lists the files that could not."""
    if b"\0" in raw:
        return False
    check(raw.decode("utf-8", "replace"), private)
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def staged(root, message, private):
    check(message, private)
    for identity in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
        if not payload(git(root, "var", identity), private):
            raise Blocked("unreadable_identity")
    paths = git(root, "diff", "--cached", "--name-only", "-z", "--no-renames", "--diff-filter=ACMRT")
    unread = []
    for name in paths.decode().split("\0")[:-1]:
        filename(name, private)
        if not payload(git(root, "show", ":" + name), private):
            unread.append(name)
    return {"ok": True, "unread_files": unread}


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
            ids[oid] = path
    return ids


def history(root, head, private, base=None, others=()):
    if not re.fullmatch("[0-9a-f]{40}", head) or git(root, "cat-file", "-t", head) != b"commit\n":
        raise Blocked("invalid_head")
    if git(root, "rev-parse", "--is-shallow-repository").strip() != b"false":
        raise Blocked("incomplete_history")
    if base:
        ids = changed_objects(root, base, head, private)
    else:
        rows = (line.partition(b" ") for line in git(root, "rev-list", "--objects", head, *others).split(b"\n")[:-1])
        ids = {oid: path.decode("utf-8", "replace") for oid, _, path in rows}
    counts = {"commits": 0, "blobs": 0, "unread_files": []}
    with subprocess.Popen(["git", "--no-replace-objects", "-C", str(root), "cat-file", "--batch"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as proc:
        for oid, path in ids.items():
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
                    if not payload(raw, private):
                        counts["unread_files"].append(path or oid.decode())
                except Blocked as error:
                    if str(error) == "credential" and re.fullmatch(b"[0-9a-f]{40}", oid):
                        error.object_id = oid.decode()
                    raise
                name = kind.decode()+"s"
                counts[name] = counts.get(name, 0) + 1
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
    if private is None and meta.get("visibility") != "private":
        raise Blocked("target_changed")
    for field in fields(meta):
        check(field, private)
    counts = {} if incremental else {"unresolved_old_commits": removed_commits(root, repo)}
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


AUDITED = "gateworkflow.incrementalRepo"


def audited(root):
    # Names the public repository whose existing content passed a full audit or was accepted by the user.
    try:
        return git(root, "config", "--local", "--no-includes", "--get-all", AUDITED).decode().splitlines()
    except subprocess.CalledProcessError as error:
        if error.returncode == 1:
            return []
        raise


def forget_audit(root):
    # Becoming public later needs a new full audit.
    if audited(root):
        git(root, "config", "--local", "--unset-all", AUDITED)


def remote_base(root, target, head):
    """Return the newest commit the remote already has, or None when nothing can be skipped."""
    rows = (line.split("\t") for line in git(root, "ls-remote", "origin", "HEAD", target).decode().splitlines())
    refs = {name: sha for sha, name in rows}
    tip = refs.get(target) or refs.get("HEAD")
    if not tip:
        return None
    require_commit(root, tip, "fetch_target")
    if target in refs:
        return tip
    try:
        return git(root, "merge-base", tip, head).decode().strip()
    except subprocess.CalledProcessError as error:
        if error.returncode == 1:
            return None
        raise


def full_audit(root, repo, head, private):
    # Every published branch and tag counts, not only the ones that lead to this head.
    rows = (line.split("\t") for line in git(root, "ls-remote", "--refs", "origin", "refs/heads/*",
                                             "refs/tags/*").decode().splitlines())
    others = sorted({sha for sha, name in rows if name.startswith(("refs/heads/", "refs/tags/"))})
    for sha in others:
        require_commit(root, sha, "fetch_target")
    return {**history(root, head, private, others=others), **audit(root, repo, private)}


def verify_remote(root, repo, repository):
    remotes = git(root, "remote", "get-url", "--push", "--all", "origin").splitlines()
    if repository(root) != repo or remotes != git(root, "remote", "get-url", "origin").splitlines():
        raise Blocked("target_changed")


def push_tag(root, repo, data, private, repository):
    """Publish one new tag for a commit the remote default branch already has. Never move a tag."""
    if set(data) != {"tag", "head"}:
        raise Blocked("invalid_fields")
    tag, head = data["tag"], data["head"]
    if not all(isinstance(v, str) for v in (tag, head)) or not re.fullmatch("[0-9a-f]{40}", head):
        raise Blocked("invalid_input")
    check(tag, private)
    target = "refs/tags/" + tag
    try:
        git(root, "check-ref-format", target)
    except subprocess.CalledProcessError:
        raise Blocked("invalid_tag")
    # Listing compares the stored name, so another letter case or a branch never matches.
    rows = git(root, "for-each-ref", "--format=%(refname) %(objectname)", target).decode().splitlines()
    oid = dict(row.split(" ") for row in rows).get(target)
    if not oid:
        raise Blocked("invalid_tag")
    kind = git(root, "cat-file", "-t", oid).decode().strip()
    if kind == "tag":
        raw = git(root, "cat-file", "tag", oid)
        if not raw.startswith(f"object {head}\ntype commit\n".encode()):
            raise Blocked("invalid_tag")
        if not payload(raw, private):
            raise Blocked("unreadable_tag")
    elif oid != head or kind != "commit":
        raise Blocked("invalid_tag")

    def remote():
        rows = (line.split("\t") for line in git(root, "ls-remote", "origin", "HEAD", target).decode().splitlines())
        return {name: sha for sha, name in rows}

    # The content was checked with the rules for this visibility.
    if is_private(root, repo) != (private is None):
        raise Blocked("target_changed")
    refs = remote()
    # Only local steps follow until the push, so origin is confirmed after the slow reads.
    verify_remote(root, repo, repository)
    if "HEAD" not in refs:
        raise Blocked("undelivered_commit")
    require_commit(root, refs["HEAD"], "fetch_target")
    # The branch push has already checked everything the tag leads to.
    if git(root, "rev-list", "--max-count=1", head, "--not", refs["HEAD"]):
        raise Blocked("undelivered_commit")
    result = {"tag": tag, "object": oid, "commit": head}
    if target in refs:
        # The same tag means an earlier attempt landed.
        if refs[target] != oid:
            raise Blocked("tag_exists")
        return {**result, "already": True}
    if private is None:
        forget_audit(root)
    # Git guesses at a single name and may pick a branch that ends the same way. A pattern is exact on
    # both sides. Without force, Git also refuses a tag that appeared in the meantime.
    space = f"refs/gate-workflow-tag/{uuid.uuid4().hex}/"
    git(root, "update-ref", space+tag, oid)
    try:
        git(root, "push", "--no-follow-tags", "--recurse-submodules=no", "origin", space+"*:refs/tags/*")
    finally:
        git(root, "update-ref", "-d", space+tag)
    if remote().get(target) != oid:
        raise Blocked("tag_unconfirmed")
    return result


def push(root, repo, data, private, repository, guard, *, before_head=None):
    if set(data) != {"branch", "head"}:
        raise Blocked("invalid_fields")
    head, branch = data["head"], data["branch"]
    check(branch, private)
    target = "refs/heads/" + branch

    def verify(expected):
        verify_remote(root, repo, repository)
        if (git(root, "symbolic-ref", "HEAD").decode().strip() != target
                or git(root, "rev-parse", "HEAD").decode().strip() != expected
                or git(root, "status", "--porcelain")):
            raise Blocked("target_changed")

    verify(before_head or head)
    # The first push to a public repository also reads everything that is already there.
    full = private is not None and audited(root) != [repo]
    if private is None:
        forget_audit(root)
    if full:
        counts = full_audit(root, repo, head, private)
    else:
        base = remote_base(root, target, head)
        counts = {**history(root, head, private, base), **audit(root, repo, private, incremental=True)}
        if remote_base(root, target, head) != base:
            raise Blocked("target_changed")
        if base:
            counts["base"] = base
    verify(before_head or head)
    # A guard may return a context, such as the Gate lock, that must cover the push itself.
    with guard(root, repo, data) or nullcontext():
        verify(head)
        if full:
            git(root, "config", "--local", "--replace-all", AUDITED, repo)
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


# Every comment sent by the installed entry starts with this line. It tells readers who typed the
# text. It proves nothing about approval, and a missing line does not prove the owner wrote it.
AGENT_NOTE = "> 🤖 由 agent 代發，內容經本人在對話中同意\n\n"


def comment_text(body):
    # GitHub may return other line endings or drop outer whitespace.
    return (body or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def find_comment(root, repo, number, author, body, count=None):
    # Return the ID of the author's own copy. A match is proof by itself.
    # Absence is only known after reading every expected comment.
    seen, page = set(), 1
    while True:
        rows = gh_read(root, f"repos/{repo}/issues/{number}/comments?per_page=100&page={page}")
        for row in rows:
            if (row.get("user") or {}).get("id") == author and comment_text(row["body"]) == comment_text(body):
                return row["id"]
            seen.add(row["id"])
        if len(rows) < 100:
            break
        page += 1
    if len(seen) != count:
        raise Blocked("comments_unverified")
    return None


def ensure_comment(root, repo, number, body, count, private):
    author = gh_read(root, "user")["id"]
    if type(author) is not int:
        raise Blocked("comments_unverified")
    found = find_comment(root, repo, number, author, body, count)
    if found:
        return found
    try:
        github(root, repo, dict(action="comment", number=number, body=body), private,
               lambda *_: nullcontext())
    except Exception:
        pass  # The reply may be lost after the comment landed. Only reading it back decides.
    try:
        found = find_comment(root, repo, number, author, body)
    except Exception:
        found = None
    if not found:
        raise Blocked("comment_unconfirmed")
    return found


def agent_comment(body, private):
    if not isinstance(body, str) or not body.strip():
        raise Blocked("invalid_input")
    check(body, private)
    return AGENT_NOTE + body


def github_with_comment(root, repo, data, private, guard):
    # Only the installed entry marks comments. Every check on the text runs before any write.
    if data.get("action") == "comment":
        if set(data) != {"action", "number", "body"}:
            raise Blocked("invalid_fields")
        number, body = data["number"], agent_comment(data["body"], private)
        if type(number) is not int or number < 1:
            raise Blocked("invalid_target")
        with idle_issue(root, repo, number, paused=True) as item:
            return dict(number=number, id=ensure_comment(root, repo, number, body, item["comments"], private))
    if "comment" in data:
        guard = partial(guard, comment=agent_comment(data.pop("comment"), private), private=private)
    return github(root, repo, data, private, guard)


@contextmanager
def idle_issue(root, repo, number, paused=False):
    # An open issue without its own active record. Holds the Gate lock, so no work starts meanwhile.
    # With paused, held work also counts. Gate then sees the changed scope and asks for approval.
    with gate_ledger(root) as (gate, folder):
        record = folder / f"{number}.json"
        if record.exists():
            job = json.loads(record.read_text())
            if not (gate.at_rest(job) if paused else job["phase"] in ("done", "cancelled")):
                raise Blocked("use_gate_workflow")
        item = gh_read(root, f"repos/{repo}/issues/{number}")
        if item["number"] != number or "pull_request" in item or item["state"] != "open":
            raise Blocked("issue_not_open")
        yield item


@contextmanager
def gate_github(root, repo, action, data, number, comment=None, private=()):
    # Besides a single comment, closing an idle issue, optionally after one comment, is the only
    # standalone GitHub write.
    if action != "edit" or data != {"state": "closed"}:
        raise Blocked("use_gate_workflow")
    with idle_issue(root, repo, number) as item:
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
    # History and audit answer whether the content may become public, whatever the repository is now.
    private = terms(root) if args.action in ("history", "audit") else outgoing(root, repo)
    data = json.load(sys.stdin)
    if args.action == "staged" and isinstance(data, str) and data.strip():
        return staged(root, data, private)
    if args.action == "history":
        return history(root, data, private)
    if args.action == "audit":
        return full_audit(root, repo, data, private)
    if args.action == "push":
        return push(root, repo, data, private, repository, guard_push)
    if args.action == "tag":
        return push_tag(root, repo, data, private, repository)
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
