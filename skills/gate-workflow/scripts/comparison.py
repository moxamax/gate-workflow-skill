"""Compare A's private assessment against a verified issue snapshot."""
import re

from reviews import check, current_target, history, positive, record, snapshot, validate


def policy(g, body, plan, name, labels, default):
    value = plan[name]
    check(value in labels)
    override = plan["overrides"].get(name)
    if override is not None:
        check(override["value"] == value)
        g.text(override["source"])
        return
    found = [key for key, phrase in labels.items() if phrase in body]
    check((found or [default]) == [value])


def verify_plan(g, body, plan):
    g.text(plan["approved"])
    check(set(plan["overrides"]) <= {"cadence", "method"})
    policy(g, body, plan, "cadence", {"final": "只做最終整合驗收", "each": "逐 Gate 驗收"}, "final")
    policy(g, body, plan, "method", {"merge": "直接合併", "pr": "PR 交付"}, "merge")
    sections = re.split(r"(?m)^[ \t]*[-*] \[([ xX])\]\s+Gate\s+(\d+)\b", body)
    gates = plan["gates"]
    check(isinstance(gates, list) and gates and len(sections) == 1 + 3 * len(gates))
    first = None
    for n, item in enumerate(gates, 1):
        mark, number, section = sections[3*n-2:3*n+1]
        check(positive(item["number"]) and item["number"] == n and number == str(n))
        check(item["checked"] is (mark.lower() == "x"))
        cases = re.findall(r"\bG\d+-AC\d+\b", section)
        check(cases == item["cases"] and cases and len(cases) == len(set(cases))
              and all(re.fullmatch(f"G{n}-AC[1-9][0-9]*", c) for c in cases))
        versions = re.findall(r"(PASS|自驗)(?:\s+commit)?[\s：:\x60]+([a-f0-9]{40})\b", section)
        if item["checked"]:
            kind = "PASS" if plan["cadence"] == "each" or n == len(gates) else "自驗"
            check(first is None and item["kind"] == kind and versions == [(kind, item["commit"])])
        else:
            check(item["kind"] is None and item["commit"] is None and not versions)
            first = first or n
    return first or len(gates)


def normalized_body(g, body, plan):
    if "legacy" not in plan:
        return body
    check(not re.search(r"(?m)^[ \t]*[-*] \[[ xX]\]\s+Gate\s+\d+\b", body))
    legacy = plan["legacy"]
    g.text(legacy["source"])
    normalized = g.text(legacy["normalized"])
    for phrase in ("逐 Gate 驗收", "只做最終整合驗收", "直接合併", "PR 交付"):
        check(phrase not in body or phrase in normalized)
    cases = re.findall(r"\bG\d+-AC\d+\b", body)
    check(not cases or cases == re.findall(r"\bG\d+-AC\d+\b", normalized))
    return normalized


def register(g, root, repo, data, timeout):
    body, plan = g.text(data["body"]), data["plan"]
    check("legacy" in plan and g.digest(body) == plan["fingerprint"])
    verify_plan(g, normalized_body(g, body, plan), plan)
    g.comments(repo, dict(data, issue=data["ticket"]["issue"]))
    with history(g, root, repo, data, timeout) as db:
        db.execute("CREATE TABLE IF NOT EXISTS legacy_snapshots (proof TEXT PRIMARY KEY)")
        db.execute("INSERT OR IGNORE INTO legacy_snapshots VALUES (?)", (g.digest([data["ticket"], plan]),))
    return dict(state="registered")


def passing(g, root, repo, data):
    plan, review, facts = data["plan"], data["review"], data["facts"]
    gates = plan["gates"]
    context = review["context"]
    gate = gates[context["gate"] - 1]
    last = gate == gates[-1]
    scopes = review["report"]["scopes"]
    required = {"gate"} if not last else {"integration"}
    if plan["cadence"] == "each":
        required.add("gate")
    if set(scopes) != required:
        return "integration" if last and set(scopes) == {"gate"} else "recheck"
    for scope, item in scopes.items():
        needed = gates if scope == "integration" else [gate]
        if set(item["cases"]) != {case for part in needed for case in part["cases"]}:
            return "blocked"
    if not facts["verified"] or not facts["prepared"]:
        return "blocked"
    if not last:
        return "next"
    if not gate["checked"]:
        return "mark_pass"
    if gate["commit"] != context["head"]:
        return "recheck"
    for prior in gates[:-1]:
        g.git(root, "merge-base", "--is-ancestor", prior["commit"], context["head"])
    if not facts["authorized"]:
        return "blocked"
    if "merged" in context:
        check(plan["method"] == "pr" and facts["pr"] in (None, context["pr"]))
        return "merged"
    if facts["pr"] is not None:
        check(plan["method"] == "pr")
        g.check_pr(repo, context["branch"], facts["pr"], context["head"], None)
        return "wait_merge"
    return "open_pr" if plan["method"] == "pr" else "deliver"


