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
import uuid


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


def present(repo, draft, identity, version, existing=None):
    require(set(draft) == {"summary", "preview", "delivery", "permissions", "roles", "issues"},
            "draft_fields")
    issues = draft["issues"]
    require(isinstance(issues, list) and len(issues) == 1, "single_issue_only")
    issue = issues[0]
    require(set(issue) == {"title", "body"}, "issue_fields")
    require(len(text(issue["title"]).splitlines()) == 1, "invalid_title")
    marker = f"計畫 {identity} / v{existing or version} / 1"
    body = text(issue["body"])
    require(not re.search(r"(?m)^計畫 [a-f0-9-]{36} / v\d+ / \d+", body), "duplicate_marker")
    item = dict(issue, number=1, depends=[], body=body + "\n" + marker)
    roles = draft["roles"]
    require(isinstance(roles, dict) and set(roles) <= {"A", "B"}, "roles")
    for role in roles.values():
        text(role)
    summary = "\n".join([
        f"{repo} · {identity} / v{version} · 示範 {text(draft['preview'])}",
        text(draft["summary"]), f"1. {issue['title']}",
        f"交付：{text(draft['delivery'])}。外部操作：{text(draft['permissions'])}。",
        f"A：{roles.get('A', '未指定')}。B：{roles.get('B', '未指定')}。",
        "只建單：建立並核對後停止。",
    ])
    return dict(draft, repo=repo, id=identity, version=version, display=uuid.uuid4().hex,
                summary=summary, issues=[item], modes=["create"])


@contextmanager
def ledger(root):
    common = root / git(root, "rev-parse", "--git-common-dir")
    directory = common / "gate-workflow"
    directory.mkdir(mode=0o700, exist_ok=True)
    with (directory / "lock").open("ab") as lock:
        # A POST inherits the lock: loss of the driver cannot release a live send.
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Stop("busy")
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
    return plan


def api(repo, resource):
    return ["gh", "api", "--hostname", "github.com", f"repos/{repo}/{resource}"]


def read(repo, resource):
    return json.loads(subprocess.check_output(api(repo, resource), timeout=30,
                                              stderr=subprocess.DEVNULL))


def issue_number(item):
    require(isinstance(item, dict) and type(item.get("number")) is int and item["number"] > 0,
            "invalid_issue")
    return item["number"]


def scan(plan, ordinal):
    page = 1
    found = None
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
            if index == ordinal:
                require(not found, "duplicate_marker")
                found = (number, version)
        if len(items) < 100:
            return found
        page += 1


def verify(plan, item, number):
    remote = read(plan["repo"], f"issues/{number}")
    require(issue_number(remote) == number and "pull_request" not in remote
            and remote["state"] == "open" and remote["title"] == item["title"]
            and text(remote["body"]) == item["body"], "issue_mismatch")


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
    extra = {}
    if retry is not None:
        require(attempt and not attempt["receipt"], "no_pending_attempt")
        report = risk_report(plan, ordinal, attempt)
        require(attempt["checked"] == digest(report) and report == retry["permit"]
                and retry["accept"] == report["risk"], "invalid_permit")
        decision = digest(text(retry["reply"]))
        require(decision != current(db, plan["repo"], plan)["reply"], "separate_decision")
        extra = dict(decision=decision, risk=report["risk"], original=attempt["token"])
    match = scan(plan, ordinal)
    require(repository(root) == plan["repo"], "repo_changed")
    if attempt and attempt["receipt"]:
        require(match and match[0] == attempt["receipt"], "receipt_mismatch")
    if match:
        number = match[0]
        verify(plan, item, number)
        token = attempt["token"] if attempt else reserve(db, plan, ordinal, None)
    else:
        if attempt and retry is None:
            report = risk_report(plan, ordinal, attempt)
            record(db, plan, ordinal, attempt["token"], checked=digest(report))
            raise Stop(report)
        token = reserve(db, plan, ordinal, attempt, **extra)
        number = send(db, lock, plan, item, token, timeout)
        verify(plan, item, number)
    record(db, plan, ordinal, token, receipt=number, verified=1)
    return status(db, plan)


def recover(db, repo, old, draft):
    identity = old["id"]
    require(isinstance(identity, str) and str(uuid.UUID(identity)) == identity
            and old["repo"] == repo, "bad_locator")
    require(type(old["version"]) is int and old["version"] >= 1, "bad_version")
    local = db.execute("SELECT * FROM plans WHERE id=?", (identity,)).fetchone()
    require(not local or local["repo"] == repo, "wrong_repository")
    prior = latest(db, old, 1)
    match = scan(old, 1)
    if prior and prior["receipt"]:
        require(match and match[0] == prior["receipt"], "receipt_mismatch")
    actual = match[1] if match else 0
    version = max(old["version"], local["version"] if local else 0, actual) + 1
    new = present(repo, draft, identity, version, actual)
    if match:
        verify(new, new["issues"][0], match[0])
    # Even after losing all local state, never create a fresh, unattempted action.
    with db:
        if not prior:
            db.execute("""INSERT INTO attempts(plan, ordinal, action, token, fingerprint, original)
                       VALUES (?, 1, 'create', ?, ?, 'unknown')""",
                       (identity, uuid.uuid4().hex, digest(new)))
        if match:
            db.execute("UPDATE attempts SET receipt=?, verified=1 WHERE token=?",
                       (match[0], latest(db, old, 1)["token"]))
        return save(db, new)


def status(db, plan):
    row = current(db, plan["repo"], plan)
    result = dict(mode=row["mode"], fingerprint=row["fingerprint"])
    attempt = latest(db, plan, 1)
    if attempt:
        result.update(attempt=attempt["token"], verified=bool(attempt["verified"]))
        if attempt["verified"]:
            result["issue"] = attempt["receipt"]
    return result


def run(root, action, data, timeout):
    repo = repository(root)
    with ledger(root) as (db, lock):
        if action == "show":
            return save(db, present(repo, data, str(uuid.uuid4()), 1))
        plan = data["plan"]
        if action == "recover":
            return recover(db, repo, plan, data["draft"])
        record = current(db, repo, plan)
        if action == "revise":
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
            return create(db, lock, root, plan, plan["issues"][0], timeout, data)
        require(set(data) == {"plan"}, "unexpected_fields")
        if action == "status":
            return status(db, plan)
        require(record["mode"], "not_confirmed")
        if action == "step":
            return create(db, lock, root, plan, plan["issues"][0], timeout)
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
