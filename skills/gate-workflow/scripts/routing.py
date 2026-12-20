"""Verified review routing. Keep private assessment separate from B's locator."""
from pathlib import Path

import comparison
import reviews
import rulings
from reviews import check


def next_step(g, root, repo, data, timeout):
    result = comparison.run(g, root, repo, data, timeout, formal=True)
    return {name: result[name] for name in ("step", "gate", "returns", "reworks")}


def locate(g, root, repo, data, gate):
    ticket, context = data["ticket"], data["context"]
    reviews.validate(context, ticket, root)
    check(context["gate"] == gate and context["head"] == g.git(root, "rev-parse", "HEAD")
          and not g.git(root, "status", "--porcelain"))
    origin = data["origin"]
    gates = data["plan"]["gates"]
    bases = {}
    if data["plan"]["cadence"] == "each":
        bases["gate"] = gates[gate-2]["commit"] if gate > 1 else origin
    if gate == len(gates):
        bases["integration"] = origin
        check(reviews.current_target(g, root, repo, context))
        check(context["tree"] == g.git(root, "merge-tree", "--write-tree", context["target"], context["head"]))
    originals = bases.copy()
    prior = data["review"]
    supplement = set()
    if prior and prior["context"]["head"] != context["head"]:
        check(data["impact"] in ("known", "unknown"))
        report = prior["report"]
        scopes = report["scopes"]
        if data["impact"] == "known" and prior["current"] and report.get("independent"):
            supplement = {name for name in bases if name in scopes and scopes[name]["verdict"] != "驗收受阻"}
            for name in supplement:
                bases[name] = prior["context"]["head"]
    check(bases and bases == context["bases"])
    for sha in bases.values():
        g.git(root, "merge-base", "--is-ancestor", sha, context["head"])
    rows, authors = g.discussion(repo, dict(data, issue=ticket["issue"]))
    external = g.outsiders(authors)
    handoff = data["handoff"]
    check(handoff["id"] not in external)
    check(handoff["id"] == context["handoff"] and rows[context["handoff"]] ==
          (g.text(handoff["updated_at"]), g.text(handoff["body"])))
    url = f'https://github.com/{repo}/issues/{ticket["issue"]}#issuecomment-'
    reviewer = Path(__file__).resolve().parents[1] / "references/reviewer.md"
    check(reviewer.is_file())
    parts = [f'依 {reviewer} 驗收 issue #{ticket["issue"]}']
    for scope, base in bases.items():
        title = f"Gate {gate}" if scope == "gate" else "最終整合"
        if scope in supplement:
            parts.append(f"{title} 補驗 base {base} 原 base {originals[scope]}")
        else:
            parts.append(f"{title} base {base}")
    if supplement:
        previous = prior["comment"]["id"]
        if len(supplement) != len(bases):
            separate = data["separate"]
            check(separate["id"] not in external)
            check(separate["scope"] in supplement and reviews.positive(separate["id"])
                  and previous < separate["id"] < handoff["id"]
                  and rows[separate["id"]] == (g.text(separate["updated_at"]), g.text(separate["body"]))
                  and url+str(previous) in separate["body"])
            previous = separate["id"]
        parts.append(f"補驗前次結論 {url}{previous}")
    parts.extend([f'head {context["head"]}', f"worktree {root.resolve()}"])
    for item in ticket.get("requires", []):
        parts.append(f'前置序號 {item["ordinal"]} 同 repo #{item["issue"]} 合併結果 {item["merge"]}')
    if "integration" in bases:
        parts.extend(f"{name} {context[name]}" for name in ("branch", "target", "tree"))
    parts.append(f'交接留言（第 3 步才讀）{url}{context["handoff"]}')
    trusted = {key: row for key, row in rows.items() if key not in external}
    return "，".join(parts)+"。", rows, trusted


def run(g, root, repo, action, data, timeout):
    ticket = data["ticket"]
    number = ticket["issue"]
    with g.ledger(root, timeout) as (ledger, lock):
        job = g.job(ledger, repo, number)
        legacy = job["flow"] == 1
        if not legacy:
            check(job["flow"] == 2 and job["checkout"] == str(root.resolve())
                  and job["topic"] == g.git(root, "symbolic-ref", "--short", "HEAD"))
            origin = ledger.execute("SELECT sha FROM origins WHERE repo=? AND issue=?",
                                    (repo, number)).fetchone()
            check(origin and data["origin"] == origin["sha"])
    if legacy:
        check(action == "review_open")
        return reviews.run(g, root, repo, action, data, timeout)
    if action in ("ruling_status", "review_ruling"):
        return rulings.run(g, root, repo, action, data, timeout)
    if action == "register_snapshot":
        return comparison.register(g, root, repo, data, timeout)
    if action == "review_next":
        return next_step(g, root, repo, data, timeout)
    issue = g.digest([repo, number])
    request = g.digest([g.digest(ticket), g.text(data["request"])])
    with reviews.history(g, root, repo, data, timeout) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS locators (
            token TEXT PRIMARY KEY, proof TEXT, head TEXT, cases TEXT, expected TEXT, requirements TEXT, body TEXT)""")
        before = reviews.snapshot(db, issue)
    existing = before and before[-1]["request"] == request
    replacing = "replaces" in data and not existing
    if existing or replacing:
        row = before[-1]
        check(not row["effect"] and (replacing or not row["receipt"]))
        if replacing:
            check(action == "review_open" and row["token"] == data["replaces"]["round"]
                  and not any(r["request"] == request for r in before))
        gate = row["gate"]
    else:
        check(action == "review_open" and not any(r["request"] == request for r in before))
        result = next_step(g, root, repo, data, timeout)
        step = result["step"]
        if step == "recheck":
            g.text(data["rechecked"])
            check(data["handoff"]["id"] > data["review"]["comment"]["id"] and data["impact"] == "unknown")
        elif step == "redispatch":
            check(data["handoff"] == data["review"]["handoff"] and data["context"] == data["review"]["context"])
        elif step in ("deliver", "open_pr", "wait_merge", "merged"):
            g.text(data["invalidated"])
        else:
            check(step in ("handoff", "integration", "supplement", "candidate"))
        gate = result["gate"]
    check(data["facts"]["prepared"] and data["facts"]["verified"])
    prompt, rows, trusted = locate(g, root, repo, data, gate)
    fields = {k: v for k, v in data.items() if k not in ("round", "request", "replaces")}
    proof = g.digest([fields, trusted])
    # Rounds opened before external comments were left out stored the proof over every comment.
    proofs = (proof, g.digest([fields, rows]))
    if existing or replacing:
        with reviews.history(g, root, repo, data, timeout) as db:
            check(before == reviews.snapshot(db, issue))
            check(set(rulings.status(db, issue, before)["held"]) <= {"delivery"})
            saved = db.execute("SELECT proof FROM locators WHERE token=?", (row["token"],)).fetchone()
            check(saved and saved["proof"] in proofs)
        if action == "review_prompt":
            check(data["round"] == row["token"])
            return prompt
        if existing:
            return dict(state="opened", round=row["token"])
    return reviews.run(g, root, repo, action, data, timeout, route=dict(
        before=before, proof=proof, requirements=comparison.requirements(g, data["body"], data["plan"])))