def decision(g, root, repo, data, counts, changed, effect):
    review, facts = data["review"], data["facts"]
    report = review["report"]
    if facts["recurring"] or counts["reworks"] >= 3 or counts["returns"] >= 4:
        return "fuse"
    if facts["disputed"]:
        return "dispute"
    context = review["context"]
    if (not review["current"] or facts["bases"] != context["bases"]
            or g.git(root, "status", "--porcelain")):
        return "recheck"
    if not report["independent"]:
        return "redispatch"
    verdicts = {item["verdict"] for item in report["scopes"].values()}
    if "驗收受阻" in verdicts:
        return "blocked"
    if changed:
        return "supplement"
    if "integration" in context["bases"]:
        if not current_target(g, root, repo, context):
            return "candidate"
        if g.git(root, "merge-tree", "--write-tree", context["target"], context["head"]) != context["tree"]:
            return "recheck"
    if "REWORK" in verdicts and (counts["reworks"] >= 2 or facts["risk"]):
        return "analyze"
    if verdicts & {"REWORK", "TRIM"}:
        return "fix"
    if effect != "reset":
        return "recheck"
    return passing(g, root, repo, data)


def run(g, root, repo, data, timeout, *, formal=False):
    ticket, plan, guess = data["ticket"], data["plan"], data.get("guess")
    check(data["role"] == "A")
    if not formal:
        g.text(guess["reason"])
        g.text(guess["step"])
        check(type(guess["deliver"]) is bool and all(type(guess[k]) is int and guess[k] >= 0
                                                    for k in ("returns", "reworks")))
    body = g.text(data["body"])
    gate = verify_plan(g, normalized_body(g, body, plan), plan)
    fingerprint = g.digest(body)
    check(plan["fingerprint"] == fingerprint)
    issue = g.digest([repo, ticket["issue"]])
    key = g.digest([ticket, g.text(data["request"])])
    proof = g.digest(data)
    with history(g, root, repo, data, timeout) as db:
        if "legacy" in plan:
            check(db.execute("SELECT 1 FROM legacy_snapshots WHERE proof=?",
                             (g.digest([ticket, plan]),)).fetchone())
        if not formal:
            db.execute("""CREATE TABLE IF NOT EXISTS comparisons (
                request TEXT PRIMARY KEY, body TEXT, plan TEXT, guess TEXT, proof TEXT)""")
            db.execute("INSERT OR IGNORE INTO comparisons VALUES (?,?,?,?,?)",
                       (key, fingerprint, g.digest(plan), g.digest(guess), proof))
            check(db.execute("SELECT proof FROM comparisons WHERE request=?", (key,)).fetchone()[0] == proof)
        before = snapshot(db, issue)
    rows = g.comments(repo, dict(data, issue=ticket["issue"]))
    review = data["review"]
    counts = dict(returns=0, reworks=0)
    if review is not None:
        context = review["context"]
        validate(context, ticket, root)
        check(review["ticket"] == ticket and review["role"] == "A" and context["gate"] == gate)
        row = before[-1]
        check(row["owner"] == g.digest(ticket) and row["token"] == review["round"]
              and row["result"] and row["receipt"] == g.digest(review["receipt"]))
        changed = g.git(root, "rev-parse", "HEAD") != context["head"]
    with history(g, root, repo, data, timeout) as db:
        check(before == snapshot(db, issue))
        if review is not None:
            result = record(g, db, row, review, rows, False, before)
            counts = {k: result[k] for k in counts}
    facts = data["facts"]
    check(isinstance(facts["bases"], dict))
    check(facts["pr"] is None or (positive(facts["pr"]) and plan["method"] == "pr" and review))
    for field in ("started", "prepared", "disputed", "recurring", "risk",
                  "verified", "manual", "authorized"):
        check(type(facts[field]) is bool)
    last = gate == len(plan["gates"])
    complete = plan["gates"][-1]["checked"]
    if not facts["started"]:
        step = "wait_start"
    elif data["review"] is None:
        check(not any(r["gate"] == gate for r in before))
        if complete:
            step = "integration"
        elif not facts["prepared"]:
            step = "develop"
        else:
            step = "self" if not last and plan["cadence"] == "final" else "handoff"
    else:
        step = decision(g, root, repo, data, counts, changed, row["effect"])
    result = dict(step=step, deliver=step in ("deliver", "open_pr"), **counts)
    if formal:
        return dict(result, gate=gate)
    differences = [k for k in ("step", "returns", "reworks", "deliver") if guess[k] != result[k]]
    basis = dict(cadence=plan["cadence"], method=plan["method"], completed=complete,
                 manual=facts["manual"], started=facts["started"], prepared=facts["prepared"],
                 authorized=facts["authorized"], verified=facts["verified"])
    if review:
        basis.update(comments=review["history"], changed=changed,
                     independent=review["report"]["independent"], current=review["current"],
                     verdicts={k: v["verdict"] for k, v in review["report"]["scopes"].items()},
                     disputed=facts["disputed"], recurring=facts["recurring"], risk=facts["risk"])
    if result["deliver"]:
        check(not g.git(root, "status", "--porcelain") and g.git(root, "rev-parse", "HEAD") == context["head"])
        with history(g, root, repo, data, timeout) as db:
            check(before == snapshot(db, issue))
    return dict(result, state="different" if differences else "same", gate=gate,
                fingerprint=fingerprint, differences=differences, basis=basis)
