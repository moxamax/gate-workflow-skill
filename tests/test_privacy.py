"""Black-box checks in an isolated repository with a recording gh substitute."""
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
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
stored = flags/"comments"
comments = json.loads(stored.read_text()) if stored.exists() else []
if "--input" in args:
    with Path("write").open("a") as log:
        sent = json.load(sys.stdin)
        print(json.dumps([args, sent]), file=log)
    if args[3].endswith("/issues/41/comments"):
        if not (flags/"comment-unapplied").exists():
            # GitHub may return other line endings and drop outer whitespace.
            body = sent["body"].strip().replace("\n", "\r\n")
            stored.write_text(json.dumps([*comments, dict(id=len(comments)+1, user=dict(id=7), body=body)]))
        if (flags/"comment-lost").exists():
            sys.exit(1)
        print('{"id":123}')
        sys.exit()
    if args[3].endswith("/issues/41") and not (flags/"unapplied").exists():
        (flags/"issue").write_text(json.dumps(dict(number=41, state=sent["state"])))
    if (flags/"lost-reply").exists():
        sys.exit(1)
    print("" if (flags/"empty-reply").exists() else '{"number":8,"id":123}')
elif args[3]=="graphql" and "object(oid:" in args[-1]:
    print(json.dumps(dict(data=dict(repository=dict(old0={} if Path("still-live").exists() else None)))))
elif args[3]=="graphql":
    node=dict(userContentEdits=dict(totalCount=0, nodes=[]))
    if (flags/"revision").exists():
        node["userContentEdits"]=dict(totalCount=1, nodes=[dict(deletedAt=None, diff="BlueExample")])
    nodes = [node, node] if (flags/"leak").exists() else [node]
    print(json.dumps(dict(data=dict(nodes=nodes))))
elif args[3]=="repos/example/demo":
    if (flags/"offline").exists():
        sys.exit(1)
    visibility = (flags/"visibility").read_text() if (flags/"visibility").exists() else "public"
    print(json.dumps(dict(full_name="example/demo", visibility=visibility, default_branch="main")))
    if (flags/"origin-moves").exists():
        # The first read selects the rules. Origin changes during the second one.
        if (flags/"origin-moves").read_text():
            config = Path(".git/config")
            config.write_text(config.read_text().replace("example/demo", "example/other"))
        (flags/"origin-moves").write_text("next")
    if (flags/"turns-public").exists():
        (flags/"visibility").write_text("public")
elif args[3].endswith("/commits/main"):
    print(json.dumps(dict(sha=(flags/"default-tip").read_text())))
elif args[3].endswith("/pulls/41"):
    print(json.dumps(dict(head=dict(ref="issue/41-old"))))
elif args[3]=="user":
    print('{"id":7}')
elif "/issues/41/comments?" in args[3]:
    if (flags/"comments-unreadable").exists():
        sys.exit(1)
    query = dict(part.split("=") for part in args[3].split("?")[1].split("&"))
    size, page = int(query["per_page"]), int(query["page"])
    print(json.dumps(comments[size*(page-1):size*page]))
elif args[3].endswith("/issues/41"):
    item = json.loads((flags/"issue").read_text()) if (flags/"issue").exists() else dict(number=41, state="open")
    print(json.dumps(dict(dict(comments=len(comments)), **item)))
elif "issues/comments" in args[3] and (flags/"leak").exists():
    print('[{"node_id":"Y","body":"BlueExample"}]')
elif "/issues?" in args[3]:
    print('[{"node_id":"X", "body":"ok"}]')
