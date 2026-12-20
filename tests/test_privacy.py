"""Black-box checks in an isolated repository with a recording gh substitute."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


class PrivacyTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "project"
        self.root.mkdir()
        self.cli = shutil.copytree(Path(__file__).resolve().parents[1]/"skills/gate-workflow",
                                   self.base/"installed")/"scripts/privacy.py"
        (self.base/"git").symlink_to(shutil.which("git"))
        gh = self.base/"gh"
        gh.write_text("#!" + sys.executable + "\n" + r'''
from pathlib import Path
import json, sys
args = sys.argv[1:]
flags = Path(__file__).parent
if "--input" in args:
    with Path("write").open("a") as log:
        print(json.dumps([args, json.load(sys.stdin)]), file=log)
    print('{"number":8,"id":123}')
elif args[3]=="graphql" and "object(oid:" in args[-1]:
    print(json.dumps(dict(data=dict(repository=dict(old0={} if Path("still-live").exists() else None)))))
elif args[3]=="graphql":
    node=dict(userContentEdits=dict(totalCount=0, nodes=[]))
    if (flags/"revision").exists():
        node["userContentEdits"]=dict(totalCount=1, nodes=[dict(deletedAt=None, diff="BlueExample")])
    nodes = [node, node] if (flags/"leak").exists() else [node]
    print(json.dumps(dict(data=dict(nodes=nodes))))
elif args[3]=="repos/example/demo":
    if (flags/"dirty-during-audit").exists():
        Path("changed").touch()
    if (flags/"move").exists():
        (flags/"remote").write_text((flags/"move").read_text())
    print('{"full_name":"example/demo","visibility":"public"}')
elif "issues/comments" in args[3] and (flags/"leak").exists():
    print('[{"node_id":"Y","body":"BlueExample"}]')
elif "/issues?" in args[3]:
    print('[{"node_id":"X", "body":"ok"}]')
elif "secret-scanning" in args[3] and (flags/"alert").exists():
    print('[{"state":"open"}]')
else:
    print("[]")
''')
        gh.chmod(0o700)
        self.env = dict(PATH=str(self.base), HOME=str(self.base/"PersonZero"),
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q")
        self.git("config", "user.name", "Example")
        self.git("config", "user.email", "example@users.noreply.github.com")
        self.git("remote", "add", "origin", "https://github.com/example/demo.git")
        self.terms = self.root/".git/gate-workflow/private-terms.txt"
        self.terms.parent.mkdir()
        self.terms.write_text("BlueExample\n")
        self.post = self.root/"write"
        self.git("commit", "--allow-empty", "-qm", "first")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, env=self.env, text=True).strip()

    def call(self, action, body, ok=True):
        result = subprocess.run([sys.executable, "-B", self.cli, "--root", self.root, action],
                                cwd=self.base, input=json.dumps(body), capture_output=True,
                                text=True, env=self.env, timeout=15)
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def test_github_blocks_and_redacts(self):
        for value in ["PersonZero", "BlueExample", "%42lueExample", "Someone"+"@mail.test",
                      "/Us"+"ers/other/repo", "ctx_"+"123456789", "ghp_"+"t"*32]:
            payload = dict(action="comment", number=1, body=value)
            result = self.call("github", payload, False)
            self.assertEqual(result["stop"], "privacy_blocked")
            self.assertNotIn(value, str(result))
            self.assertFalse(self.post.exists())

    def test_long_line_before_email(self):
        value = "a" * 131072 + " someone" + "@mail.test"
        self.assertEqual(self.call("check", value, False)["category"], "email")

    def test_checked_github_payload(self):
        result = self.call("github", dict(action="comment", number=3, body="通過"))
        self.assertEqual(result["id"], 123)
        args, sent = json.loads(self.post.read_text())
        self.assertIn("repos/example/demo/issues/3/comments", args)
        self.assertEqual(sent, dict(body="通過"))

    def test_index_metadata_and_filenames(self):
        self.call("staged", "BlueExample", False)
        self.git("config", "user.email", "someone"+"@mail.test")
        self.call("staged", "ok", False)
        self.git("config", "user.email", "example@users.noreply.github.com")
        (self.root/"note").write_text("BlueExample")
        self.git("add", "--", "note")
        (self.root/"note").write_text("clean")
        self.call("staged", "ok", False)
        self.git("add", "--", "note")
        self.assertTrue(self.call("staged", "ok")["ok"])
        self.git("mv", "note", "BlueExample")
        self.call("staged", "ok", False)

    def test_earlier_commits_are_in_scope(self):
        path = self.root/"note"
        for value in ("first", "BlueExample", "clean"):
            path.write_text(value)
            self.git("add", "--", "note")
            self.git("commit", "-qm", "change")
        head = self.git("rev-parse", "HEAD")
        self.assertEqual(self.call("history", head, False)["category"], "private_term")
        self.terms.write_text("SomethingElse\n")
        self.assertEqual(self.call("history", head)["commits"], 4)

    def test_publish_checks_titles_and_excludes_unrelated_operations(self):
        for payload in (dict(action="edit", number=1, title="BlueExample"),
                        dict(action="pr", title="ok", body="ok", head="BlueExample", base="main"),
                        dict(action="comment", number=True, body="ok"),
                        dict(action="issue", title="ok", body="ok", labels=["other"])):
            self.call("github", payload, False)
            self.assertFalse(self.post.exists())

    def test_issue_requires_gate_layout(self):
        good = "## Gates\n\n- [ ] Gate 1：清單（PASS commit：待填）\n  - G1-AC1 列出一項\n"
        for body in ("沒有 Gate", "- [ ] Gate 1：清單\n- [ ] Gate 2：篩選\n\n### Gate 1\n- G1-AC1 列出\n"):
            result = self.call("github", dict(action="issue", title="ok", body=body), False)
            self.assertEqual(result, dict(stop="privacy_blocked", category="invalid_layout"))
            self.assertFalse(self.post.exists())
        result = self.call("github", dict(action="issue", title="ok", body="BlueExample 沒有 Gate"), False)
        self.assertEqual(result["category"], "private_term")
        self.assertFalse(self.post.exists())
        self.assertEqual(self.call("github", dict(action="issue", title="ok", body=good))["number"], 8)
        writes = [json.loads(line) for line in self.post.read_text().splitlines()]
        self.assertEqual(len(writes), 1)
        self.assertIn("repos/example/demo/issues", writes[0][0])
        self.assertEqual(writes[0][1], dict(title="ok", body=good))
        self.call("github", dict(action="edit", number=8, body="- [x] Gate 1：清單\n  - G1-AC1 列出一項\n"))
        self.assertEqual(len(self.post.read_text().splitlines()), 2)

    def test_issue_checks_early_push(self):
        gates = "## Gates\n\n- [ ] Gate 1：部署（PASS commit：待填）\n  - G1-AC1 看 CI\n"
        bad = "## 驗收前推送\n\n- Gate 2：不存在的 Gate\n\n" + gates
        result = self.call("github", dict(action="issue", title="ok", body=bad), False)
        self.assertEqual(result, dict(stop="privacy_blocked", category="invalid_layout"))
        self.assertFalse(self.post.exists())
        good = bad.replace("Gate 2：不存在的 Gate", "Gate 1：push 觸發 CI")
        self.call("github", dict(action="issue", title="ok", body=good))
        self.assertEqual(len(self.post.read_text().splitlines()), 1)

    def test_issue_checks_case_references(self):
        gates = ("## Gates\n\n- [ ] Gate 1：抽題（PASS commit：待填）\n  - G1-AC1 抽一次\n  - G1-AC2 重抽\n\n"
                 "## 測試邊界\n\n- 對應 G1-AC1、G1-AC2\n\n## 人工確認\n\n- [ ] G1-AC2：擁有者用手機完成一局\n")
        bad = gates.replace("G1-AC2：擁有者", "G1-AC4：擁有者")
        result = self.call("github", dict(action="issue", title="ok", body=bad), False)
        self.assertEqual(result, dict(stop="privacy_blocked", category="invalid_layout"))
        self.assertFalse(self.post.exists())
        self.call("github", dict(action="issue", title="ok", body=gates))
        self.assertEqual(len(self.post.read_text().splitlines()), 1)

    def test_issue_requires_progress_placeholder(self):
        body = "## Gates\n\n- [ ] Gate 1：清單\n  - G1-AC1 列出一項\n"
        result = self.call("github", dict(action="issue", title="ok", body=body), False)
        self.assertEqual(result, dict(stop="privacy_blocked", category="invalid_layout"))
        self.assertFalse(self.post.exists())
        self.call("github", dict(action="issue", title="ok", body=body.replace("清單", "清單（PASS commit 待填）")))
        self.assertEqual(len(self.post.read_text().splitlines()), 1)

    def test_audit_checks_live_edits_and_alerts(self):
        head = self.git("rev-parse", "HEAD")
        for marker in [self.base/"leak", self.base/"revision", self.base/"alert"]:
            marker.touch()
            category = "secret_alert" if marker.name == "alert" else "private_term"
            self.assertEqual(self.call("audit", head, False)["category"], category)
            marker.unlink()
        self.assertEqual(self.call("audit", head)["commits"], 1)
        self.assertFalse(self.post.exists())

    def test_audit_rechecks_removed_commits_when_configured(self):
        head = self.git("rev-parse", "HEAD")
        self.terms.with_name("removed-commits.txt").write_text("a"*40+"\n")
        (self.root/"still-live").touch()
        self.assertEqual(self.call("audit", head, False)["category"], "old_commit_accessible")
        (self.root/"still-live").unlink()
        self.assertEqual(self.call("audit", head)["unresolved_old_commits"], 1)

    def test_binary_and_credential_files_need_review(self):
        for name, value in (("photo", b"abc\0x"), (".env", b"value")):
            (self.root/name).write_bytes(value)
            self.git("add", "--", name)
            self.call("staged", "ok", False)
            self.git("rm", "--cached", "-q", "--", name)

    def record_push(self):
        shim = self.base / "git"
        real = str(shim.resolve())
        shim.unlink()
        shim.write_text("#!" + sys.executable + "\n" + r'''
import json, os, sys
from pathlib import Path
if "push" in sys.argv[1:]:
    Path(__file__).with_name("attempt").write_text(json.dumps(sys.argv[1:]))
elif "ls-remote" in sys.argv[1:]:
    print(Path(__file__).with_name("remote").read_text(), end="")
else:
    os.execv(REAL, ["git", *sys.argv[1:]])
'''.replace("REAL", repr(real)))
        shim.chmod(0o700)
        self.attempt = self.base/"attempt"
        return dict(head=self.git("rev-parse", "HEAD"), branch=self.git("branch", "--show-current"))

    def assert_push_blocked(self, data, category):
        self.assertEqual(self.call("push", data, False),
                         dict(stop="privacy_blocked", category=category))
        self.assertFalse(self.attempt.exists())

    def test_push_checks_remote_comments(self):
        data = self.record_push()
        (self.base/"leak").touch()
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assert_push_blocked(data, "private_term")

    def incremental(self):
        self.git("config", "--local", "gateworkflow.incrementalRepo", "example/demo")
        (self.root/"old").write_text("BlueExample")
        (self.root/"photo").write_bytes(b"photo\0")
        self.git("add", "--", "old", "photo")
        self.git("commit", "-qm", "BlueExample")
        base = self.git("rev-parse", "HEAD")
        branch = self.git("branch", "--show-current")
        (self.base/"remote").write_text(f"{base}\trefs/heads/{branch}\n")
        return base

    def test_incremental_checks_only_new_commits(self):
        base = self.incremental()
        (self.base/"leak").touch()
        (self.root/"note").write_text("safe")
        self.git("add", "--", "note")
        self.git("commit", "-qm", "update")
        data = self.record_push()
        result = self.call("push", data)
        self.assertEqual((result["base"], result["commits"], result["blobs"]), (base, 1, 1))
        self.assertTrue(self.attempt.exists())
        self.call("audit", data["head"], False)

    def test_incremental_rejects_renamed_sensitive_file(self):
        self.incremental()
        self.git("mv", "old", "copy")
        self.git("commit", "-qm", "rename")
        self.assert_push_blocked(self.record_push(), "private_term")

    def test_incremental_checks_intermediate_commits(self):
        self.incremental()
        self.assert_deleted_file_blocks_push("temporary", "BlueExample")

    def test_incremental_checks_new_credentials(self):
        self.incremental()
        (self.root/"note").write_text("ghp_"+"t"*32)
        self.git("add", "--", "note")
        self.git("commit", "-qm", "update")
        self.assert_push_blocked(self.record_push(), "credential")

    def test_incremental_checks_modified_binary(self):
        self.incremental()
        (self.root/"photo").write_bytes(b"other\0")
        self.git("commit", "-qam", "change")
        self.assert_push_blocked(self.record_push(), "binary_needs_review")

    def test_incremental_checks_merge_history(self):
        self.incremental()
        branch = self.git("branch", "--show-current")
        self.git("switch", "-qc", "side")
        self.git("commit", "--allow-empty", "-qm", "BlueExample")
        self.git("switch", "-q", branch)
        self.git("commit", "--allow-empty", "-qm", "clean")
        self.git("merge", "-q", "-m", "merge", "side")
        self.assert_push_blocked(self.record_push(), "private_term")

    def test_incremental_rechecks_remote_and_alerts(self):
        base = self.incremental()
        self.git("commit", "--allow-empty", "-qm", "safe")
        data = self.record_push()
        alert = self.base/"alert"
        alert.touch()
        self.assert_push_blocked(data, "secret_alert")
        alert.unlink()
        remote = self.base/"remote"
        (self.base/"move").write_text(remote.read_text().replace(base, data["head"]))
        self.assert_push_blocked(data, "target_changed")
        remote.write_text("")
        self.assert_push_blocked(data, "unknown_remote_base")
        self.git("config", "--local", "gateworkflow.incrementalRepo", "example/other")
        self.assert_push_blocked(data, "wrong_repository")

    def test_incremental_rejects_divergence(self):
        self.incremental()
        data = self.record_push()
        self.git("switch", "-qc", "elsewhere")
        self.git("commit", "--allow-empty", "-qm", "unrelated")
        other = self.git("rev-parse", "HEAD")
        self.git("switch", "-q", data["branch"])
        (self.base/"remote").write_text(f"{other}\trefs/heads/{data['branch']}\n")
        self.assert_push_blocked(data, "non_fast_forward")

    def assert_deleted_file_blocks_push(self, name, value):
        (self.root/name).write_text(value)
        self.git("add", "--", name)
        self.git("commit", "-qm", "add note")
        self.git("rm", "-q", "--", name)
        self.git("commit", "-qm", "remove note")
        data = self.record_push()
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assert_push_blocked(data, "private_term")

    def test_push_checks_deleted_content(self):
        self.assert_deleted_file_blocks_push("note", "BlueExample")

    def test_push_checks_deleted_filename(self):
        self.assert_deleted_file_blocks_push("BlueExample", "clean")

    def test_push_rechecks_clean_tree_after_audit(self):
        data = self.record_push()
        (self.base/"dirty-during-audit").touch()
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assert_push_blocked(data, "target_changed")
        self.assertTrue((self.root/"changed").exists())

    def test_push_stops_before_writing_and_pins_the_sha(self):
        old_head = self.git("rev-parse", "HEAD")
        self.git("commit", "--allow-empty", "-qm", "second")
        data = self.record_push()
        self.git("remote", "set-url", "--push", "origin", "https://github.com/example/other.git")
        self.assert_push_blocked(data, "target_changed")
        self.git("remote", "set-url", "--push", "origin", "https://github.com/example/demo.git")
        self.assert_push_blocked(dict(data, head=old_head), "target_changed")
        self.assert_push_blocked(dict(data, branch=data["branch"]+"-other"), "target_changed")
        (self.root/"untracked").touch()
        self.assert_push_blocked(data, "target_changed")
        (self.root/"untracked").unlink()
        self.call("push", data)
        args = json.loads(self.attempt.read_text())
        self.assertEqual(args[-1], data["head"] + ":refs/heads/" + data["branch"])
        self.assertNotIn("--force", args)
