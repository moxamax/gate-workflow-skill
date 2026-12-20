"""Compare A's private assessment against a verified issue snapshot."""
import re
import rulings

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


CASE = re.compile(r"\bG\d+-AC\d+\b")
# A Gate stops at a top or second level heading at the start of a line. "### " and deeper do not stop it.
HEADING = re.compile(r"\n(?=#{1,2}[ \t])")


def unique(items):
    return list(dict.fromkeys(items))


def sections(body, strict=True):
    """Split a body at its Gate checkboxes. The old reading runs every Gate to the next one or the end;
    the strict reading also stops at the next "# " or "## " heading. Returns (gates, errors, outside),
    where outside is the text no Gate owns: before the first checkbox and what a heading cut off."""
    parts = re.split(r"(?m)^[ \t]*[-*] \[([ xX])\]\s+Gate\s+(\d+)\b", body.replace("\r\n", "\n"))
    gates, errors, outside = [], [], [parts[0]]

    def fail(gate, reason, cases=None):
        for error in errors:
            if (error["gate"], error["reason"]) == (gate, reason):
                if cases:
                    error["cases"] = unique(error["cases"] + cases)
                return
        errors.append(dict(gate=gate, reason=reason, **({"cases": unique(cases)} if cases is not None else {})))

    if len(parts) == 1:
        fail(None, "no_gates")
    opened = False
    for n in range(1, len(parts) // 3 + 1):
        mark, number, section = parts[3*n-2:3*n+1]
        if strict:
            cut = HEADING.search(section)
            if cut:
                outside.append(section[cut.end():])
                section = section[:cut.end()]
        checked = mark.lower() == "x"
        if number != str(n):
            fail(n, "gate_order")
        cases = CASE.findall(section)
        if not cases:
            fail(n, "no_cases")
        foreign = [c for c in cases if not re.fullmatch(f"G{n}-AC[1-9][0-9]*", c)]
        if foreign:
            fail(n, "foreign_case", foreign)
        repeated = [c for i, c in enumerate(cases) if c in cases[:i]]
        if repeated:
            fail(n, "duplicate_case", repeated)
        versions = re.findall(r"(PASS|自驗)(?:\s+commit)?[\s：:\x60]+([a-f0-9]{40})\b", section)
        if checked and opened:
            fail(n, "checked_after_open")
        if len(versions) != (1 if checked else 0):
            fail(n, "commit_mismatch")
        opened = opened or not checked
        gates.append(dict(number=n, checked=checked, cases=cases, versions=versions,
                          line=section.split("\n", 1)[0]))
    return gates, errors, "\n".join(outside)


def layout(body):
    """The Gates a created issue is checked against. A body the old reading accepts keeps that exact
    result, so issues that work today never change; otherwise the strict reading decides."""
    gates, errors, _ = sections(body, strict=False)
    if not errors:
        return gates, errors
    return sections(body)[:2]


GATE_LINE = re.compile(r"[ \t]*[-*] \[[ xX]\]\s+Gate\s+\d+\b")


def branch_name(name):
    """A verification branch name: "/"-separated segments of A-Za-z0-9._-, no "..", no dot or .lock edges."""
    return ".." not in name and all(
        re.fullmatch(r"[A-Za-z0-9._-]+", part) and not part.startswith(".")
        and not part.endswith(".") and not part.endswith(".lock") for part in name.split("/"))


def early_push(body):
    """Read the "驗收前推送" section: the Gates that may push the issue branch before the final PASS,
    and the verification branches the issue may push within those Gates."""
    lines = body.replace("\r\n", "\n").split("\n")
    heads = [i for i, line in enumerate(lines) if re.fullmatch(r"## 驗收前推送[ \t]*", line)]
    if not heads:
        return [], [], []
    first_gate = next((i for i, line in enumerate(lines) if GATE_LINE.match(line)), len(lines))
    if len(heads) > 1 or heads[0] > first_gate:
        return [], [], [dict(gate=None, reason="early_push_position")]
    known = {gate["number"] for gate in layout(body)[0]}
    gates, branches, errors = [], [], []

    def fail(gate, reason):
        if dict(gate=gate, reason=reason) not in errors:
            errors.append(dict(gate=gate, reason=reason))

    for line in lines[heads[0] + 1:]:
        if re.match(r"#{1,6}[ \t]", line) or GATE_LINE.match(line):
            break
        if not line.strip():
            continue
        match = re.match(r"- Gate ([1-9]\d*)[：:][ \t]*\S", line)
        branch = re.match(r"- 驗證 branch \x60([^\x60]+)\x60[：:][ \t]*\S", line)
        if branch:
            name = branch[1]
            if not branch_name(name) or name in branches:
                fail(None, "early_push_branch")
            else:
                branches.append(name)
            continue
        if not match:
            fail(None, "early_push_format")
            continue
        number = int(match[1])
        if number not in known or number in gates:
            fail(number, "early_push_gate")
        gates.append(number)
    if not gates:
        fail(None, "early_push_format")
    return sorted(set(gates)), sorted(branches), errors


def lint(body):
    """Errors a new issue body must not have. Created issues keep using verify_plan."""
    gates, errors, outside = sections(body)
    defined = {case for gate in gates for case in gate["cases"]}
    undefined = unique(case for case in CASE.findall(outside) if case not in defined)
    if undefined:
        errors.append(dict(gate=None, reason="undefined_case", cases=undefined))
    errors += early_push(body)[2]
    errors += [dict(gate=gate["number"], reason="placeholder") for gate in gates
               if not gate["checked"] and not re.search(r"PASS\s*commit\s*[：:]?\s*待填", gate["line"])]
    return sorted(errors, key=lambda error: error["gate"] or 0)


def verify_plan(g, body, plan):
    g.text(plan["approved"])
    check(set(plan["overrides"]) <= {"cadence", "method"})
    policy(g, body, plan, "cadence", {"final": "只做最終整合驗收", "each": "逐 Gate 驗收"}, "final")
    policy(g, body, plan, "method", {"merge": "直接合併", "pr": "PR 交付"}, "merge")
    found, errors = layout(body)
    gates = plan["gates"]
    check(isinstance(gates, list) and gates and len(found) == len(gates) and not errors)
    first = None
    for n, (item, gate) in enumerate(zip(gates, found), 1):
        check(positive(item["number"]) and item["number"] == n)
        check(item["checked"] is gate["checked"] and gate["cases"] == item["cases"])
        if item["checked"]:
            kind = "PASS" if plan["cadence"] == "each" or n == len(gates) else "自驗"
            check(item["kind"] == kind and gate["versions"] == [(kind, item["commit"])])
        else:
            check(item["kind"] is None and item["commit"] is None)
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


def requirements_v1(g, body, plan):
    # Locators stored before v2 carry no prefix and keep this exact comparison.
    normalized = normalized_body(g, body, plan)
    normalized = re.sub(r"(?m)^([ \t]*[-*] )\[[xX]\](?=\s+Gate\s+\d+)", r"\1[ ]", normalized)
    normalized = re.sub(r"(?:PASS|自驗)(?:\s+commit)?[\s：:\x60]+(?:[a-f0-9]{40}\b|待填)", "PASS", normalized)
    return g.digest([normalized, plan["method"], plan["cadence"]])


# A progress mark ends a Gate line: a placeholder, a bare or backquoted SHA, or nothing after a colon.
PROGRESS = re.compile(r"(?:PASS|自驗)(?:[ \t]+commit)?(?:[ \t　：:]+(?:\x60[a-f0-9]{40}\x60|[a-f0-9]{40}\b|待填)"
                      r"|[ \t　]*[：:][ \t　]*)(?=[）)\s]*$)")


def requirements(g, body, plan):
    # Ignore only the checkbox and trailing progress mark of each Gate line, never other text.
    lines = normalized_body(g, body, plan).split("\n")
    for index, line in enumerate(lines):
        if re.match(r"[ \t]*[-*] \[[ xX]\]\s+Gate\s+\d+", line):
            line = re.sub(r"^([ \t]*[-*] )\[[xX]\]", r"\1[ ]", line)
            lines[index] = PROGRESS.sub("PASS", line, count=1)
    return "v2:" + g.digest(["\n".join(lines), plan["method"], plan["cadence"]])


def same_requirements(g, stored, body, plan):
    current = requirements if stored.startswith("v2:") else requirements_v1
    return stored == current(g, body, plan)


def verify_history(g, db, plan, gate, rounds, rows):
    latest = {}
    for item in rounds:
        if item["effect"] == "superseded":
            continue
        check(item["result"] and item["gate"] <= gate)
        check(item["source"] == g.digest([rows[item["handoff"]], rows[item["comment"]]]))
        latest[item["gate"]] = item
    if plan["cadence"] == "each":
        for prior in plan["gates"][:gate-1]:
            row = latest[prior["number"]]
            check(row["effect"] == "reset" and db.execute(
                "SELECT 1 FROM locators WHERE token=? AND head=? AND cases=?",
                (row["token"], prior["commit"], g.digest(prior["cases"]))).fetchone())
    return latest.get(gate)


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
    context = review["context"]
    if (not review["current"] or facts["bases"] != context["bases"]
            or g.git(root, "status", "--porcelain")):
        return "recheck"
    if not report.get("independent"):
        return "recheck" if changed or effect == "stale" else "redispatch"
    if effect == "stale":
        return "recheck"
    verdicts = {item["verdict"] for item in report["scopes"].values()}
    if not facts["verified"] or not facts["prepared"]:
        return "blocked"
    if "驗收受阻" in verdicts:
        if not data.get("restored"):
            return "blocked"
        g.text(data["restored"])
        if not changed and not verdicts & {"REWORK", "TRIM"}:
            return "handoff"
    if "REWORK" in verdicts and (counts["reworks"] >= 2 or facts["risk"]):
        if not data.get("analysis"):
            return "analyze"
        g.text(data["analysis"])
    if changed:
        return "supplement"
    if "integration" in context["bases"]:
        if not current_target(g, root, repo, context):
            return "candidate"
        if g.git(root, "merge-tree", "--write-tree", context["target"], context["head"]) != context["tree"]:
            return "recheck"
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
    facts = data["facts"]
    check(isinstance(facts["bases"], dict))
    check(facts["pr"] is None or (positive(facts["pr"]) and plan["method"] == "pr" and review))
    for field in ("started", "prepared", "disputed", "recurring", "risk",
                  "verified", "manual", "authorized"):
        check(type(facts[field]) is bool)
    with history(g, root, repo, data, timeout, include_flow=True) as (db, flow):
        check(before == snapshot(db, issue))
        if review is not None:
            result = record(g, db, row, review, rows, False, before)
            counts = {k: result[k] for k in counts}
        revised = False
        if flow == 2:
            active = verify_history(g, db, plan, gate, before, rows)
            if active:
                check(review and active["token"] == review["round"])
                locator = db.execute("SELECT * FROM locators WHERE token=?", (active["token"],)).fetchone()
                check(locator and locator["head"] == context["head"])
                if plan["gates"][-1]["checked"]:
                    check(active["effect"] == "reset" and context["head"] == plan["gates"][-1]["commit"])
                revised = not same_requirements(g, locator["requirements"], body, plan)
        held = rulings.assess(g, db, issue, before, facts, counts, formal)
    last = gate == len(plan["gates"])
    complete = plan["gates"][-1]["checked"]
    if not facts["started"]:
        step = "wait_start"
    elif "fuse" in held:
        step = "fuse"
    elif "dispute" in held:
        step = "dispute"
    elif data["review"] is None:
        check(not any(r["gate"] == gate for r in before))
        if complete:
            step = "integration"
        elif not facts["prepared"]:
            step = "develop"
        else:
            step = "self" if not last and plan["cadence"] == "final" else "handoff"
    elif revised:
        step = "recheck"
    else:
        step = decision(g, root, repo, data, counts, changed, row["effect"])
    if ("delivery" in held and step in ("deliver", "open_pr", "wait_merge", "merged")
            or "review" in held and step in ("handoff", "integration", "supplement", "candidate", "redispatch")):
        step = "blocked"
    result = dict(step=step, deliver=step in ("deliver", "open_pr"), **counts)
    if formal:
        return dict(result, gate=gate)
    differences = [k for k in ("step", "returns", "reworks", "deliver") if guess[k] != result[k]]
    basis = dict(cadence=plan["cadence"], method=plan["method"], completed=complete,
                 manual=facts["manual"], started=facts["started"], prepared=facts["prepared"],
                 authorized=facts["authorized"], verified=facts["verified"])
    if review:
        basis.update(comments=review["history"], changed=changed,
                     independent=review["report"].get("independent", False), current=review["current"],
                     verdicts={k: v["verdict"] for k, v in review["report"]["scopes"].items()},
                     disputed=facts["disputed"], recurring=facts["recurring"], risk=facts["risk"])
    if result["deliver"]:
        check(not g.git(root, "status", "--porcelain") and g.git(root, "rev-parse", "HEAD") == context["head"])
        with history(g, root, repo, data, timeout) as db:
            check(before == snapshot(db, issue))
    return dict(result, state="different" if differences else "same", gate=gate,
                fingerprint=fingerprint, differences=differences, basis=basis)