elif "secret-scanning" in args[3]:
    # The last read of every audit.
    if (flags/"dirty-during-audit").exists():
        Path("changed").touch()
    if (flags/"move").exists():
        (flags/"remote").write_text((flags/"move").read_text())
    print('[{"state":"open"}]' if (flags/"alert").exists() else "[]")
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

    def use_project_cli(self):
        # This checkout contains the scanner, but no working Gate installation or ledger.
        project = "moxamax/gate-workflow-skill"
        self.git("remote", "set-url", "origin", f"https://github.com/{project}.git")
        gh = self.base/"gh"
        gh.write_text(gh.read_text().replace("example/demo", project))
        scripts = self.root/"skills/gate-workflow/scripts"
        scripts.mkdir(parents=True)
        shutil.copy(self.cli, scripts)
        self.cli = self.root/"scripts/project_privacy.py"
        self.cli.parent.mkdir()
        shutil.copy(Path(__file__).resolve().parents[1]/"scripts/project_privacy.py", self.cli)
        self.git("add", "--", "scripts/project_privacy.py", "skills/gate-workflow/scripts/privacy.py")
        self.git("commit", "-qm", "project tools")
        (self.terms.parent/"bound-v2").touch()

    def test_project_privacy_without_gate(self):
        self.use_project_cli()
        self.assertTrue(self.call("check", "維護說明")["ok"])
        self.assertTrue(self.call("staged", "一般修改")["ok"])
        self.assertEqual(self.call("check", "BlueExample", False)["category"], "private_term")
        self.assertEqual(self.call("staged", "BlueExample", False)["category"], "private_term")
        self.assertFalse((self.terms.parent/"operations.sqlite3").exists())

    def test_project_issue_without_gate_layout(self):
        self.use_project_cli()
        issue = dict(action="issue", title="文件", body="補充一個操作範例")
        self.call("github", dict(issue, body="BlueExample"), False)
        self.assertFalse(self.post.exists())
        self.assertEqual(self.call("github", issue)["number"], 8)
        self.git("remote", "set-url", "origin", "https://github.com/example/demo.git")
        self.assertEqual(self.call("github", issue, False)["category"], "wrong_repository")
        self.assertEqual(len(self.post.read_text().splitlines()), 1)

    def test_project_push_without_gate(self):
        self.use_project_cli()
        self.git("branch", "-M", "main")
        data = self.record_push()
        (self.base/"alert").touch()
        self.assert_push_blocked(data, "secret_alert")
        (self.base/"alert").unlink()
        self.assert_push_blocked(dict(data, head="0"*40), "target_changed")
        self.assert_push_blocked(dict(data, delivery="legacy"), "invalid_fields")
        self.call("push", data)
        self.assertEqual(json.loads(self.attempt.read_text())[-1], data["head"]+":refs/heads/main")
        self.assertFalse((self.terms.parent/"operations.sqlite3").exists())

    def test_project_protects_old_issue_work(self):
        self.use_project_cli()
        self.git("branch", "-M", "main")
        base = self.git("rev-parse", "HEAD")
        (self.base/"default-tip").write_text(base)
        self.git("switch", "-qc", "issue/41-old")
        self.git("commit", "--allow-empty", "-qm", "unfinished")
        data = self.record_push()
        self.assert_push_blocked(data, "reserved_branch")
        self.git("switch", "-q", "main")
        self.git("merge", "--ff-only", data["branch"])
        self.assert_push_blocked(dict(data, branch="main"), "unreleased_issue")
        (self.base/"default-tip").write_text(data["head"])
        self.git("commit", "--allow-empty", "-qm", "new change")
        self.call("push", dict(branch="main", head=self.git("rev-parse", "HEAD")))
        self.assertTrue(self.attempt.exists())
        pr = dict(action="pr", title="修正", body="驗證", head=data["branch"], base="main")
        self.call("github", pr, False)
        edit = dict(action="edit-pr", number=41, title="更新")
        self.assertEqual(self.call("github", edit, False)["category"], "reserved_branch")
        self.assertFalse(self.post.exists())
        self.assertEqual(self.call("github", dict(pr, head="maintenance"))["number"], 8)

    # Passes the checksum. Split so this file can be published.
    CARD = "4539 1488" + " 0343 6467"

    def test_github_blocks_and_redacts(self):
        for value in ["PersonZero", "BlueExample", "%42lueExample", "Someone"+"@mail.test",
                      "/Us"+"ers/other/repo", "ghp_"+"t"*32, self.CARD]:
            payload = dict(action="comment", number=1, body=value)
            result = self.call("github", payload, False)
            self.assertEqual(result["stop"], "privacy_blocked")
            self.assertNotIn(value, str(result))
            self.assertFalse(self.post.exists())

    def test_long_line_before_email(self):
        value = "a" * 131072 + " someone" + "@mail.test"
        self.assertEqual(self.call("check", value, False)["category"], "email")

    def test_checked_github_payload(self):
        self.use_project_cli()
        result = self.call("github", dict(action="comment", number=3, body="通過"))
        self.assertEqual(result["id"], 123)
        args, sent = json.loads(self.post.read_text())
        self.assertIn("repos/moxamax/gate-workflow-skill/issues/3/comments", args)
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

    def test_issue_uses_plain_language(self):
        self.use_project_cli()
        payload = dict(action="issue", title="清單", body="新增篩選。輸入空白時顯示全部。")
        self.assertEqual(self.call("github", payload)["number"], 8)
        self.assertEqual(json.loads(self.post.read_text())[1]["body"], payload["body"])
        self.call("github", dict(payload, body="BlueExample"), False)
        self.assertEqual(len(self.post.read_text().splitlines()), 1)

    def test_public_cli_cannot_bypass_delivery(self):
        folder = self.root/".git/gate-workflow-v2"
        folder.mkdir()
        (folder/"41.json").write_text(json.dumps(dict(phase="review")))
        self.call("github", dict(action="pr", base="main", head="other", body="ok", title="ok"), False)
        result = self.call("github", dict(action="edit", number=41, state="closed"), False)
        self.assertEqual(result["category"], "use_gate_workflow")
        self.call("github", dict(action="edit", number=41, body="changed"), False)
        self.call("github", dict(action="comment", number=41, body="new scope"), False)
        self.call("github", dict(action="issue", title="new", body="unrelated"), False)
        self.assertFalse(self.post.exists())
        self.assert_push_blocked(self.record_push(), "use_gate_workflow")

    def test_cli_does_not_discard_legacy_work(self):
        (self.terms.parent/"bound-v2").touch()
        self.assert_push_blocked(self.record_push(), "legacy_work")
        result = self.call("github", dict(action="edit", number=41, state="closed"), False)
        self.assertEqual(result["category"], "legacy_work")
        self.assertFalse(self.post.exists())

    def test_audit_checks_live_edits_and_alerts(self):
        self.record_push()
        head = self.git("rev-parse", "HEAD")
        for marker in [self.base/"leak", self.base/"revision", self.base/"alert"]:
            marker.touch()
            category = "secret_alert" if marker.name == "alert" else "private_term"
            self.assertEqual(self.call("audit", head, False)["category"], category)
            marker.unlink()
        self.assertEqual(self.call("audit", head)["commits"], 1)
        self.assertFalse(self.post.exists())

    def test_audit_rechecks_removed_commits_when_configured(self):
        self.record_push()
        head = self.git("rev-parse", "HEAD")
        self.terms.with_name("removed-commits.txt").write_text("a"*40+"\n")
        (self.root/"still-live").touch()
        self.assertEqual(self.call("audit", head, False)["category"], "old_commit_accessible")
        (self.root/"still-live").unlink()
        self.assertEqual(self.call("audit", head)["unresolved_old_commits"], 1)

    def stage(self, name, value):
        (self.root/name).write_bytes(value)
        self.git("add", "--", name)

    def test_unreadable_files_are_listed(self):
        self.stage("photo", b"abc\0x")
        self.stage("big5", "中文".encode("big5"))
        self.stage("note", "正常\ufffd".encode())
        self.stage("mixed", "正常\ufffd".encode() + "中文".encode("big5"))
        self.assertEqual(self.call("staged", "ok")["unread_files"], ["big5", "mixed", "photo"])
        self.git("commit", "-qm", "files")
        self.assertEqual(sorted(self.call("history", self.git("rev-parse", "HEAD"))["unread_files"]),
                         ["big5", "mixed", "photo"])
        self.stage("big5", "中文".encode("big5") + b" BlueExample")
        self.assertEqual(self.call("staged", "ok", False)["category"], "private_term")

    def test_unreadable_identity_is_blocked(self):
        with (self.root/".git/config").open("ab") as config:
            config.write(b"[user]\n\tname = " + "中文".encode("big5") + b"\n")
        self.assertEqual(self.call("staged", "ok", False)["category"], "unreadable_identity")

    def test_credential_files_are_blocked_everywhere(self):
        self.stage(".env", b"value")
        for visibility in ("public", "private"):
            (self.base/"visibility").write_text(visibility)
            self.assertEqual(self.call("staged", "ok", False)["category"], "restricted_filename")

    def test_card_numbers(self):
        digits = self.CARD.replace(" ", "")
        for value in (self.CARD, digits, self.CARD.replace(" ", "-"), f"卡號{digits}，到期 12/28", self.CARD + " 123",
                      "3700 000000" + " 00002", "62220202" + "00012349"):
            self.assertEqual(self.call("check", value, False)["category"], "card_number", value)
        for value in (digits[:-1] + "8", "a" + digits, "0." + digits, "4111 1111 1111 1111", "3714 496353 98431",
                      "2200000000000004", "1766534400000"):
            self.assertTrue(self.call("check", value)["ok"], value)

    def test_code_that_reads_secrets_is_not_a_secret(self):
        for value in ('api_key = os.environ.get("SERVICE_KEY")', 'api_key = os.environ.get("SERVICE_KEY", "")',
                      'Client(api_key=os.environ["SERVICE_KEY"])', "password: process.env.DB_PASSWORD",
                      "{ password: process.env.DB_PASSWORD, host: 'db.internal.example' }",
                      "apiKey: process.env.SERVICE_KEY!,", "access_token = get_access_token()",
                      "/tmp/build/output.log", "ctx_123456789", "user@example.com",
                      'password: process.env.DB_PASSWORD,\n"/assets/images/logo"',
                      "access_token = get_access_token()  # cached\nother = 1"):
            self.assertTrue(self.call("check", value)["ok"], value)

    def test_literal_secrets_next_to_code_are_blocked(self):
        # Split so this file can be published.
        secret, key, auth = "abcdefgh" + "12345678", "pass" + "word", "author" + "ization"
        for value in (f'{key} = "{secret}"', f"{key}={secret}", f'{key} = "{secret}("',
                      f"{key}={secret}(prod)", f"{auth}: Bearer {secret}", f"{auth}: Bearer {secret}(x)",
                      f'{key} = process.env.DB_PASSWORD || "{secret}"', f"{key} = process.env.DB_PASSWORD || `{secret}`",
                      f'{key} = process.env.DB_PASSWORD\n  || "{secret}"', f'{key} = process.env.PW || "{secret}"',
                      f'{auth} = process.env.AUTH || "Bearer {secret}"',
                      f'{key} = os.environ.get("KEY", "{secret}!")', f'{key} = os.environ.get("KEY", default="{secret}")',
                      f'{key} = os.environ.get(\n  "KEY",\n  "{secret}",\n)', f'{key} = os.getenv("KEY", "{secret}")',
                      f'{key} = os.getenv("KEY") or b"{secret}"', f'{key} = os.environ["KEY"] or "{secret}"',
                      f'{key} = os.getenv("KEY", "") or "{secret}"', f'{key} = os.getenv("KEY", None) or "{secret}"',
                      f'{key} = get_db_secret()  # note\n  or "{secret}"',
                      f'{key} = process.env.DB_PASSWORD // note\n  || "{secret}"',
                      f'{key} = config.get("KEY", "{secret}")', f'{key} = base64.b64decode("{secret}")'):
            self.assertEqual(self.call("check", value, False)["category"], "credential", value)
        self.assertEqual(self.call("check", "someone@" + "notexample.com", False)["category"], "email")

    def test_allowed_values_cover_only_themselves(self):
        address = "service@" + "shop.test"
        self.assertEqual(self.call("check", address, False)["category"], "email")
        self.terms.with_name("allowed-public.txt").write_text(address + "\nBlue\nghp_" + "t"*32 + "\n")
        self.assertTrue(self.call("check", f"客服信箱 {address}。")["ok"])
        for value, category in (("x" + address, "email"), (address + ".tw", "email"), ("BlueExample", "private_term"),
                                ("ghp_" + "t"*32, "credential")):
            self.assertEqual(self.call("check", value, False)["category"], category)

    def test_private_repository_checks_only_secrets(self):
        personal = "BlueExample someone" + "@mail.test"
        (self.base/"visibility").write_text("private")
        self.git("config", "user.email", "someone" + "@mail.test")
        self.stage("BlueExample", personal.encode())
        self.assertTrue(self.call("staged", personal)["ok"])
        for value, category in (("ghp_" + "t"*32, "credential"), (self.CARD, "card_number")):
            self.assertEqual(self.call("check", value, False)["category"], category)
            self.assertEqual(self.call("staged", value, False)["category"], category)
        # Preparing to publish uses the public rules while the repository is still private.
        self.record_push()
        self.assertEqual(self.call("audit", self.git("rev-parse", "HEAD"))["commits"], 1)
        self.git("commit", "-qm", "personal")
        for action in ("history", "audit"):
            self.assertIn(self.call(action, self.git("rev-parse", "HEAD"), False)["category"], ("email", "private_term"))

    def test_unconfirmed_visibility_uses_public_rules(self):
        for name, value in (("visibility", "internal"), ("offline", "")):
            (self.base/name).write_text(value)
            self.assertEqual(self.call("check", "BlueExample", False)["category"], "private_term")
            (self.base/name).unlink()

    def marker(self):
        return subprocess.run(["git", "config", "--local", "gateworkflow.incrementalRepo"], cwd=self.root,
                              env=self.env, capture_output=True, text=True).stdout.strip()

    def test_first_public_push_audits_everything_once(self):
        self.stage("old", b"BlueExample")
        self.git("commit", "-qm", "old")
        data = self.record_push()
        remote = self.base/"remote"
        remote.write_text("")
        (self.base/"visibility").write_text("private")
        self.assertEqual(self.call("push", data)["commits"], 2)
        self.assertEqual(self.marker(), "")
        remote.write_text(f"{data['head']}\trefs/heads/{data['branch']}\n")
        self.attempt.unlink()
        # Turning public is noticed on the next push, even when the new commit is clean.
        (self.base/"visibility").write_text("public")
        self.git("commit", "--allow-empty", "-qm", "clean")
        data["head"] = self.git("rev-parse", "HEAD")
        self.assert_push_blocked(data, "private_term")
        self.assertEqual(self.marker(), "")
        self.terms.write_text("SomethingElse\n")
        self.assertEqual(self.call("push", data)["commits"], 3)
        self.assertEqual(self.marker(), "example/demo")
        (self.base/"leak").touch()
        self.assertEqual(self.call("push", data)["commits"], 1)
        # A stay in private forgets the audit.
        (self.base/"visibility").write_text("private")
        self.call("push", data)
        self.assertEqual(self.marker(), "")

    def test_first_public_push_reads_every_remote_branch_and_tag(self):
        main = self.git("branch", "--show-current")
        self.git("switch", "-qc", "side")
        self.stage("old", b"BlueExample")
        self.git("commit", "-qm", "old")
        side = self.git("rev-parse", "HEAD")
        self.git("tag", "-am", "release", "v1")
        tag = self.git("rev-parse", "v1")
        self.git("switch", "-q", main)
        data = self.record_push()
        remote = self.base/"remote"
        for row in (f"{side}\trefs/heads/side\n", f"{tag}\trefs/tags/v1\n"):
            remote.write_text(row)
            self.assert_push_blocked(data, "private_term")
            self.assertEqual(self.call("audit", data["head"], False)["category"], "private_term")
        remote.write_text(f"{'b'*40}\trefs/heads/side\n")
        self.assert_push_blocked(data, "fetch_target")
        self.assertEqual(self.marker(), "")
        self.terms.write_text("SomethingElse\n")
        remote.write_text(f"{tag}\trefs/tags/v1\n")
        self.assertEqual(self.call("push", data)["commits"], 2)

    def real_remote(self):
        """Send pushes and remote reads to a local bare repository through real Git."""
        shim, self.attempt, self.bare = self.base/"git", self.base/"attempt", self.base/"origin.git"
        real, url = str(shim.resolve()), self.git("remote", "get-url", "origin")
        self.git("init", "-q", "--bare", str(self.bare))
        self.git("--git-dir", str(self.bare), "symbolic-ref", "HEAD", "refs/heads/main")
        shim.unlink()
        shim.write_text("#!" + sys.executable + "\n" + r'''
import json, os, sys
from pathlib import Path
base, args = Path(__file__).parent, sys.argv[1:]
if "push" in args:
    (base/"attempt").write_text(json.dumps(args))
    if (base/"tag-lost").exists():
        sys.exit()
# Every GitHub address stays on this machine, including one a test switches to.
local = [part for url in ("{URL}", "https://github.com/example/other.git")
         for part in ("-c", f"url.{base}/origin.git.insteadOf={url}")]
os.execv(REAL, ["git", *(local if {"push", "ls-remote"} & set(args) else []), *args])
'''.replace("REAL", repr(real)).replace("{URL}", url))
        shim.chmod(0o700)

    def tagged(self, *args):
        self.git("tag", *(args or ("-am", "demo v1", "v1")))
        self.real_remote()
        head = self.git("rev-parse", "HEAD")
        self.publish(f"{head}:refs/heads/main")
        return dict(tag="v1", head=head)

    def publish(self, *refspecs):
        self.git("push", "-q", "--force", str(self.bare), *refspecs)
        self.attempt.unlink()

    def published(self):
        rows = self.git("ls-remote", "--refs", str(self.bare)).splitlines()
        return {name: sha for sha, name in (row.split("\t") for row in rows)}

    def assert_tag_blocked(self, data, category):
        before = self.published()
        self.assertEqual(self.call("tag", data, False), dict(stop="privacy_blocked", category=category))
        self.assertFalse(self.attempt.exists())
        self.assertEqual(self.published(), before)

    def test_tag_publishes_one_new_tag_of_a_delivered_commit(self):
        self.git("tag", "other")
        data = self.tagged()
        # Neither uncommitted files nor a newer local commit belong to the tag.
        (self.root/"untracked").touch()
        self.git("commit", "--allow-empty", "-qm", "later")
        local, oid = self.git("for-each-ref"), self.git("rev-parse", "v1")
        result = dict(tag="v1", object=oid, commit=data["head"])
        self.assertEqual(self.call("tag", data), result)
        self.assertEqual(self.published(), {"refs/heads/main": data["head"], "refs/tags/v1": oid})
        self.assertEqual(self.git("for-each-ref"), local)
        args = json.loads(self.attempt.read_text())
        self.assertFalse([a for a in args if "force" in a or a in ("-f", "--tags", "--delete") or a[0] == "+"])
        # A repeated request reads the remote and sends nothing.
        self.attempt.unlink()
        self.assertEqual(self.call("tag", data), dict(result, already=True))
        self.assertFalse(self.attempt.exists())

    def test_lightweight_tag_from_the_project_entry(self):
        self.use_project_cli()
        data = dict(self.tagged("release/v1"), tag="release/v1")
        self.assertEqual(self.call("tag", data)["object"], data["head"])
        self.assertEqual(self.published()["refs/tags/release/v1"], data["head"])

    def test_tag_never_replaces_a_remote_tag(self):
        old = self.git("rev-parse", "HEAD")
        self.git("commit", "--allow-empty", "-qm", "second")
        data = self.tagged()
        self.publish(f"{old}:refs/tags/v1")
        self.assert_tag_blocked(data, "tag_exists")

    def test_tag_needs_a_delivered_commit(self):
        delivered = self.git("rev-parse", "HEAD")
        self.git("commit", "--allow-empty", "-qm", "local only")
        data = self.tagged()
        self.publish(f"{delivered}:refs/heads/main", f"{data['head']}:refs/heads/side")
        self.assert_tag_blocked(data, "undelivered_commit")
        # A graft claims that the remote commit already contains the local one.
        grafts = self.root/".git/info/grafts"
        grafts.parent.mkdir(exist_ok=True)
        grafts.write_text(f"{delivered} {data['head']}\n{data['head']}\n")
        self.assertEqual(self.git("rev-list", data["head"], "--not", delivered), "")
        self.assert_tag_blocked(data, "undelivered_commit")
        grafts.unlink()
        # The remote moved to a commit this clone has not fetched.
        tree = self.git("--git-dir", str(self.bare), "rev-parse", "main^{tree}")
        new = self.git("--git-dir", str(self.bare), "-c", "user.name=E", "-c", "user.email=e@example.com",
                       "commit-tree", "-m", "elsewhere", tree)
        self.git("--git-dir", str(self.bare), "update-ref", "refs/heads/main", new)
        self.assert_tag_blocked(data, "fetch_target")
        self.git("--git-dir", str(self.bare), "update-ref", "-d", "refs/heads/main")
        self.assert_tag_blocked(data, "undelivered_commit")

    def test_tag_never_resolves_to_a_similar_name(self):
        old = self.git("rev-parse", "HEAD")
        self.git("commit", "--allow-empty", "-qm", "second")
        data = self.tagged()
        similar = ("refs/heads/refs/tags/v1", "refs/remotes/refs/tags/v1/HEAD")
        self.publish(*(f"{old}:{name}" for name in similar))
        oid = self.git("rev-parse", "v1")
        # A branch named like the tag object must not become the source.
        self.git("update-ref", "refs/heads/" + oid, old)
        self.call("tag", data)
        self.assertEqual(self.published(), {"refs/heads/main": data["head"], "refs/tags/v1": oid,
                                            **dict.fromkeys(similar, old)})
        self.git("branch", "refs/tags/v2")
        for name in ("v2", "V1"):
            self.attempt.unlink(missing_ok=True)
            self.assert_tag_blocked(dict(data, tag=name), "invalid_tag")

    def test_private_tag_follows_visibility_changes(self):
        (self.base/"visibility").write_text("private")
        self.git("config", "--local", "gateworkflow.incrementalRepo", "example/demo")
        data = self.tagged("-am", "BlueExample", "v1")
        (self.base/"turns-public").touch()
        self.assert_tag_blocked(data, "target_changed")
        (self.base/"turns-public").unlink()
        (self.base/"visibility").write_text("private")
        (self.base/"origin-moves").touch()
        self.assert_tag_blocked(data, "target_changed")
        (self.base/"origin-moves").unlink()
        self.git("remote", "set-url", "origin", "https://github.com/example/demo.git")
        self.call("tag", data)
        # Becoming public again needs a full audit, which reads this tag.
        self.assertEqual(self.marker(), "")

    def test_tag_checks_its_own_content(self):
        data = self.tagged("-am", "BlueExample", "v1")
        self.assert_tag_blocked(data, "private_term")
        self.git("tag", "-f", "-am", "ghp_" + "t"*32, "v1")
        self.assert_tag_blocked(data, "credential")
        self.git("tag", "BlueExample")
        self.assert_tag_blocked(dict(data, tag="BlueExample"), "private_term")

    def test_tag_rejects_other_targets(self):
        old = self.git("rev-parse", "HEAD")
        self.git("commit", "--allow-empty", "-qm", "second")
        self.git("tag", "-am", "outer", "outer", self.git("rev-parse", "HEAD^{tree}"))
        data = self.tagged()
        for change, category in ((dict(head=old), "invalid_tag"), (dict(tag="v2"), "invalid_tag"),
                                 (dict(tag="outer"), "invalid_tag"), (dict(tag="v1:refs/heads/main"), "invalid_tag"),
                                 (dict(tag="*"), "invalid_tag"), (dict(tag="../heads/main"), "invalid_tag"),
                                 (dict(head="HEAD"), "invalid_input"), (dict(tag=1), "invalid_input"),
                                 (dict(force=True), "invalid_fields")):
            self.assert_tag_blocked(dict(data, **change), category)
        self.git("remote", "set-url", "--push", "origin", "https://github.com/example/other.git")
        self.assert_tag_blocked(data, "target_changed")

    def test_tag_reports_an_unconfirmed_push(self):
        data = self.tagged()
        (self.base/"tag-lost").touch()
        self.assertEqual(self.call("tag", data, False)["category"], "tag_unconfirmed")
        self.assertTrue(self.attempt.exists())
        self.assertEqual(self.git("for-each-ref", "refs/gate-workflow-tag"), "")

    def test_refused_push_does_not_record_an_audit(self):
        folder = self.root/".git/gate-workflow-v2"
        folder.mkdir()
        (folder/"41.json").write_text(json.dumps(dict(phase="review")))
        self.assert_push_blocked(self.record_push(), "use_gate_workflow")
        self.assertEqual(self.marker(), "")

    def test_push_stops_when_the_repository_turns_public(self):
        (self.base/"visibility").write_text("private")
        (self.base/"turns-public").touch()
        self.assert_push_blocked(self.record_push(), "target_changed")

    def test_private_push_blocks_new_secrets(self):
        (self.base/"visibility").write_text("private")
        self.stage("note", b"ghp_" + b"t"*32)
        self.git("commit", "-qm", "secret")
        data = self.record_push()
        (self.base/"remote").write_text("")
        self.assertEqual(self.call("push", data, False)["category"], "credential")
        self.assertFalse(self.attempt.exists())

    def test_new_branch_starts_from_the_remote_default(self):
        base = self.incremental()
        self.git("switch", "-qc", "topic")
        self.git("commit", "--allow-empty", "-qm", "clean")
        data = self.record_push()
        (self.base/"remote").write_text(f"{base}\tHEAD\n{'c'*40}\trefs/other/refs/heads/topic\n")
        result = self.call("push", data)
        self.assertEqual((result["base"], result["commits"]), (base, 1))
        (self.base/"remote").write_text(f"{'b'*40}\tHEAD\n")
        self.attempt.unlink()
        self.assert_push_blocked(data, "fetch_target")

    def record_push(self):
        shim = self.base / "git"
        real = str(shim.resolve())
        shim.unlink()
        shim.write_text("#!" + sys.executable + "\n" + r'''
import fcntl, json, os, signal, sys, time
from pathlib import Path
base = Path(__file__).parent
if "push" in sys.argv[1:]:
    lock = Path(sys.argv[sys.argv.index("-C")+1])/".git/gate-workflow-v2/lock"
    if lock.exists():
        try:
            fcntl.flock(lock.open("a"), fcntl.LOCK_EX | fcntl.LOCK_NB)
            (base/"unlocked").touch()
        except BlockingIOError:
            pass
    (base/"attempt").write_text(json.dumps(sys.argv[1:]))
    if (base/"interrupt").exists():
        os.kill(os.getppid(), signal.SIGINT)
        time.sleep(5)
elif "rev-list" in sys.argv[1:] and "--not" in sys.argv[1:] and (base/"broken").exists():
    sys.exit(128)
elif "ls-remote" in sys.argv[1:] and sys.argv[-1] == "refs/heads/issue/*":
    if (base/"remote-issues").exists():
        print((base/"remote-issues").read_text())
elif "ls-remote" in sys.argv[1:]:
    remote = base/"remote"
    print(remote.read_text() if remote.exists() else "", end="")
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
        self.use_project_cli()
        base = self.incremental()
        self.git("config", "--local", "gateworkflow.incrementalRepo", "moxamax/gate-workflow-skill")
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
        result = self.call("push", self.record_push(), False)
        self.assertEqual(result["category"], "credential")
        self.assertEqual(result["object_id"], self.git("rev-parse", "HEAD:note"))
        self.assertNotIn("t"*32, str(result))
        self.assertFalse(self.attempt.exists())

    def test_common_words_and_credential_prefixes(self):
        self.assertTrue(self.call("check", "task-queue-worker disk-cache-directory asia-pacific-region")["ok"])
        for prefix in ("sk-", "ASIA", "AKIA", "ghp_"):
            value = prefix + "a"*24
            result = self.call("check", value, False)
            self.assertEqual(result["category"], "credential")
            self.assertNotIn(value, str(result))

    def test_incremental_checks_modified_binary(self):
        self.incremental()
        (self.root/"photo").write_bytes(b"other\0")
        self.git("commit", "-qam", "change")
        self.assertEqual(self.call("push", self.record_push())["unread_files"], ["photo"])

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
        (self.base/"move").unlink()
        # Without a usable starting point or an audit of this very repository, everything is read.
        remote.write_text("")
        self.assert_push_blocked(data, "private_term")
        remote.write_text(f"{base}\trefs/heads/{data['branch']}\n")
        self.git("config", "--local", "gateworkflow.incrementalRepo", "example/other")
        self.assert_push_blocked(data, "private_term")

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
        self.use_project_cli()
        old_head = self.git("rev-parse", "HEAD")
        self.git("commit", "--allow-empty", "-qm", "second")
        data = self.record_push()
        self.git("remote", "set-url", "--push", "origin", "https://github.com/example/other.git")
        self.assert_push_blocked(data, "target_changed")
        self.git("remote", "set-url", "--push", "origin", "https://github.com/moxamax/gate-workflow-skill.git")
        self.assert_push_blocked(dict(data, head=old_head), "target_changed")
        self.assert_push_blocked(dict(data, branch=data["branch"]+"-other"), "target_changed")
        (self.root/"untracked").touch()
        self.assert_push_blocked(data, "target_changed")
        (self.root/"untracked").unlink()
        self.call("push", data)
        args = json.loads(self.attempt.read_text())
        self.assertEqual(args[-1], data["head"] + ":refs/heads/" + data["branch"])
        self.assertNotIn("--force", args)

    def test_direct_push_without_job(self):
        self.git("branch", "-M", "main")
        data = self.record_push()
        (self.base/"leak").touch()
        self.assert_push_blocked(data, "private_term")
        (self.base/"leak").unlink()
        self.assert_push_blocked(dict(data, approval="request"), "invalid_fields")
        self.assertEqual(self.call("push", data)["commits"], 1)
        self.assertFalse((self.base/"unlocked").exists(), "Gate could start during the push")
        args = json.loads(self.attempt.read_text())
        self.assertEqual(args[-1], data["head"] + ":refs/heads/main")
        self.assertNotIn("--force", args)

    def test_direct_push_ignores_finished_work_and_respects_the_lock(self):
        folder = self.root/".git/gate-workflow-v2"
        folder.mkdir()
        for number, phase in ((41, "done"), (42, "cancelled")):
            (folder/f"{number}.json").write_text(json.dumps(dict(phase=phase)))
        data = self.record_push()
        with (folder/"lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assert_push_blocked(data, "busy")
        self.call("push", data)
        self.assertTrue(self.attempt.exists())

    def test_direct_push_passes_paused_work_without_remote_effects(self):
        self.git("branch", "-M", "main")
        (self.base/"default-tip").write_text(self.git("rev-parse", "HEAD"))
        folder = self.root/".git/gate-workflow-v2"
        folder.mkdir()
        record, held = folder/"41.json", dict(phase="deliver", hold="wait for user")
        data = self.record_push()
        for change in (dict(pending="push"), dict(pr=5), dict(merged="a"*40)):
            record.write_text(json.dumps(dict(held, **change)))
            self.assert_push_blocked(data, "use_gate_workflow")
        record.write_text(json.dumps(held))
        self.git("switch", "-qc", "issue/41")
        self.git("commit", "--allow-empty", "-qm", "unfinished")
        self.git("switch", "-qc", "topic")
        self.assert_push_blocked(dict(branch="topic", head=self.git("rev-parse", "HEAD")), "unreleased_issue")
        self.git("switch", "-q", "main")
        close = dict(action="edit", number=41, state="closed")
        self.assertEqual(self.call("github", close, False)["category"], "use_gate_workflow")
        self.call("push", data)
        self.assertTrue(self.attempt.exists())

    def test_direct_push_never_carries_issue_work(self):
        self.git("branch", "-M", "main")
        base = self.git("rev-parse", "HEAD")
        (self.base/"default-tip").write_text(base)
        self.git("switch", "-qc", "issue/41-old")
        self.git("commit", "--allow-empty", "-qm", "unfinished")
        data = self.record_push()
        self.assert_push_blocked(data, "use_gate_workflow")
        self.git("switch", "-qc", "topic")
        self.assert_push_blocked(dict(data, branch="topic"), "unreleased_issue")
        (self.base/"default-tip").write_text("a"*40)
        self.assert_push_blocked(dict(data, branch="topic"), "fetch_target")
        (self.base/"default-tip").write_text(base)
        self.git("switch", "-q", "main")
        self.git("commit", "--allow-empty", "-qm", "ordinary change")
        head = self.git("rev-parse", "HEAD")
        self.call("push", dict(branch="main", head=head))
        self.assertEqual(json.loads(self.attempt.read_text())[-1], head + ":refs/heads/main")

    def test_direct_push_finds_issue_work_outside_local_branches(self):
        self.git("branch", "-M", "main")
        base = self.git("rev-parse", "HEAD")
        (self.base/"default-tip").write_text(base)
        self.git("commit", "--allow-empty", "-qm", "unfinished")
        data = self.record_push()
        self.git("update-ref", "refs/remotes/origin/issue/41", data["head"])
        self.assert_push_blocked(data, "unreleased_issue")
        self.git("update-ref", "-d", "refs/remotes/origin/issue/41")
        remote = self.base/"remote-issues"
        remote.write_text(f"{data['head']}\trefs/heads/issue/41\n")
        self.assert_push_blocked(data, "unreleased_issue")
        remote.write_text(f"{'b'*40}\trefs/heads/issue/41\n")
        self.assert_push_blocked(data, "fetch_issue_branches")
        remote.write_text(f"{base}\trefs/heads/issue/41\n")
        (self.base/"broken").touch()
        self.assert_push_blocked(data, "check_or_operation_failed")
        (self.base/"broken").unlink()
        self.call("push", data)
        self.assertTrue(self.attempt.exists())

    def test_interrupted_push_hides_local_paths(self):
        data = self.record_push()
        (self.base/"interrupt").touch()
        # A background shell ignores SIGINT. A handled signal resets to the default in the child.
        self.addCleanup(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, signal.default_int_handler))
        self.assertEqual(self.call("push", data, False), dict(stop="privacy_blocked", category="interrupted"))
        self.assertTrue(self.attempt.exists())

    def test_direct_close_requires_confirmation(self):
        close = dict(action="edit", number=41, state="closed")
        for flags in (["unapplied"], ["lost-reply"], ["empty-reply"], ["unapplied", "lost-reply"]):
            for name in flags:
                (self.base/name).touch()
            self.assertEqual(self.call("github", close, False)["category"], "close_unconfirmed")
            for name in flags:
                (self.base/name).unlink()
            (self.base/"issue").unlink(missing_ok=True)
        self.assertEqual(len(self.post.read_text().splitlines()), 4)

    def test_direct_close_without_job(self):
        folder = self.root/".git/gate-workflow-v2"
        folder.mkdir()
        (folder/"42.json").write_text(json.dumps(dict(phase="review")))
        close = dict(action="edit", number=41, state="closed")
        for item in (dict(number=41, state="open", pull_request={}), dict(number=41, state="closed"),
                     dict(number=5, state="open")):
            (self.base/"issue").write_text(json.dumps(item))
            self.assertEqual(self.call("github", close, False)["category"], "issue_not_open")
        (self.base/"issue").unlink()
        self.assertFalse(self.post.exists())
        self.assertEqual(self.call("github", close)["number"], 8)
        args, sent = json.loads(self.post.read_text())
        self.assertIn("repos/example/demo/issues/41", args)
        self.assertEqual(sent, dict(state="closed"))

    REPORT = "\n已重開服務。\n\n觀察一天正常。\n"
    CLOSE = dict(action="edit", number=41, state="closed", comment=REPORT)

    def writes(self):
        # Route and body of every write, in order.
        lines = self.post.read_text().splitlines() if self.post.exists() else []
        return [(args[3].removeprefix("repos/example/demo/"), sent) for args, sent in map(json.loads, lines)]

    NOTE = "> 🤖 由 agent 代發，內容經本人在對話中同意\n\n"
    COMMENTED = ("issues/41/comments", dict(body=NOTE + REPORT))
    CLOSED = ("issues/41", dict(state="closed"))

    def store_comments(self, *rows):
        (self.base/"comments").write_text(json.dumps(
            [dict(id=n, user=user and dict(id=user), body=body) for n, (user, body) in enumerate(rows, 1)]))

    def test_close_comments_first(self):
        self.assertEqual(self.call("github", self.CLOSE)["number"], 8)
        self.assertEqual(self.writes(), [self.COMMENTED, self.CLOSED])

    def test_close_comment_is_checked_before_any_write(self):
        for value, category in (("BlueExample", "private_term"), ("", "invalid_input"), (" \n", "invalid_input"),
                                (None, "invalid_input"), (["ok"], "invalid_input")):
            result = self.call("github", dict(self.CLOSE, comment=value), False)
            self.assertEqual(result["category"], category)
        self.assertEqual(self.writes(), [])

    def test_close_comment_keeps_close_conditions(self):
        for item in (dict(number=41, state="open", pull_request={}), dict(number=41, state="closed"),
                     dict(number=5, state="open")):
            (self.base/"issue").write_text(json.dumps(item))
            self.assertEqual(self.call("github", self.CLOSE, False)["category"], "issue_not_open")
        (self.base/"issue").unlink()
        folder = self.root/".git/gate-workflow-v2"
        folder.mkdir(exist_ok=True)
        (folder/"41.json").write_text(json.dumps(dict(phase="review")))
        self.assertEqual(self.call("github", self.CLOSE, False)["category"], "use_gate_workflow")
        self.assertEqual(self.writes(), [])

    def test_close_comment_is_not_repeated_after_failed_close(self):
        (self.base/"unapplied").touch()
        self.assertEqual(self.call("github", self.CLOSE, False)["category"], "close_unconfirmed")
        (self.base/"unapplied").unlink()
        self.call("github", self.CLOSE)
        self.assertEqual(self.writes(), [self.COMMENTED, self.CLOSED, self.CLOSED])

    def test_close_comment_with_unknown_result(self):
        # Nothing arrived: never close. The next run finds no comment and sends it.
        for name in ("comment-lost", "comment-unapplied"):
            (self.base/name).touch()
        self.assertEqual(self.call("github", self.CLOSE, False)["category"], "comment_unconfirmed")
        self.assertEqual(self.writes(), [self.COMMENTED])
        (self.base/"comment-unapplied").unlink()
        # It arrived and only the reply was lost: reading it back is enough to close.
        self.call("github", self.CLOSE)
        self.assertEqual(self.writes(), [self.COMMENTED, self.COMMENTED, self.CLOSED])

    def test_close_comment_success_reply_still_needs_read_back(self):
        (self.base/"comment-unapplied").touch()
        self.assertEqual(self.call("github", self.CLOSE, False)["category"], "comment_unconfirmed")
        self.assertEqual(self.writes(), [self.COMMENTED])

    def test_close_comment_stops_when_comments_are_unclear(self):
        (self.base/"comments-unreadable").touch()
        self.call("github", self.CLOSE, False)
        (self.base/"comments-unreadable").unlink()
        (self.base/"issue").write_text(json.dumps(dict(number=41, state="open", comments=1)))
        self.assertEqual(self.call("github", self.CLOSE, False)["category"], "comments_unverified")
        self.assertEqual(self.writes(), [])

    def test_close_comment_finds_own_copy_on_later_page(self):
        self.store_comments(*[(5, "其他")]*120, (7, (self.NOTE + self.REPORT).strip().replace("\n", "\r\n")), (5, "後續"))
        self.call("github", self.CLOSE)
        self.assertEqual(self.writes(), [self.CLOSED])

    def test_close_comment_ignores_copies_by_others(self):
        self.store_comments((5, self.NOTE + self.REPORT), (None, self.NOTE + self.REPORT),
                            (7, self.NOTE + self.REPORT + "補充"))
        self.call("github", self.CLOSE)
        self.assertEqual(self.writes(), [self.COMMENTED, self.CLOSED])

    def test_close_comment_allows_no_other_change(self):
        for change in (dict(state="open"), dict(title="hello"), dict(body="hello")):
            self.assertEqual(self.call("github", dict(self.CLOSE, **change), False)["category"], "use_gate_workflow")
        self.call("github", dict(action="edit", number=41, comment="hello"), False)
        self.call("github", dict(action="comment", number=41, body="hello", comment="hello"), False)
        self.use_project_cli()
        self.assertEqual(self.call("github", self.CLOSE, False)["category"], "invalid_fields")
        self.assertEqual(self.writes(), [])

    COMMENT = dict(action="comment", number=41, body=REPORT)

    def test_direct_comment_is_marked_and_leaves_issue_open(self):
        self.assertEqual(self.call("github", self.COMMENT), dict(number=41, id=1))
        self.assertEqual(self.writes(), [self.COMMENTED])
        # The same request again finds the first copy.
        self.assertEqual(self.call("github", self.COMMENT), dict(number=41, id=1))
        self.assertEqual(self.writes(), [self.COMMENTED])

    def test_direct_comment_is_checked_before_any_write(self):
        for change, category in ((dict(body="BlueExample"), "private_term"), (dict(body=" \n"), "invalid_input"),
                                 (dict(body=None), "invalid_input"), (dict(number=True), "invalid_target"),
                                 (dict(number="41"), "invalid_target"), (dict(number=0), "invalid_target"),
                                 (dict(state="closed"), "invalid_fields"), (dict(title="hi"), "invalid_fields"),
                                 (dict(comment="hi"), "invalid_fields")):
            self.assertEqual(self.call("github", dict(self.COMMENT, **change), False)["category"], category)
        self.assertEqual(self.call("github", dict(action="comment", number=41), False)["category"], "invalid_fields")
        self.assertEqual(self.writes(), [])

    def test_direct_comment_needs_open_issue_without_active_work(self):
        for item in (dict(number=41, state="open", pull_request={}), dict(number=41, state="closed"),
                     dict(number=5, state="open")):
            (self.base/"issue").write_text(json.dumps(item))
            self.assertEqual(self.call("github", self.COMMENT, False)["category"], "issue_not_open")
        (self.base/"issue").unlink()
        folder = self.root/".git/gate-workflow-v2"
        folder.mkdir(exist_ok=True)
        held = dict(phase="deliver", hold="wait for user")
        for job in (dict(phase="develop"), dict(phase="review"), dict(held, pending="push"), dict(held, pr=5),
                    dict(held, merged="a"*40)):
            (folder/"41.json").write_text(json.dumps(job))
            self.assertEqual(self.call("github", self.COMMENT, False)["category"], "use_gate_workflow")
        self.assertEqual(self.writes(), [])
        (folder/"41.json").write_text(json.dumps(dict(phase="cancelled")))
        self.call("github", self.COMMENT)
        self.assertEqual(self.writes(), [self.COMMENTED])

    def test_direct_comment_on_paused_work_keeps_the_record(self):
        folder = self.root/".git/gate-workflow-v2"
        folder.mkdir(exist_ok=True)
        record = json.dumps(dict(phase="develop", hold="rework_limit"))
        (folder/"41.json").write_text(record)
        self.call("github", self.COMMENT)
        self.assertEqual(self.writes(), [self.COMMENTED])
        self.assertEqual((folder/"41.json").read_text(), record)
        # Closing stays with Gate, with or without a comment.
        for close in (self.CLOSE, dict(action="edit", number=41, state="closed")):
            self.assertEqual(self.call("github", close, False)["category"], "use_gate_workflow")
        self.assertEqual(self.writes(), [self.COMMENTED])

    def test_direct_comment_with_unknown_result(self):
        (self.base/"comment-unapplied").touch()
        self.assertEqual(self.call("github", self.COMMENT, False)["category"], "comment_unconfirmed")
        (self.base/"comment-unapplied").unlink()
        (self.base/"comment-lost").touch()
        # Only the reply was lost: reading it back confirms it.
        self.assertEqual(self.call("github", self.COMMENT)["id"], 1)
        self.assertEqual(self.writes(), [self.COMMENTED, self.COMMENTED])

    def test_other_direct_writes_stay_blocked(self):
        for payload in (dict(action="issue", title="hi", body="hello"),
                        dict(action="edit", number=41, state="open"),
                        dict(action="edit", number=41, state="closed", body="changed"),
                        dict(action="edit-comment", number=41, body="hello"),
                        dict(action="edit-pr", number=41, title="hello"),
                        dict(action="pr", title="hi", body="hello", head="topic", base="main")):
            self.assertEqual(self.call("github", payload, False)["category"], "use_gate_workflow")
        self.assertFalse(self.post.exists())
