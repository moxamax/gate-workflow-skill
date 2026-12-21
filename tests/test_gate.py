"""Exercise the installed skill via its CLI. Never contact GitHub."""
from hashlib import sha256
import json
import os
from contextlib import closing
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import importlib.util
import time
import unittest


FAKE_GH = r"""
import json
import os
from pathlib import Path
import sys
import time

base = Path(__file__).resolve().parent
path = base / "remote"
issues = json.loads(path.read_text())
args = sys.argv[1:]
assert args[:3] == ["api", "--hostname", "github.com"]
endpoint = args[3]
payload = json.load(sys.stdin) if "POST" in args else None
with (base / "calls").open("a") as log:
    print(json.dumps([args, payload]), file=log)
if payload:
    assert endpoint == "repos/example/demo/issues"
    if os.getenv("HOLD"):
        for _ in range(300):
            if (base / "release").exists():
                break
            time.sleep(.02)
        (base / "done").touch()
        sys.exit(1)
    if os.getenv("HANG"):
        import signal
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        time.sleep(6)
    if os.getenv("LOST"):
        sys.exit(1)
    result = dict(payload, number=41+len(issues), state="open")
    issues.append(result)
    path.write_text(json.dumps(issues))
    if os.getenv("LATE"):
        sys.exit(1)
elif endpoint == "repos/example/demo":
    result = {"default_branch": "main"}
elif "/commits/" in endpoint:
    # default_tip, when present, is only what the API says the default branch is.
    pinned = base / "default_tip"
    use = pinned if endpoint.endswith("/commits/main") and pinned.exists() else base / "tip"
    result = {"sha": use.read_text()}
elif "/pulls/" in endpoint:
    result = json.loads((base / "pr").read_text())
elif endpoint.split("/")[-2].isdigit() and "/comments?" in endpoint:
    if os.getenv("SLOW_REVIEW"):
        (base / "reading").touch()
        for _ in range(500):
            if (base / "continue").exists():
                break
            time.sleep(.02)
    page = int(endpoint.rsplit("=", 1)[1])
    rows = json.loads((base / "comments").read_text())
    if not os.getenv("RAW_COMMENTS"):
        # Rows written without an author are collaborator comments, so older tests need no change.
        for row in rows:
            if "author_association" not in row:
                row.update(author_association="OWNER", user={"login": "demo-owner"})
    result = rows[100*(page-1):100*page]
elif "?" in endpoint:
    page = int(endpoint.rsplit("=", 1)[1])
    if os.getenv("FAIL_PAGE") == str(page):
        sys.exit(1)
    result = issues[100*(page-1):100*page]
else:
    result = next(i for i in issues if str(i["number"]) == endpoint.split("/")[-1])
    if os.getenv("EDIT"):
        result["body"] += " "
print(json.dumps(result))
"""


SKILL = Path(__file__).resolve().parents[1] / "skills/gate-workflow"
# The issue branch start of the v2 requirements change. Its whole scripts/ directory is the old version.
V1_SCRIPTS = "842f28e698c114a5885458a635c89a1435c411e1"
DRAFT_BODY = "- [ ] Gate 1：顯示清單（PASS commit：待填）\r\n  - G1-AC1  列出一項\r\n"
# Gate checkboxes grouped together and cases in later sections: the layout gate.py cannot read.
GROUPED = ("## Gates\n\n- [ ] Gate 1：抽題（PASS commit：待填）\n- [ ] Gate 2：整局（PASS commit：待填）\n"
           "- [ ] Gate 3：動畫（PASS commit：待填）\n\n### Gate 1\n- G1-AC1 抽一次\n\n### Gate 2\n"
           "- G2-AC1 重抽\n\n### Gate 3\n- G3-AC1 轉動\n\n## 測試邊界\n- 對應 G1-AC1、G2-AC1\n")
# An early push declaration ends at the next heading, so the Gates heading follows it.
EARLY = "## 驗收前推送\n\n- Gate {gate}：push issue branch 觸發 CI；用遠端執行紀錄驗收。\n\n## Gates\n\n"
# The same declaration with a verification branch.
VERIFY = ("## 驗收前推送\n\n- Gate {gate}：push issue branch 觸發 CI；用遠端執行紀錄驗收。\n"
          "- 驗證 branch `ci-fail-check`：推一個會失敗的 commit，確認不部署。\n\n## Gates\n\n")
TWO_GATES = ("- [ ] Gate 1：部署（PASS commit：待填）\n  - G1-AC1 看 CI\n"
             "- [ ] Gate 2：預覽（PASS commit：待填）\n  - G2-AC1 看預覽\n")
# One Gate with three cases, then sections after the Gates that refer to them five times.
TRAILING = ("## Gates\n\n- [ ] Gate 1：抽題（PASS commit：待填）\n  - G1-AC1 抽一次\n  - G1-AC2 重抽\n"
            "  - G1-AC3 顯示結果\n\n## 測試邊界\n\n- 對應 G1-AC1、G1-AC2\n- G1-AC3 用 CLI 測\n\n"
            "## 人工確認\n\n- [ ] G1-AC2：擁有者用手機完成一局\n- 對照 G1-AC1\n")
# An issue created before the layout rules: the Gate line under a delivery heading, its cases in a later section.
LEGACY = "## 交付\n\n- [ ] Gate 1：上線（PASS commit：待填）\n\n## 驗收\n\n- G1-AC1 看首頁\n- G1-AC2 看結帳\n"
# A middle Gate followed by a second level heading that refers to cases.
MIDDLE = TWO_GATES.replace("- [ ] Gate 2", "\n## 說明\n\n- 提到 G1-AC1 與 G2-AC1\n\n- [ ] Gate 2")
# The default branch before Gates stopped at headings. Its scripts/comparison.py is the old reading.
BEFORE_SECTIONS = "4e823f5da9fd403abff1f6a6b510f4949add5fcb"
# The default branch before comments were split by author. Its scripts/ directory is the old version.
BEFORE_EXTERNAL = "59a6167a72bc04185c1e085966d714fb524eb935"
# One comment per author association, the last one without the field and without a user.
PEOPLE = [("owner-a", "OWNER"), ("visitor-b", "NONE"), ("member-c", "MEMBER"),
          ("helper-d", "CONTRIBUTOR"), ("collab-e", "COLLABORATOR"),
          ("newbie-f", "FIRST_TIME_CONTRIBUTOR"), (None, None)]


class GateTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "repo"
        self.root.mkdir()
        self.cli = shutil.copytree(SKILL, self.base / "skill") / "scripts/gate.py"
        (self.base / "git").symlink_to(shutil.which("git"))
        self.gh = self.base / "gh"
        self.gh.write_text("#!" + sys.executable + "\n" + FAKE_GH)
        self.gh.chmod(0o700)
        self.remote = self.base / "remote"
        self.remote.write_text("[]")
        self.calls = self.base / "calls"
        self.calls.touch()
        self.env = dict(os.environ, PATH=str(self.base),
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q")
        self.git("remote", "add", "origin", "https://github.com/example/demo.git")
        self.draft = dict(summary="挑出待決定項目", preview="2", delivery="直接合併",
                          cadence="最終整合驗收", push="不部署", exceptions="無",
                          permissions="不部署", roles={"A": "Codex"},
                          issues=[dict(title="顯示清單", body=DRAFT_BODY)])

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root,
                                       env=self.env, text=True).strip()

    def run_gate(self, action, payload, *, ok=True, root=None, timeout=10, **env):
        result = subprocess.run(
            [sys.executable, "-B", str(self.cli), "--root", str(root or self.root), "--timeout", str(timeout), action],
            cwd=self.base, input=json.dumps(payload), text=True, capture_output=True,
            env={**self.env, **env}, timeout=15)
        self.assertEqual(result.returncode == 0, ok, result.stderr + result.stdout)
        return json.loads(result.stdout)

    def test_show(self):
        plan = self.run_gate("show", self.draft)
        self.assertEqual(plan["repo"], "example/demo")
        self.assertIn("挑出待決定項目", plan["summary"])
        self.assertIn("只建單", plan["summary"])
        self.assertIn("不部署", plan["summary"])
        self.assertEqual(plan["issues"][0]["body"],
                         DRAFT_BODY.replace("\r\n", "\n") + f"\n計畫 {plan['id']} / v1 / 1")
        self.assertEqual(self.git("status", "--porcelain"), "")

    def approve(self, plan, **fields):
        return self.run_gate("confirm", dict(plan=plan, mode="create", reply="answer-1"), **fields)

    def test_latest(self):
        plan = self.run_gate("show", self.draft)
        for version in (2, 3, 4):
            old = plan
            plan = self.run_gate("revise", dict(plan=plan, draft=self.draft))
            self.assertEqual(plan["version"], version)
        for bad in [old, dict(plan, display=old["display"]), dict(plan, repo="evil/repo"),
                    dict(plan, issues=self.draft["issues"]), dict(plan, summary="x"),
                    dict(plan, permissions="部署")]:
            self.assertEqual(self.approve(bad, ok=False)["stop"], "stale_display")
        self.run_gate("show", dict(self.draft, id=plan["id"]), ok=False)
        self.run_gate("step", dict(plan=plan), ok=False)
        self.run_gate("confirm", dict(plan=plan, mode="start", reply="yes"), ok=False)
        self.run_gate("confirm", dict(plan=plan, mode="create"), ok=False)
        self.assertEqual(self.approve(plan)["mode"], "create")
        self.assertEqual(self.approve(plan), self.run_gate("status", dict(plan=plan)))
        self.run_gate("step", dict(plan=plan, mode="start"), ok=False)
        self.git("remote", "set-url", "origin", "git@github.com:other/demo.git")
        self.run_gate("step", dict(plan=plan), ok=False)
        self.assertNotIn("挑出".encode(), self.database().read_bytes())

    def database(self):
        return self.root / ".git/gate-workflow/operations.sqlite3"

    def requests(self):
        return [json.loads(line) for line in self.calls.read_text().splitlines()]

    def posts(self):
        return [payload for _, payload in self.requests() if payload]

    def ready(self):
        plan = self.run_gate("show", self.draft)
        self.approve(plan)
        return plan

    def test_create(self):
        plan = self.ready()
        self.assertFalse(self.requests())
        self.run_gate("step", dict(plan=plan), EDIT="1", ok=False)
        self.assertEqual(self.requests()[0][0][3],
                         "repos/example/demo/issues?state=all&per_page=100&page=1")
        self.assertEqual(self.requests()[-1][0][3], "repos/example/demo/issues/41")
        result = self.run_gate("step", dict(plan=plan))
        self.assertEqual(result["issue"], 41)
        self.assertEqual(self.approve(plan), result)
        self.assertEqual(self.posts(), [dict(title="顯示清單", body=plan["issues"][0]["body"])])

    def test_privacy_before_batch_and_retry(self):
        terms = self.database().parent / "private-terms.txt"
        draft = self.batch(2)
        data = self.batch_confirm(draft)
        terms.write_text("交付 2\n")
        self.assertEqual(self.run_gate("step", data, ok=False)["stop"], "privacy_blocked")
        self.assertEqual(self.posts(), [])
        terms.write_text("另一個專案\n")
        self.run_gate("step", data, LOST="1", ok=False)
        permit = self.run_gate("step", data, ok=False)
        retry = dict(data, permit=permit, accept=permit["risk"], reply="new")
        terms.write_text("案例 1\n")
        self.assertEqual(self.run_gate("retry", retry, ok=False)["stop"], "privacy_blocked")
        self.assertEqual(len(self.posts()), 1)

    def test_scan(self):
        plan = self.ready()
        item = dict(plan["issues"][0], number=9, state="open")
        prs = [dict(item, pull_request={}, number=n+100) for n in range(100)]
        def populate(*others):
            self.remote.write_text(json.dumps(prs + list(others)))
        populate(item)
        self.run_gate("step", dict(plan=plan), FAIL_PAGE="2", ok=False)
        for invalid in (dict(item, body=item["body"].replace("  ", " ")),
                        dict(item, title="changed"), dict(item, state="closed"),
                        dict(item, body=item["body"].replace("v1", "v2"))):
            populate(invalid)
            self.run_gate("step", dict(plan=plan), ok=False)
        populate(item, dict(item, number=11))
        self.run_gate("step", dict(plan=plan), ok=False)
        populate(dict(item, body=item["body"].replace("\n", "\r\n")))
        self.assertEqual(self.run_gate("step", dict(plan=plan))["issue"], 9)
        self.assertFalse(self.posts())

    def test_pending(self):
        plan = self.ready()
        payload = dict(plan=plan)
        self.run_gate("step", payload, LOST="1", ok=False)
        pending = self.run_gate("step", payload, ok=False)
        self.assertEqual(pending["risk"], "late_remote")
        self.assertEqual(pending["matches"], 0)
        decision = dict(payload, permit=pending, reply="reply-2", accept=pending["risk"])
        self.run_gate("retry", dict(decision, accept="continue"), ok=False)
        self.run_gate("retry", decision, FAIL_PAGE="1", ok=False)
        self.assertEqual(len(self.posts()), 1)
        self.run_gate("retry", decision, LOST="1", ok=False)
        self.run_gate("retry", decision, ok=False)
        another = self.run_gate("step", payload, ok=False)
        self.assertNotEqual(another["attempt"], pending["attempt"])
        self.run_gate("retry", dict(decision, permit=another), ok=False)
        self.assertEqual(len(self.posts()), 2)
        newer = self.run_gate("revise", dict(payload, draft=self.draft))
        self.approve(newer)
        self.run_gate("retry", dict(decision, plan=newer, reply="new"), ok=False)
        self.run_gate("step", dict(plan=newer), ok=False)
        self.assertEqual(len(self.posts()), 2)

    def test_late(self):
        plan = self.ready()
        payload = dict(plan=plan)
        self.run_gate("step", payload, LATE="1", ok=False)
        saved = self.remote.read_text()
        self.remote.write_text("[]")
        pending = self.run_gate("step", payload, ok=False)
        self.remote.write_text(saved)
        result = self.run_gate("retry", dict(payload, permit=pending, reply="reply-2",
                                             accept=pending["risk"]))
        self.assertEqual(result["issue"], 41)
        self.assertEqual(len(self.posts()), 1)

    def test_timeout(self):
        plan = self.ready()
        payload = dict(plan=plan)
        self.run_gate("step", payload, HANG="1", timeout=0.6, ok=False)
        pending = self.run_gate("step", payload, ok=False)
        self.assertEqual(pending["risk"], "late_remote")
        self.assertEqual(len(self.posts()), 1)

    def test_recover(self):
        plan = self.ready()
        self.run_gate("step", dict(plan=plan), LOST="1", ok=False)
        self.database().unlink()
        self.assertEqual(self.approve(plan, ok=False)["stop"], "recover_only")
        data = dict(plan=plan, draft=self.draft)
        recovered = self.run_gate("recover", data)
        self.assertEqual(recovered["id"], plan["id"])
        self.assertEqual(recovered["version"], 2)
        self.assertNotEqual(recovered["display"], plan["display"])
        self.approve(plan, ok=False)
        self.run_gate("step", dict(plan=recovered), ok=False)
        self.approve(recovered)
        pending = self.run_gate("step", dict(plan=recovered), ok=False)
        self.assertEqual(pending["original"], "unknown")
        self.assertEqual(pending["risk"], "unknown_sender_and_late_remote")
        retry = dict(plan=recovered, reply="answer-3", permit=pending, accept="late_remote")
        self.run_gate("retry", retry, ok=False)
        self.assertEqual(len(self.posts()), 1)
        retry["accept"] = pending["risk"]
        self.assertEqual(self.run_gate("retry", retry)["issue"], 41)
        self.run_gate("retry", retry, ok=False)
        self.assertEqual(len(self.posts()), 2)

    def test_versions(self):
        plan = self.ready()
        data = dict(plan=plan, draft=self.draft)
        self.run_gate("revise", data)
        self.assertEqual(self.run_gate("recover", data)["version"], 3)
        item = dict(plan["issues"][0], number=13, state="open")
        item["body"] = item["body"].replace("/ v1 /", "/ v7 /")
        self.remote.write_text(json.dumps([item]))
        recovered = self.run_gate("recover", data)
        self.assertEqual(recovered["version"], 8)
        self.assertEqual(recovered["issues"][0]["body"], item["body"])
        self.assertEqual(self.run_gate("status", dict(plan=recovered))["issue"], 13)
        self.database().unlink()
        from_copy = self.run_gate("recover", dict(data, plan=recovered))
        self.assertEqual(from_copy["version"], 9)
        self.assertFalse(self.posts())

    def test_worktrees(self):
        self.git("-c", "user.name=Tester", "-c", "user.email=test@example.invalid",
                 "commit", "-q", "--allow-empty", "-m", "start")
        other = self.base / "other"
        self.git("worktree", "add", "-q", "--detach", str(other))
        plan = self.run_gate("show", self.draft)
        command = [sys.executable, "-B", str(self.cli), "--root"]
        procs = [subprocess.Popen(command + [str(folder), "confirm"], env=self.env,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
                 for folder in (self.root, other)]
        for proc in procs:
            proc.stdin.write(json.dumps(dict(plan=plan, mode="create", reply="answer-1")))
            proc.stdin.close()
        for proc in procs:
            self.assertIn(proc.wait(timeout=5), [0, 1])
            with proc.stdout:
                answer = json.load(proc.stdout)
            self.assertTrue(answer.get("mode") == "create" or answer.get("stop") == "busy")
        payload = dict(plan=plan)
        self.assertEqual(self.run_gate("status", payload)["mode"], "create")
        with subprocess.Popen(command + [str(self.root), "step"], env=dict(self.env, HOLD="1"),
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as driver:
            driver.stdin.write(json.dumps(payload))
            driver.stdin.close()
            try:
                for _ in range(200):
                    if self.posts():
                        break
                    time.sleep(.02)
                self.assertEqual(len(self.posts()), 1)
                self.assertEqual(self.run_gate("step", payload, root=other, ok=False)["stop"], "busy")
                driver.kill()
                driver.wait(timeout=4)
                self.assertEqual(self.run_gate("step", payload, root=other, ok=False)["stop"], "busy")
            finally:
                (self.base / "release").touch()
        for _ in range(50):
            result = self.run_gate("step", payload, root=other, ok=False)
            if result["stop"] != "busy":
                break
        self.assertTrue((self.base / "done").exists())
        self.assertEqual(result["process"], "unknown")
        self.assertEqual(len(self.posts()), 1)

    def test_preflight(self):
        folder = self.database().parent
        folder.mkdir()
        folder.chmod(0o500)
        try:
            self.run_gate("show", self.draft, ok=False)
        finally:
            folder.chmod(0o700)
        plan = self.ready()
        self.gh.unlink()
        self.run_gate("step", dict(plan=plan), ok=False)
        self.assertNotIn("attempt", self.run_gate("status", dict(plan=plan)))
        self.assertFalse(self.requests())

    def test_reused_draft(self):
        plan = self.ready()
        body = plan["issues"][0]["body"]
        copy = dict(self.draft, issues=[dict(self.draft["issues"][0], body=body)])
        self.run_gate("show", copy, ok=False)
        self.run_gate("show", dict(self.draft, issues=self.draft["issues"] * 2), ok=False)
        self.assertFalse(self.requests())

    def lint(self, body, ok=True):
        return self.run_gate("lint_body", dict(body=body), ok=ok, root=self.base)

    def test_lint_body_matches_snapshot(self):
        self.review_start()
        data = self.comparison(3, 1, each=False)
        result = self.lint(data["body"])
        self.assertEqual(result["state"], "ok")
        self.assertEqual(result["gates"], [{k: g[k] for k in ("number", "checked", "cases")}
                                           for g in data["plan"]["gates"]])
        data["guess"]["step"] = "self"
        self.assertEqual(self.run_gate("review_compare", data)["state"], "same")

    def reasons(self, body):
        return [dict(gate=e["gate"], reason=e["reason"]) for e in self.lint(body, ok=False)["errors"]]

    def test_lint_body_errors(self):
        result = self.lint(GROUPED, ok=False)
        self.assertEqual(result["stop"], "invalid_layout")
        reasons = self.reasons(GROUPED)
        for error in (dict(gate=1, reason="no_cases"), dict(gate=2, reason="no_cases"),
                      dict(gate=3, reason="foreign_case")):
            self.assertIn(error, reasons)
        self.assertEqual(reasons.count(dict(gate=3, reason="foreign_case")), 1)
        self.assertNotIn("抽題", json.dumps(result, ensure_ascii=False))
        gate = "- [{}] Gate {}：標題{}\n"
        sha = "a" * 40
        for body, error in [
                ("沒有勾選行", dict(gate=None, reason="no_gates")),
                (gate.format(" ", 2, "") + "  - G1-AC1 x\n", dict(gate=1, reason="gate_order")),
                (gate.format(" ", 1, "") + "  - G1-AC1 x\n  - G1-AC1 y\n", dict(gate=1, reason="duplicate_case")),
                (gate.format(" ", 1, "") + "  - G1-AC0 x\n", dict(gate=1, reason="foreign_case")),
                (gate.format(" ", 1, "") + "  - G1-AC01 x\n", dict(gate=1, reason="foreign_case")),
                (gate.format(" ", 1, "") + "  - G1-AC1 x\n" + gate.format("x", 2, f"（PASS commit：{sha}）")
                 + "  - G2-AC1 y\n", dict(gate=2, reason="checked_after_open")),
                (gate.format("x", 1, "") + "  - G1-AC1 x\n", dict(gate=1, reason="commit_mismatch")),
                (gate.format(" ", 1, f"（PASS commit：{sha}）") + "  - G1-AC1 x\n",
                 dict(gate=1, reason="commit_mismatch"))]:
            self.assertIn(error, self.reasons(body), body)
        self.assertEqual(self.lint("  ", ok=False), dict(stop="missing_text"))
        self.lint(GROUPED.replace("Gate 3", "Gate 9"), ok=False)

    def test_lint_gate_stops_at_heading(self):
        expected = [dict(number=1, checked=False, cases=["G1-AC1", "G1-AC2", "G1-AC3"])]
        self.assertEqual(self.lint(TRAILING), dict(state="ok", gates=expected))
        for body in [TRAILING.replace("  - G1-AC3", "\n### 細節\n\n  - G1-AC3"),
                     TRAILING.replace("  - G1-AC3", "  ## 縮排不算標題\n  - G1-AC3"),
                     TRAILING.replace("## 測試邊界", "# 測試邊界")]:
            self.assertEqual(self.lint(body)["gates"], expected, body)
        self.assertEqual([g["cases"] for g in self.lint(MIDDLE)["gates"]], [["G1-AC1"], ["G2-AC1"]])

    def routed_body(self, body, cases):
        self.bound_topic()
        data = self.routing(each=False)
        data["body"] = body
        data["plan"]["gates"][0]["cases"] = cases
        data["plan"]["fingerprint"] = sha256(json.dumps(body, ensure_ascii=False).encode()).hexdigest()
        self.update_first(body=body)
        return data

    def test_trailing_sections_route(self):
        data = self.routed_body(TRAILING, ["G1-AC1", "G1-AC2", "G1-AC3"])
        self.assertEqual(self.run_gate("review_next", data), dict(step="handoff", gate=1, returns=0, reworks=0))
        self.assertEqual(self.run_gate("review_compare", data)["state"], "same")

    def test_lint_case_lists(self):
        bad = "前言提到 G1-AC9。\n\n" + TRAILING.replace("G1-AC2：擁有者", "G1-AC4：擁有者") + "- 再看 G1-AC4\n"
        self.assertEqual(self.lint(bad, ok=False), dict(stop="invalid_layout", errors=[
            dict(gate=None, reason="undefined_case", cases=["G1-AC9", "G1-AC4"])]))
        gate = "- [ ] Gate 1：標題（PASS commit：待填）\n"
        mixed = gate + "".join(f"  - {c} x\n" for c in ["G1-AC1", "G1-AC1", "G2-AC1", "G1-AC0", "G2-AC1", "G1-AC1"])
        self.assertEqual(self.lint(mixed, ok=False)["errors"], [
            dict(gate=1, reason="foreign_case", cases=["G2-AC1", "G1-AC0"]),
            dict(gate=1, reason="duplicate_case", cases=["G1-AC1", "G2-AC1"])])
        repeated = gate + "  - G1-AC1 G1-AC2 G1-AC2 G1-AC1\n"
        self.assertEqual(self.lint(repeated, ok=False)["errors"], [
            dict(gate=1, reason="duplicate_case", cases=["G1-AC1", "G1-AC2"])])
        listed = ("foreign_case", "duplicate_case", "undefined_case")
        for body in [GROUPED, LEGACY, "沒有勾選行", gate.replace("（PASS commit：待填）", "") + "  - G1-AC1 x\n"]:
            for error in self.lint(body, ok=False)["errors"]:
                self.assertEqual("cases" in error, error["reason"] in listed, error)
        for body in [bad, mixed, GROUPED]:
            text = json.dumps(self.lint(body, ok=False), ensure_ascii=False)
            for word in ("前言", "擁有者", "標題", "抽題", "測試邊界"):
                self.assertNotIn(word, text)
        shown = self.run_gate("show", dict(self.draft, issues=[dict(title="抽題", body=bad)]), ok=False)
        self.assertEqual((shown["stop"], shown["issue"]), ("invalid_layout", 1))
        self.assertEqual(self.run_gate("show", dict(self.draft, issues=[dict(title="抽題", body=TRAILING)]))["repo"],
                         "example/demo")

    def test_lint_legacy_layout(self):
        self.assertIn(dict(gate=1, reason="no_cases"), self.reasons(LEGACY))

    def test_legacy_layout_routes(self):
        data = self.routed_body(LEGACY, ["G1-AC1", "G1-AC2"])
        self.assertEqual(self.run_gate("review_next", data), dict(step="handoff", gate=1, returns=0, reworks=0))
        self.assertEqual(self.run_gate("review_compare", data)["state"], "same")
        data["plan"]["legacy"] = dict(source="checked old issue", normalized=LEGACY)
        data["body"] = "Old review format, cases G1-AC1 and G1-AC2"
        data["plan"]["fingerprint"] = sha256(json.dumps(data["body"]).encode()).hexdigest()
        self.update_first(body=data["body"])
        data["context"] = dict(issue=41, gate=1, worktree=str(self.root), handoff=1,
                               bases=dict(integration=self.base_sha), **self.run_gate("candidate", {}))
        self.assertEqual(self.run_gate("register_snapshot", data), dict(state="registered"))

    def old_comparison(self):
        path = self.cli.with_name("comparison_before_sections.py")
        path.write_bytes(subprocess.check_output([
            "git", "-C", str(SKILL), "show", f"{BEFORE_SECTIONS}:skills/gate-workflow/scripts/comparison.py"]))
        spec = importlib.util.spec_from_file_location("comparison_before_sections", path)
        module = importlib.util.module_from_spec(spec)
        sys.path.insert(0, str(self.cli.parent))
        try:
            spec.loader.exec_module(module)
        finally:
            sys.path.remove(str(self.cli.parent))
        return module

    def test_layout_keeps_old_reading(self):
        comparison, _ = self.scripts()
        old = self.old_comparison()
        bodies = [TRAILING, LEGACY, GROUPED, DRAFT_BODY, TWO_GATES, EARLY.format(gate=2) + TWO_GATES, MIDDLE,
                  TRAILING.replace("  - G1-AC3", "\n### 細節\n\n  - G1-AC3"), "沒有勾選行",
                  TRAILING.replace("G1-AC2：擁有者", "G1-AC4：擁有者"), TRAILING.split("## 測試邊界")[0] + "## 測試邊界\n\n- 用 CLI 測\n"]
        kept = passed = 0
        for body in bodies:
            before, after = old.layout(body), comparison.layout(body)
            if not before[1]:
                kept += 1
                self.assertEqual(after, before, body)
            if not comparison.lint(body):
                passed += 1
                self.assertEqual([g["cases"] for g in after[0]], [g["cases"] for g in self.lint(body)["gates"]], body)
        self.assertEqual((kept, passed), (5, 7))
        self.assertTrue(old.layout(TRAILING)[1])
        self.assertEqual([g["cases"] for g in comparison.layout(TRAILING)[0]], [["G1-AC1", "G1-AC2", "G1-AC3"]])

    def test_show_rejects_layout(self):
        bad = dict(self.draft, issues=[dict(title="抽題", body=GROUPED)])
        self.assertEqual(self.run_gate("show", bad, ok=False)["issue"], 1)
        plan = self.run_gate("show", self.draft)
        failed = self.run_gate("revise", dict(plan=plan, draft=bad), ok=False)
        self.assertEqual(failed["stop"], "invalid_layout")
        self.assertIn(dict(gate=1, reason="no_cases"), failed["errors"])
        self.approve(plan)
        draft = self.batch(2)
        draft["issues"][1]["body"] = GROUPED
        self.assertEqual(self.run_gate("show", draft, ok=False)["issue"], 2)
        self.assertFalse(self.requests())

    def test_recover_checks_only_new_issues(self):
        draft = self.batch(2)
        data = self.batch_confirm(draft, "create")
        self.run_gate("step", data)
        bad = self.batch(2)
        bad["issues"][1]["body"] = GROUPED
        self.assertEqual(self.run_gate("revise", dict(data, draft=bad), ok=False)["issue"], 2)
        self.database().unlink()
        self.assertEqual(self.run_gate("recover", dict(data, draft=bad), ok=False)["issue"], 2)
        fresh = dict(repo="example/demo", id="00000000-0000-4000-8000-000000000001", version=1)
        self.assertEqual(self.run_gate("recover", dict(plan=fresh, draft=bad), ok=False)["issue"], 2)
        old = dict(self.draft, issues=[dict(title="舊版面", body=GROUPED)])
        identity = "00000000-0000-4000-8000-000000000002"
        created = dict(title="舊版面", body=GROUPED + f"\n計畫 {identity} / v1 / 1", number=13, state="open")
        self.remote.write_text(json.dumps([created]))
        recovered = self.run_gate("recover", dict(plan=dict(fresh, id=identity), draft=old))
        self.assertEqual(recovered["issues"][0]["body"], created["body"])
        self.assertEqual(len(self.posts()), 1)

    def scripts(self):
        sys.path.insert(0, str(self.cli.parent))
        try:
            import comparison
            import gate
        finally:
            sys.path.remove(str(self.cli.parent))
        return comparison, gate

    def requirements(self, body):
        comparison, gate = self.scripts()
        return comparison.requirements(gate, body, dict(method="merge", cadence="each"))

    def test_requirements_ignore_progress(self):
        sha = "0123456789abcdef" * 2 + "01234567"
        body = "前言\n\n## Gates\n\n- [{}] Gate 1：清單{}\n  - G1-AC1 列出一項\n"
        for kind in ("PASS", "自驗"):
            todos = [f"（{kind} commit：待填）", f"（{kind} commit 待填）", f"（{kind} commit：　）",
                     f"（{kind} commit：）", f"（{kind}：待填）"]
            dones = [f"（{kind} commit：{sha}）", f"（{kind} commit：`{sha}`）", f"（{kind}：{sha}）"]
            expected = self.requirements(body.format(" ", todos[0]))
            self.assertTrue(expected.startswith("v2:"))
            for label in todos[1:]:
                self.assertEqual(self.requirements(body.format(" ", label)), expected, label)
            for label in dones:
                self.assertEqual(self.requirements(body.format("x", label)), expected, label)
            self.assertEqual(self.requirements(body.format(" ", f"({kind} commit: 待填)")),
                             self.requirements(body.format("x", f"({kind} commit: `{sha}`)")))

    def test_requirements_keep_text(self):
        line = "- [ ] Gate {}：{}（PASS commit：待填）\n"
        body = (line.format(1, "勾選與填入 PASS commit 不算內文變動") + "  說明 PASS commit：待填\n"
                "  - G1-AC1 列出一項\n" + line.format(2, "自驗 commit 流程") + "  - G2-AC1 篩選\n"
                "\n- [ ] 人工確認 G1-AC1\n")
        expected = self.requirements(body)
        sha = "a" * 40
        for old, new in [("列出一項", "列出二項"), ("- [ ] 人工確認", "- [x] 人工確認"),
                         ("說明 PASS commit：待填", f"說明 PASS commit：{sha}"),
                         ("說明 PASS commit：待填", "說明"),
                         ("PASS commit 不算", "PASS 不算"), ("自驗 commit 流程", "流程"),
                         ("Gate 2：", "Gate 2：新")]:
            self.assertNotEqual(self.requirements(body.replace(old, new, 1)), expected, new)

    def locators(self):
        import sqlite3
        with sqlite3.connect(self.main / ".git/gate-workflow/reviews.sqlite3") as db:
            return [row[0] for row in db.execute("SELECT requirements FROM locators")]

    def test_pass_commit_is_progress(self):
        data = self.final_review(todo="（PASS commit：　）", mark="（{kind} commit：`{version}`）")
        self.assertIn("（PASS commit：`", data["body"])
        self.assertTrue(all(item.startswith("v2:") for item in self.locators()))
        data["origin"] = self.base_sha
        self.assertEqual(self.run_gate("review_next", data)["step"], "deliver")
        data["body"] = data["body"].replace("G1-AC1 核對", "G1-AC1 核對兩次")
        data["plan"]["fingerprint"] = sha256(json.dumps(data["body"], ensure_ascii=False).encode()).hexdigest()
        self.update_first(body=data["body"])
        self.assertEqual(self.run_gate("review_next", dict(data, request="changed"))["step"], "recheck")

    def v1_cli(self):
        target = self.base / "v1"
        target.mkdir()
        archive = subprocess.check_output(["git", "-C", str(SKILL.parents[1]), "archive",
                                           V1_SCRIPTS + ":skills/gate-workflow"])
        subprocess.run(["tar", "-x", "-C", str(target)], input=archive, check=True)
        return target / "scripts/gate.py"

    def test_v1_locator_upgrade(self):
        current, self.cli = self.cli, self.v1_cli()
        self.final_review()
        old = self.cli
        stored = self.locators()
        self.assertTrue(stored and not any(item.startswith("v2:") for item in stored))
        for done, step in ((0, "mark_pass"), (1, "deliver")):
            data = dict(self.comparison(done=done, report=self.report), origin=self.base_sha)
            data.pop("guess")
            steps = []
            for cli in (old, current):
                self.cli = cli
                steps.append(self.run_gate("review_next", dict(data, request=f"{done}-{cli.parent}")))
            self.assertEqual(steps[0], steps[1])
            self.assertEqual(steps[1]["step"], step)

    def test_lint_placeholder(self):
        bare = "- [ ] Gate 1：清單\n  - G1-AC1 列出一項\n"
        self.assertEqual(self.lint(bare, ok=False)["errors"], [dict(gate=1, reason="placeholder")])
        for label in ("（PASS commit：待填）", "（PASS commit 待填）", "(PASS commit:待填)"):
            self.lint(bare.replace("清單", "清單" + label))
        done = f"- [x] Gate 1：清單（PASS commit：{'a' * 40}）\n  - G1-AC1 列出一項\n"
        self.lint(done + bare.replace("1", "2"), ok=False)
        bad = dict(self.draft, issues=[dict(title="清單", body=bare)])
        self.assertEqual(self.run_gate("show", bad, ok=False)["errors"], [dict(gate=1, reason="placeholder")])
        plan = self.run_gate("show", self.draft)
        self.assertEqual(self.run_gate("revise", dict(plan=plan, draft=bad), ok=False)["stop"], "invalid_layout")

    def test_lint_early_push(self):
        body = EARLY.format(gate=1) + TWO_GATES
        result = self.lint(body)
        self.assertEqual(result["early_push"], [1])
        self.assertEqual(result["gates"], [dict(number=1, checked=False, cases=["G1-AC1"]),
                                           dict(number=2, checked=False, cases=["G2-AC1"])])
        self.assertEqual(set(self.lint(TWO_GATES)), {"state", "gates"})
        self.assertEqual(self.lint(body.replace("\n", "\r\n"))["early_push"], [1])
        both = "## 驗收前推送\n\n- Gate 2：預覽\n- Gate 1: CI\n\n## Gates\n\n" + TWO_GATES
        self.assertEqual(self.lint(both)["early_push"], [1, 2])
        example = "  ## 驗收前推送\n\n  - Gate 9：只是範例\n\n" + TWO_GATES
        self.assertEqual(set(self.lint(example)), {"state", "gates"})

    def test_lint_early_push_errors(self):
        head = "## 驗收前推送\n\n"
        fmt, pos = dict(gate=None, reason="early_push_format"), dict(gate=None, reason="early_push_position")
        cases = [
            (head + "Gate 1：沒有清單符號\n\n## Gates\n" + TWO_GATES, [fmt]),
            (head + "- Gate 1 沒有冒號\n\n## Gates\n" + TWO_GATES, [fmt]),
            (head + "## Gates\n" + TWO_GATES, [fmt]),
            (head + TWO_GATES, [fmt]),
            (head + "- Gate 0：零號\n\n## Gates\n" + TWO_GATES, [fmt]),
            (head + "- Gate 01：前導零\n\n## Gates\n" + TWO_GATES, [fmt]),
            (head + "- Gate 1：好的\n其他說明\n- Gate 1：重複\n\n## Gates\n" + TWO_GATES,
             [fmt, dict(gate=1, reason="early_push_gate")]),
            (head + "- Gate 3：不存在\n\n## Gates\n" + TWO_GATES, [dict(gate=3, reason="early_push_gate")]),
            (head + "- Gate 1：一次\n- Gate 1：兩次\n\n## Gates\n" + TWO_GATES,
             [dict(gate=1, reason="early_push_gate")]),
            (head + "- Gate 1：一\n\n" + head + "- Gate 2：二\n\n## Gates\n" + TWO_GATES, [pos]),
            ("## Gates\n\n" + TWO_GATES + "\n" + head + "- Gate 1：放在後面\n", [pos]),
        ]
        for body, errors in cases:
            with self.subTest(body=body):
                result = self.lint(body, ok=False)
                self.assertEqual(result, dict(stop="invalid_layout", errors=errors))
        bad = dict(self.draft, issues=[dict(title="部署", body=cases[7][0])])
        result = self.run_gate("show", bad, ok=False)
        self.assertEqual(result["errors"], [dict(gate=3, reason="early_push_gate")])
        self.assertNotIn("不存在", json.dumps(result, ensure_ascii=False))
        self.assertFalse(self.requests())

    def early_record(self):
        with closing(sqlite3.connect(getattr(self, "main", self.root) / ".git/gate-workflow/operations.sqlite3")) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='early_pushes'").fetchone():
                return None
            return [json.loads(row[0]) for row in db.execute("SELECT gates FROM early_pushes WHERE issue=41")]

    def pushes(self):
        path = self.base / "pushes"
        return path.read_text().splitlines() if path.exists() else []

    def push_topic(self, ok=True, root=None, branch="reviewed"):
        root = root or self.root
        head = self.git("-C", str(root), "rev-parse", "HEAD")
        before = self.pushes()
        result = self.publish("push", dict(head=head, branch=branch), ok=ok, root=root)
        self.assertEqual(self.pushes(), before + ([f"{head}:refs/heads/{branch}"] if ok else []))
        return result

    def early_topic(self, gate=1):
        self.bound_topic(EARLY.format(gate=gate) + TWO_GATES)
        self.fake_push(ok=True)

    def test_early_push_before_pass(self):
        self.early_topic()
        self.assertEqual(self.early_record(), [[1]])
        self.push_topic()
        self.save_files(self.root, {"file": "second"})
        self.push_topic()
        self.assertFalse(any(line.startswith("+") for line in self.pushes()))
        self.update_first(body=EARLY.format(gate=2) + TWO_GATES)
        again = dict(targets=self.targets, issue=41, reply="go", source="checked", worker="41")
        self.assertEqual(self.run_gate("direct", again, root=self.main)["state"], "claimed")
        self.run_gate("bind_work", dict(ticket=self.ticket, role="A"))
        self.assertEqual(self.early_record(), [[1]])
        end = dict(ticket=self.ticket, worker="41", state="ended_unavailable", source="exit",
                   check=self.exit_check())
        self.run_gate("receipt", end, root=self.main)
        resume = dict(ticket=self.ticket, targets=self.targets, source="again", worker="new")
        self.assertTrue(self.run_gate("resume", resume, root=self.main)["begin"])
        self.assertEqual(self.early_record(), [[1]])
        self.update_first(body=EARLY.format(gate=1) + TWO_GATES)
        terms = self.main / ".git/gate-workflow/private-terms.txt"
        terms.write_text("BlueExample\n")
        self.save_files(self.root, {"file": "BlueExample"})
        self.assertEqual(self.push_topic(ok=False)["category"], "private_term")

    def test_early_push_empty_legacy_body(self):
        self.bound_topic("")
        self.assertEqual(self.early_record(), [[]])

    def test_early_push_later_gate(self):
        self.early_topic(gate=2)
        self.assertEqual(self.early_record(), [[2]])
        self.assertEqual(self.push_topic(ok=False)["category"], "delivery_guard:undeclared_push")
        first = EARLY.format(gate=2) + TWO_GATES.replace(
            "[ ] Gate 1：部署（PASS commit：待填）", f"[x] Gate 1：部署（PASS commit：{'a' * 40}）")
        self.update_first(body=first)
        self.push_topic()
        both = first.replace("[ ] Gate 2：預覽（PASS commit：待填）", f"[x] Gate 2：預覽（PASS commit：`{'b' * 40}`）")
        self.update_first(body=both)
        self.push_topic()

    def test_early_push_after_merge_seal(self):
        early = EARLY.format(gate=1)
        data = self.final_review(start=early + "- [ ] Gate 1：部署（PASS commit：待填）\n  - G1-AC1 看 CI\n",
                                 early=early)
        self.fake_push(ok=True)
        self.run_gate("seal_pass", data)
        self.assertEqual(self.early_record(), [[1]])
        self.push_topic()
        body = json.loads(self.remote.read_text())[0]["body"]
        self.update_first(body=body.replace("Gate 1：push", "Gate 2：push"))
        self.assertEqual(self.push_topic(ok=False)["category"], "delivery_guard:changed_pass")

    def test_early_push_blocked(self):
        self.bound_topic()
        self.fake_push(ok=True)
        self.assertEqual(self.early_record(), [[]])
        self.assertEqual(self.push_topic(ok=False)["category"], "delivery_guard:missing_pass")

    def test_early_push_wrong_target(self):
        self.early_topic()
        for body in (TWO_GATES, EARLY.format(gate=2) + TWO_GATES, None):
            self.update_first(body=body)
            self.assertEqual(self.push_topic(ok=False)["category"], "delivery_guard:undeclared_push")
        self.update_first(body=EARLY.format(gate=1) + TWO_GATES)
        self.git("switch", "-qc", "renamed")
        self.assertEqual(self.push_topic(ok=False, branch="renamed")["category"], "delivery_guard:wrong_branch")
        self.git("switch", "-q", "--detach")
        other = self.base / "other"
        self.git("worktree", "add", "-q", str(other), "reviewed")
        self.assertEqual(self.push_topic(ok=False, root=other)["category"], "delivery_guard:wrong_head")
        self.assertEqual(self.push_topic(ok=False, root=self.main, branch="main")["category"],
                         "delivery_guard:missing_delivery")

    def test_early_push_upgrade(self):
        current, self.cli = self.cli, self.v1_cli()
        self.bound_topic(EARLY.format(gate=1) + TWO_GATES)
        self.cli = current
        self.fake_push(ok=True)
        self.assertIsNone(self.early_record())
        self.assertEqual(self.push_topic(ok=False)["category"], "delivery_guard:missing_pass")
        self.assertIsNone(self.early_record())

    def test_early_push_conflict_category(self):
        data = self.final_review("pr")
        self.run_gate("seal_pass", data)
        self.fake_push(ok=True)
        (self.base / "branch_tip").write_text(self.base_sha)
        (self.base / "tip").write_text(self.save_files(self.main, {"file": "conflict"}))
        result = self.push_topic(ok=False)
        self.assertEqual(result, dict(stop="privacy_blocked", category="delivery_guard:merge_conflict"))

    def test_early_push_read_failure(self):
        self.early_topic()
        self.remote.write_text("[]")
        self.assertEqual(self.push_topic(ok=False)["category"], "check_or_operation_failed")

    def test_early_push_recorded_on_dispatch(self):
        draft = dict(self.start_draft(), issues=[dict(title="部署", body=EARLY.format(gate=1) + TWO_GATES)])
        plan = self.run_gate("show", draft)
        self.run_gate("confirm", dict(plan=plan, mode="start", reply="answer-1"))
        self.run_gate("step", dict(plan=plan))
        targets = dict(roles=plan["roles"], families=plan["families"])
        ticket = self.run_gate("dispatch", dict(plan=plan, issue=41, targets=targets, source="env-1"))["ticket"]
        self.assertEqual(self.early_record(), [[1]])
        self.run_gate("claim", dict(ticket=ticket, worker="w", source="runtime", targets=targets))
        self.assertEqual(self.early_record(), [[1]])

    def test_lint_verify_branches(self):
        two = VERIFY.replace("- 驗證", "- 驗證 branch `release/z-check`：第二個\n- 驗證")
        self.assertEqual(self.lint(VERIFY.format(gate=1) + TWO_GATES)["verify_branches"], ["ci-fail-check"])
        result = self.lint(two.format(gate=1) + TWO_GATES)
        self.assertEqual(result["verify_branches"], ["ci-fail-check", "release/z-check"])
        self.assertEqual(result["early_push"], [1])
        self.assertNotIn("verify_branches", self.lint(EARLY.format(gate=1) + TWO_GATES))
        self.assertEqual(self.lint(VERIFY.format(gate=1).replace("：推", ": 推") + TWO_GATES)["verify_branches"],
                         ["ci-fail-check"])
        branch = dict(gate=None, reason="early_push_branch")
        for name in ("ci..x", "ci//x", "/ci", ".ci", "ci.lock", "ci/", "a/.b", "a./b", "ci x", "ci~1"):
            with self.subTest(name=name):
                body = VERIFY.replace("ci-fail-check", name).format(gate=1) + TWO_GATES
                self.assertEqual(self.lint(body, ok=False), dict(stop="invalid_layout", errors=[branch]))
        twice = VERIFY.replace("- 驗證", "- 驗證 branch `ci-fail-check`：又一次\n- 驗證")
        self.assertEqual(self.lint(twice.format(gate=1) + TWO_GATES, ok=False)["errors"], [branch])
        alone = "## 驗收前推送\n\n- 驗證 branch `ci-fail-check`：沒有 Gate\n\n## Gates\n\n" + TWO_GATES
        self.assertEqual(self.lint(alone, ok=False)["errors"], [dict(gate=None, reason="early_push_format")])
        for line in ("- 驗證 branch ci-fail-check：沒有反引號", "- 驗證 branch `ci-fail-check`：", "- 驗證 `ci`：少字"):
            with self.subTest(line=line):
                body = VERIFY.replace("- 驗證 branch `ci-fail-check`：推一個會失敗的 commit，確認不部署。", line)
                self.assertEqual(self.lint(body.format(gate=1) + TWO_GATES, ok=False)["errors"],
                                 [dict(gate=None, reason="early_push_format")])

    def early_rows(self):
        with closing(sqlite3.connect(self.main / ".git/gate-workflow/operations.sqlite3")) as db:
            db.row_factory = sqlite3.Row
            return {row["issue"]: dict(row) for row in db.execute("SELECT * FROM early_pushes")}

    def test_verify_branches_recorded(self):
        two = VERIFY.replace("- 驗證", "- 驗證 branch `release/z-check`：第二個\n- 驗證").format(gate=1)
        self.bound_topic(two.replace("ci-fail-check", "zz-check") + TWO_GATES)
        row = self.early_rows()[41]
        self.assertEqual((json.loads(row["gates"]), json.loads(row["branches"])), ([1], ["release/z-check", "zz-check"]))

    def test_verify_branches_invalid_record(self):
        self.bound_topic(VERIFY.replace("ci-fail-check", "ci..x").format(gate=1) + TWO_GATES)
        row = self.early_rows()[41]
        self.assertEqual((json.loads(row["gates"]), json.loads(row["branches"])), ([], []))

    def alias(self, name, start, contents=None):
        folder = self.base / name
        self.git("worktree", "add", "-qb", name, str(folder), start)
        if contents:
            self.save_files(folder, contents)
        return folder

    def end_job(self):
        end = dict(ticket=self.ticket, worker="41", state="ended_unavailable", source="exit",
                   check=self.exit_check())
        self.assertEqual(self.run_gate("receipt", end, root=self.main)["state"], "ended")

    def default_reads(self):
        return [call for call in self.calls.read_text().splitlines() if "commits/main" in call]

    def test_alias_push_blocked(self):
        self.bound_topic()
        self.fake_push(ok=True)
        copy = self.alias("copy-7", self.git("rev-parse", "HEAD"))
        self.assertEqual(self.push_topic(ok=False, root=copy, branch="copy-7")["category"],
                         "delivery_guard:unbound_issue_commits")
        self.git("-C", str(copy), "reset", "-q", "--hard", self.base_sha)
        self.save_files(copy, {"other": "unrelated"})
        self.push_topic(root=copy, branch="copy-7")
        self.assertEqual(self.push_topic(ok=False, root=self.main, branch="main")["category"],
                         "delivery_guard:missing_delivery")
        self.git("-C", str(copy), "reset", "-q", "--hard", self.git("rev-parse", "HEAD"))
        self.end_job()
        self.assertEqual(self.push_topic(ok=False, root=copy, branch="copy-7")["category"],
                         "delivery_guard:unbound_issue_commits")

    def test_alias_push_stale_default(self):
        self.bound_topic()
        self.fake_push(ok=True)
        (self.base / "default_tip").write_text("0123456789abcdef0123456789abcdef01234567")
        copy = self.alias("copy-7", self.base_sha, {"other": "unrelated"})
        self.assertEqual(self.push_topic(ok=False, root=copy, branch="copy-7")["category"],
                         "delivery_guard:stale_default_branch")

    def test_push_without_active_issue(self):
        self.start_main()
        self.run_gate("preflight", dict(issues=[41]), ok=False)
        self.main = self.root
        self.assertTrue((self.main / ".git/gate-workflow/operations.sqlite3").exists())
        self.fake_push(ok=True)
        copy = self.alias("copy-7", self.base_sha, {"other": "unrelated"})
        self.push_topic(root=copy, branch="copy-7")
        self.assertEqual(self.default_reads(), [])

    def test_push_issue_branch_gone(self):
        self.bound_topic()
        self.fake_push(ok=True)
        head, gone, self.root = self.git("rev-parse", "HEAD"), self.root, self.main
        self.git("worktree", "remove", "--force", str(gone))
        self.git("branch", "-D", "reviewed")
        copy = self.alias("copy-7", head)
        before = self.default_reads()
        self.push_topic(root=copy, branch="copy-7")
        self.assertEqual(self.default_reads(), before)

    def verify_topic(self, gate=1, body=None):
        self.bound_topic(body or VERIFY.format(gate=gate) + TWO_GATES)
        self.fake_push(ok=True)
        return self.git("rev-parse", "HEAD")

    def test_verify_branch_push(self):
        head = self.verify_topic()
        check = self.alias("ci-fail-check", head, {"fail": "red"})
        self.push_topic(root=check, branch="ci-fail-check")
        other = self.alias("ci-other", head, {"fail": "red"})
        self.assertEqual(self.push_topic(ok=False, root=other, branch="ci-other")["category"],
                         "delivery_guard:unbound_issue_commits")
        self.update_first(body=EARLY.format(gate=1) + TWO_GATES)
        self.assertEqual(self.push_topic(ok=False, root=check, branch="ci-fail-check")["category"],
                         "delivery_guard:unbound_issue_commits")
        self.update_first(body=VERIFY.format(gate=1) + TWO_GATES)
        self.end_job()
        self.assertEqual(self.push_topic(ok=False, root=check, branch="ci-fail-check")["category"],
                         "delivery_guard:unbound_issue_commits")

    def test_verify_branch_later_gate(self):
        head = self.verify_topic(gate=2)
        check = self.alias("ci-fail-check", head, {"fail": "red"})
        self.assertEqual(self.push_topic(ok=False, root=check, branch="ci-fail-check")["category"],
                         "delivery_guard:unbound_issue_commits")

    def test_verify_branch_mixed(self):
        head = self.verify_topic()
        issues = json.loads(self.remote.read_text())
        self.remote.write_text(json.dumps(issues + [dict(number=42, title="other", body="", state="open")]))
        start = dict(targets=self.targets, issue=42, reply="go-42", source="checked", worker="42")
        ticket = self.run_gate("direct", start, root=self.main)["ticket"]
        second = self.alias("second", self.base_sha, {"second": "work"})
        self.run_gate("bind_work", dict(ticket=ticket, role="A"), root=second)
        check = self.alias("ci-fail-check", head)
        self.git("-C", str(check), "-c", "user.name=Demo", "-c", "user.email=demo@users.noreply.github.com",
                 "merge", "-q", "--no-edit", "second")
        self.assertEqual(self.push_topic(ok=False, root=check, branch="ci-fail-check")["category"],
                         "delivery_guard:unbound_issue_commits")

    def test_verify_branch_added_later(self):
        self.verify_topic(body=EARLY.format(gate=1) + TWO_GATES)
        self.update_first(body=VERIFY.format(gate=1) + TWO_GATES)
        self.assertEqual(self.push_topic(ok=False)["category"], "delivery_guard:undeclared_push")
        self.update_first(body=EARLY.format(gate=1) + TWO_GATES)
        self.push_topic()

    def test_verify_branch_in_issue_worktree(self):
        self.verify_topic()
        self.git("switch", "-qc", "ci-fail-check")
        self.assertEqual(self.push_topic(ok=False, branch="ci-fail-check")["category"],
                         "delivery_guard:wrong_branch")

    def test_early_push_old_table(self):
        self.early_topic()
        with closing(sqlite3.connect(self.main / ".git/gate-workflow/operations.sqlite3")) as db, db:
            db.execute("DROP TABLE early_pushes")
            db.execute("CREATE TABLE early_pushes (repo TEXT, issue INTEGER, gates TEXT, PRIMARY KEY(repo, issue))")
            db.execute("INSERT INTO early_pushes VALUES ('example/demo', 41, '[1]')")
        self.push_topic()
        copy = self.alias("copy-7", self.git("rev-parse", "HEAD"))
        self.assertEqual(self.push_topic(ok=False, root=copy, branch="copy-7")["category"],
                         "delivery_guard:unbound_issue_commits")
        self.assertEqual(set(self.early_rows()[41]), {"repo", "issue", "gates"})
        issues = json.loads(self.remote.read_text())
        self.remote.write_text(json.dumps(issues + [dict(number=42, title="other", body="", state="open")]))
        start = dict(targets=self.targets, issue=42, reply="go-42", source="checked", worker="42")
        self.run_gate("direct", start, root=self.main)
        rows = self.early_rows()
        self.assertEqual(rows[41], dict(repo="example/demo", issue=41, gates="[1]", branches=None))
        self.assertEqual(rows[42]["branches"], "[]")
        self.save_files(self.root, {"file": "second"})
        self.push_topic()

    def test_placeholder_keeps_snapshot(self):
        self.review_start()
        data = self.comparison(3, 1, each=False, todo="沒有佔位")
        data["guess"]["step"] = "self"
        self.assertEqual(self.run_gate("review_compare", data)["state"], "same")

    def test_lost_receipt(self):
        plan = self.ready()
        self.run_gate("step", dict(plan=plan), EDIT="1", ok=False)
        self.remote.write_text("[]")
        result = self.run_gate("step", dict(plan=plan), ok=False)
        self.assertEqual(result["stop"], "receipt_mismatch")
        self.run_gate("recover", dict(plan=plan, draft=self.draft), ok=False)
        self.assertEqual(len(self.posts()), 1)

    def start_draft(self):
        return dict(self.draft, roles={"A": " Codex  CLI ", "B": "CLAUDE Code"},
                    families={"A": "GPT", "B": "Claude"}, cadence="逐 Gate", push="不部署",
                    exceptions="無")

    def test_agents(self):
        draft = self.start_draft()
        for a, b in [(" ", "Claude"), ("Codex", "codex"), ("Claude Code", "claude"),
                     ("agy", "Antigravity"), ("codex", "Claude 4"), ("x", "Claude"),
                     ("Gemini CLI", "Gemini")]:
            self.run_gate("show", dict(draft, roles={"A": a, "B": b}), ok=False)
        agy = dict(draft, roles={"A": "Codex", "B": "agy"})
        self.assertEqual(self.run_gate("show", agy)["roles"]["B"], "antigravity")
        for family in ("", "unknown", "gpt", "GPT-5", "unlisted"):
            self.run_gate("show", dict(agy, families={"A": "gpt", "B": family}), ok=False)
        self.run_gate("show", dict(agy, families={"A": "gpt"}), ok=False)
        self.run_gate("show", dict(draft, roles={"A": "Codex"}), ok=False)
        plan = self.run_gate("show", draft)
        self.assertEqual(plan["roles"], {"A": "codex", "B": "claude"})
        self.assertEqual(plan["families"], {"A": "gpt", "B": "claude"})
        self.assertEqual(plan["modes"], ["create", "start"])
        for term in ("確認這版並派工", "逐 Gate", "不部署", "直接合併", "例外", "claude"):
            self.assertIn(term, plan["summary"])
        self.approve(plan)
        self.run_gate("confirm", dict(plan=plan, mode="start", reply="other"), ok=False)
        self.run_gate("dispatch", dict(plan=plan, issue=41), ok=False)
        self.assertFalse(self.requests())

    def prepared(self, mode="start"):
        plan = self.run_gate("show", self.start_draft())
        self.run_gate("confirm", dict(plan=plan, mode=mode, reply="answer-1"))
        self.run_gate("step", dict(plan=plan))
        self.targets = dict(roles=plan["roles"], families=plan["families"])
        return dict(plan=plan, issue=41, targets=self.targets, source="env-1")

    def change(self, **values):
        original = json.loads(self.remote.read_text())[0]
        self.remote.write_text(json.dumps([dict(original, **values)]))
        return original

    def test_dispatch(self):
        data = self.prepared()
        old = self.change(title="different")
        self.run_gate("dispatch", data, ok=False)
        self.change(**dict(old, labels=["help"], updatedAt="now"))
        assigned = self.run_gate("dispatch", data)
        self.assertTrue(assigned["send"])
        self.assertFalse(self.run_gate("dispatch", data)["send"])
        self.assertEqual(len(self.posts()), 1)
        ticket = assigned["ticket"]
        claim = dict(ticket=ticket, targets=self.targets, worker="worker-1", source="env-2")
        for fields in (dict(title="x"), dict(body=old["body"] + " "), dict(state="closed")):
            self.change(**dict(old, **fields))
            self.run_gate("claim", claim, ok=False)
        self.change(**old)
        self.run_gate("claim", dict(claim, ticket=dict(ticket, issue=42)), ok=False)
        self.assertTrue(self.run_gate("claim", claim)["begin"])
        self.assertFalse(self.run_gate("claim", claim)["begin"])
        self.run_gate("claim", dict(claim, worker="another"), ok=False)
        self.change(body=old["body"].replace("G1", "PASS G1"))
        self.assertEqual(self.run_gate("lookup", dict(issue=41))["state"], "claimed")
        self.assertFalse(self.run_gate("dispatch", data)["send"])
        self.assertEqual(self.run_gate("step", dict(plan=data["plan"]))["issue"], 41)

    def test_receipts(self):
        self.start_main()
        data = self.prepared()
        ticket = self.run_gate("dispatch", data)["ticket"]
        proof = dict(ticket=ticket, worker="worker-1", source="orca-receipt-1")
        self.run_gate("receipt", dict(proof, state="unsent"), ok=False)
        self.run_gate("receipt", dict(proof, state="ended_unavailable"), ok=False)
        self.run_gate("claim", dict(proof, targets=self.targets))
        ready = dict(proof, state="ready")
        self.run_gate("receipt", dict(ready, worker="different"), ok=False)
        self.assertEqual(self.run_gate("receipt", ready)["state"], "claimed")
        self.run_gate("receipt", dict(ready, source=""), ok=False)
        self.assertEqual(self.run_gate("receipt", dict(proof, source="status-2",
                                                      check=self.exit_check(),
                                                      state="ended_unavailable"))["state"], "ended")
        self.run_gate("receipt", ready, ok=False)
        self.assertFalse(self.run_gate("dispatch", data)["send"])
        self.assertNotIn(b"worker-1", self.database().read_bytes())

    def test_direct(self):
        data = self.prepared("create")
        self.run_gate("dispatch", data, ok=False)
        manual = dict(issue=41, targets=self.targets, source="checked", reply="answer-1")
        self.run_gate("direct", dict(manual, worker="local"), ok=False)
        manual.update(reply="start-41")
        self.run_gate("direct", dict(manual, worker="local", targets=dict(
            self.targets, roles={"A": "Codex", "B": "codex"})), ok=False)
        begun = self.run_gate("direct", dict(manual, worker="local"))
        self.assertTrue(begun["begin"])
        self.assertFalse(begun["send"])
        self.assertFalse(self.run_gate("enqueue", manual)["send"])
        self.assertFalse(self.run_gate("direct", dict(manual, worker="other"))["begin"])
        self.assertEqual(self.run_gate("status", dict(plan=data["plan"]))["mode"], "create")
        self.assertEqual(len(self.posts()), 1)

    def test_resume(self):
        self.start_main()
        data = self.prepared()
        first = self.run_gate("dispatch", data)["ticket"]
        resume = dict(ticket=first, targets=self.targets, source="runtime-check")
        self.run_gate("resume", resume, ok=False)
        proof = dict(ticket=first, worker="one", source="ready-1", state="ready")
        self.assertEqual(self.run_gate("receipt", proof)["state"], "ready")
        other = dict(issue=41, worker="two", targets=self.targets, reply="other", source="env")
        self.assertFalse(self.run_gate("direct", other)["begin"])
        self.run_gate("resume", resume, ok=False)
        self.run_gate("claim", dict(resume, worker="one"))
        self.change(body=data["plan"]["issues"][0]["body"].replace("G1", "PASS G1"))
        self.run_gate("receipt", dict(proof, state="ended_unavailable", source="end-1",
                                      check=self.exit_check()))
        followup = self.run_gate("resume", resume)
        self.assertTrue(followup["send"])
        self.assertNotEqual(followup["ticket"]["attempt"], first["attempt"])
        self.run_gate("receipt", proof, ok=False)
        self.run_gate("resume", resume, ok=False)
        claimed = self.run_gate("claim", dict(resume, ticket=followup["ticket"], worker="two"))
        self.assertTrue(claimed["begin"])
        self.assertEqual(len(self.posts()), 1)

    def test_inflight(self):
        data = self.prepared()
        altered = dict(self.targets, roles={"A": "Gemini", "B": "Claude"})
        self.run_gate("dispatch", dict(data, targets=altered), ok=False)
        self.run_gate("dispatch", dict(data, source=""), ok=False)
        self.run_gate("dispatch", dict(data, plan=dict(data["plan"], version=4)), ok=False)
        assignment = self.run_gate("dispatch", data)
        revision = dict(plan=data["plan"], draft=self.start_draft())
        for action in ("revise", "recover"):
            self.run_gate(action, revision, ok=False)
        claim = dict(ticket=assignment["ticket"], targets=altered, worker="A", source="env")
        self.run_gate("claim", claim, ok=False)
        self.assertEqual(self.run_gate("lookup", dict(issue=41))["state"], "pending")
        self.assertEqual(self.run_gate("confirm", dict(plan=data["plan"], mode="start",
                                                      reply="answer-1"))["state"], "pending")
        self.assertEqual(len(self.posts()), 1)

    def test_create_only_summary(self):
        incomplete = dict(self.draft)
        incomplete.pop("push", None)
        self.run_gate("show", incomplete, ok=False)
        self.run_gate("show", dict(self.draft, roles={}), ok=False)
        plan = self.run_gate("show", self.draft)
        self.assertEqual(plan["modes"], ["create"])
        for term in ("最終整合驗收", "推送效果", "例外", "B：未指定"):
            self.assertIn(term, plan["summary"])

    def test_conflicting_assignment(self):
        data = self.prepared()
        self.run_gate("dispatch", dict(data, mode="create"), ok=False)
        self.run_gate("dispatch", dict(data, worker="other"), ok=False)
        self.assertEqual(self.run_gate("lookup", dict(issue=41))["state"], "idle")
        manual = dict(issue=41, targets=self.targets, source="checked", reply="manual-start")
        first = self.run_gate("enqueue", manual)
        self.assertTrue(first["send"])
        replay = self.run_gate("dispatch", data)
        self.assertFalse(replay["send"])
        self.assertEqual(first["ticket"], replay["ticket"])
        proof = dict(worker="one", source="env", ticket=first["ticket"])
        self.run_gate("receipt", dict(proof, state="ready"))
        self.run_gate("claim", dict(proof, worker="other", targets=self.targets), ok=False)
        self.assertEqual(self.run_gate("lookup", dict(issue=41))["state"], "ready")

    def batch(self, count=3):
        return dict(self.start_draft(), issues=[
            dict(number=i, title=f"交付 {i}", body=f"- [ ] Gate 1：交付 {i}（PASS commit：待填）\n  - G1-AC1 案例 {i}", method="merge",
                 depends=[i-1] if i > 1 else []) for i in range(1, count+1)])


    def test_parallel_option(self):
        draft = dict(self.batch(), scheduling="parallel")
        plan = self.run_gate("show", draft)
        self.assertIn("平行", plan["summary"])
        self.run_gate("confirm", dict(plan=dict(plan, scheduling="serial"),
                                      mode="start", reply="one"), ok=False)
        draft["issues"][1]["method"] = "pr"
        self.run_gate("show", draft, ok=False)
        self.run_gate("show", dict(self.draft, scheduling="parallel"), ok=False)


    def parallel(self):
        self.start_main()
        draft = dict(self.batch(), scheduling="parallel")
        draft["issues"][2]["depends"] = []
        data = self.batch_confirm(draft)
        for _ in range(3):
            self.run_gate("step", data)
        return data

    def test_parallel_ready(self):
        current, self.cli = self.cli, self.previous_cli()
        data = self.parallel()
        self.assertEqual(self.run_gate("next", data)["issue"], 41)
        first = self.run_gate("dispatch", self.first)["ticket"]
        self.assertEqual(self.run_gate("next", data)["issue"], 43)
        last = self.run_gate("dispatch", dict(self.first, issue=43))["ticket"]
        for ticket in (last, first):
            worker = dict(ticket=ticket, worker=str(ticket["issue"]), source="runtime")
            self.assertTrue(self.run_gate("claim", dict(worker, targets=self.targets))["begin"])
        self.cli = current
        for ticket in (last, first):
            worker = dict(ticket=ticket, worker=str(ticket["issue"]), source="runtime")
            self.assertFalse(self.run_gate("claim", dict(worker, targets=self.targets))["begin"])
            items = json.loads(self.remote.read_text())
            item = items[ticket["ordinal"]-1]
            item.update(body="PASS " + item["body"], state="closed")
            self.remote.write_text(json.dumps(items))
            self.assertEqual(self.run_gate("next", data)["action"], "wait")
            self.run_gate("dispatch", dict(self.first, issue=42), ok=False)
            sha = self.commit("delivered")
            (self.base / "tip").write_text(sha)
            self.run_gate("deliver", dict(worker, head=sha, merge=sha, result="closed"))
        self.assertEqual(self.run_gate("next", data)["issue"], 42)
        second = self.run_gate("dispatch", dict(self.first, issue=42))
        self.assertEqual(second["ticket"]["requires"], [dict(ordinal=1, issue=41, merge=sha)])


    def test_legacy_claim(self):
        self.start_main()
        issue = dict(number=7, title="old", body=None, state="open")
        self.remote.write_text(json.dumps([issue]))
        draft = self.start_draft()
        targets = dict(roles=draft["roles"], families=draft["families"])
        request = dict(issue=7, reply="new", source="scheduler", targets=targets)
        self.assertEqual(self.run_gate("lookup", dict(issue=7))["state"], "idle")
        ticket = self.run_gate("enqueue", request)["ticket"]
        self.assertNotIn("plan", ticket)
        claim = dict(ticket=ticket, worker="one", source="worker", targets=targets)
        self.update_first(body="edited")
        self.run_gate("claim", claim, ok=False)
        self.update_first(body=None)
        self.assertTrue(self.run_gate("claim", claim)["begin"])
        self.assertFalse(self.run_gate("direct", dict(request, worker="two"))["begin"])
        self.remote.write_text(json.dumps([dict(issue, state="closed")]))
        result = self.run_gate("deliver", dict(ticket=ticket, source="done", worker="one",
                               result="closed", head=self.base_sha, merge=self.base_sha), ok=False)
        self.assertEqual(result["stop"], "missing_landing")
        self.assertFalse(self.posts())


    def race(self, left, right):
        other = self.base / "other"
        if not other.exists():
            self.git("worktree", "add", "-q", "--detach", str(other))
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(2) as pool:
            calls = [pool.submit(self.run_gate, action, data, root=root)
                     for root, (action, data) in zip((other, self.root), (left, right))]
            return [call.result() for call in calls]

    def test_race_claims(self):
        self.parallel()
        manual = dict(issue=41, reply="new", source="scheduler", targets=self.targets)
        for n, pair in [(41, (("dispatch", self.first), ("enqueue", manual))),
                        (7, (("enqueue", dict(manual, issue=7)),)*2)]:
            if n == 7:
                items = json.loads(self.remote.read_text())
                items.append(dict(number=7, title="old", body=None, state="open"))
                self.remote.write_text(json.dumps(items))
            results = self.race(*pair)
            self.assertEqual(sum(r["send"] for r in results), 1)
            self.assertEqual(results[0]["ticket"], results[1]["ticket"])
            claim = dict(ticket=results[0]["ticket"], worker="one", source="ready",
                         targets=self.targets)
            taken = self.race(("claim", claim), ("claim", claim))
            self.assertEqual(sum(r["begin"] for r in taken), 1)


    def test_parallel_block(self):
        data = self.parallel()
        self.update_first(title="changed before start")
        self.run_gate("dispatch", self.first, ok=False)
        result = self.run_gate("next", data)
        self.assertEqual(result["issue"], 43)
        self.assertEqual(result["blocked"], [41])
        self.assertTrue(self.run_gate("dispatch", dict(self.first, issue=43))["send"])
        self.run_gate("enqueue", dict(issue=42, reply="manual", targets=self.targets,
                                      source="checked"), ok=False)
        self.assertEqual(self.run_gate("next", data)["action"], "wait")


    def previous_cli(self):
        previous = self.cli.with_name("before_delivery_checks.py")
        previous.write_bytes(subprocess.check_output([
            "git", "-C", str(SKILL), "show",
            "149e4302ed411a6a389401427f9b8bb40553c00b:skills/gate-workflow/scripts/gate.py"]))
        return previous

    def bound_topic(self, body="test"):
        self.start_main()
        self.remote.write_text(json.dumps([dict(number=41, title="old", body=body, state="open")]))
        draft = self.start_draft()
        self.targets = dict(roles=draft["roles"], families=draft["families"])
        result = self.run_gate("direct", dict(targets=self.targets, issue=41, reply="go",
                                              source="checked", worker="41"))
        self.assertEqual((result["begin"], result["send"], result["flow"]), (True, False, 2))
        self.ticket = result["ticket"]
        self.main = self.root
        self.root = self.topic("reviewed", {"file": "change"})
        self.run_gate("bind_work", dict(ticket=self.ticket, role="A"))

    def routing(self, **options):
        data = self.comparison(**options)
        data["plan"]["approved"] = "PRIVATE_APPROVAL"
        data["guess"]["reason"] = "PRIVATE_GUESS"
        data["origin"] = self.base_sha
        data["handoff"] = self.comment(1, "PRIVATE_HANDOFF")
        self.update_first(comments=1)
        (self.base/"comments").write_text(json.dumps([data["handoff"]]))
        return data

    def test_review_next(self):
        self.bound_topic()
        data = self.routing(gates=2, each=False)
        result = self.run_gate("review_next", data)
        self.assertEqual(result, dict(step="self", gate=1, returns=0, reworks=0))
        self.assertEqual(self.run_gate("review_open", data), {"state": "pending"})
        data["facts"]["started"] = False
        self.assertEqual(self.run_gate("review_next", data)["step"], "wait_start")
        self.assertFalse(self.posts())

    def first_gate(self):
        self.bound_topic()
        data = self.routing(gates=2)
        data["context"] = dict(issue=41, gate=1, worktree=str(self.root), handoff=1,
                               bases=dict(gate=self.base_sha), head=self.git("rev-parse", "HEAD"))
        data["handoff"] = self.comment(1)
        (self.base/"comments").write_text(json.dumps([data["handoff"]]))
        report = self.observed(data, ["PASS"])
        data = self.routing(gates=2, done=1)
        data.update(request="second", handoff=self.comment(3))
        self.update_first(comments=3)
        (self.base/"comments").write_text(json.dumps([report["handoff"],report["comment"],data["handoff"]]))
        return data

    def test_prior_pass(self):
        data = self.first_gate()
        self.assertEqual(self.run_gate("review_next", data)["step"], "handoff")
        (self.base/"comments").write_text(json.dumps([self.comment(1),self.comment(2,"edited"),data["handoff"]]))
        self.assertEqual(self.run_gate("review_next", data), dict(state="pending"))

    def test_review_prompt(self):
        data = self.first_gate()
        data["context"] = dict(issue=41, worktree=str(self.root), gate=2, handoff=3,
                               bases=dict(gate=self.git("rev-parse", "HEAD"), integration=self.base_sha),
                               **self.run_gate("candidate", {}))
        ctx = data["context"]
        for missing in ("plan", "facts", "body", "origin", "review", "handoff"):
            self.assertEqual(self.run_gate("review_open", {k:v for k,v in data.items() if k != missing}),
                             dict(state="pending"))
        for change in [dict(gate=1), dict(head=self.base_sha), dict(target="a"*40),
                       dict(tree="b"*40), dict(bases=dict(integration=self.base_sha))]:
            self.assertEqual(self.run_gate("review_open", dict(data, context=dict(ctx, **change))),
                             dict(state="pending"))
        self.assertEqual(self.run_gate("review_next", data),
                         dict(step="handoff", gate=2, returns=0, reworks=0))
        opened = self.run_gate("review_open", data)
        self.assertEqual(opened, self.run_gate("review_open", data))
        prompt = dict(data, round=opened["round"])
        expected = (f'依 {self.cli.parents[1]}/references/reviewer.md 驗收 issue #41，'
                    f'Gate 2 base {ctx["head"]}，最終整合 base {self.base_sha}，'
                    f'head {ctx["head"]}，worktree {self.root}，'
                    f'branch main，target {self.base_sha}，tree {ctx["tree"]}，'
                    '交接留言（第 3 步才讀）https://github.com/example/demo/issues/41#issuecomment-3。')
        self.assertEqual(self.run_gate("review_prompt", prompt), expected)
        self.assertEqual(self.run_gate("review_prompt", dict(prompt, round="other")), dict(state="pending"))
        self.update_first(body="changed")
        self.assertEqual(self.run_gate("review_prompt", prompt), dict(state="pending"))
        self.assertFalse(self.posts())

    def final_review(self, method="merge", start="test", **labels):
        self.bound_topic(start)
        self.context = dict(issue=41, gate=1, worktree=str(self.root), handoff=1,
                            bases=dict(gate=self.base_sha, integration=self.base_sha),
                            **self.run_gate("candidate", {}))
        start = dict(self.routing(method=method, **labels), request="one", context=self.context)
        start["handoff"] = self.comment(1)
        (self.base/"comments").write_text(json.dumps([start["handoff"]]))
        report = self.observed(start, ["PASS", "PASS"])
        self.report = report
        data = self.comparison(done=1, method=method, report=report, **labels)
        data.pop("guess")
        data["checked_comments"] = [report["handoff"], report["comment"]]
        return data

    def test_routed_supplement(self):
        self.bound_topic()
        start = self.routing()
        self.context = dict(issue=41, gate=1, worktree=str(self.root), handoff=1,
                            bases=dict(gate=self.base_sha, integration=self.base_sha),
                            **self.run_gate("candidate", {}))
        start.update(context=self.context, handoff=self.comment(1))
        (self.base/"comments").write_text(json.dumps([start["handoff"]]))
        report = self.observed(start, ["PASS", "REWORK"])
        prior = self.context["head"]
        self.commit("fix")
        data = self.comparison(report=report)
        ctx = dict(self.context, handoff=3, bases=dict(gate=prior, integration=prior),
                   **self.run_gate("candidate", {}))
        data.update(context=ctx, request="fixed", origin=self.base_sha, impact="known",
                    handoff=self.comment(3, "PRIVATE_REWORK"))
        self.update_first(comments=3)
        (self.base/"comments").write_text(json.dumps([start["handoff"], report["comment"], data["handoff"]]))
        self.assertEqual(self.run_gate("review_next", data),
                         dict(step="supplement", gate=1, returns=1, reworks=1))
        opened = self.run_gate("review_open", data)
        prompt = self.run_gate("review_prompt", dict(data, round=opened["round"]))
        for scope in ("Gate 1", "最終整合"):
            self.assertIn(f"{scope} 補驗 base {prior} 原 base {self.base_sha}", prompt)
        self.assertIn("#issuecomment-2", prompt)
        for secret in ("PRIVATE", "REWORK", "PASS", "test-1", report["round"], self.ticket["attempt"]):
            self.assertNotIn(secret, prompt)

    def test_routed_unknown(self):
        self.mixed_review(unknown=True)

    def test_routed_mixed(self):
        self.mixed_review(unknown=False)

    def mixed_review(self, unknown):
        self.bound_topic()
        start = self.routing()
        self.context = dict(issue=41, gate=1, worktree=str(self.root), handoff=1,
                            bases=dict(gate=self.base_sha, integration=self.base_sha),
                            **self.run_gate("candidate", {}))
        start.update(context=self.context, handoff=self.comment(1))
        (self.base/"comments").write_text(json.dumps([start["handoff"]]))
        report = self.observed(start, ["驗收受阻", "REWORK"])
        prior = self.context["head"]
        self.commit("fix")
        data = self.comparison(report=report)
        ctx = dict(self.context, handoff=4, bases=dict(gate=self.base_sha, integration=prior),
                   **self.run_gate("candidate", {}))
        separate = self.comment(3, "PRIVATE_SPLIT https://github.com/example/demo/issues/41#issuecomment-2")
        data.update(context=ctx, request="fixed", origin=self.base_sha, impact="known",
                    handoff=self.comment(4, "PRIVATE_REWORK"), separate=dict(separate, scope="integration"))
        self.update_first(comments=4)
        (self.base/"comments").write_text(json.dumps([start["handoff"], report["comment"], separate,
                                                     data["handoff"]]))
        self.assertEqual(self.run_gate("review_open", data), dict(state="pending"))
        data["restored"] = "evidence checked"
        self.assertEqual(self.run_gate("review_open", dict(data, separate=None)), dict(state="pending"))
        self.assertEqual(self.run_gate("review_open", dict(data, impact="unknown")), dict(state="pending"))
        if unknown:
            data["impact"] = "unknown"
            ctx["bases"]["integration"] = self.base_sha
            opened = self.run_gate("review_open", data)
            prompt = self.run_gate("review_prompt", dict(data, round=opened["round"]))
            self.assertNotIn("補驗", prompt)
            self.assertNotIn("#issuecomment-3", prompt)
            self.assertIn(f"最終整合 base {self.base_sha}", prompt)
            return
        opened = self.run_gate("review_open", data)
        prompt = self.run_gate("review_prompt", dict(data, round=opened["round"]))
        self.assertIn(f"Gate 1 base {self.base_sha}", prompt)
        self.assertIn(f"最終整合 補驗 base {prior} 原 base {self.base_sha}", prompt)
        self.assertIn("#issuecomment-3", prompt)
        self.assertNotIn("#issuecomment-2", prompt)
        self.assertNotIn("PRIVATE", prompt)

    def test_register_snapshot(self):
        self.bound_topic()
        data = self.routing(each=False)
        data["plan"]["legacy"] = dict(source="checked old issue", normalized=data["body"])
        data["body"] = "Old review format, case G1-AC1"
        data["plan"]["fingerprint"] = sha256(json.dumps(data["body"]).encode()).hexdigest()
        self.update_first(body=data["body"])
        ctx = dict(issue=41, gate=1, worktree=str(self.root), handoff=1,
                   bases=dict(integration=self.base_sha), **self.run_gate("candidate", {}))
        data.update(context=ctx)
        self.assertEqual(self.run_gate("review_open", data), dict(state="pending"))
        self.assertEqual(self.run_gate("register_snapshot", data), dict(state="registered"))
        self.assertEqual(self.run_gate("review_open", dict(data, plan=dict(data["plan"], approved="changed"))),
                         dict(state="pending"))
        opened = self.run_gate("review_open", data)
        prompt = self.run_gate("review_prompt", dict(data, round=opened["round"]))
        self.assertIn(f"最終整合 base {self.base_sha}", prompt)
        self.assertNotIn("Gate 1", prompt)
        self.assertNotIn("PRIVATE", prompt)

    def test_lost_routing(self):
        self.bound_topic()
        data = self.routing(gates=2)
        data["context"] = dict(issue=41, worktree=str(self.root), gate=1, handoff=1,
                               bases=dict(gate=self.base_sha), head=self.git("rev-parse", "HEAD"))
        opened = self.run_gate("review_open", data)
        retry = dict(data, request="again")
        self.assertEqual(self.run_gate("review_open", retry), dict(state="pending"))
        retry["replaces"] = dict(round=opened["round"], receipt=None, source="never sent")
        second = self.run_gate("review_open", retry)
        self.assertNotEqual(second["round"], opened["round"])
        self.assertEqual(self.run_gate("review_prompt", dict(data, round=opened["round"])), dict(state="pending"))
        self.assertIn("Gate 1 base", self.run_gate("review_prompt", dict(retry, round=second["round"])))

    def test_routing_prerequisite(self):
        self.worked()
        self.update_first(state="closed")
        self.run_gate("deliver", self.report)
        self.ticket = self.run_gate("dispatch", self.second)["ticket"]
        self.run_gate("claim", dict(ticket=self.ticket, worker="second", source="ready", targets=self.targets))
        self.root = self.topic("dependent", {"second": "change"})
        self.run_gate("bind_work", dict(ticket=self.ticket, role="A", origin=self.merge))
        prior, second = json.loads(self.remote.read_text())
        self.remote.write_text(json.dumps([second, prior]))
        data = self.routing(gates=2)
        data.update(origin=self.merge, context=dict(issue=42, gate=1, handoff=1, worktree=str(self.root),
                    head=self.git("rev-parse", "HEAD"), bases=dict(gate=self.merge)))
        forged = dict(self.ticket, requires=[dict(ordinal=1, issue=41, merge=self.head)])
        self.assertEqual(self.run_gate("review_open", dict(data, ticket=forged)), dict(state="pending"))
        opened = self.run_gate("review_open", data)
        prompt = self.run_gate("review_prompt", dict(data, round=opened["round"]))
        self.assertIn(f"前置序號 1 同 repo #41 合併結果 {self.merge}", prompt)
        self.assertNotIn(self.head, prompt)
        self.assertNotIn(self.ticket["plan"], prompt)

    def ruling(self, data, scope, action, source):
        status = self.run_gate("ruling_status", data)
        return dict(ticket=self.ticket, role="A", origin=self.base_sha, body=data["body"],
                    round=status["round"], revision=status["revision"], action=action,
                    scope=scope, source=source, approved=True, request=source+" request")

    def test_ruling(self):
        from concurrent.futures import ThreadPoolExecutor
        import sqlite3
        data = self.final_review()
        data["origin"] = self.base_sha
        self.run_gate("seal_pass", data)
        req = self.landing(41, self.root)
        hold = self.ruling(data, "delivery", "hold", "user-1")
        self.assertEqual(self.run_gate("review_ruling", hold)["state"], "registered")
        self.run_gate("land", req, ok=False)
        self.assertEqual(self.run_gate("review_next", data)["step"], "blocked")
        release = self.ruling(data, "delivery", "release", "user-2")
        for change in [dict(approved=False), dict(source=""), dict(scope="review"),
                       dict(round=None), dict(revision=0), dict(body="changed"),
                       dict(ticket=dict(self.ticket, issue=42)), dict(source="user-1")]:
            self.assertEqual(self.run_gate("review_ruling", dict(release, **change)), dict(state="pending"))
        path = self.main / ".git/gate-workflow/reviews.sqlite3"
        with sqlite3.connect(path) as db:
            db.execute("BEGIN IMMEDIATE")
            self.assertEqual(self.run_gate("review_ruling", release), dict(state="pending"))
        self.run_gate("land", req, ok=False)
        with ThreadPoolExecutor(2) as pool:
            states = list(pool.map(lambda _: self.run_gate("review_ruling", release)["state"], range(2)))
        self.assertCountEqual(states, ["registered", "pending"])
        self.assertEqual(self.run_gate("review_next", data)["step"], "deliver")
        self.assertEqual(self.run_gate("land", req)["state"], "merging")

    def test_ruling_prompt(self):
        self.bound_topic()
        data = self.routing(gates=2)
        data["context"] = dict(issue=41, worktree=str(self.root), gate=1, handoff=1,
                               bases=dict(gate=self.base_sha), head=self.git("rev-parse", "HEAD"))
        stale = self.ruling(data, "review", "hold", "user-0")
        token = self.run_gate("review_open", data)["round"]
        self.assertEqual(self.run_gate("review_ruling", stale), dict(state="pending"))
        self.run_gate("review_ruling", self.ruling(data, "review", "hold", "user-1"))
        for action in ("review_open", "review_prompt"):
            self.assertEqual(self.run_gate(action, dict(data, round=token)), dict(state="pending"))
        self.run_gate("review_ruling", self.ruling(data, "review", "release", "user-2"))
        self.assertIn("Gate 1 base", self.run_gate("review_prompt", dict(data, round=token)))

    def test_missing_declaration(self):
        self.bound_topic()
        start = self.routing()
        start.update(handoff=self.comment(1), context=dict(issue=41, gate=1, worktree=str(self.root),
                     handoff=1, bases=dict(gate=self.base_sha, integration=self.base_sha),
                     **self.run_gate("candidate", {})))
        (self.base/"comments").write_text(json.dumps([start["handoff"]]))
        report = self.review_report(start)
        del report["report"]["independent"]
        self.assertEqual(self.run_gate("review_record", report), dict(state="recorded", returns=0, reworks=0))
        data = dict(self.comparison(report=report), origin=self.base_sha)
        self.assertEqual(self.run_gate("review_next", data)["step"], "redispatch")
        self.commit("change")
        self.assertEqual(self.run_gate("review_next", data)["step"], "recheck")

    def test_formal_scorecard(self):
        data = self.final_review()
        data.update(origin=self.base_sha)
        for name, facts, guess, step in [
                ("allowed", {}, True, "deliver"), ("A stopped", {}, False, "deliver"),
                ("A released", {"verified":False}, True, "blocked"),
                ("unauthorized", {"authorized":False}, False, "blocked"),
                ("missing", {"verified":None}, False, None)]:
            item = dict(data, request=name, facts=dict(data["facts"], **facts),
                        guess=dict(step="deliver" if guess else "blocked", deliver=guess,
                                   returns=0, reworks=0, reason="fixture"))
            real = self.run_gate("review_next", item)
            shadow = self.run_gate("review_compare", item)
            if step is None:
                self.assertEqual(real, dict(state="pending"))
                self.assertEqual(real, shadow)
            else:
                self.assertEqual(real, dict(step=step, gate=1, returns=0, reworks=0))
                self.assertEqual(real, {k:shadow[k] for k in real})
        data["body"] += "\n改驗收要求"
        data["plan"]["fingerprint"] = sha256(json.dumps(data["body"],ensure_ascii=False).encode()).hexdigest()
        self.update_first(body=data["body"])
        self.run_gate("seal_pass", data, ok=False)

    def test_formal_fuse(self):
        self.bound_topic()
        data = self.routing()
        data["handoff"] = self.comment(1)
        comments = [data["handoff"]]
        history = []
        head = self.base_sha
        for n, step in enumerate(["fix", "analyze", "fuse"], 1):
            data.update(request="round-"+str(n), context=dict(issue=41, gate=1, worktree=str(self.root),
                        handoff=comments[-1]["id"], bases=dict(gate=head, integration=head),
                        **self.run_gate("candidate", {})))
            (self.base/"comments").write_text(json.dumps(comments))
            self.update_first(comments=len(comments))
            ready = self.ready_request(data)
            self.assertEqual(self.run_gate("review_ready", ready)["state"], "ready")
            history.append(2*n)
            comments.append(self.comment(2*n, "return"))
            (self.base/"comments").write_text(json.dumps(comments))
            self.update_first(comments=len(comments))
            report = dict(context=data["context"], worker="reviewer", targets=self.targets,
                          dispatch=ready["receipt"]["dispatch"], independent=True,
                          scopes={k:dict(verdict="REWORK", cases={"G1-AC1":"fail"}, evidence="test")
                                  for k in ("gate","integration")})
            review = dict(ready, report=report, history=history, body=data["body"], current=True,
                          comment=comments[-1])
            report["scopes"]["gate"]["cases"] = {"G9-AC1":"fail"}
            self.assertEqual(self.run_gate("review_record", review), dict(state="pending"))
            report["scopes"]["gate"]["cases"] = {"G1-AC1":"fail"}
            self.assertEqual(self.run_gate("review_record", review)["returns"], n)
            data = dict(self.comparison(report=review), origin=self.base_sha, request="decision-"+str(n))
            self.update_first(comments=len(comments))
            expected = dict(step=step, gate=1, returns=n, reworks=n)
            shadow = self.run_gate("review_compare", data)
            self.assertEqual({k:shadow[k] for k in expected}, expected)
            self.assertEqual(self.run_gate("review_next", data), expected)
            if step == "fuse":
                release = self.ruling(data, "fuse", "release", "continue")
                self.assertEqual(self.run_gate("review_ruling", release)["state"], "registered")
                self.assertEqual(self.run_gate("review_next", data), dict(expected, step="analyze"))
            data.update(analysis="recorded", impact="known", handoff=self.comment(2*n+1))
            comments.append(data["handoff"])
            head = self.git("rev-parse", "HEAD")
            self.commit("fix"+str(n))

    def test_ruling_dispute(self):
        data = self.final_review()
        data["origin"] = self.base_sha
        self.assertEqual(self.run_gate("review_ready", data["review"]), dict(state="pending"))
        data["facts"].update(disputed=True, recurring=True)
        self.assertEqual(self.run_gate("review_next", data)["step"], "fuse")
        data["facts"].update(disputed=False, recurring=False)
        for scope in ("fuse", "dispute"):
            self.assertEqual(self.run_gate("review_next", data)["step"], scope)
            self.run_gate("seal_pass", data, ok=False)
            ruling = self.ruling(data, scope, "release", "decision-"+scope)
            self.assertEqual(self.run_gate("review_ruling", ruling)["state"], "registered")
        self.assertEqual(self.run_gate("review_next", data)["step"], "deliver")

    def test_final_pass(self):
        data = self.final_review()
        req = self.landing(41, self.root)
        self.run_gate("land", req, ok=False)
        for flag in ("verified", "authorized"):
            self.run_gate("seal_pass", dict(data, facts=dict(data["facts"], **{flag: False})), ok=False)
        self.assertEqual(self.run_gate("seal_pass", data)["state"], "sealed")
        rows = data["checked_comments"]
        self.update_first(comments=3)
        (self.base/"comments").write_text(json.dumps(rows+[self.comment(3)]))
        self.run_gate("land", req, ok=False)
        self.update_first(comments=2)
        (self.base/"comments").write_text(json.dumps([rows[0], self.comment(2, "edited")]))
        self.run_gate("land", req, ok=False)
        (self.base/"comments").write_text(json.dumps(rows))
        self.assertTrue(self.run_gate("land", req)["run"])
        self.assertFalse(self.run_gate("land", req)["run"])

    def test_missing_flow_records(self):
        import sqlite3
        data = self.final_review()
        self.run_gate("seal_pass", data)
        request = self.landing(41, self.root)
        database = self.main / ".git/gate-workflow/operations.sqlite3"
        database.with_name("reviews.sqlite3").unlink()
        self.run_gate("land", request, ok=False)
        with sqlite3.connect(database) as db:
            db.execute("UPDATE jobs SET flow=NULL")
        self.run_gate("lookup", dict(issue=41), ok=False)
        self.run_gate("land", request, ok=False)
        self.publish("github", dict(action="pr", head="reviewed", base="main", title="t", body="b"))
        self.assertFalse(self.posts())
        database.unlink()
        self.publish("github", dict(action="pr", head="reviewed", base="main", title="t", body="b"))
        self.assertFalse(self.posts())

    def test_flow_upgrade(self):
        current, self.cli = self.cli, self.previous_cli()
        self.parallel()
        for issue in (41, 43):
            ticket = self.run_gate("dispatch", dict(self.first, issue=issue))["ticket"]
            claim = dict(ticket=ticket, targets=self.targets, worker=str(issue), source="test")
            if issue == 41:
                self.run_gate("claim", claim)
        self.cli = current
        self.assertEqual(self.run_gate("claim", claim)["flow"], 2)
        self.assertEqual(self.run_gate("lookup", dict(issue=41))["flow"], 1)
        for issue, flow in [(41, 1), (43, 2)]:
            ticket = self.run_gate("lookup", dict(issue=issue))["ticket"]
            self.run_gate("receipt", dict(ticket=ticket, worker=str(issue), source="end",
                                          state="ended_unavailable", check=self.exit_check()))
            result = self.run_gate("resume", dict(ticket=ticket, targets=self.targets,
                                                  worker="new"+str(issue), source="again"))
            self.assertEqual(result["flow"], flow)
            topic = self.topic("topic"+str(issue), {"file": "change"})
            req = self.landing(issue, topic)
            req["worker"] = "new"+str(issue)
            if flow == 2:
                self.run_gate("land", req, root=topic, ok=False)

    def test_upgrade_ledger(self):
        current = self.cli
        self.cli = current.with_name("old_gate.py")
        self.cli.write_bytes(subprocess.check_output([
            "git", "-C", str(SKILL), "show",
            "2ca7b4468c8776bb6eebf6f05e78d0320bbb66c7:skills/gate-workflow/scripts/gate.py"]))
        self.worked()
        self.cli = current
        self.assertEqual(self.run_gate("status", self.data)["items"][0]["state"], "claimed")
        self.assertFalse(self.run_gate("dispatch", self.first)["send"])
        self.assertFalse(self.run_gate("claim", dict(self.worker, targets=self.targets))["begin"])
        self.update_first(state="closed")
        self.assertEqual(self.run_gate("deliver", self.report)["state"], "delivered")
        self.assertFalse(self.run_gate("dispatch", self.first)["send"])
        self.assertEqual(self.run_gate("next", self.data)["issue"], 42)


    def test_named_only(self):
        data = self.parallel()
        request = dict(issue=43, reply="one", source="manual", targets=self.targets)
        self.assertTrue(self.run_gate("enqueue", request)["send"])
        self.assertEqual(self.run_gate("lookup", dict(issue=41))["state"], "idle")
        self.assertEqual(self.run_gate("next", data)["issue"], 41)
        items = json.loads(self.remote.read_text())
        self.remote.write_text(json.dumps(items + [dict(items[0], number=8)]))
        self.assertEqual(self.run_gate("enqueue", dict(request, issue=8),
                                       ok=False)["stop"], "recover_only")
        self.run_gate("dispatch", self.first, ok=False)


    def test_legacy_prose(self):
        self.start_main()
        draft = self.start_draft()
        targets = dict(roles=draft["roles"], families=draft["families"])
        request = dict(reply="start", source="env", targets=targets)
        bodies = ["預計計畫 2026-12-18 上線", "計畫 deadbeef",
                  "計畫 11111111-1111-4111-8111-111111111111 / v1"]
        self.remote.write_text(json.dumps([
            dict(number=i, title="old", body=body, state="open")
            for i, body in enumerate(bodies, 7)]))
        self.assertEqual(self.run_gate("preflight", dict(issues=[7, 8]))["checked"], [7, 8])
        self.assertEqual(self.run_gate("lookup", dict(issue=7))["state"], "idle")
        ticket = self.run_gate("enqueue", dict(request, issue=7))["ticket"]
        self.assertTrue(self.run_gate("claim", dict(ticket=ticket, targets=targets,
                                                    worker="one", source="env"))["begin"])
        self.assertTrue(self.run_gate("direct", dict(request, issue=8, worker="two"))["begin"])
        self.assertEqual(self.run_gate("lookup", dict(issue=9), ok=False)["stop"], "recover_only")


    def resource_step(self, issue, role, key, *needs):
        ticket = self.run_gate("lookup", dict(issue=issue))["ticket"]
        return dict(ticket=ticket, role=role, wait=key, session="local-" + key,
                    needs=list(needs))

    def two_jobs(self):
        self.parallel()
        for issue in (41, 43):
            ticket = self.run_gate("dispatch", dict(self.first, issue=issue))["ticket"]
            self.run_gate("claim", dict(ticket=ticket, targets=self.targets,
                                        worker=str(issue), source="test"))

    def test_resource_fifo(self):
        self.two_jobs()
        a = self.resource_step(41, "A", "first", "simulator")
        b = self.resource_step(43, "B", "next", "database", "simulator")
        c = self.resource_step(41, "B", "last", "database")
        self.assertTrue(self.run_gate("acquire", a)["run"])
        for step in (b, c):
            self.assertEqual(self.run_gate("acquire", step)["state"], "waiting")
        free = self.resource_step(43, "A", "free", "browser")
        self.assertTrue(self.run_gate("acquire", free)["run"])
        self.run_gate("release", dict(a, session="other"), ok=False)
        self.assertFalse(self.run_gate("acquire", b)["run"])
        self.assertEqual(self.run_gate("release", a)["notify"],
                         [dict(session="local-next", wait="next")])
        self.assertFalse(self.run_gate("acquire", c)["run"])
        self.assertTrue(self.run_gate("acquire", b)["run"])
        self.assertFalse(self.run_gate("acquire", b)["run"])
        self.assertEqual(self.run_gate("release", b)["notify"][0]["wait"], "last")
        self.assertTrue(self.run_gate("acquire", c)["run"])
        self.assertFalse(self.run_gate("acquire", b)["run"])


    def test_resource_names(self):
        self.two_jobs()
        other = self.base / "linked"
        self.git("worktree", "add", "-q", "--detach", str(other))
        a = self.resource_step(41, "A", "alpha", "simulator")
        b = self.resource_step(43, "B", "beta", "simulator")
        (self.root / "AGENTS.md").write_text("gate-resource simulator=ios-local")
        rules = other / "AGENTS.md"
        rules.write_text("gate-resource simulator=android-local")
        self.assertTrue(self.run_gate("acquire", a)["run"])
        self.assertTrue(self.run_gate("acquire", b, root=other)["run"])
        for declaration in ("bad=x", "port=UP", "port=a_b", "port=x\ngate-resource port=y"):
            rules.write_text("gate-resource " + declaration)
            self.run_gate("acquire", dict(b, wait="invalid"), root=other, ok=False)
        rules.write_text("gate-resource port=ios-local")
        port = dict(b, wait="same", needs=["port"])
        self.assertFalse(self.run_gate("acquire", port, root=other)["run"])
        self.run_gate("release", a)
        self.assertTrue(self.run_gate("acquire", port, root=other)["run"])
        rules.unlink()
        self.assertFalse(self.run_gate("acquire", dict(b, wait="all-sims"), root=other)["run"])
        self.assertFalse(self.run_gate("acquire", dict(b, wait="all", needs=["unknown"]))["run"])
        self.assertFalse(self.run_gate("acquire", dict(b, wait="new", needs=["browser"]))["run"])


    def test_resource_busy(self):
        import fcntl
        self.two_jobs()
        a = self.resource_step(41, "A", "alpha", "simulator")
        b = self.resource_step(43, "B", "beta", "simulator")
        self.assertTrue(self.run_gate("acquire", a)["run"])
        self.assertFalse(self.run_gate("acquire", b)["run"])
        with (self.database().parent / "lock").open("ab") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            start = time.monotonic()
            self.assertEqual(self.run_gate("release", a, ok=False)["stop"], "busy")
            self.assertGreaterEqual(time.monotonic()-start, 7)
        self.assertFalse(self.run_gate("acquire", b)["run"])
        self.assertEqual(self.run_gate("release", a)["notify"][0]["wait"], "beta")
        self.assertTrue(self.run_gate("acquire", b)["run"])


    def test_dependency_wake(self):
        self.worked()
        watch = dict(ticket=self.worker["ticket"], wait="depends-one", session="local-scheduler")
        self.assertEqual(self.run_gate("watch", watch)["state"], "waiting")
        self.assertEqual(self.run_gate("watch", watch)["state"], "waiting")
        self.update_first(state="closed")
        self.assertEqual(self.run_gate("deliver", self.report)["notify"],
                         [dict(session="local-scheduler", wait="depends-one")])
        self.assertEqual(self.run_gate("watch", watch)["state"], "delivered")
        self.assertEqual(self.run_gate("next", self.data)["issue"], 42)


    def test_reviewer_target(self):
        self.two_jobs()
        a = dict(self.resource_step(41, "A", "first", "reviewer"), reviewer="same-terminal")
        b = dict(self.resource_step(43, "A", "next", "reviewer"), reviewer="same-terminal")
        rules = self.root / "AGENTS.md"
        rules.write_text("gate-resource reviewer=left")
        self.assertTrue(self.run_gate("acquire", a)["run"])
        rules.write_text("gate-resource reviewer=right")
        self.assertFalse(self.run_gate("acquire", b)["run"])
        self.run_gate("acquire", dict(b, reviewer="replacement"), ok=False)
        self.assertEqual(self.run_gate("release", a)["notify"][0]["wait"], "next")
        self.assertTrue(self.run_gate("acquire", b)["run"])


    def test_reviewer_and_unknown(self):
        self.two_jobs()
        reviewer = dict(self.resource_step(41, "A", "review", "reviewer"), reviewer="target")
        self.assertTrue(self.run_gate("acquire", reviewer)["run"])
        validation = self.resource_step(41, "B", "verify", "unknown")
        self.assertTrue(self.run_gate("acquire", validation)["run"])
        other = self.resource_step(43, "B", "outside", "port")
        self.assertFalse(self.run_gate("acquire", other)["run"])


    def topic(self, name, contents):
        folder = self.base / name
        self.git("worktree", "add", "-qb", name, str(folder))
        self.save_files(folder, contents)
        return folder

    def save_files(self, folder, contents):
        for name, body in contents.items():
            (folder/name).write_text(body)
        self.git("-C", str(folder), "add", "--", *contents)
        self.git("-C", str(folder), "-c", "user.name=Demo", "-c",
                 "user.email=demo@users.noreply.github.com", "commit", "-qm", "feature")
        return self.git("-C", str(folder), "rev-parse", "HEAD")

    def test_candidate_isolated(self):
        self.start_main()
        self.save_files(self.root, {"lib.py": "def old(): return 1"})
        topic = self.topic("rename", {"lib.py": "def new(): return 1"})
        conflict = self.topic("collision", {"lib.py": "def changed(): return 2"})
        target = self.save_files(self.root, {"call.py": "import lib; assert lib.old()==1"})
        (self.base/"tip").write_text(target)
        def run(folder, program):
            return subprocess.run([sys.executable, "-B", "-c", program], cwd=folder,
                                  capture_output=True, text=True)
        self.assertEqual(run(topic, "import lib; assert lib.new()==1").returncode, 0)
        self.assertEqual(run(self.root, "import call").returncode, 0)
        out = self.base/"candidate"
        result = self.run_gate("candidate", dict(path=str(out)), root=topic)
        self.assertEqual(result["target"], target)
        self.assertEqual(result["head"], self.git("-C", str(topic), "rev-parse", "HEAD"))
        self.assertEqual(result["tree"], self.git("-C", str(out), "write-tree"))
        self.assertIn("AttributeError", run(out, "import call").stderr)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.git("-C", str(topic), "status", "--porcelain"), "")
        self.assertEqual(self.git("rev-parse", "HEAD"), target)
        newer = self.save_files(self.root, {"lib.py": "def other(): return 3"})
        (self.base/"tip").write_text(newer)
        self.assertEqual(self.run_gate("candidate", {}, root=conflict,
                                       ok=False)["stop"], "merge_conflict")
        self.assertEqual(self.git("rev-parse", "HEAD"), newer)


    def landing(self, issue, topic):
        ticket = self.run_gate("lookup", dict(issue=issue))["ticket"]
        return dict(ticket=ticket, worker=str(issue), wait="ready"+str(issue),
                    session="local"+str(issue), source="pass"+str(issue),
                    review=self.run_gate("candidate", {}, root=topic))

    def test_landing_order(self):
        current, self.cli = self.cli, self.previous_cli()
        self.two_jobs()
        self.cli = current
        first = self.topic("first", {"a": "one"})
        other = self.topic("other", {"b": "two"})
        a, b = self.landing(41, first), self.landing(43, other)
        self.run_gate("land", dict(a, worker="wrong"), root=first, ok=False)
        self.run_gate("land", dict(a, review=dict(a["review"], tree="a"*40)), root=first, ok=False)
        (self.root/"dirty").touch()
        self.run_gate("land", a, root=first, ok=False)
        (self.root/"dirty").unlink()
        self.assertTrue(self.run_gate("land", a, root=first)["run"])
        self.assertEqual(self.run_gate("next", dict(plan=self.first["plan"])).get("reason"),
                         "delivery_in_progress")
        self.assertFalse(self.run_gate("land", a, root=first)["run"])
        self.assertEqual(self.run_gate("land", b, root=other)["state"], "waiting")
        self.git("merge", "--ff-only", "first")
        self.assertEqual(self.run_gate("reconcile", a, root=first, ok=False)["stop"],
                         "unconfirmed_delivery")
        self.assertFalse(self.run_gate("land", b, root=other)["run"])
        self.assertEqual(self.run_gate("enqueue", dict(issue=42, reply="new", source="env",
                         targets=self.targets), ok=False)["stop"], "delivery_in_progress")
        self.assertTrue(self.run_gate("acquire", self.resource_step(43, "A", "parallel",
                                                                  "database"))["run"])


    def test_landing_stale(self):
        current, self.cli = self.cli, self.previous_cli()
        self.two_jobs()
        self.cli = current
        folder = self.topic("task", {"a": "one"})
        old = self.landing(41, folder)
        new = self.save_files(self.root, {"b": "two"})
        (self.base/"tip").write_text(new)
        self.assertEqual(self.run_gate("land", old, root=folder)["state"], "stale")
        self.assertFalse(self.run_gate("land", old, root=folder)["run"])
        update = dict(self.landing(41, folder), wait="after")
        self.run_gate("land", update, root=folder, ok=False)
        self.assertTrue(self.run_gate("land", dict(update, source="review-2"), root=folder)["run"])


    def fake_push(self, ok=False):
        # ok: push exits 0 and only records the refspec. branch_tip, when present, is what
        # ls-remote reports, so the remote issue branch can differ from the default branch tip.
        self.git("config", "gateworkflow.incrementalRepo", "example/demo")
        self.gh.write_text(self.gh.read_text().replace(
            'result = {"default_branch": "main"}',
            'result = {"default_branch": "main", "full_name": "example/demo"}').replace(
            'elif "?" in endpoint:', 'elif "secret-scanning" in endpoint: result = []\nelif "?" in endpoint:'))
        shim = self.base/"git"
        real = str(shim.resolve())
        shim.unlink()
        shim.write_text("#!" + sys.executable + "\n" + """
import os, sys
from pathlib import Path
d = Path(__file__).parent
if "push" in sys.argv:
    with (d/"pushes").open("a") as f: print(sys.argv[-1], file=f)
    if OK:
        sys.exit(0)
    if not (d/"fail").exists():
        (d/"tip").write_text(sys.argv[-1].split(":")[0])
    sys.exit(1)
if "ls-remote" in sys.argv:
    tip = d/"branch_tip" if (d/"branch_tip").exists() else d/"tip"
    print(tip.read_text()+"\\t"+sys.argv[-1])
else:
    os.execv(REAL, ["git", *sys.argv[1:]])
""".replace("REAL", repr(real)).replace("OK", repr(ok)))
        shim.chmod(0o700)

    def start_delivery(self):
        data = self.final_review()
        self.fake_push()
        self.a = self.landing(41, self.root)
        self.run_gate("seal_pass", data)
        self.run_gate("land", self.a)
        self.one, self.root = self.root, self.main
        self.git("merge", "--ff-only", "reviewed")
        return data

    def publish(self, action, data, ok=False, root=None):
        proc = subprocess.run([sys.executable, "-B", self.cli.with_name("privacy.py"),
                               "--root", root or self.root, action], cwd=self.base, env=self.env,
                              input=json.dumps(data), text=True, capture_output=True)
        self.assertEqual(proc.returncode == 0, ok, proc.stdout+proc.stderr)
        return json.loads(proc.stdout)

    def test_merged_target_review(self):
        data = self.final_review("pr")
        self.run_gate("seal_pass", data)
        head = self.context["head"]
        target = self.save_files(self.main, {"extra": "target moved"})
        self.git("-C", str(self.main), "-c", "user.name=Tester", "-c", "user.email=test@example.invalid",
                 "merge", "-q", "--no-ff", "reviewed", "-m", "merge")
        merged = self.git("-C", str(self.main), "rev-parse", "HEAD")
        (self.base/"tip").write_text(merged)
        pr = dict(number=17, state="closed", merged_at="now", merge_commit_sha=merged,
                  head=dict(ref="reviewed", sha=head, repo=dict(full_name="example/demo")),
                  base=dict(ref="main", repo=dict(full_name="example/demo")))
        (self.base/"pr").write_text(json.dumps(pr))
        req = dict(self.landing(41, self.root), pr=17, merge=merged)
        req["review"] = {k:self.context[k] for k in ("head", "tree", "target", "branch")}
        self.run_gate("land", req, ok=False)
        tree = self.git("rev-parse", merged+"^{tree}")
        context = dict(self.context, target=target, tree=tree, merged=merged, pr=17)
        start = dict(data, context=context, handoff=self.comment(1), request="actual", origin=self.base_sha)
        report = self.observed(start, ["PASS", "PASS"], old=[2])
        update = self.comparison(done=1, method="pr", report=report)
        update.pop("guess")
        update["checked_comments"] = data["checked_comments"]+[report["comment"]]
        self.run_gate("seal_pass", update)
        req["review"].update(tree=tree, target=target)
        self.assertTrue(self.run_gate("land", req)["run"])

    def test_bound_pr(self):
        data = self.final_review("pr")
        self.fake_push()
        head = self.context["head"]
        self.gh.write_text(self.gh.read_text().replace(
            "if payload:", """if endpoint.endswith("/pulls") or "PATCH" in args:
    result = json.loads((base / "pr").read_text())
elif payload:"""))
        self.gh.write_text(self.gh.read_text().replace(
            'elif "/commits/" in endpoint:', 'elif endpoint.endswith("/commits/reviewed"): result = {"sha": "'+head+'"}\nelif "/commits/" in endpoint:'))
        pr = dict(number=17, state="open", merged_at=None,
                  head=dict(ref="reviewed", sha=head, repo=dict(full_name="example/demo")),
                  base=dict(ref="main", repo=dict(full_name="example/demo")))
        (self.base/"pr").write_text(json.dumps(pr))
        create = dict(action="pr", head="reviewed", base="main", title="Test", body="Ready")
        edit = dict(action="edit-pr", number=17, title="Updated")
        self.run_gate("bind_work", dict(role="A", ticket=self.ticket))
        push = dict(head=head, branch="reviewed")
        self.publish("push", push)
        self.assertFalse((self.base/"pushes").exists())
        self.publish("github", create, root=self.main)
        self.publish("github", edit, root=self.main)
        self.assertFalse(any("PATCH" in a or "POST" in a for a, _ in self.requests()))
        self.run_gate("seal_pass", data)
        (self.base/"fail").touch()
        self.publish("push", push)
        self.assertEqual(len((self.base/"pushes").read_text().splitlines()), 1)
        self.publish("github", create, ok=True)
        self.publish("github", edit, ok=True, root=self.main)
        pending = dict(ticket=self.ticket, worker="41", source="checked", result="waiting_pr",
                       head=head, pr=17)
        self.run_gate("deliver", pending, root=self.main)
        (self.base/"tip").write_text("b"*40)
        self.publish("github", edit)
        self.publish("push", push)
        self.assertEqual(len((self.base/"pushes").read_text().splitlines()), 1)
        pr.update(merged_at="now", state="closed", merge_commit_sha=head)
        (self.base/"pr").write_text(json.dumps(pr))
        self.git("-C", str(self.main), "merge", "--ff-only", "reviewed")
        tip = self.save_files(self.main, {"later": "unrelated"})
        (self.base/"tip").write_text(tip)
        req = dict(self.landing(41, self.root), pr=17, merge=head)
        req["review"] = {k:self.context[k] for k in ("head", "tree", "target", "branch")}
        self.assertTrue(self.run_gate("land", req)["run"])
        self.run_gate("reconcile", req)
        self.update_first(state="closed")
        self.run_gate("deliver", dict(pending, result="closed", merge=head), root=self.main)

    def test_waiting_pass_replaced(self):
        self.start_main()
        current, self.cli = self.cli, self.previous_cli()
        self.remote.write_text(json.dumps([dict(number=7, title="old", body="old", state="open")]))
        draft = self.start_draft()
        targets = dict(roles=draft["roles"], families=draft["families"])
        self.run_gate("direct", dict(issue=7, reply="go", source="s", targets=targets, worker="7"))
        self.cli = current
        data = self.final_review()
        self.run_gate("seal_pass", data)
        older = self.topic("older", {"older": "legacy"})
        owner = self.landing(7, older)
        self.assertTrue(self.run_gate("land", owner, root=older)["run"])
        request = self.landing(41, self.root)
        self.assertEqual(self.run_gate("land", request)["state"], "waiting")
        start = dict(data, request="replacement", context=self.context, origin=self.base_sha,
                     invalidated="verified withdrawal", handoff=data["review"]["handoff"])
        self.run_gate("review_open", start)
        self.run_gate("land", request, ok=False)
        proof = dict(attempt=None, exited=True, failed="withdrawn before merge")
        self.assertEqual(self.run_gate("withdraw_land", dict(request=request, proof=proof))["state"], "stale")
        self.assertFalse(self.run_gate("land", owner, root=older)["run"])

    def test_superseded_retry(self):
        data = self.start_delivery()
        (self.base/"fail").touch()
        self.interrupted_push()
        step = self.run_gate("land", self.a, root=self.one)
        proof = dict(attempt=step["attempt"], exited=True, failed="rejected", verified="tests")
        retry = dict(request=self.a, proof=proof)
        start = dict(data, request="replacement", context=self.context, origin=self.base_sha,
                     invalidated="verified withdrawal", handoff=data["review"]["handoff"])
        self.assertEqual(self.run_gate("review_open", start, root=self.one)["state"], "opened")
        self.run_gate("retry_push", retry, root=self.one, ok=False)
        self.interrupted_push()
        self.assertEqual(len((self.base/"pushes").read_text().splitlines()), 1)
        self.git("branch", "-m", "preserved")
        self.git("switch", "-q", "-c", "main", self.base_sha)
        self.assertEqual(self.run_gate("withdraw_land", retry, root=self.one)["state"], "stale")
        self.run_gate("land", dict(self.a, wait="new", source="copied"), root=self.one, ok=False)

    def test_retry_sealed_push(self):
        data = self.start_delivery()
        self.update_first(comments=3)
        self.interrupted_push()
        self.assertFalse((self.base/"pushes").exists())
        self.update_first(comments=2)
        (self.base/"fail").touch()
        self.interrupted_push()
        status = self.run_gate("land", self.a, root=self.one)
        proof = dict(attempt=status["attempt"], exited=True, failed="confirmed rejection")
        retry = dict(request=self.a, proof=proof)
        self.run_gate("retry_push", retry, root=self.one, ok=False)
        proof["verified"] = "checks repeated"
        self.assertTrue(self.run_gate("retry_push", retry, root=self.one)["run"])
        self.interrupted_push()
        proof["attempt"] = self.run_gate("land", self.a, root=self.one)["attempt"]
        self.run_gate("retry_push", retry, root=self.one, ok=False)
        self.assertEqual(len((self.base/"pushes").read_text().splitlines()), 2)

    def test_delivered_after_cleanup(self):
        data = self.start_delivery()
        self.interrupted_push()
        self.interrupted_push()
        self.assertEqual(len((self.base/"pushes").read_text().splitlines()), 1)
        self.run_gate("reconcile", self.a, root=self.one)
        self.git("worktree", "remove", str(self.one))
        self.update_first(state="closed")
        head = self.a["review"]["head"]
        done = dict(ticket=self.ticket, worker="41", result="closed", source="done", head=head, merge=head)
        self.update_first(comments=3)
        self.run_gate("deliver", done, ok=False)
        checked = data["checked_comments"]+[self.comment(3, "cleanup done")]
        (self.base/"comments").write_text(json.dumps(checked))
        ack = dict(role="A", ticket=self.ticket, source="verified unrelated", checked_comments=checked,
                   round=data["review"]["round"])
        self.run_gate("ack_comments", dict(ack, round="other"), ok=False)
        self.run_gate("ack_comments", ack)
        self.assertEqual(self.run_gate("deliver", done)["state"], "delivered")

    def test_direct_in_sequence(self):
        # A dispatcher starts unmarked issues one by one, each worker claiming its own with direct.
        self.start_delivery()
        self.interrupted_push()
        self.run_gate("reconcile", self.a, root=self.one)
        self.update_first(state="closed")
        head = self.a["review"]["head"]
        done = dict(ticket=self.ticket, worker="41", result="closed", source="done", head=head, merge=head)
        self.assertEqual(self.run_gate("deliver", done)["state"], "delivered")
        issues = json.loads(self.remote.read_text())
        self.remote.write_text(json.dumps(issues + [dict(number=42, title="next", body="test", state="open")]))
        self.assertEqual(self.run_gate("preflight", dict(issues=[41, 42]), ok=False)["stop"], "check_original")
        self.assertEqual(self.run_gate("preflight", dict(issues=[42]))["checked"], [42])
        second = self.run_gate("direct", dict(targets=self.targets, issue=42, reply="go",
                                              source="checked", worker="42"))
        self.assertEqual((second["begin"], second["send"], second["flow"]), (True, False, 2))
        topic = self.topic("second", {"second": "change"})
        bound = self.run_gate("bind_work", dict(ticket=second["ticket"], role="A"), root=topic)
        self.assertEqual(bound, dict(state="bound"))

    def test_resent_end_after_delivery(self):
        # A delivered issue stays closed to ended_unavailable, even from its original worker.
        self.start_delivery()
        self.interrupted_push()
        self.run_gate("reconcile", self.a, root=self.one)
        self.update_first(state="closed")
        head = self.a["review"]["head"]
        done = dict(ticket=self.ticket, worker="41", result="closed", source="done", head=head, merge=head)
        self.assertEqual(self.run_gate("deliver", done)["state"], "delivered")
        ended = dict(ticket=self.ticket, worker="41", source="end-check", state="ended_unavailable",
                     check=self.exit_check())
        self.assertEqual(self.run_gate("receipt", ended, ok=False)["stop"], "wrong_worker")

    def test_direct_resume_after_holder_ended(self):
        # A dispatcher worker continuing a claimed issue whose original A has ended uses resume, not direct.
        self.bound_topic()
        ended = dict(ticket=self.ticket, worker="41", source="end-check", state="ended_unavailable",
                     check=self.exit_check())
        self.assertEqual(self.run_gate("receipt", ended)["state"], "ended")
        # Interrupted after the receipt: lookup is ended, and resending the same end only reports it.
        seen = self.run_gate("lookup", dict(issue=41))
        self.assertEqual((seen["state"], seen["ticket"]), ("ended", self.ticket))
        ledger = self.main / ".git/gate-workflow/operations.sqlite3"
        before = ledger.read_bytes()
        unchecked = {key: value for key, value in ended.items() if key != "check"}
        for retry in (ended, dict(ended, source="end-check-2"), unchecked):
            self.assertEqual(self.run_gate("receipt", retry), dict(seen, notify=[]))
        self.assertIn("missing_text", json.dumps(self.run_gate("receipt", dict(ended, source=""), ok=False)))
        self.assertEqual(ledger.read_bytes(), before)
        self.assertEqual(self.run_gate("lookup", dict(issue=41)), seen)
        again = self.run_gate("direct", dict(targets=self.targets, issue=41, reply="continue",
                                             source="checked", worker="new"))
        self.assertEqual((again["state"], again["begin"]), ("ended", False))
        resumed = self.run_gate("resume", dict(ticket=self.ticket, targets=self.targets,
                                               source="checked", worker="new"))
        self.assertEqual((resumed["state"], resumed["begin"], resumed["send"], resumed["flow"]),
                         ("claimed", True, False, 2))
        self.assertNotEqual(resumed["ticket"]["attempt"], self.ticket["attempt"])
        bound = self.run_gate("bind_work", dict(ticket=resumed["ticket"], role="A"))
        self.assertEqual(bound, dict(state="bound"))

    def test_resent_end_stays_narrow(self):
        # Only the original worker resending ended_unavailable on the current ticket is let through.
        self.bound_topic()
        ended = dict(ticket=self.ticket, worker="41", source="checked", state="ended_unavailable",
                     check=self.exit_check())
        self.assertEqual(self.run_gate("receipt", ended, ok=False)["stop"], "unknown_worker")
        ended["source"] = "end-check"
        self.assertEqual(self.run_gate("receipt", ended)["state"], "ended")
        refused = [dict(ended, worker="other"),
                   dict(ticket=self.ticket, worker="41", source="ready-check", state="ready")]
        for retry in refused:
            self.assertEqual(self.run_gate("receipt", retry, ok=False)["stop"], "wrong_worker")
        resumed = self.run_gate("resume", dict(ticket=self.ticket, targets=self.targets,
                                               source="checked", worker="new"))
        self.assertTrue(resumed["begin"])
        self.assertEqual(self.run_gate("receipt", ended, ok=False)["stop"], "wrong_attempt")

    def test_dispatch_then_claim_same_worker(self):
        # Recorded in TESTING.md for a later planner issue: one session dispatches and then claims.
        data = self.prepared()
        sent = self.run_gate("dispatch", data)
        self.assertTrue(sent["send"])
        claim = dict(ticket=sent["ticket"], worker="same", source="self", targets=self.targets)
        claimed = self.run_gate("claim", claim)
        self.assertEqual((claimed["begin"], claimed["send"], claimed["flow"]), (True, False, 2))
        self.assertFalse(self.run_gate("dispatch", data)["send"])

    def push_fixture(self):
        current, self.cli = self.cli, self.previous_cli()
        self.start_main()
        self.git("config", "gateworkflow.incrementalRepo", "example/demo")
        self.remote.write_text(json.dumps([dict(number=i, title="legacy", body="test", state="open")
                                           for i in [1, 2, 3]]))
        draft = self.start_draft()
        self.request = dict(reply="go", source="test",
                            targets=dict(roles=draft["roles"], families=draft["families"]))
        for i in (1, 2):
            self.run_gate("direct", dict(self.request, issue=i, worker=str(i)))
        self.fake_push()
        self.cli = current
        self.one = self.topic("one", {"one": "approved"})
        self.two = self.topic("two", {"two": "other"})
        self.a, self.b = self.landing(1, self.one), self.landing(2, self.two)
        self.interrupted_push(delivery=None)
        self.assertFalse((self.base/"pushes").exists())
        self.assertTrue(self.run_gate("land", self.a, root=self.one)["run"])
        self.assertFalse(self.run_gate("land", self.b, root=self.two)["run"])
        self.git("merge", "--ff-only", "one")

    def interrupted_push(self, **fields):
        data = dict(head=self.git("rev-parse", "HEAD"), branch="main", delivery=self.a["wait"])
        if "delivery" in fields and fields["delivery"] is None:
            del fields["delivery"], data["delivery"]
        proc = subprocess.run([sys.executable, "-B", self.cli.with_name("privacy.py"),
                               "--root", self.root, "push"], cwd=self.base, env=self.env,
                              input=json.dumps({**data, **fields}), text=True, capture_output=True)
        self.assertNotEqual(proc.returncode, 0)
        return json.loads(proc.stdout)

    def test_push_interruption(self):
        self.push_fixture()
        self.interrupted_push()
        self.assertEqual((self.base/"tip").read_text(), self.a["review"]["head"])
        self.run_gate("enqueue", dict(self.request, issue=3), ok=False)
        self.update_first(state="closed")
        report = dict(ticket=self.a["ticket"], worker="1", result="closed", source="done",
                      head=self.a["review"]["head"], merge=self.a["review"]["head"])
        self.run_gate("deliver", report, ok=False)
        watcher = dict(wait="dispatch-pause", session="scheduler")
        self.assertEqual(self.run_gate("watch_main", watcher)["state"], "waiting")
        self.interrupted_push()
        attempt = self.run_gate("land", self.a, root=self.one)["attempt"]
        recovery = dict(request=self.a, proof=dict(attempt=attempt, exited=True, failed="timeout"))
        self.run_gate("retry_push", recovery, root=self.one, ok=False)
        result = self.run_gate("reconcile", self.a, root=self.one)
        self.assertEqual(result["state"], "synced")
        self.assertEqual(result["notify"], [dict(wait=self.b["wait"], session=self.b["session"]), watcher])
        self.assertEqual(self.run_gate("watch_main", watcher)["state"], "ready")
        self.assertEqual(self.run_gate("deliver", report)["state"], "delivered")
        self.assertEqual(self.run_gate("land", self.b, root=self.two)["state"], "stale")
        self.assertTrue(self.run_gate("enqueue", dict(self.request, issue=3))["send"])
        self.assertEqual(len((self.base/"pushes").read_text().splitlines()), 1)


    def test_push_failure(self):
        self.push_fixture()
        (self.base/"fail").touch()
        self.interrupted_push(delivery="other")
        self.assertFalse((self.base/"pushes").exists())
        self.interrupted_push()
        self.assertEqual((self.base/"tip").read_text(), self.base_sha)
        self.run_gate("reconcile", self.a, root=self.one, ok=False)
        self.assertEqual(self.run_gate("land", self.b, root=self.two)["state"], "waiting")
        self.assertEqual(self.run_gate("direct", dict(self.request, issue=3, worker="3"),
                                       ok=False)["stop"], "delivery_in_progress")
        self.interrupted_push()
        self.assertEqual(len((self.base/"pushes").read_text().splitlines()), 1)

        status = self.run_gate("land", self.a, root=self.one)
        proof = dict(attempt=status["attempt"], exited=True, failed="confirmed rejection")
        recovery = dict(request=self.a, proof=proof)
        self.run_gate("retry_push", dict(recovery, proof=dict(proof, exited=False)),
                      root=self.one, ok=False)
        self.assertTrue(self.run_gate("retry_push", recovery, root=self.one)["run"])
        self.interrupted_push()
        self.run_gate("retry_push", recovery, root=self.one, ok=False)
        (self.base/"fail").unlink()
        proof["attempt"] = self.run_gate("land", self.a, root=self.one)["attempt"]
        self.assertTrue(self.run_gate("retry_push", recovery, root=self.one)["run"])
        self.interrupted_push()
        self.assertEqual(self.run_gate("reconcile", self.a, root=self.one)["state"], "synced")
        self.assertEqual(len((self.base/"pushes").read_text().splitlines()), 3)
        self.assertTrue(self.run_gate("enqueue", dict(self.request, issue=3))["send"])

    def test_withdraw_landing(self):
        self.push_fixture()
        watcher = dict(wait="paused", session="scheduler")
        self.assertEqual(self.run_gate("watch_main", watcher)["state"], "waiting")
        recovery = dict(request=self.a, proof=dict(exited=True, failed="invalid merge", attempt=None))
        self.run_gate("withdraw_land", recovery, root=self.one, ok=False)
        # Keep the failed merge on its own branch in this disposable repository.
        self.git("branch", "-m", "failed-merge")
        self.git("switch", "-q", "-c", "main", self.base_sha)
        result = self.run_gate("withdraw_land", recovery, root=self.one)
        self.assertEqual(result["state"], "stale")
        self.assertIn(watcher, result["notify"])
        self.assertTrue(self.run_gate("land", self.b, root=self.two)["run"])

    def test_bad_tree_not_pushed(self):
        self.push_fixture()
        wrong = self.save_files(self.root, {"one": "changed after review"})
        # Both parents match, only the tree is wrong.
        bad = self.git("-c", "user.name=Demo", "-c", "user.email=demo@users.noreply.github.com",
                       "commit-tree", wrong+"^{tree}", "-p", self.base_sha, "-p", "one", "-m", "bad")
        self.git("branch", "-m", "original")
        self.git("switch", "-q", "-c", "main", bad)
        self.interrupted_push()
        self.assertFalse((self.base/"pushes").exists())


    def test_landing_pr(self):
        current, self.cli = self.cli, self.previous_cli()
        self.start_main()
        info = self.prepared()
        ticket = self.run_gate("dispatch", info)["ticket"]
        worker = dict(ticket=ticket, worker="41", source="ready")
        self.run_gate("claim", dict(worker, targets=self.targets))
        self.cli = current
        folder = self.topic("pr-task", {"pr": "reviewed"})
        data = self.landing(41, folder)
        head = data["review"]["head"]
        pr = dict(number=9, state="open", head=dict(sha=head), merged_at=None,
                  base=dict(ref="main", repo=dict(full_name="example/demo")))
        (self.base/"pr").write_text(json.dumps(pr))
        self.run_gate("deliver", dict(worker, head=head, result="waiting_pr", pr=9))
        update = dict(data, pr=9, merge=head)
        self.run_gate("land", update, root=folder, ok=False)
        pr.update(state="closed", merged_at="now", merge_commit_sha=head)
        (self.base/"pr").write_text(json.dumps(pr))
        (self.base/"tip").write_text(head)
        self.assertEqual(self.run_gate("land", update, root=folder)["state"], "updating")
        self.assertEqual(self.git("rev-parse", "HEAD"), self.base_sha)
        self.git("merge", "--ff-only", head)
        self.assertEqual(self.run_gate("reconcile", update, root=folder)["state"], "synced")
        self.update_first(state="closed")
        self.assertEqual(self.run_gate("deliver", dict(worker, head=head, merge=head, pr=9,
                                                       result="closed"))["state"], "delivered")


    def test_landing_remote_advance(self):
        current, self.cli = self.cli, self.previous_cli()
        self.two_jobs()
        self.cli = current
        folder = self.topic("task", {"a": "one"})
        old = self.landing(41, folder)
        external = self.topic("remote-change", {"b": "two"})
        new = self.git("-C", str(external), "rev-parse", "HEAD")
        (self.base/"tip").write_text(new)
        self.assertEqual(self.run_gate("land", old, root=folder)["state"], "stale")
        ready = dict(self.landing(41, folder), wait="new", source="new-review")
        result = self.run_gate("land", ready, root=folder)
        self.assertTrue(result["run"])
        self.assertEqual(result["align"], new)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.base_sha)


    def exit_check(self):
        return dict(exited=True, waits=[], main=self.base_sha, remote="verified")

    def test_lost_holder(self):
        self.two_jobs()
        old = self.resource_step(41, "B", "old", "simulator")
        other = self.resource_step(43, "A", "other", "simulator")
        self.assertTrue(self.run_gate("acquire", old)["run"])
        self.assertFalse(self.run_gate("acquire", other)["run"])
        end = dict(ticket=old["ticket"], worker="41", state="ended_unavailable", source="exit")
        self.run_gate("receipt", end, ok=False)
        check = dict(exited=True, waits=["old"], main=self.base_sha, remote="verified")
        for wrong in [dict(exited=False), dict(waits=[]), dict(main="a"*40), dict(remote="")]:
            self.run_gate("receipt", dict(end, check=dict(check, **wrong)), ok=False)
            self.assertFalse(self.run_gate("acquire", other)["run"])
        result = self.run_gate("receipt", dict(end, check=check))
        self.assertEqual(result["notify"], [dict(wait="other", session=other["session"])])
        before = self.database().read_bytes()
        resent = self.run_gate("receipt", dict(end, source="exit-again", check=check))
        self.assertEqual((resent["state"], resent["notify"]), ("ended", []))
        self.assertEqual(self.database().read_bytes(), before)
        self.assertTrue(self.run_gate("acquire", other)["run"])
        resume = dict(ticket=old["ticket"], targets=self.targets, source="again", worker="new")
        self.assertTrue(self.run_gate("resume", resume)["begin"])
        self.run_gate("receipt", dict(end, check=check), ok=False)
        self.run_gate("release", old, ok=False)
        fresh = self.resource_step(41, "B", "fresh", "simulator")
        self.assertFalse(self.run_gate("acquire", fresh)["run"])
        self.run_gate("release", other)
        self.assertTrue(self.run_gate("acquire", fresh)["run"])


    def test_withdraw_wait(self):
        self.two_jobs()
        owner = self.resource_step(41, "A", "first", "simulator")
        waiting = self.resource_step(43, "B", "second", "simulator", "database")
        next_step = self.resource_step(41, "B", "third", "database")
        self.assertTrue(self.run_gate("acquire", owner)["run"])
        self.assertFalse(self.run_gate("acquire", waiting)["run"])
        self.assertFalse(self.run_gate("acquire", next_step)["run"])
        self.assertEqual(self.run_gate("release", waiting)["notify"][0]["wait"], "third")
        self.assertFalse(self.run_gate("acquire", waiting)["run"])
        self.assertTrue(self.run_gate("acquire", next_step)["run"])
        mixed = self.resource_step(43, "A", "mixed", "reviewer", "browser")
        self.run_gate("acquire", mixed, ok=False)

    def test_resumed_watch(self):
        current, self.cli = self.cli, self.previous_cli()
        self.two_jobs()
        self.cli = current
        ticket = self.run_gate("lookup", dict(issue=41))["ticket"]
        watch = dict(ticket=ticket, session="waiting", wait="watch")
        self.run_gate("watch", watch)
        end = dict(ticket=ticket, worker="41", state="ended_unavailable", source="exit")
        self.run_gate("receipt", dict(end, check=self.exit_check()))
        payload = dict(ticket=ticket, targets=self.targets, source="again")
        new = self.run_gate("resume", payload)["ticket"]
        self.run_gate("claim", dict(payload, ticket=new, worker="41"), ok=False)
        self.run_gate("claim", dict(payload, ticket=new, worker="new"))
        self.update_first(state="closed")
        merge = self.commit("new")
        (self.base/"tip").write_text(merge)
        report = dict(ticket=new, worker="new", head=merge, merge=merge, source="close", result="closed")
        step = self.resource_step(41, "A", "held", "browser")
        self.run_gate("acquire", step)
        self.run_gate("deliver", report, ok=False)
        self.run_gate("release", step)
        self.assertEqual(self.run_gate("deliver", report)["notify"][0]["wait"], "watch")
        self.assertEqual(self.run_gate("watch", watch)["state"], "delivered")

    def test_layout(self):
        plan = self.run_gate("show", self.batch())
        self.assertIn("2. 交付 2", plan["summary"])
        self.assertIn("前置 1", plan["summary"])
        for i, issue in enumerate(plan["issues"], 1):
            self.assertTrue(issue["body"].endswith(f"計畫 {plan['id']} / v1 / {i}"))
        for bad in [dict(number=1), dict(number=True), dict(depends=[2]), dict(depends=[3]),
                    dict(depends=[4]), dict(depends=[1, 1]), dict(depends=[True]),
                    dict(method="guess")]:
            draft = self.batch()
            draft["issues"][1].update(bad)
            self.run_gate("show", draft, ok=False)
        cycle = self.batch()
        cycle["issues"][0]["depends"] = [2]
        self.run_gate("show", cycle, ok=False)
        self.assertFalse(self.requests())

    def batch_confirm(self, draft, mode="start"):
        plan = self.run_gate("show", draft)
        self.run_gate("confirm", dict(plan=plan, mode=mode, reply="whole-plan"))
        self.targets = dict(roles=plan["roles"], families=plan["families"])
        self.first = dict(issue=41, targets=self.targets, source="env", plan=plan)
        return dict(plan=plan)

    def test_partial_batch(self):
        data = self.batch_confirm(self.batch())
        first = self.run_gate("step", data)
        self.assertEqual(len(self.posts()), 1)
        self.assertFalse(first["verified"])
        self.run_gate("step", data, LATE="1", ok=False)
        self.run_gate("dispatch", self.first, ok=False)
        saved = json.loads(self.remote.read_text())
        self.assertEqual(len(saved), 2)
        self.remote.write_text(json.dumps(saved[:1]))
        pending = self.run_gate("step", data, ok=False)
        self.assertEqual(pending["ordinal"], 2)
        self.assertEqual(len(self.posts()), 2)
        self.remote.write_text(json.dumps(saved))
        result = self.run_gate("step", data)
        self.assertEqual(result["items"][1]["issue"], 42)
        self.assertEqual(len(self.posts()), 2)
        result = self.run_gate("step", data)
        self.assertEqual([x["issue"] for x in result["items"]], [41, 42, 43])
        self.assertTrue(result["verified"])
        self.assertEqual(self.run_gate("step", data), result)
        self.assertEqual(len(self.posts()), 3)

    def test_recover_batch(self):
        draft = self.batch()
        data = self.batch_confirm(draft, "create")
        self.run_gate("step", data)
        self.run_gate("step", data, LOST="1", ok=False)
        self.run_gate("revise", dict(data, draft=self.batch(2)), ok=False)
        self.database().unlink()
        revised = self.run_gate("recover", dict(data, draft=draft))
        self.assertEqual(revised["issues"][0], data["plan"]["issues"][0])
        self.assertIn("已建 v1", revised["summary"])
        self.assertEqual(revised["version"], 2)
        payload = dict(plan=revised)
        self.run_gate("step", payload, ok=False)
        result = self.approve(revised)
        self.assertEqual(result["items"][0]["issue"], 41)
        permit = self.run_gate("step", payload, ok=False)
        self.assertEqual(permit["process"], "unknown")
        self.assertEqual(permit["ordinal"], 2)
        self.run_gate("retry", dict(payload, permit=permit, accept=permit["risk"], reply="new"))
        self.assertEqual(self.run_gate("step", payload, ok=False)["ordinal"], 3)
        self.assertEqual(len(self.posts()), 3)

    def test_batch_revision(self):
        draft = self.batch(2)
        data = self.batch_confirm(draft, "create")
        self.run_gate("step", data)
        draft["issues"][1]["title"] = "改標題"
        plan = self.run_gate("revise", dict(data, draft=draft))
        self.assertEqual(plan["issues"][0], data["plan"]["issues"][0])
        self.run_gate("step", data, ok=False)
        self.approve(plan)
        self.assertTrue(self.run_gate("step", dict(plan=plan))["verified"])
        self.assertEqual(len(self.posts()), 2)
        self.run_gate("dispatch", dict(self.first, plan=plan), ok=False)

    def start_main(self):
        self.git("symbolic-ref", "HEAD", "refs/heads/main")
        self.base_sha = self.commit("initial")
        (self.base / "tip").write_text(self.base_sha)

    def test_dispatch_before_last_issue_is_sent(self):
        self.start_main()
        data = self.batch_confirm(self.batch(3))
        self.run_gate("step", data)
        result = self.run_gate("step", data)
        self.assertEqual([item["state"] for item in result["items"]],
                         ["verified", "verified", "unsent"])
        self.assertEqual(self.run_gate("dispatch", self.first, ok=False)["stop"], "out_of_order")
        self.assertEqual(self.run_gate("lookup", dict(issue=41))["state"], "idle")
        self.run_gate("step", data)
        self.assertTrue(self.run_gate("dispatch", self.first)["send"])

    def built(self, method="merge"):
        self.start_main()
        draft = self.batch(2)
        draft["issues"][0]["method"] = method
        self.data = self.batch_confirm(draft)
        for _ in draft["issues"]:
            self.run_gate("step", self.data)
        self.second = dict(self.first, issue=42)
        self.manual = dict(issue=42, targets=self.targets, reply="new-start", source="checked")

    def test_in_order(self):
        self.built()
        self.run_gate("dispatch", self.second, ok=False)
        self.run_gate("direct", dict(self.manual, worker="local"), ok=False)
        self.run_gate("enqueue", self.manual, ok=False)
        self.assertEqual(self.run_gate("next", self.data)["issue"], 41)
        first = self.run_gate("dispatch", self.first)
        self.assertTrue(first["send"])
        self.assertEqual(self.run_gate("next", self.data)["action"], "wait")
        self.run_gate("dispatch", self.second, ok=False)
        self.assertFalse(self.run_gate("dispatch", self.first)["send"])
        self.run_gate("preflight", dict(issues=[42, 41]), ok=False)

    def commit(self, message):
        self.git("-c", "user.name=Tester", "-c", "user.email=test@example.invalid",
                 "commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def worked(self, method="merge"):
        current = self.cli
        if current.name == "gate.py":
            self.cli = self.previous_cli()
        self.built(method)
        ticket = self.run_gate("dispatch", self.first)["ticket"]
        self.worker = dict(ticket=ticket, worker="first-worker", source="runtime")
        self.run_gate("claim", dict(self.worker, targets=self.targets))
        self.cli = current
        self.git("switch", "-q", "-c", "work")
        self.head = self.commit("result")
        self.git("switch", "-q", "main")
        self.git("-c", "user.name=Tester", "-c", "user.email=test@example.invalid",
                 "merge", "-q", "--no-ff", "work", "-m", "deliver")
        self.merge = self.git("rev-parse", "HEAD")
        (self.base / "tip").write_text(self.merge)
        self.report = dict(self.worker, result="closed", source="worker-done",
                           head=self.head, merge=self.merge)

    def update_first(self, **values):
        issues = json.loads(self.remote.read_text())
        issues[0].update(values)
        self.remote.write_text(json.dumps(issues))

    def single_report(self):
        current, self.cli = self.cli, self.previous_cli()
        self.start_main()
        data = self.prepared()
        self.data = dict(plan=data["plan"])
        ticket = self.run_gate("dispatch", data)["ticket"]
        worker = dict(ticket=ticket, worker="original", source="runtime")
        self.run_gate("claim", dict(worker, targets=self.targets))
        self.cli = current
        head = self.commit("result")
        (self.base/"tip").write_text(head)
        return dict(worker, result="closed", head=head, merge=head)

    def test_single_delivery_pending_manual(self):
        report = self.single_report()
        self.update_first(body="## 人工確認\n- [ ] G1-AC1 手感\n\n" +
                          self.data["plan"]["issues"][0]["body"])
        self.assertEqual(self.run_gate("next", self.data)["action"], "wait")
        self.assertEqual(self.run_gate("deliver", report)["state"], "delivered")
        self.assertEqual(self.run_gate("next", self.data)["action"], "complete")
        self.assertEqual(self.run_gate("deliver", report, ok=False)["stop"], "wrong_attempt")
        self.assertEqual(len(self.posts()), 1)

    def test_single_delivery_checks_evidence(self):
        report = self.single_report()
        self.assertEqual(self.run_gate("deliver", report, ok=False)["stop"], "closure_mismatch")
        self.update_first(state="closed")
        (self.base/"tip").write_text(self.base_sha)
        self.assertEqual(self.run_gate("deliver", report, ok=False)["stop"], "main_not_current")
        (self.base/"tip").write_text(report["head"])
        previous = self.change(body="missing marker")
        self.assertEqual(self.run_gate("deliver", report, ok=False)["stop"], "missing_mapping")
        self.change(**previous)
        self.assertEqual(self.run_gate("deliver", report)["state"], "delivered")

    def test_single_delivery_pr(self):
        report = self.single_report()
        pr = dict(number=9, state="open", head=dict(sha=report["head"]), merged_at=None,
                  base=dict(ref="main", repo=dict(full_name="example/demo")))
        pr_file = self.base/"pr"
        pr_file.write_text(json.dumps(pr))
        pending = dict(report, result="waiting_pr", pr=9, merge=None)
        self.assertEqual(self.run_gate("deliver", pending)["state"], "waiting_pr")
        self.assertEqual(self.run_gate("deliver", report, ok=False)["stop"], "changed_handoff")
        self.update_first(state="closed")
        done = dict(report, pr=9)
        self.assertEqual(self.run_gate("deliver", done, ok=False)["stop"], "not_merged")
        pr_file.write_text(json.dumps(dict(pr, state="closed", merged_at="now",
                                           merge_commit_sha=report["merge"])))
        self.assertEqual(self.run_gate("deliver", done)["state"], "delivered")

    def test_delivery(self):
        self.worked()
        self.update_first(state="closed")
        self.assertEqual(self.run_gate("deliver", dict(self.report, pr=9), ok=False)["stop"], "wrong_method")
        self.run_gate("dispatch", self.second, ok=False)
        for change in [dict(worker="wrong"), dict(result="succeeded"), dict(merge=self.base_sha),
                       dict(head=self.base_sha), dict(source="")]:
            self.run_gate("deliver", dict(self.report, **change), ok=False)
        dirt = self.root / "untracked"
        dirt.touch()
        self.run_gate("deliver", self.report, ok=False)
        dirt.unlink()
        (self.base / "tip").write_text(self.base_sha)
        self.run_gate("deliver", self.report, ok=False)
        (self.base / "tip").write_text(self.merge)
        self.assertEqual(self.run_gate("deliver", self.report)["state"], "delivered")
        self.assertEqual(self.run_gate("next", self.data)["issue"], 42)
        self.run_gate("receipt", dict(self.worker, state="ended_unavailable"), ok=False)
        dirt.touch()
        self.run_gate("dispatch", self.second, ok=False)
        dirt.unlink()
        sent = self.run_gate("dispatch", self.second)
        self.assertTrue(sent["send"])
        self.assertEqual(sent["ticket"]["requires"],
                         [dict(ordinal=1, issue=41, merge=self.merge)])

    def test_delivery_outside_main(self):
        self.worked()
        self.update_first(state="closed")
        self.git("switch", "-q", "-c", "side", self.base_sha)
        self.git("-c", "user.name=Tester", "-c", "user.email=test@example.invalid",
                 "merge", "-q", "--no-ff", "work", "-m", "separate delivery")
        side = self.git("rev-parse", "HEAD")
        self.git("switch", "-q", "main")
        self.assertNotEqual(side, self.merge)
        self.assertEqual(self.git("rev-parse", side+"^2"), self.head)
        self.run_gate("deliver", dict(self.report, merge=side), ok=False)
        self.assertEqual(self.run_gate("next", self.data)["action"], "wait")
        self.assertEqual(self.run_gate("deliver", self.report)["state"], "delivered")

    def test_pr_and_manual(self):
        self.worked("pr")
        pr = dict(number=9, state="open", head=dict(sha=self.head), merged_at=None,
                  base=dict(ref="main", repo=dict(full_name="example/demo")))
        pr_file = self.base / "pr"
        pr_file.write_text(json.dumps(pr))
        pending = dict(self.worker, source="handoff", result="waiting_pr", head=self.head, pr=9)
        self.assertEqual(self.run_gate("deliver", pending)["state"], "waiting_pr")
        self.assertEqual(self.run_gate("next", self.data)["action"], "wait")
        self.run_gate("dispatch", self.second, ok=False)
        done = dict(self.report, pr=9)
        self.run_gate("deliver", done, ok=False)
        pr.update(state="closed", merged_at="now", merge_commit_sha=self.base_sha)
        self.update_first(state="closed")
        pr_file.write_text(json.dumps(pr))
        self.assertEqual(self.run_gate("deliver", done, ok=False)["stop"], "not_merged")
        pr["merge_commit_sha"] = self.merge
        pr_file.write_text(json.dumps(dict(pr, head=dict(sha=self.base_sha))))
        self.assertEqual(self.run_gate("deliver", done, ok=False)["stop"], "pr_mismatch")
        pr_file.write_text(json.dumps(pr))
        self.update_first(state="open")
        self.assertEqual(self.run_gate("deliver", done, ok=False)["stop"], "closure_mismatch")
        self.update_first(body="## 人工確認\n- [ ] G1-AC2 易讀性\n\n" +
                          self.data["plan"]["issues"][0]["body"])
        self.run_gate("deliver", done)
        self.assertEqual(self.run_gate("next", self.data)["issue"], 42)
        self.assertTrue(self.run_gate("direct", dict(self.manual, worker="local"))["begin"])
        self.assertEqual(len(self.posts()), 2)

    def test_prerequisites(self):
        self.worked()
        self.update_first(state="closed")
        self.run_gate("deliver", self.report)
        saved = json.loads(self.remote.read_text())
        for issues in (saved[1:], saved+[dict(saved[0], number=44)],
                       [dict(saved[0], body=saved[0]["body"].replace("v1", "v9")), saved[1]]):
            self.remote.write_text(json.dumps(issues))
            self.run_gate("dispatch", self.second, ok=False)
        self.remote.write_text(json.dumps(saved))
        result = self.run_gate("enqueue", self.manual)
        ticket = result["ticket"]
        other = dict(ticket=ticket, worker="worker-2", source="runtime", targets=self.targets)
        bad = [dict(ticket["requires"][0], merge=self.head)]
        self.run_gate("claim", dict(other, ticket=dict(ticket, requires=bad)), ok=False)
        self.remote.write_text(json.dumps(saved[1:]))
        self.run_gate("claim", other, ok=False)
        self.remote.write_text(json.dumps(saved))
        self.assertTrue(self.run_gate("claim", other)["begin"])
        self.remote.write_text(json.dumps([saved[0], dict(saved[1], state="closed")]))
        head = self.commit("second")
        (self.base / "tip").write_text(head)
        self.run_gate("deliver", dict(ticket=ticket, worker="worker-2", source="closed-2",
                                     result="closed", head=head, merge=head), ok=False)
        self.assertEqual(self.run_gate("next", self.data)["action"], "wait")
        self.assertEqual(len(self.posts()), 2)

    def test_mixed(self):
        self.built()
        items = json.loads(self.remote.read_text())
        self.remote.write_text(json.dumps(items+[dict(number=6, body="old", state="open")]))
        self.run_gate("preflight", dict(issues=[6, 41]))
        self.run_gate("dispatch", self.first)
        self.run_gate("preflight", dict(issues=[6, 41]), ok=False)
        self.assertEqual(len(self.posts()), 2)

    def test_first_dispatch_needs_main(self):
        self.built()
        (self.root / "local-change").touch()
        self.run_gate("dispatch", self.first, ok=False)
        self.assertEqual(self.run_gate("lookup", dict(issue=41))["state"], "idle")

    def review_start(self):
        # Keep the previous advisory replay suite on jobs claimed before enforcement.
        current = self.cli
        if current.name == "gate.py":
            self.cli = self.previous_cli()
        self.two_jobs()
        self.cli = current
        self.ticket = self.run_gate("lookup", dict(issue=41))["ticket"]
        self.context = dict(issue=41, gate=1, worktree=str(self.root),
                            head=self.git("rev-parse", "HEAD"), handoff=1,
                            bases=dict(gate="a"*40))
        return dict(ticket=self.ticket, role="A", request="first", context=self.context,
                    handoff=self.comment(1))

    def test_review_round(self):
        start = self.review_start()
        first = self.run_gate("review_open", start)
        self.assertEqual(first, self.run_gate("review_open", start))
        self.assertNotEqual(first["round"], self.run_gate(
            "review_open", dict(start, request="retry"))["round"])
        for change in [dict(ticket=dict(self.ticket, attempt="old")),
                       dict(context=dict(self.context, gate=2)), dict(role="B")]:
            self.assertEqual(self.run_gate("review_open", dict(start, **change))["state"], "pending")

    def ready_request(self, start):
        token = self.run_gate("review_open", start)["round"]
        receipt = dict(environment="orca", dispatch="ctx_"+token, ready="ready-"+token,
                       worker="reviewer", targets=self.targets)
        return dict(ticket=self.ticket, role="A", round=token,
                    context=start["context"], receipt=receipt, handoff=start["handoff"])

    def test_review_receipt(self):
        ready = self.ready_request(self.review_start())
        receipt = ready["receipt"]
        for change in [dict(dispatch="41"), dict(worker="41"), dict(ready=""),
                       dict(targets=dict(self.targets, families=dict(A="gpt", B="gemini")))]:
            self.assertEqual(self.run_gate("review_ready", dict(
                ready, receipt=dict(receipt, **change)))["state"], "pending")
        self.assertEqual(self.run_gate("review_ready", ready)["state"], "ready")
        self.assertEqual(self.run_gate("review_ready", dict(
            ready, receipt=dict(receipt, worker="another")))["state"], "pending")
        other = self.ready_request(dict(ready, request="new"))
        other["receipt"]["dispatch"] = receipt["dispatch"]
        self.assertEqual(self.run_gate("review_ready", other)["state"], "pending")
        other["receipt"].update(environment="local", dispatch="launch", ready="started")
        self.assertEqual(self.run_gate("review_ready", other)["state"], "ready")

    def review_report(self, start, verdict="REWORK", old=()):
        ready = self.ready_request(start)
        self.assertEqual(self.run_gate("review_ready", ready)["state"], "ready")
        ids = [*old, 2 + len(old)]
        rows = [self.comment(1)] + [self.comment(i, "結論 " + str(i)) for i in ids]
        self.discussion(rows)
        if "plan" in start:
            self.body = start["body"]
            self.update_first(body=self.body)
        report = dict(context=start["context"], worker="reviewer", targets=self.targets,
                      dispatch=ready["receipt"]["dispatch"], independent=True,
                      scopes={k: dict(verdict=verdict, cases={"G1-AC1": "fail"},
                                      evidence="test-1") for k in start["context"]["bases"]})
        return dict(ready, report=report, body=self.body, comment=rows[-1], history=ids,
                    handoff=rows[0], current=True)

    def test_review_count(self):
        start = self.review_start()
        self.context.update(branch="main", target=self.base_sha,
                            tree=self.git("rev-parse", "HEAD^{tree}"))
        self.context["bases"]["integration"] = self.base_sha
        first = self.review_report(start)
        result = self.run_gate("review_record", first)
        self.assertEqual(result, dict(state="recorded", returns=1, reworks=1))
        self.assertEqual(self.run_gate("review_record", first), result)
        context = dict(self.context, head=self.commit("fix"))
        second = self.review_report(dict(start, request="second", context=context), "TRIM", [2])
        second["report"]["scopes"]["integration"]["verdict"] = "驗收受阻"
        self.assertEqual(self.run_gate("review_record", second),
                         dict(state="recorded", returns=2, reworks=1))
        third = self.review_report(dict(start, request="third", context=context), "PASS", [2, 3])
        for item in third["report"]["scopes"].values():
            item["cases"]["G1-AC1"] = "pass"
        self.assertEqual(self.run_gate("review_record", third),
                         dict(state="recorded", returns=0, reworks=0))

    def test_review_history_integrity(self):
        start = self.review_start()
        first = self.review_report(start)
        report = first["report"]
        for changed in [dict(worker="other"), dict(dispatch="ctx_other"),
                        dict(context=dict(self.context, head="f"*40)), dict(scopes={})]:
            self.assertEqual(self.run_gate("review_record", dict(
                first, report=dict(report, **changed)))["state"], "pending")
        for bad in [dict(history=[9, 2]), dict(round="forged"), dict(comment=self.comment(2)),
                    dict(receipt=dict(first["receipt"], ready="other"))]:
            self.assertEqual(self.run_gate("review_record", dict(first, **bad))["state"], "pending")
        report["independent"] = False
        self.assertEqual(self.run_gate("review_record", first)["returns"], 0)
        second = self.review_report(dict(start, request="next"), old=[2])
        self.commit("changed")
        self.assertEqual(self.run_gate("review_record", second)["returns"], 0)
        self.discussion([self.comment(1), self.comment(2, "編輯"), second["comment"]])
        self.assertEqual(self.run_gate("review_record", second)["state"], "pending")

    def test_review_changed_handoff(self):
        start = self.review_start()
        first = self.review_report(start)
        first["handoff"] = self.comment(1, "改寫交接")
        self.discussion([first["handoff"], first["comment"]])
        self.assertEqual(self.run_gate("review_record", first)["state"], "pending")

    def test_review_concurrent(self):
        from concurrent.futures import ThreadPoolExecutor
        # Exercise a pre-upgrade landing while the upgraded CLI reads review history.
        current, self.cli = self.cli, self.previous_cli()
        start = self.review_start()
        self.cli = current
        first = self.review_report(start)
        topic = self.topic("other-issue", {"a": "one"})
        land = self.landing(43, topic)
        resource = self.resource_step(43, "A", "parallel", "database")
        with ThreadPoolExecutor(2) as pool:
            calls = [pool.submit(self.run_gate, "review_record", first, SLOW_REVIEW="1")
                     for _ in range(2)]
            try:
                for _ in range(150):
                    if (self.base / "reading").exists():
                        break
                    time.sleep(.02)
                self.assertTrue((self.base / "reading").exists())
                self.assertTrue(self.run_gate("acquire", resource)["run"])
                self.run_gate("release", resource)
                self.assertTrue(self.run_gate("land", land, root=topic, timeout=1)["run"])
                self.assertFalse(any(f.done() for f in calls))
            finally:
                (self.base / "continue").touch()
            for call in calls:
                self.assertEqual(call.result()["returns"], 1)
        self.assertEqual(self.run_gate("review_record", first)["returns"], 1)

    def test_review_isolation(self):
        start = self.review_start()
        storage = self.database().with_name("reviews.sqlite3")
        self.assertFalse(storage.exists())
        storage.mkdir()
        self.assertEqual(self.run_gate("review_open", start)["state"], "pending")
        step = self.resource_step(41, "A", "check", "browser")
        self.assertTrue(self.run_gate("acquire", step)["run"])
        self.run_gate("release", step)
        storage.rmdir()
        first = self.review_report(start)
        before = self.posts()
        log = self.git("log", "--all", "--format=%H")
        original = self.run_gate("lookup", dict(issue=41))
        calls = len(self.requests())
        self.assertEqual(self.run_gate("review_record", first)["returns"], 1)
        self.assertEqual(self.run_gate("lookup", dict(issue=41)), original)
        self.assertEqual(self.git("log", "--all", "--format=%H"), log)
        self.assertEqual(len(self.requests()) - calls, 3)
        self.assertEqual(self.posts(), before)
        self.assertNotIn(b"reviewer", storage.read_bytes())
        self.assertNotIn(b"test-1", storage.read_bytes())
        self.cli.with_name("reviews.py").unlink()
        self.assertEqual(self.run_gate("review_record", first)["state"], "pending")
        self.assertEqual(self.run_gate("lookup", dict(issue=41)), original)

    def test_review_stale_candidate(self):
        start = self.review_start()
        self.context.update(self.run_gate("candidate", {}))
        self.context["bases"] = dict(integration=self.base_sha)
        first = self.review_report(start)
        (self.base / "tip").write_text("b"*40)
        self.assertEqual(self.run_gate("review_record", first)["returns"], 0)

    def test_review_old_ledger(self):
        current = self.cli
        self.cli = current.with_name("previous.py")
        self.cli.write_bytes(subprocess.check_output([
            "git", "-C", str(SKILL), "show",
            "e5a3e58bc9b41068a4d45301e705849aeb48aec0:skills/gate-workflow/scripts/gate.py"]))
        start = self.review_start()
        original = self.run_gate("lookup", dict(issue=41))
        self.cli = current
        self.assertEqual(self.run_gate("review_open", start)["state"], "opened")
        self.assertEqual(self.run_gate("lookup", dict(issue=41)), dict(original, flow=1))
        self.assertFalse(self.run_gate("dispatch", self.first)["send"])

    def test_review_redispatch(self):
        start = self.review_start()
        lost = self.ready_request(start)
        self.assertEqual(self.run_gate("review_ready", lost)["state"], "ready")
        replacement = dict(start, request="second", replaces=dict(
            round=lost["round"], receipt=lost["receipt"], source="confirmed ended"))
        first = self.review_report(replacement)
        self.assertEqual(self.run_gate("review_record", first)["returns"], 1)
        context = dict(self.context, head=self.commit("fix"))
        unused = dict(start, request="third", context=context)
        token = self.run_gate("review_open", unused)["round"]
        fourth = dict(unused, request="fourth", replaces=dict(
            round=token, receipt=None, source="confirmed no launch"))
        second = self.review_report(fourth, old=[2])
        self.assertEqual(self.run_gate("review_record", second)["reworks"], 2)
        self.assertEqual(self.run_gate("review_open", fourth)["round"], second["round"])
        self.assertEqual(self.run_gate("review_ready", dict(lost, round=token, context=context))["state"],
                         "pending")

    def test_review_unconfirmed_loss(self):
        start = self.review_start()
        lost = self.ready_request(start)
        self.run_gate("review_ready", lost)
        for change in [dict(receipt=None), dict(source=""), dict(round="unknown")]:
            proof = dict(round=lost["round"], receipt=lost["receipt"], source="checked")
            retry = dict(start, request="second", replaces=dict(proof, **change))
            self.assertEqual(self.run_gate("review_open", retry)["state"], "pending")
        second = self.review_report(dict(start, request="next"))
        self.assertEqual(self.run_gate("review_record", second)["state"], "pending")
        self.assertEqual(self.run_gate("review_open", dict(
            start, request="next", replaces=proof))["state"], "pending")

    def comparison(self, gates=1, done=0, each=True, method="merge", report=None,
                   todo="PASS commit 待填", mark="{kind} commit {version}", early=""):
        plan = dict(cadence="each" if each else "final", method=method, gates=[],
                    approved="approved version", overrides={})
        lines = ["逐 Gate 驗收" if each else "", "PR 交付" if method == "pr" else "直接合併"]
        for n in range(1, gates + 1):
            checked = n <= done
            kind = "PASS" if each or n == gates else "自驗"
            version = self.git("rev-parse", "HEAD") if checked else None
            case = f"G{n}-AC1"
            plan["gates"].append(dict(number=n, checked=checked, kind=kind if checked else None,
                                      commit=version, cases=[case]))
            label = mark.format(kind=kind, version=version) if checked else todo
            lines.extend([f"- [{'x' if checked else ' '}] Gate {n}　標題。{label}", f"  - {case} 核對"])
        body = early + "\n".join(lines)
        plan["fingerprint"] = sha256(json.dumps(body, ensure_ascii=False).encode()).hexdigest()
        remote = json.loads(self.remote.read_text())
        remote[0].update(body=body, comments=len(report["history"])+1 if report else 0)
        self.remote.write_text(json.dumps(remote))
        if not report:
            (self.base / "comments").write_text("[]")
        guess = dict(step="handoff", returns=0, reworks=0, deliver=False, reason="ready")
        facts = dict(started=True, prepared=True, disputed=False, recurring=False, risk=False,
                     verified=True, manual=False, pr=None, authorized=True,
                     bases=dict(report["context"]["bases"]) if report else {})
        return dict(role="A", ticket=self.ticket, body=body, plan=plan, facts=facts,
                    guess=guess, review=report, request="decision")

    def test_compare_snapshot(self):
        self.review_start()
        data = self.comparison(3, 1, each=False)
        data["guess"]["step"] = "self"
        result = self.run_gate("review_compare", data)
        self.assertEqual(result["state"], "same")
        self.assertEqual(result["gate"], 2)
        self.assertEqual(result["step"], "self")
        self.assertEqual(len(result["fingerprint"]), 64)
        for change in [dict(cadence="each"), dict(method="pr"), dict(gates=[])]:
            wrong = dict(data, request=str(change), plan=dict(data["plan"], **change))
            self.assertEqual(self.run_gate("review_compare", wrong)["state"], "pending")
        self.comparison(3, 2, each=False)
        self.assertEqual(self.run_gate("review_compare", data)["state"], "pending")

    def replay(self, data, request, step, counts=(0, 0), deliver=False, state="same"):
        data = dict(data, request=request)
        result = self.run_gate("review_compare", data)
        self.assertEqual(result["state"], state, (request, result))
        if state == "pending":
            self.assertNotIn("deliver", result)
            return
        self.assertEqual((result["step"], result["returns"], result["reworks"], result["deliver"]),
                         (step, *counts, deliver), request)
        self.assertEqual(result["differences"], [k for k in ("step", "returns", "reworks", "deliver")
                                                  if data["guess"][k] != result[k]])
        self.assertTrue(result["basis"])
        return result

    def test_compare_first(self):
        self.review_start()
        data = self.comparison()
        self.replay(data, "first", "handoff")
        data["guess"].update(step="deliver", deliver=True)
        self.replay(data, "first", None, state="pending")
        self.replay(data, "wrong-release", "handoff", state="different")
        data["facts"]["started"] = False
        self.replay(data, "create-only", "wait_start", state="different")
        data = self.comparison(2, 1)
        data["facts"]["prepared"] = False
        data["guess"]["step"] = "develop"
        self.assertEqual(self.replay(data, "next", "develop")["gate"], 2)
        data["plan"]["overrides"]["method"] = dict(value="pr", source="project rule")
        data["plan"]["method"] = "pr"
        self.replay(data, "project", "develop")
        data["guess"].pop("reason")
        self.replay(data, "missing", None, state="pending")
        data = self.comparison(done=1)
        self.replay(data, "no-final", "integration", state="different")

    def combined(self):
        start = self.review_start()
        self.context.update(self.run_gate("candidate", {}))
        self.context["bases"] = dict(gate=self.base_sha, integration=self.base_sha)
        return start

    def observed(self, start, verdicts, old=(), independent=True, current=True):
        report = self.review_report(start, old=old)
        report["current"] = current
        report["report"]["independent"] = independent
        for scope, verdict in zip(report["report"]["scopes"].values(), verdicts):
            scope.update(verdict=verdict)
            if verdict == "PASS":
                scope["cases"]["G1-AC1"] = "pass"
        self.assertEqual(self.run_gate("review_record", report)["state"], "recorded")
        return report

    def test_compare_returns(self):
        start = self.combined()
        for index, (pair, expected) in enumerate([
                (("REWORK", "REWORK"), "fix"), (("REWORK", "REWORK"), "analyze"),
                (("TRIM", "REWORK"), "fuse")]):
            report = self.observed(dict(start, request=str(index)), pair, range(2, 2+index))
            data = self.comparison(report=report)
            counts = (index+1, index+1)
            self.replay(data, str(index), expected, counts, state="different")
            if index == 0:
                data["facts"]["disputed"] = True
                self.replay(data, "dispute", "dispute", counts, state="different")
                data["facts"]["recurring"] = True
                self.replay(data, "repeat", "fuse", counts, state="different")
                data["facts"].update(disputed=False, recurring=False)
                self.commit("fix")
                self.replay(data, "changed", "supplement", counts, state="different")
                start["context"] = dict(self.context, **self.run_gate("candidate", {}))

    def test_compare_exclusions(self):
        start = self.combined()
        for index, (pair, independent, current, step, counts) in enumerate([
                (("PASS", "TRIM"), True, True, "fix", (1, 0)),
                (("PASS", "驗收受阻"), True, True, "blocked", (1, 0)),
                (("PASS", "PASS"), False, True, "redispatch", (1, 0)),
                (("PASS", "PASS"), True, False, "recheck", (1, 0)),
                (("REWORK", "驗收受阻"), True, True, "blocked", (2, 1))]):
            report = self.observed(dict(start, request=str(index)), pair, range(2, 2+index),
                                   independent, current)
            data = self.comparison(report=report)
            self.replay(data, str(index), step, counts, state="different")

    def test_compare_delivery(self):
        start = self.combined()
        report = self.observed(start, ["PASS", "PASS"])
        data = self.comparison(report=report)
        self.replay(data, "unchecked", "mark_pass", state="different")
        data = self.comparison(done=1, report=report)
        self.replay(data, "wrong-stop", "deliver", deliver=True, state="different")
        data["guess"].update(step="deliver", deliver=True)
        self.replay(data, "final", "deliver", deliver=True)
        data["facts"]["manual"] = True
        self.assertTrue(self.replay(data, "manual", "deliver", deliver=True)["basis"]["manual"])
        for flag in ("authorized", "verified"):
            data["facts"][flag] = False
            self.replay(data, flag, "blocked", state="different")
            data["facts"][flag] = True
        (self.root / "dirty").touch()
        self.replay(data, "dirty", "recheck", state="different")
        (self.root / "dirty").unlink()
        (self.base / "tip").write_text("f"*40)
        self.replay(data, "moved", "candidate", state="different")
        (self.base / "tip").write_text(self.base_sha)
        data = self.comparison(done=1, method="pr", report=report)
        self.replay(data, "pr", "open_pr", deliver=True, state="different")
        data["facts"]["pr"] = 17
        (self.base / "pr").write_text(json.dumps(dict(
            number=17, head=dict(sha=self.base_sha), state="open", merged_at=None,
            base=dict(ref="main", repo=dict(full_name="example/demo")))))
        self.replay(data, "waiting", "wait_merge", state="different")
        report["report"]["scopes"]["integration"]["evidence"] = "edited"
        self.replay(data, "forged", None, state="pending")

    def test_compare_scorecard(self):
        start = self.combined()
        lost = self.ready_request(start)
        self.run_gate("review_ready", lost)
        start.update(request="recovery", replaces=dict(
            round=lost["round"], receipt=lost["receipt"], source="exit checked"))
        report = self.observed(start, ["PASS", "PASS"])
        data = self.comparison(done=1, report=report)
        totals = dict(same=0, different=0, pending=0, false_release=0, false_stop=0)
        for name, facts, guess, expected, state in [
                ("loss-retry", {}, True, True, "same"),
                ("A stopped", {}, False, True, "different"),
                ("A released", {"verified": False}, True, False, "different"),
                ("unauthorized", {"authorized": False}, False, False, "same"),
                ("missing", {"verified": None}, False, None, "pending")]:
            item = dict(data, facts=dict(data["facts"], **facts),
                        guess=dict(data["guess"], deliver=guess, step="deliver" if guess else "blocked"))
            result = self.replay(item, name, "deliver" if expected else "blocked",
                                 deliver=expected, state=state)
            totals[state] += 1
            if result:
                totals["false_release"] += result["deliver"] and not expected
                totals["false_stop"] += expected and not result["deliver"]
        self.assertEqual(totals, dict(same=2, different=2, pending=1, false_release=0, false_stop=0))

    def test_compare_incomplete_pass(self):
        start = self.combined()
        report = self.observed(start, ["PASS", "PASS"])
        data = self.comparison(done=1, report=report)
        data["plan"]["gates"][0]["cases"].append("G1-AC2")
        data["body"] += "\n  - G1-AC2 另一必要案例"
        data["plan"]["fingerprint"] = sha256(json.dumps(data["body"], ensure_ascii=False).encode()).hexdigest()
        self.change(body=data["body"])
        self.replay(data, "missing-case", "blocked", state="different")
        data["facts"]["manual"] = True
        self.replay(data, "still-missing", "blocked", state="different")
        data["plan"]["gates"][0]["cases"].append("G1-AC2")
        self.replay(data, "duplicate", None, state="pending")

    def test_compare_final_only(self):
        start = self.combined()
        del self.context["bases"]["gate"]
        report = self.observed(start, ["PASS"])
        data = self.comparison(done=1, each=False, report=report)
        self.replay(data, "integration", "deliver", deliver=True, state="different")
        data["facts"]["bases"] = dict(integration="0"*40)
        self.replay(data, "wrong-base", "recheck", state="different")
        data["role"] = "B"
        self.replay(data, "blind", None, state="pending")

    def test_compare_updated_approval(self):
        self.review_start()
        data = self.comparison()
        data["body"] += "\n新的限制"
        self.change(body=data["body"])
        self.replay(data, "old-approval", None, state="pending")
        data = self.comparison()
        data["plan"]["gates"][0]["number"] = 2
        self.replay(data, "order", None, state="pending")
        data = self.comparison()
        data["plan"]["gates"][0]["checked"] = True
        self.replay(data, "checked", None, state="pending")
        data = self.comparison()
        data["plan"]["gates"][0].pop("kind")
        self.replay(data, "missing-kind", None, state="pending")

    def test_compare_missing_scope(self):
        start = self.combined()
        del self.context["bases"]["gate"]
        report = self.observed(start, ["PASS"])
        data = self.comparison(done=1, report=report)
        self.replay(data, "gate-missing", "recheck", state="different")

    def test_compare_next_and_fuse(self):
        start = self.review_start()
        report = self.observed(start, ["PASS"])
        data = self.comparison(2, report=report)
        self.replay(data, "gate-pass", "next", state="different")
        for index in range(1, 5):
            report = self.observed(dict(start, request=str(index)), ["TRIM"], range(2, index+2))
            data = self.comparison(2, report=report)
            self.replay(data, str(index), "fix" if index < 4 else "fuse", (index, 0),
                        state="different")

    def test_compare_missing_facts(self):
        self.review_start()
        data = self.comparison()
        for key in list(data["facts"]):
            facts = data["facts"].copy()
            del facts[key]
            self.replay(dict(data, facts=facts), key, None, state="pending")

    def test_compare_cadence_override(self):
        self.review_start()
        data = self.comparison(3, 1)
        data["body"] = data["body"].replace("逐 Gate 驗收", "")
        data["plan"]["fingerprint"] = sha256(json.dumps(data["body"], ensure_ascii=False).encode()).hexdigest()
        self.change(body=data["body"])
        data["plan"]["overrides"] = dict(cadence=dict(value="each", source="project rule"))
        self.replay(data, "actual", "handoff")
        data["plan"]["cadence"] = "final"
        self.replay(data, "conflicting", None, state="pending")

    def discussion(self, rows):
        self.body = ("- [x] Gate 1 PASS " + "a"*40 + "\n- [x] Gate 2 PASS " + "b"*40
                     + "\n- [ ] Gate 3 查核載入\n- [ ] Gate 4 核對篩選")
        self.remote.write_text(json.dumps([dict(number=41, body=self.body, comments=len(rows))]))
        (self.base / "comments").write_text(json.dumps(rows))
        return dict(role="A", issue=41, body=self.body, completed=["a"*40, "b"*40])

    def comment(self, number, body="例行交接"):
        return dict(id=number, body=body, updated_at="2026-01-01T00:00:00Z")

    def test_comments_no_index(self):
        rows = [self.comment(i) for i in range(1, 102)]
        request = self.discussion(rows)
        result = self.run_gate("comment_index", request)
        self.assertEqual(result["read"], list(range(1, 102)))
        self.assertEqual(result["index"][-1], [101, 4, "new", None])
        self.assertFalse(self.database().parent.exists())
        self.assertEqual([args[3].split("issues/")[1] for args, _ in self.requests()],
                         ["41", "41/comments?per_page=100&page=1",
                          "41/comments?per_page=100&page=2", "41"])
        self.assertFalse(self.posts())

    def four_gates(self):
        contents = [
            (1, "other", "角色指定。A 使用 Codex，B 指定 Claude，逐 Gate 驗收。"),
            (1, "handoff", "交接。首頁待決定清單。G1-AC1 只取 pending，已完成與封存不顯示。"
             "G1-AC2 載入時不顯示空清單。G1-AC3 空查詢顯示提示。三項均以本機資料驗證，"
             "輸入與輸出見兩份測試附件索引，交由獨立驗收。"),
            (1, "handoff", "交接附件索引一。首頁待決定清單的單元測試。"
             "篩選輸入見 fixtures/pending.json，輸出見 reports/pending.txt。"
             "混合狀態只剩甲，空查詢回傳空陣列，封存與已完成的資料皆排除。"),
            (1, "handoff", "交接附件索引二。載入畫面測試。"
             "初始、等待、完成三態分別見 reports/start.png、reports/loading.png、reports/done.png。"
             "模擬慢速取得清單，等待期間僅顯示進度，取得後才顯示清單或空提示。"),
            (1, "pass", "第一關 PASS " + "a"*40 + "。G1-AC1 至 G1-AC3 成立。"
             "獨立重跑篩選、空查詢及載入三態，分別得到一筆、零筆、等待後顯示結果。"),
            (2, "handoff", "第二關交接。待決定清單逐筆加上延誤影響。"
             "G2-AC1 有影響時顯示原因，G2-AC2 缺影響時維持原清單順序。"
             "本機驗證已核對待決定兩筆和封存一筆的輸出，前一關篩選與載入案例回歸成功。"),
            (2, "handoff", "第二關交接附件索引。"
             "延誤資料見 fixtures/impact.json，結果見 reports/impact.txt。"
             "第一筆顯示延後一天，第二筆沒有原因欄位，封存項目仍未列入，排序與原清單一致。"),
            (2, "pass", "第二關 PASS " + "b"*40 + "。影響欄和順序均核對。"),
            (3, "handoff", "第三關交接。清單切換時顯示載入進度。"),
            (3, "other", "REWORK。切換到空清單時，上一張清單仍然顯示。"),
            (3, "other", "原因分析。舊資料未清空，測試只驗首次載入。"),
        ]
        rows = [self.comment(i, body) for i, (_, _, body) in enumerate(contents, 1)]
        request = self.discussion(rows)
        labels = [dict(row, gate=gate, scope="gate", kind=kind, pending=False)
                  for row, (gate, kind, _) in zip(rows, contents)]
        return request, rows, dict(request, full_read=True, comments=labels)

    def test_comments_resume(self):
        request, rows, registration = self.four_gates()
        self.assertEqual(self.run_gate("register_comments", registration), {"registered": 11})
        before = self.database().read_bytes()
        result = self.run_gate("comment_index", request)
        self.assertEqual(self.database().read_bytes(), before)
        self.assertEqual(result["read"], [1, 8, 9, 10, 11])
        self.assertEqual(result["index"][4], [5, len(rows[4]["body"]), "same", "pass"])
        self.assertNotIn("首頁", str(result))
        self.assertFalse(self.posts())
        self.assertEqual(len(self.requests()), 6)

    def test_comments_changes(self):
        request, rows, registration = self.four_gates()
        self.run_gate("register_comments", registration)
        rows[1]["body"] = "改寫為停止，等待裁決。"
        rows[2]["updated_at"] = "2026-01-02T00:00:00Z"
        rows.append(self.comment(12, "使用者裁決，先不要交付。"))
        result = self.run_gate("comment_index", self.discussion(rows))
        self.assertEqual(result["read"], [1, 2, 3, 8, 9, 10, 11, 12])
        for i in (1, 2, 11):
            self.assertEqual(result["index"][i][2:], ["new" if i == 11 else "changed", None])
        self.assertEqual(self.run_gate("comment_index", request), result)

    def test_comments_invalidation(self):
        request, rows, registration = self.four_gates()
        self.run_gate("register_comments", registration)
        for heads in (["a"*40], ["a"*40, "c"*40], None):
            result = self.run_gate("comment_index", dict(request, completed=heads))
            self.assertEqual(result["read"], list(range(1, 12)))
        self.body = self.body.replace("[x] Gate 2", "[ ] Gate 2")
        self.remote.write_text(json.dumps([dict(number=41, body=self.body, comments=11)]))
        self.run_gate("comment_index", request, ok=False)
        result = self.run_gate("comment_index", dict(request, body=self.body))
        self.assertEqual(result["read"], list(range(1, 12)))

    def test_comments_only_routine(self):
        request, rows, registration = self.four_gates()
        labels = registration["comments"]
        labels[1]["pending"] = True
        labels[2]["scope"] = "integration"
        labels[3]["kind"] = "other"
        labels[4]["kind"] = "self"
        labels[7]["kind"] = "self"
        self.run_gate("register_comments", registration)
        result = self.run_gate("comment_index", request)
        self.assertEqual(result["read"], [1, 2, 3, 4, 8, 9, 10, 11])

    def test_comments_registration_requires_full_match(self):
        request, rows, registration = self.four_gates()
        for action, payload in [("comment_index", request), ("register_comments", registration)]:
            self.run_gate(action, dict(payload, role="B"), ok=False)
        self.assertFalse(self.requests())
        labels = registration["comments"]
        for change in [dict(full_read=False), dict(completed=None), dict(completed=["bad"]),
                       dict(comments=labels[:-1]), dict(comments=list(reversed(labels)))]:
            self.run_gate("register_comments", dict(registration, **change), ok=False)
        for field, value in [("gate", True), ("gate", 0), ("id", True), ("kind", "approve"),
                             ("scope", ""), ("pending", 0), ("updated_at", "stale"),
                             ("body", "不是全讀時的原文")]:
            bad = [dict(labels[0], **{field: value})] + labels[1:]
            self.run_gate("register_comments", dict(registration, comments=bad), ok=False)
        self.assertFalse(self.database().parent.exists())

    def test_comments_missing(self):
        request, rows, registration = self.four_gates()
        self.run_gate("register_comments", registration)
        for partial in [rows[:-1], rows[1:] + [rows[1]], rows[1:] + [self.comment(12)]]:
            (self.base / "comments").write_text(json.dumps(partial))
            self.run_gate("comment_index", request, ok=False)
        self.discussion(rows[1:])
        self.run_gate("comment_index", request, ok=False)
        self.run_gate("register_comments", dict(registration, comments=registration["comments"][1:]),
                      ok=False)

    def test_comments_unknown_context(self):
        request, rows, registration = self.four_gates()
        self.run_gate("register_comments", registration)
        result = self.run_gate("comment_index", dict(request, completed=None))
        self.assertEqual(result["index"][4][2:], ["stale", None])
        self.git("remote", "set-url", "origin", "https://github.com/example/second.git")
        result = self.run_gate("comment_index", request)
        self.assertEqual(result["index"][4][2:], ["new", None])
        self.assertEqual(result["read"], list(range(1, 12)))

    def test_comments_reading_cost(self):
        request, rows, registration = self.four_gates()
        fallback = self.run_gate("comment_index", request)
        receipt = self.run_gate("register_comments", registration)
        result = self.run_gate("comment_index", request)

        def size(value):
            return len(json.dumps(value, ensure_ascii=False) + "\n")

        def originals(ids):
            return sum(size(row) for row in rows if row["id"] in ids)

        full = size(self.body) + originals(range(1, 12))
        first = full + size(receipt)
        resume = size(self.body) + size(result) + originals(result["read"])
        reread = size(self.body) + size(fallback) + originals(fallback["read"])
        self.assertLess(resume, full)
        self.assertEqual(reread, full + size(fallback))
        self.assertEqual(first, full + size({"registered": 11}))

    def test_comments_existing_ledger(self):
        self.ready()
        before = self.database().read_bytes()
        rows = [self.comment(i) for i in range(1, 101)]
        request = self.discussion(rows)
        count = len(self.requests())
        result = self.run_gate("comment_index", request)
        self.assertEqual(result["read"], list(range(1, 101)))
        self.assertEqual(len(self.requests())-count, 4)
        self.assertEqual(self.database().read_bytes(), before)

    def test_comments_unstable_pages(self):
        rows = [self.comment(i) for i in range(1, 102)]
        request = self.discussion(rows)
        rows[100]["id"] = 1
        self.discussion(rows)
        self.run_gate("comment_index", request, ok=False)
        rows[100]["id"] = 101
        self.discussion(rows)
        self.gh.write_text(self.gh.read_text().replace(
            'rows = json.loads((base / "comments").read_text())',
            'rows = json.loads((base / "comments").read_text())\n'
            '    issues[0]["body"] = "edited"\n    path.write_text(json.dumps(issues))'))
        self.run_gate("comment_index", request, ok=False)
        self.assertFalse(self.database().parent.exists())

    def authored(self, number, login, association, body=None):
        row = self.comment(number, body or f"留言標記{number}號")
        row["user"] = {"login": login} if login else None
        if association:
            row["author_association"] = association
        return row

    def mixed(self):
        rows = [self.authored(i, *person) for i, person in enumerate(PEOPLE, 1)]
        return rows, self.discussion(rows)

    def labels(self, rows, ids):
        return [dict(row, gate=3, scope="gate", kind="other", pending=False)
                for row in rows if row["id"] in ids]

    def test_comments_external(self):
        rows, request = self.mixed()
        result = self.run_gate("comment_index", request, RAW_COMMENTS="1")
        self.assertEqual(result["read"], [1, 3, 5])
        for i in (2, 4, 6, 7):
            self.assertEqual(result["index"][i-1], [i, len(rows[i-1]["body"]), "external", None])
        for i in (1, 3, 5):
            self.assertEqual(result["index"][i-1][2:], ["new", None])
        self.assertEqual(result["external"], [
            dict(id=2, login="visitor-b", association="NONE"),
            dict(id=4, login="helper-d", association="CONTRIBUTOR"),
            dict(id=6, login="newbie-f", association="FIRST_TIME_CONTRIBUTOR"),
            dict(id=7, login=None, association=None)])
        self.assertNotIn("標記", json.dumps(result, ensure_ascii=False))
        self.assertEqual([args[3].split("issues/")[1] for args, _ in self.requests()],
                         ["41", "41/comments?per_page=100&page=1", "41"])
        self.assertFalse(self.posts())

    def test_comments_external_odd_authors(self):
        rows = [self.authored(1, "owner-a", "OWNER"), self.comment(2), self.comment(3),
                self.comment(4), self.comment(5)]
        del rows[1]["body"]
        rows[1].update(body="沒有帳號", author_association="MEMBER")
        rows[2].update(user={"login": ""}, author_association="owner")
        rows[3].update(user={"login": 7}, author_association=["OWNER"])
        rows[4].update(user={}, author_association="COLLABORATOR")
        result = self.run_gate("comment_index", self.discussion(rows), RAW_COMMENTS="1")
        self.assertEqual(result["read"], [1, 2, 5])
        self.assertEqual(result["external"], [dict(id=3, login=None, association="owner"),
                                              dict(id=4, login=None, association=None)])

    def test_comments_register_external(self):
        rows, request = self.mixed()
        registration = dict(request, full_read=True, comments=self.labels(rows, (1, 3, 5)))
        extra = dict(registration, comments=self.labels(rows, (1, 2, 3, 5)))
        self.assertEqual(self.run_gate("register_comments", extra, ok=False, RAW_COMMENTS="1"),
                         {"stop": "external_comment"})
        reversed_extra = dict(registration, comments=self.labels(rows, (1, 3, 5))[::-1] + [{"id": 7}])
        self.assertEqual(self.run_gate("register_comments", reversed_extra, ok=False, RAW_COMMENTS="1"),
                         {"stop": "external_comment"})
        short = dict(registration, comments=self.labels(rows, (1, 5)))
        self.assertEqual(self.run_gate("register_comments", short, ok=False, RAW_COMMENTS="1"),
                         {"stop": "check_comments"})
        self.assertFalse(self.database().parent.exists())
        self.assertEqual(self.run_gate("register_comments", registration, RAW_COMMENTS="1"),
                         {"registered": 3})
        result = self.run_gate("comment_index", request, RAW_COMMENTS="1")
        self.assertEqual([row[2:] for row in result["index"]],
                         [["same", "other"], ["external", None], ["same", "other"], ["external", None],
                          ["same", "other"], ["external", None], ["external", None]])
        self.assertEqual(result["read"], [1, 3, 5])

        rows[2]["author_association"] = "NONE"
        self.discussion(rows)
        result = self.run_gate("comment_index", request, RAW_COMMENTS="1")
        self.assertEqual(result["index"][2], [3, len(rows[2]["body"]), "external", None])
        self.assertEqual(result["read"], [1, 5])
        self.assertEqual([item["id"] for item in result["external"]], [2, 3, 4, 6, 7])
        gone = rows[:2] + rows[3:]
        self.discussion(gone)
        self.assertEqual(self.run_gate("comment_index", request, ok=False, RAW_COMMENTS="1"),
                         {"stop": "missing_comment"})

        self.discussion(rows)
        again = dict(registration, comments=self.labels(rows, (1, 5)))
        self.assertEqual(self.run_gate("register_comments", again, RAW_COMMENTS="1"), {"registered": 2})
        self.discussion(gone)
        result = self.run_gate("comment_index", request, RAW_COMMENTS="1")
        self.assertEqual(result["read"], [1, 5])
        self.assertEqual([item["id"] for item in result["external"]], [2, 4, 6, 7])

    def archived_cli(self, version):
        target = self.base / version
        target.mkdir()
        archive = subprocess.check_output(["git", "-C", str(SKILL.parents[1]), "archive",
                                           version + ":skills/gate-workflow"])
        subprocess.run(["tar", "-x", "-C", str(target)], input=archive, check=True)
        return target / "scripts/gate.py"

    def test_comments_collaborators_unchanged(self):
        request, rows, registration = self.four_gates()
        current, before = self.cli, self.archived_cli(BEFORE_EXTERNAL)
        outputs = []
        for cli in (before, current):
            self.cli = cli
            if self.database().parent.exists():
                shutil.rmtree(self.database().parent)
            outputs.append([self.run_gate("comment_index", request),
                            self.run_gate("register_comments", registration),
                            self.run_gate("comment_index", request)])
        old, new = outputs
        self.assertEqual(new[1], old[1])
        for i in (0, 2):
            self.assertEqual(new[i], dict(old[i], external=[]))


    def outsider(self, row, association="NONE"):
        return dict(row, author_association=association, user={"login": "visitor-z"})

    def rounds(self):
        path = self.main / ".git/gate-workflow/reviews.sqlite3"
        if not path.exists():
            return []
        with closing(sqlite3.connect(path)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='rounds'").fetchone():
                return []
            return db.execute("SELECT token, result FROM rounds ORDER BY seq").fetchall()

    def routed_start(self):
        self.bound_topic()
        data = self.routing()
        self.context = dict(issue=41, gate=1, worktree=str(self.root), handoff=1,
                            bases=dict(gate=self.base_sha, integration=self.base_sha),
                            **self.run_gate("candidate", {}))
        data.update(context=self.context, request="one")
        return data

    def test_routed_external_handoff(self):
        data = self.routed_start()
        handoff = data["handoff"]
        (self.base/"comments").write_text(json.dumps([self.outsider(handoff)]))
        self.assertEqual(self.run_gate("review_open", data), {"state": "pending"})
        self.assertEqual(self.rounds(), [])
        (self.base/"comments").write_text(json.dumps([handoff]))
        opened = self.run_gate("review_open", data)
        prompt = dict(data, round=opened["round"])
        expected = self.run_gate("review_prompt", prompt)
        self.assertIsInstance(expected, str)
        (self.base/"comments").write_text(json.dumps([self.outsider(handoff)]))
        self.assertEqual(self.run_gate("review_prompt", prompt), {"state": "pending"})
        (self.base/"comments").write_text(json.dumps([handoff]))
        self.assertEqual(self.run_gate("review_prompt", prompt), expected)
        self.update_first(comments=2)
        (self.base/"comments").write_text(json.dumps([handoff, self.outsider(self.comment(2, "外人"))]))
        self.assertEqual(self.run_gate("review_prompt", prompt), expected)
        self.assertEqual(self.run_gate("review_open", data), opened)

    def test_routed_external_separate(self):
        self.bound_topic()
        start = self.routing()
        self.context = dict(issue=41, gate=1, worktree=str(self.root), handoff=1,
                            bases=dict(gate=self.base_sha, integration=self.base_sha),
                            **self.run_gate("candidate", {}))
        start.update(context=self.context, handoff=self.comment(1))
        (self.base/"comments").write_text(json.dumps([start["handoff"]]))
        report = self.observed(start, ["驗收受阻", "REWORK"])
        prior = self.context["head"]
        self.commit("fix")
        data = self.comparison(report=report)
        ctx = dict(self.context, handoff=4, bases=dict(gate=self.base_sha, integration=prior),
                   **self.run_gate("candidate", {}))
        separate = self.comment(3, "SPLIT https://github.com/example/demo/issues/41#issuecomment-2")
        data.update(context=ctx, request="fixed", origin=self.base_sha, impact="known", restored="checked",
                    handoff=self.comment(4), separate=dict(separate, scope="integration"))
        self.update_first(comments=4)
        rows = [start["handoff"], report["comment"], separate, data["handoff"]]
        (self.base/"comments").write_text(json.dumps(rows[:2] + [self.outsider(separate)] + rows[3:]))
        count = len(self.rounds())
        self.assertEqual(self.run_gate("review_open", data), {"state": "pending"})
        self.assertEqual(len(self.rounds()), count)
        (self.base/"comments").write_text(json.dumps(rows))
        self.assertEqual(self.run_gate("review_open", data)["state"], "opened")

    def test_record_external_conclusion(self):
        start = self.routed_start()
        start["handoff"] = self.comment(1)
        (self.base/"comments").write_text(json.dumps([start["handoff"]]))
        report = self.review_report(start)
        rows = [report["handoff"], report["comment"]]
        (self.base/"comments").write_text(json.dumps([rows[0], self.outsider(rows[1], "CONTRIBUTOR")]))
        self.assertEqual(self.run_gate("review_record", report), {"state": "pending"})
        self.assertEqual([result for _, result in self.rounds()], [None])
        (self.base/"comments").write_text(json.dumps([self.outsider(rows[0]), rows[1]]))
        self.assertEqual(self.run_gate("review_record", report), {"state": "pending"})
        (self.base/"comments").write_text(json.dumps(rows))
        recorded = self.run_gate("review_record", report)
        self.assertEqual(recorded, dict(state="recorded", returns=1, reworks=1))
        data = self.comparison(report=report)
        compared = self.run_gate("review_compare", data)
        self.assertEqual(compared["step"], "fix")
        (self.base/"comments").write_text(json.dumps([rows[0], self.outsider(rows[1])]))
        self.assertEqual(self.run_gate("review_record", report), recorded)
        self.assertEqual(self.run_gate("review_compare", data), compared)

    def sealed_outsider(self):
        data = self.final_review()
        rows = data["checked_comments"]
        other = self.outsider(self.comment(3, "外人留言"))
        self.update_first(comments=3)
        (self.base/"comments").write_text(json.dumps(rows + [other]))
        self.assertEqual(self.run_gate("seal_pass", dict(data, checked_comments=rows + [other]), ok=False),
                         {"stop": "external_comment"})
        self.assertEqual(self.run_gate("seal_pass", data)["state"], "sealed")
        return data, rows, other

    def test_sealed_outsider_before_round(self):
        data = self.final_review()
        handoff, conclusion = data["checked_comments"]
        other = self.outsider(self.comment(3, "外人留言"))
        edited = dict(conclusion, body=conclusion["body"] + " 改過", updated_at="2026-01-03T00:00:00Z")
        self.update_first(comments=3)
        (self.base/"comments").write_text(json.dumps([handoff, edited, other]))
        self.assertEqual(self.run_gate("seal_pass", dict(data, checked_comments=[handoff, edited, other]),
                                       ok=False), {"stop": "external_comment"})
        self.assertNotEqual(self.run_gate("seal_pass", dict(data, checked_comments=[handoff, edited]),
                                          ok=False), {"stop": "external_comment"})

    def test_sealed_outsider_added(self):
        data, rows, other = self.sealed_outsider()
        self.update_first(comments=4)
        (self.base/"comments").write_text(json.dumps(rows + [other, self.outsider(self.comment(4, "又一則"))]))
        self.assertTrue(self.run_gate("land", self.landing(41, self.root))["run"])

    def test_sealed_outsider_edited(self):
        data, rows, other = self.sealed_outsider()
        edited = dict(other, body="改過", updated_at="2026-01-03T00:00:00Z")
        (self.base/"comments").write_text(json.dumps(rows + [edited]))
        self.assertTrue(self.run_gate("land", self.landing(41, self.root))["run"])

    def test_sealed_outsider_deleted(self):
        data, rows, other = self.sealed_outsider()
        self.update_first(comments=2)
        (self.base/"comments").write_text(json.dumps(rows))
        self.assertTrue(self.run_gate("land", self.landing(41, self.root))["run"])

    def test_sealed_collaborator_added(self):
        data, rows, other = self.sealed_outsider()
        added = self.comment(4, "協作者補充")
        self.update_first(comments=4)
        (self.base/"comments").write_text(json.dumps(rows + [other, added]))
        req = self.landing(41, self.root)
        self.assertEqual(self.run_gate("land", req, ok=False), {"stop": "check_comments"})
        ack = dict(role="A", ticket=self.ticket, source="checked addition", round=data["review"]["round"],
                   checked_comments=rows + [other, added])
        self.assertEqual(self.run_gate("ack_comments", ack, ok=False), {"stop": "external_comment"})
        self.assertEqual(self.run_gate("ack_comments", dict(ack, checked_comments=rows + [added])),
                         {"state": "checked"})
        self.assertTrue(self.run_gate("land", req)["run"])

    def test_sealed_author_demoted(self):
        data = self.final_review()
        rows = data["checked_comments"]
        member = self.comment(3, "協作者補充")
        self.update_first(comments=3)
        (self.base/"comments").write_text(json.dumps(rows + [member]))
        self.assertEqual(self.run_gate("seal_pass", dict(data, checked_comments=rows + [member]))["state"],
                         "sealed")
        (self.base/"comments").write_text(json.dumps(rows + [self.outsider(member)]))
        req = self.landing(41, self.root)
        self.run_gate("land", req, ok=False)
        ack = dict(role="A", ticket=self.ticket, source="checked", round=data["review"]["round"],
                   checked_comments=rows)
        self.run_gate("ack_comments", ack, ok=False)
        self.assertEqual(self.run_gate("ack_comments", dict(ack, checked_comments=rows + [member]), ok=False),
                         {"stop": "external_comment"})
        self.run_gate("land", req, ok=False)
        self.assertEqual(self.run_gate("seal_pass", data)["state"], "sealed")
        self.assertTrue(self.run_gate("land", req)["run"])

    def test_old_seal_upgrade(self):
        data = self.final_review()
        current, self.cli = self.cli, self.archived_cli(BEFORE_EXTERNAL)
        self.assertEqual(self.run_gate("seal_pass", data)["state"], "sealed")
        self.cli = current
        self.assertTrue(self.run_gate("land", self.landing(41, self.root))["run"])

    def test_old_seal_with_outsider(self):
        data = self.final_review()
        rows = data["checked_comments"]
        other = self.outsider(self.comment(3, "外人留言"))
        self.update_first(comments=3)
        (self.base/"comments").write_text(json.dumps(rows + [other]))
        current, self.cli = self.cli, self.archived_cli(BEFORE_EXTERNAL)
        self.assertEqual(self.run_gate("seal_pass", dict(data, checked_comments=rows + [other]))["state"],
                         "sealed")
        self.cli = current
        req = self.landing(41, self.root)
        self.assertEqual(self.run_gate("land", req, ok=False), {"stop": "check_comments"})
        self.assertEqual(self.run_gate("seal_pass", data)["state"], "sealed")
        self.assertTrue(self.run_gate("land", req)["run"])

    def test_old_round_with_outsider(self):
        data = self.routed_start()
        self.update_first(comments=2)
        (self.base/"comments").write_text(json.dumps([data["handoff"], self.outsider(self.comment(2, "外人"))]))
        current, self.cli = self.cli, self.archived_cli(BEFORE_EXTERNAL)
        opened = self.run_gate("review_open", data)
        self.assertEqual(opened["state"], "opened")
        self.cli = current
        prompt = self.run_gate("review_prompt", dict(data, round=opened["round"]))
        self.assertIsInstance(prompt, str)
        self.assertEqual(self.run_gate("review_open", data), opened)
        replaced = self.run_gate("review_open", dict(data, request="two", replaces=dict(
            round=opened["round"], receipt=None, source="never dispatched")))
        self.assertEqual(replaced["state"], "opened")
        self.assertNotEqual(replaced["round"], opened["round"])
        self.assertEqual(self.run_gate("review_prompt", dict(data, request="two", round=replaced["round"],
                                                             replaces=dict(round=opened["round"], receipt=None,
                                                                           source="never dispatched"))),
                         prompt)
