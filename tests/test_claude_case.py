"""Run the installed case helper against a local stand-in, never a Claude account."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "skills/gate-workflow/scripts/claude_case.py"


class ClaudeCaseTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.calls = self.root / "calls"
        self.rules = self.root / "rules.md"
        self.rules.write_text("v1")
        cli = self.root / "claude"
        cli.write_text(f"#!{sys.executable}\n" + """
import json, os, sys
from pathlib import Path
with open("calls", "a") as log:
    print(json.dumps([sys.argv[1:], sys.stdin.read()]), file=log)
if os.getenv("DRIFT"):
    Path("rules.md").write_text("v2")
print(json.dumps(dict(type="result", subtype="success", is_error=bool(os.getenv("ERROR")),
                      result="回答", usage=dict(output_tokens=3))))
""")
        cli.chmod(0o700)

    def run_case(self, prompt="問題", **env):
        return subprocess.run([sys.executable, SCRIPT, "A17.json", "rules.md"],
                              cwd=self.root, input=prompt, text=True, capture_output=True,
                              env=dict(PATH=str(self.root), **env))

    def test_same_case_spends_once(self):
        for status in ("recorded", "reused"):
            result = self.run_case()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(status, result.stdout)
        [call] = self.calls.read_text().splitlines()
        args, prompt = json.loads(call)
        self.assertEqual(prompt, "問題")
        for flag in ("-p", "--restricted", "--strict-mcp-config", "--disable-slash-commands",
                     "--no-session-persistence"):
            self.assertIn(flag, args)
        for flag, value in (("--tools", "Read"), ("--allowedTools", "Read"), ("--effort", "low")):
            self.assertEqual(args[args.index(flag) + 1], value)
        record = json.loads((self.root / "A17.json").read_text())
        self.assertEqual(record["result"], "回答")
        self.assertEqual(record["usage"]["output_tokens"], 3)

    def test_changes_need_new_evidence(self):
        self.assertEqual(self.run_case().returncode, 0)
        self.assertNotEqual(self.run_case("改題").returncode, 0)
        self.rules.write_text("v2")
        self.assertNotEqual(self.run_case().returncode, 0)
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)

    def test_two_simultaneous_requests_share_one_call(self):
        with ThreadPoolExecutor(2) as pool:
            requests = [pool.submit(self.run_case) for _ in range(2)]
        results = [request.result() for request in requests]
        self.assertEqual(sum(r.stdout.startswith("recorded ") for r in results), 1)
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)

    def test_unknown_result_does_not_spend_or_count_as_done(self):
        for source in ("", "{}", '{"result":"  "}'):
            (self.root / "A17.json").write_text(source)
            self.assertNotEqual(self.run_case().returncode, 0)
        self.assertFalse(self.calls.exists())

    def test_quota_error_is_not_an_answer(self):
        self.assertNotEqual(self.run_case(ERROR="1").returncode, 0)
        self.assertNotEqual(self.run_case().returncode, 0)
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)

    def test_mid_run_change_is_not_reusable_even_if_reverted(self):
        self.assertNotEqual(self.run_case(DRIFT="1").returncode, 0)
        self.rules.write_text("v1")
        self.assertNotEqual(self.run_case().returncode, 0)
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)
