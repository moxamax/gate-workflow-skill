"""Private history for comparison, routing and delivery checks."""
from contextlib import closing, contextmanager
from pathlib import Path
import re
import sqlite3
import uuid


def check(valid):
    if not valid:
        raise ValueError("unverified")


def positive(value):
    return type(value) is int and value > 0


def validate(context, ticket, root):
    bases = context["bases"]
    check(positive(context["gate"]) and positive(context["handoff"])
          and context["issue"] == ticket["issue"] and positive(context["issue"])
          and context["worktree"] == str(root.resolve())
          and isinstance(bases, dict) and bases and set(bases) <= {"gate", "integration"})
    versions = [context["head"], *bases.values()]
    if "integration" in bases:
        versions.extend([context["target"], context["tree"]])
        check(isinstance(context["branch"], str) and context["branch"].strip())
    check(all(re.fullmatch("[a-f0-9]{40}", v) for v in versions))


@contextmanager
def history(g, root, repo, data, timeout, *, include_flow=False):
    ticket = data["ticket"]
    number = ticket["issue"]
    check(data["role"] == "A")
    with g.ledger(root, timeout) as (ledger, lock):
        link = g.binding(ledger, repo, number)
        job = g.job(ledger, repo, number)
        check(job["state"] in ("claimed", "waiting_pr") and ticket == g.progress(ledger, link, job)["ticket"])
        path = Path(lock.name).with_name("reviews.sqlite3")
        with closing(sqlite3.connect(path, timeout=0)) as db, db:
            db.row_factory = sqlite3.Row
            marker = path.with_suffix(".bound")
            if marker.exists():
                check(db.execute("""SELECT COUNT(*) FROM sqlite_master
                                    WHERE type='table' AND name IN ('rounds','rulings')""").fetchone()[0] == 2)
            db.execute("""CREATE TABLE IF NOT EXISTS rounds (
                seq INTEGER PRIMARY KEY, owner TEXT, issue TEXT, gate INTEGER,
                request TEXT UNIQUE, token TEXT UNIQUE, context TEXT,
                dispatch TEXT UNIQUE, ready TEXT UNIQUE, receipt TEXT,
                comment INTEGER, handoff INTEGER, source TEXT, result TEXT, effect TEXT,
                UNIQUE(issue, comment))""")
            if not marker.exists():
                import rulings
                rulings.initialize(db)
                marker.touch()
            if job["flow"] == 2:
                check(job["checkout"] == str(root.resolve())
                      and job["topic"] == g.git(root, "symbolic-ref", "--short", "HEAD"))
            if action_receipt := data.get("receipt"):
                check(g.digest(g.target_types(action_receipt)) == job["targets"])
                for field in ("dispatch", "ready", "worker"):
                    value = g.digest(g.text(action_receipt[field]).strip())
                    check(not ledger.execute("SELECT 1 FROM jobs WHERE worker=? OR receipt=?",
                                             (value, value)).fetchone())
            yield (db, job["flow"]) if include_flow else db


def current_target(g, root, repo, context):
    branch = g.read(repo, "")["default_branch"]
    tip = g.read(repo, "commits/" + branch)["sha"]
    if branch != context["branch"]:
        return False
    if "merged" not in context:
        return tip == context["target"]
    merged = context["merged"]
    check(re.fullmatch("[a-f0-9]{40}", merged))
    g.check_pr(repo, branch, context["pr"], context["head"], merged)
    g.git(root, "merge-base", "--is-ancestor", merged, tip)
    return (g.git(root, "rev-parse", merged+"^1") == context["target"]
            and g.git(root, "rev-parse", merged+"^{tree}") == context["tree"])


