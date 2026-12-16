"""Exercise the installed skill via its CLI. Never contact GitHub."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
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
    result = dict(payload, number=41, state="open")
    issues.append(result)
    path.write_text(json.dumps(issues))
    if os.getenv("LATE"):
        sys.exit(1)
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
                          permissions="不部署", roles={"A": "Codex"},
                          issues=[dict(title="顯示清單", body="G1-AC1  列出一項\r\n")])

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
                         f"G1-AC1  列出一項\n\n計畫 {plan['id']} / v1 / 1")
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

    def test_lost_receipt(self):
        plan = self.ready()
        self.run_gate("step", dict(plan=plan), EDIT="1", ok=False)
        self.remote.write_text("[]")
        result = self.run_gate("step", dict(plan=plan), ok=False)
        self.assertEqual(result["stop"], "receipt_mismatch")
        self.run_gate("recover", dict(plan=plan, draft=self.draft), ok=False)
        self.assertEqual(len(self.posts()), 1)
