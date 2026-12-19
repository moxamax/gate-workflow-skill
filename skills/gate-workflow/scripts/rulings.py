"""Local, scoped decisions. Caller holds the shared ledger lock."""
from reviews import check, history, snapshot


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS rulings (
        issue TEXT, revision INTEGER, token TEXT, scope TEXT, action TEXT,
        source TEXT, request TEXT, proof TEXT, PRIMARY KEY(issue,revision),
        UNIQUE(issue,source), UNIQUE(issue,request))""")


def status(db, issue, rounds):
    token = rounds[-1]["token"] if rounds else None
    held, released = set(), set()
    revision = 0
    for row in db.execute("SELECT * FROM rulings WHERE issue=? ORDER BY revision", (issue,)):
        revision += 1
        check(row["revision"] == revision)
        scope = row["scope"]
        if row["action"] == "hold":
            held.add(scope)
            released.discard(scope)
        else:
            check(row["action"] == "release" and scope in held)
            held.remove(scope)
            if token == row["token"]:
                released.add(scope)
    return dict(round=token, revision=revision, held=sorted(held), released=sorted(released))


def run(g, root, repo, action, data, timeout):
    ticket = data["ticket"]
    issue = g.digest([repo, ticket["issue"]])
    with history(g, root, repo, data, timeout) as db:
        state = status(db, issue, snapshot(db, issue))
        if action == "ruling_status":
            return state
        check(data["approved"] is True and type(data["revision"]) is int
              and data["revision"] == state["revision"] and data["round"] == state["round"])
        scope, operation = data["scope"], data["action"]
        check(scope in ("review", "delivery", "dispute", "fuse")
              and operation == ("release" if scope in state["held"] else "hold"))
        body = g.text(data["body"])
        live = g.read(repo, f'issues/{ticket["issue"]}')
        check(g.issue_number(live) == ticket["issue"] and body == g.text(live["body"]))
        db.execute("INSERT INTO rulings VALUES (?,?,?,?,?,?,?,?)",
                   (issue, state["revision"]+1, state["round"], scope, operation,
                    g.digest(g.text(data["source"]).strip()), g.digest(g.text(data["request"]).strip()),
                    g.digest(data)))
        return dict(state="registered")


def assess(g, db, issue, rounds, facts, counts, formal):
    state = status(db, issue, rounds)
    held = set(state["held"])
    for scope, triggered in (("dispute", facts["disputed"]),
                             ("fuse", facts["recurring"] or counts["reworks"] >= 3 or counts["returns"] >= 4)):
        if triggered and scope not in held and scope not in state["released"]:
            held.add(scope)
            if formal:
                state["revision"] += 1
                db.execute("INSERT INTO rulings VALUES (?,?,?,?,?,NULL,NULL,?)",
                           (issue, state["revision"], state["round"], scope, "hold", g.digest([facts, counts])))
    return held