def run(g, root, repo, action, data, timeout, *, route=None):
    ticket = data["ticket"]
    context = data["context"]
    validate(context, ticket, root)
    owner = g.digest(ticket)
    issue = g.digest([repo, ticket["issue"]])
    handoff = data["handoff"]
    check(handoff["id"] == context["handoff"])
    key = g.digest([context, g.text(handoff["updated_at"]), g.text(handoff["body"])])
    if action == "review_record":
        with history(g, root, repo, data, timeout) as db:
            before = snapshot(db, issue)
        rows, authors = g.discussion(repo, dict(data, issue=ticket["issue"]))
        current = (g.git(root, "rev-parse", "HEAD") == context["head"]
                   and not g.git(root, "status", "--porcelain"))
        if current and "integration" in context["bases"]:
            current = current_target(g, root, repo, context)
            if current:
                check(context["tree"] == g.git(root, "merge-tree", "--write-tree", context["target"], context["head"]))
    with history(g, root, repo, data, timeout) as db:
        if action == "review_open":
            if route:
                import rulings
                check(set(rulings.status(db, issue, route["before"])["held"]) <= {"delivery"})
                check(snapshot(db, issue) == route["before"])
            request = g.digest([owner, g.text(data["request"])])
            inserted = db.execute("""INSERT OR IGNORE INTO rounds
                (owner,issue,gate,request,token,context) VALUES (?,?,?,?,?,?)""",
                                  (owner, issue, context["gate"], request, uuid.uuid4().hex, key)).rowcount
            row = db.execute("SELECT * FROM rounds WHERE request=?", (request,)).fetchone()
            check(row["context"] == key)
            if "replaces" in data:
                previous = data["replaces"]
                g.text(previous["source"])
                proof = g.digest([request, previous])
                prior = db.execute("""SELECT * FROM rounds WHERE issue=? AND gate=? AND seq<?
                                      ORDER BY seq DESC LIMIT 1""",
                                   (issue, row["gate"], row["seq"])).fetchone()
                check(prior and prior["token"] == previous["round"] and prior["owner"] == owner
                      and prior["result"] is None and prior["source"] == (None if inserted else proof))
                receipt = previous["receipt"]
                check(prior["receipt"] == (None if receipt is None else g.digest(receipt)))
                db.execute("UPDATE rounds SET effect='superseded',source=? WHERE token=?",
                           (proof, prior["token"]))
            if route:
                cases = data["plan"]["gates"][context["gate"]-1]["cases"]
                expected = {}
                for scope in context["bases"]:
                    expected[scope] = sorted(cases if scope == "gate" else
                                             [c for part in data["plan"]["gates"] for c in part["cases"]])
                db.execute("INSERT INTO locators VALUES (?,?,?,?,?,?,?)",
                           (row["token"], route["proof"], context["head"], g.digest(cases),
                            g.digest(expected), route["requirements"], g.digest(data["body"])))
            return dict(state="opened", round=row["token"])
        row = db.execute("SELECT * FROM rounds WHERE token=? AND owner=?",
                         (data["round"], owner)).fetchone()
        check(row and row["context"] == key and row["effect"] != "superseded")
        receipt = data["receipt"]
        if action == "review_ready":
            check(not row["result"])
            check(receipt["environment"] in ("orca", "local"))
            if receipt["environment"] == "orca":
                check(re.fullmatch(r"ctx_[a-zA-Z0-9_-]+", receipt["dispatch"]))
            check(len({g.text(receipt[k]).strip() for k in ("dispatch", "ready", "worker")}) == 3)
            proof = g.digest(receipt)
            check(row["receipt"] in (None, proof))
            db.execute("UPDATE rounds SET dispatch=?, ready=?, receipt=? WHERE token=?",
                       (g.digest(receipt["dispatch"].strip()), g.digest(receipt["ready"].strip()),
                        proof, row["token"]))
            return dict(state="ready")
        check(row["receipt"] == g.digest(receipt))
        return record(g, db, row, data, rows, current, before, g.outsiders(authors))


def snapshot(db, issue):
    return [dict(item) for item in db.execute(
        "SELECT * FROM rounds WHERE issue=? ORDER BY seq", (issue,))]


def effect(report, current):
    check(type(report.get("independent", False)) is bool)
    if not current:
        return "stale"
    if not report.get("independent"):
        return "skip"
    scopes = report["scopes"]
    check(scopes.keys() == report["context"]["bases"].keys())
    verdicts = set()
    for item in scopes.values():
        verdicts.add(item["verdict"])
        check(isinstance(item["evidence"], str) and item["evidence"].strip())
        check(isinstance(item["cases"], dict) and item["cases"])
        for case, status in item["cases"].items():
            check(case.strip() and status in ("pass", "fail", "blocked", "na"))
            check(item["verdict"] != "PASS" or status in ("pass", "na"))
    check(verdicts <= {"PASS", "TRIM", "REWORK", "驗收受阻"})
    if verdicts == {"PASS"}:
        return "reset"
    if "REWORK" in verdicts:
        return "rework"
    return "trim" if "TRIM" in verdicts else "skip"


def record(g, db, row, data, rows, current, before, external=()):
    report, receipt = data["report"], data["receipt"]
    check(report["context"] == data["context"] and type(data["current"]) is bool)
    check(all(report[k] == receipt[k] for k in ("dispatch", "worker", "targets")))
    handoff, comment = data["handoff"]["id"], data["comment"]["id"]
    check(handoff == data["context"]["handoff"] and positive(comment) and handoff < comment)
    for item in (data["handoff"], data["comment"]):
        check(rows[item["id"]] == (item["updated_at"], g.text(item["body"])))
    source = g.digest([rows[handoff], rows[comment]])
    proof = g.digest([report, data["current"], handoff, comment, source, data["body"]])
    after = snapshot(db, row["issue"])
    if row["result"]:
        check(row["result"] == proof)
    else:
        # Only a first write takes this round's handoff and conclusion; replays keep their result.
        check(handoff not in external and comment not in external)
        check(before == after and row["seq"] == after[-1]["seq"])
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='locators'").fetchone():
            locator = db.execute("SELECT * FROM locators WHERE token=?", (row["token"],)).fetchone()
            if locator:
                current = current and locator["body"] == g.digest(data["body"])
                if current and data["current"] and report.get("independent"):
                    actual = {scope: sorted(item["cases"]) for scope, item in report["scopes"].items()}
                    check(g.digest(actual) == locator["expected"])
        change = effect(report, current and data["current"])
        db.execute("""UPDATE rounds SET comment=?,handoff=?,source=?,result=?,effect=?
                      WHERE token=?""", (comment, handoff, source, proof, change, row["token"]))
    rounds = [r for r in snapshot(db, row["issue"])
              if r["gate"] == row["gate"] and r["effect"] != "superseded"]
    check([r["comment"] for r in rounds] == data["history"] == sorted(set(data["history"])))
    returns = reworks = 0
    for prior in rounds:
        check(prior["source"] == g.digest([rows[prior["handoff"]], rows[prior["comment"]]]))
        if prior["effect"] == "reset":
            returns = reworks = 0
        elif prior["effect"] in ("trim", "rework"):
            returns += 1
            reworks += prior["effect"] == "rework"
    return dict(state="recorded", returns=returns, reworks=reworks)
