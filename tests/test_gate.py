"""Exercise the installed CLI with real Git worktrees and offline GitHub and push substitutes."""
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import unittest


SKILL = Path(__file__).resolve().parents[1] / "skills/gate-workflow"
GH = r'''
import json, sys
from pathlib import Path
base = Path(__file__).parent
url = sys.argv[4].removeprefix("repos/example/demo").lstrip("/")
def read(name):
    return json.loads((base/name).read_text())
def save(name, value):
    (base/name).write_text(json.dumps(value))
def comments():
    if (base/"comments").exists():
        return read("comments")
    return [dict(id=1, author_association="OWNER", user=dict(id=7, login="example", type="User"),
                 body="new instruction", updated_at="today")]
def history(key):
    issue = key == "I141"
    row = read("issue") if issue else next(r for r in comments() if key == "C"+str(r["id"]))
    node = dict(__typename="Issue" if issue else "IssueComment", id=key, body=row["body"] or "",
                lastEditedAt=None, editor=None, userContentEdits=dict(totalCount=0, nodes=[]))
    if issue:
        node.update(title=row["title"], timelineItems=dict(totalCount=0, nodes=[]))
    if (base/"history").exists():
        changes = read("history").get(key, {})
        if changes is None:
            return None
        node.update(changes)
    return node
if "--input" in sys.argv:
    payload = json.load(sys.stdin)
    with (base/"writes").open("a") as log:
        print(url, file=log)
    if url == "issues":
        result = dict(number=41)
    elif url == "pulls":
        save("pr", dict(number=5, state="open", merged=False, head=dict(
            repo=dict(full_name="example/demo"), ref=payload["head"], sha=read("topic")),
            base=dict(ref=payload["base"])))
        result = read("pr")
    elif url in ("issues/41", "issues/42"):
        save("issue", dict(read("issue"), **payload))
        result = read("issue")
    else:
        sys.exit(1)
    if (base/"lost-write").exists():
        sys.exit(1)
elif url == "":
    result = dict(full_name="example/demo", default_branch="main", owner=read("owner"))
elif url == "user":
    result = read("viewer")
elif url == "graphql":
    ids = [arg.split("=", 1)[1] for arg in sys.argv if arg.startswith("ids[]=")]
    result = dict(data=dict(nodes=[history(key) for key in ids]))
    if (base/"graphql-error").exists():
        result["errors"] = [dict(message="internal details")]
    if (base/"arrival").exists():
        rows = read("comments") + [read("arrival")]
        save("comments", rows)
        save("issue", dict(read("issue"), comments=len(rows), updated_at="later"))
        (base/"arrival").unlink()
elif url in ("issues/41", "issues/42"):
    result = read("issue")
elif url.startswith("issues/41/comments?"):
    start = (int(url.split("page=")[-1])-1)*100
    result = [None] if (base/"malformed").exists() else [
        dict(row, node_id="C"+str(row["id"])) for row in comments()[start:start+100]]
elif url == "commits/main":
    result = dict(sha=read("tip"))
elif url.startswith("commits/issue"):
    result = dict(sha=read("topic"))
elif url == "pulls/5":
    result = read("pr")
elif url.startswith("issues?"):
    (base/"full-audit").touch()
    result = []
elif url.startswith("pulls?"):
    if (base/"move-before-pr").exists():
        save("topic", read("tip"))
    result = [read("pr")] if (base/"pr").exists() else []
elif url.startswith("secret-scanning") and (base/"alert").exists():
    result = [1]
else:
    result = []
print(json.dumps(result))
'''
GIT = r'''
import json, os, signal, sys, time
from pathlib import Path
base = Path(__file__).parent
if "rev-list" in sys.argv and "--parents" in sys.argv:
    (base/"range").write_text(sys.argv[-1])
if "ls-remote" in sys.argv[1:]:
    if "HEAD" in sys.argv:
        print(json.loads((base/"tip").read_text())+"\tHEAD")
    if (base/"topic").exists():
        print(json.loads((base/"topic").read_text())+"\t"+sys.argv[-1])
elif "push" in sys.argv[1:]:
    sha, ref = sys.argv[-1].split(":")
    with (base/"pushes").open("a") as out:
        print(sys.argv[-1], file=out)
    if (base/"failed").exists():
        sys.exit(1)
    if (base/"interrupt").exists():
        os.kill(os.getppid(), signal.SIGINT)
        time.sleep(5)
    (base/("tip" if ref=="refs/heads/main" else "topic")).write_text(json.dumps(sha))
    if (base/"lost").exists():
        sys.exit(1)
else:
    os.execv(REAL, ["git", *sys.argv[1:]])
'''


class GateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.main, self.root = self.base/"main", self.base/"work"
        self.main.mkdir()
        self.cli = shutil.copytree(SKILL, self.base/"tool")/"scripts/gate.py"
        for name, body in [("gh", GH), ("git", GIT.replace("REAL", repr(shutil.which("git"))))]:
            tool = self.base/name
            tool.write_text("#!"+sys.executable+"\n"+body)
            tool.chmod(0o700)
        self.env = dict(PATH=str(self.base), GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        HOME=str(self.base/"home"))
        self.git("init", "-q", "-b", "main", root=self.main)
        self.git("config", "user.name", "Example", root=self.main)
        self.git("config", "user.email", "a@users.noreply.github.com", root=self.main)
        self.git("remote", "add", "origin", "https://github.com/example/demo.git", root=self.main)
        self.tip = self.commit("base", self.main)
        self.write("tip", self.tip)
        self.write("owner", dict(type="User", id=7, login="example"))
        self.write("viewer", self.read("owner"))
        self.write("issue", dict(state="open", number=41, title="清單", body="顯示項目", comments=0,
                                id=141, node_id="I141", author_association="OWNER", user=self.read("owner")))
        self.git("worktree", "add", "-qb", "issue/41-list", str(self.root), root=self.main)
        self.start = dict(author="codex", reviewer="claude", method="merge", effects="ci", approval="request-1")
        self.worker = "first"

    def git(self, *args, root=None):
        return subprocess.check_output(["git", *args], cwd=root or self.root, env=self.env, text=True).strip()

    def commit(self, label, root=None):
        self.git("commit", "-q", "--allow-empty", "-m", label, root=root)
        return self.git("rev-parse", "HEAD", root=root)

    def write(self, name, data):
        (self.base/name).write_text(json.dumps(data))

    def read(self, name):
        return json.loads((self.base/name).read_text())

    def call(self, action, error=None, **args):
        payload = dict(issue=41, worker=self.worker)
        payload.update(args)
        proc = subprocess.run([sys.executable, "-B", self.cli, "--root", self.root, action],
                              cwd=self.base, env=self.env, input=json.dumps(payload),
                              text=True, capture_output=True, timeout=20)
        self.assertEqual(proc.stderr, "")
        out = json.loads(proc.stdout)
        self.assertEqual((proc.returncode, out.get("stop")), (1 if error else 0, error), out)
        return out

    def review_args(self, token, verdict="PASS"):
        return dict(round=token, reviewer="claude", verdict=verdict,
                    dispatch="run-"+token, reply="result-"+token,
                    evidence=[dict(item="list", observed="1 row", source="test_list")])

    def test_resume_preserves_review(self):
        self.assertEqual(self.call("start", **self.start)["phase"], "develop")
        self.call("start", "already_started", **self.start)
        self.head = self.commit("change")
        handoff = self.call("submit", checks="unit tests passed")
        self.assertEqual(handoff["phase"], "review")
        self.assertEqual(handoff["head"], self.head)
        self.call("resume", "exit_unverified", worker="new")
        self.worker = "new"
        self.call("resume", previous="first", exit_proof="confirmed exit")
        self.call("submit", "not_owner", worker="first")
        self.assertEqual(self.call("status")["round"], handoff["round"])
        self.call("review", "not_independent", reviewer="codex", verdict="PASS",
                  round=handoff["round"], evidence="seen")
        passed = self.verdict(handoff["round"])
        self.assertEqual(passed["phase"], "deliver")
        self.worker = "third"
        after = self.call("resume", previous="new", exit_proof="confirmed exit")
        self.assertEqual(after["phase"], "deliver")
        self.assertEqual(after["round"], handoff["round"])

    def submit(self, **options):
        self.call("start", **dict(self.start, **options))
        self.head = self.commit("change")
        return self.call("submit", checks="unit")["round"]

    def verdict(self, token, verdict="PASS", error=None):
        return self.call("review", error, **self.review_args(token, verdict))

    def test_recheck_after_resume(self):
        self.verdict(self.submit())
        self.commit("integrate change")
        self.worker = "second"
        self.assertEqual(self.call("resume", previous="first", exit_proof="exit")["phase"], "develop")
        self.assertEqual(self.call("submit", checks="rerun")["phase"], "review")

    def test_target_and_scope_change(self):
        token = self.submit()
        self.verdict("0"*32, error="wrong_round")
        self.write("tip", self.commit("other branch", self.main))
        self.assertEqual(self.verdict(token)["phase"], "develop")
        self.call("submit", "integrate_target", checks="rerun")
        self.git("merge", "-qm", "update", "main")
        updated = self.call("submit", checks="rerun")
        self.assertNotEqual(updated["round"], token)
        self.write("issue", dict(self.read("issue"), comments=1))
        self.verdict(updated["round"], error="issue_changed")
        self.assertEqual(self.call("reapprove", approval="second")["phase"], "develop")

    def test_hold_and_rework_limit(self):
        token = self.submit()
        self.call("pause", reason="decision")
        self.verdict(token, error="paused")
        self.call("continue", decision="approved")
        for i in range(3):
            result = self.verdict(token, "REWORK")
            self.assertEqual(result["phase"], "develop")
            self.commit(str(i))
            if i < 2:
                token = self.call("submit", checks="rerun")["round"]
        self.assertEqual(result["hold"], "rework_limit")
        self.call("submit", "paused", checks="rerun")
        self.call("continue", decision="proceed")
        token = self.call("submit", checks="rerun")["round"]
        self.assertEqual(self.verdict(token, "BLOCKED")["hold"], "review_blocked")

    def test_merge_and_close(self):
        token = self.submit()
        self.call("deliver", "wrong_phase")
        self.assertFalse((self.base/"pushes").exists())
        self.verdict(token)
        self.worker = "replacement"
        self.call("resume", previous="first", exit_proof="confirmed")
        result = self.call("deliver")
        self.assertEqual((result["phase"], result["merged"]), ("done", self.head))
        self.assertEqual(self.git("rev-parse", "main"), self.head)
        self.assertEqual(self.read("issue")["state"], "closed")
        self.assertEqual((self.base/"pushes").read_text().splitlines(), [self.head+":refs/heads/main"])
        self.call("deliver", "already_done")

    def test_stale_after_pass(self):
        self.verdict(self.submit())
        self.write("tip", self.commit("other", self.main))
        self.assertEqual(self.call("deliver")["phase"], "develop")
        self.assertFalse((self.base/"pushes").exists())

    def test_delivery_checks_and_recovery(self):
        self.verdict(self.submit())
        dirty = self.main/"note"
        dirty.write_text("keep")
        self.call("deliver", "main_not_ready")
        self.assertEqual(dirty.read_text(), "keep")
        dirty.unlink()
        (self.base/"alert").touch()
        self.call("deliver", "secret_alert")
        self.assertFalse((self.base/"pushes").exists())
        self.assertEqual(self.git("rev-parse", "main"), self.tip)
        (self.base/"alert").unlink()
        (self.base/"lost").touch()
        self.call("deliver", "check_failed")
        self.assertEqual(self.call("status")["pending"], "push")
        self.call("cancel", "reconcile_delivery", decision="cancel", exit_proof="exit")
        self.assertEqual(self.read("tip"), self.head)
        self.assertEqual(self.call("deliver")["phase"], "done")
        self.assertEqual(len((self.base/"pushes").read_text().splitlines()), 1)

    def test_interrupted_push_keeps_the_pending_record(self):
        self.verdict(self.submit())
        (self.base/"interrupt").touch()
        # A background shell ignores SIGINT. A handled signal resets to the default in the child.
        self.addCleanup(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, signal.default_int_handler))
        self.call("deliver", "interrupted")
        self.assertEqual(self.call("status")["pending"], "push")

    def test_pr_and_lost_receipts(self):
        self.verdict(self.submit(method="pr"))
        (self.base/"lost-write").touch()
        self.call("deliver", "check_failed")
        self.assertEqual(self.call("status")["pending"], "pr")
        self.assertEqual(self.call("deliver")["pr"], 5)
        self.call("cancel", "pr_active", decision="cancel", exit_proof="exit")
        self.assertEqual(self.read("issue")["state"], "open")
        self.write("pr", dict(self.read("pr"), merged=True, state="closed", merge_commit_sha=self.head))
        self.write("tip", self.head)
        self.call("deliver", "check_failed")
        self.assertEqual(self.call("deliver")["phase"], "done")
        self.assertEqual((self.base/"writes").read_text().splitlines(), ["pulls", "issues/41"])

    def test_cancel_from_main_after_issue_closed(self):
        self.submit()
        self.write("issue", dict(self.read("issue"), state="closed"))
        self.root = self.main
        self.call("cancel", "missing_text", decision="")
        result = self.call("cancel", decision="stop request", exit_proof="no pending operations")
        self.assertEqual(result["phase"], "cancelled")
        self.assertEqual(self.git("rev-parse", "issue/41-list"), self.head)
        self.assertFalse((self.base/"writes").exists())
        self.write("issue", dict(self.read("issue"), number=42, state="open"))
        self.root = self.base/"next"
        self.git("worktree", "add", "-qb", "issue/42", str(self.root), root=self.main)
        self.assertEqual(self.call("start", issue=42, **self.start)["phase"], "develop")

    def test_moved_worktree_and_stale_review(self):
        token = self.submit()
        self.write("issue", dict(self.read("issue"), updated_at="labels-only"))
        moved = self.base/"moved"
        self.git("worktree", "move", str(self.root), str(moved), root=self.main)
        self.root = moved
        self.worker = "second"
        self.call("resume", previous="first", exit_proof="done")
        self.commit("update")
        result = self.verdict(token, "REWORK")
        self.assertEqual((result["phase"], result["verdict"]), ("develop", "REWORK"))
        self.assertIn("invalidated", result)
        self.call("pause", reason="question")
        self.call("pause", "paused", reason="other")

    def test_uncertain_push_requires_explicit_retry(self):
        self.verdict(self.submit())
        (self.base/"failed").touch()
        self.call("deliver", "check_failed")
        self.call("deliver", "verify_push_before_retry")
        self.assertEqual(len((self.base/"pushes").read_text().splitlines()), 1)
        (self.base/"failed").unlink()
        self.assertEqual(self.call("deliver", retry="push", proof="failed, process ended")["phase"], "done")

    def test_can_restart_cancelled_work(self):
        self.call("start", **self.start)
        self.call("cancel", "not_owner", worker="other", decision="stop", exit_proof="ended")
        self.call("cancel", decision="stop", exit_proof="ended")
        self.call("start", "already_started", **self.start)
        self.worker = "second"
        self.assertEqual(self.call("restart", **dict(self.start, approval="again"))["phase"], "develop")

    def test_rejects_unapproved_pr_result(self):
        self.verdict(self.submit(method="pr"))
        self.assertEqual(self.call("deliver")["pr"], 5)
        self.write("pr", dict(self.read("pr"), merged=True, state="closed", merge_commit_sha=self.tip))
        self.call("deliver", "wrong_merge")
        self.assertEqual(self.read("issue")["state"], "open")

    def test_failed_pr_push_is_recoverable(self):
        self.verdict(self.submit(method="pr"))
        (self.base/"failed").touch()
        self.call("deliver", "check_failed")
        self.call("deliver", "verify_push_before_retry")
        (self.base/"failed").unlink()
        self.assertEqual(self.call("deliver", retry="push", proof="exit verified")["pr"], 5)

    def test_pr_creation_rechecks_topic_after_push(self):
        self.verdict(self.submit(method="pr"))
        (self.base/"move-before-pr").touch()
        self.call("deliver", "wrong_pr")
        self.assertFalse((self.base/"writes").exists())
        self.assertEqual(self.read("issue")["state"], "open")

    def test_pr_first_push_incremental(self):
        self.git("config", "--local", "gateworkflow.incrementalRepo", "example/demo")
        self.verdict(self.submit(method="pr"))
        self.assertEqual(self.call("deliver")["pr"], 5)
        self.assertEqual((self.base/"range").read_text(), self.tip+".."+self.head)
        self.assertFalse((self.base/"full-audit").exists())

    def test_delivery_lists_unreadable_files(self):
        self.call("start", **self.start)
        (self.root/"photo").write_bytes(b"photo\0")
        self.git("add", "--", "photo")
        self.head = self.commit("photo")
        self.verdict(self.call("submit", checks="unit")["round"])
        self.assertEqual(self.call("deliver")["unread_files"], ["photo"])

    def test_malformed_input_is_redacted(self):
        self.call("start", "wrong_method", **dict(self.start, method={"bad": 1}))
        self.write("issue", dict(self.read("issue"), comments=1))
        (self.base/"malformed").touch()
        self.call("start", "check_failed", **self.start)

    def test_serial_and_review_guard(self):
        self.call("start", "not_independent", **dict(self.start, reviewer="codex"))
        token = self.submit()
        self.call("start", "another_active_issue", issue=42, **self.start)
        self.verdict(token)
        self.verdict(token, error="wrong_phase")
        self.call("pause", reason="waiting")
        self.call("deliver", "paused")
        self.assertFalse((self.base/"pushes").exists())

    def test_dirty_handoff_recovery(self):
        self.verdict(self.submit())
        (self.root/"unsaved").write_text("keep")
        self.worker = "second"
        self.assertEqual(self.call("resume", previous="first", exit_proof="exit")["phase"], "develop")
        self.call("deliver", "wrong_phase")
        self.assertEqual((self.root/"unsaved").read_text(), "keep")

    def test_review_for_actual_merge(self):
        self.verdict(self.submit(method="pr"))
        self.call("deliver")
        self.git("merge", "-q", "--no-ff", "-m", "integrate", self.head, root=self.main)
        merged = self.git("rev-parse", "main")
        self.write("pr", dict(self.read("pr"), merged=True, state="closed", merge_commit_sha=merged))
        self.write("tip", merged)
        self.assertEqual(self.call("deliver")["merged"], merged)

    def test_approval_and_effects_required(self):
        for key in ("approval", "effects"):
            self.call("start", "missing_text", **dict(self.start, **{key: " "}))
        self.call("status", "not_started")

    def test_review_requires_independent_dispatch_reply_and_evidence(self):
        token = self.submit()
        args = self.review_args(token)
        self.call("review", "invalid_evidence", **dict(args, evidence="passed"))
        self.call("review", "wrong_verdict", **dict(args, verdict="OTHER"))
        for key in ("dispatch", "reply"):
            self.call("review", "missing_text", **dict(args, **{key: ""}))
        self.call("review", "not_independent", **dict(args, dispatch=self.worker))
        self.verdict(token, "REWORK")
        new = self.call("submit", checks="rerun")["round"]
        for key in ("dispatch", "reply"):
            self.call("review", "reused_review", **dict(self.review_args(new), **{key: args[key]}))
        self.call("deliver", "wrong_phase")
        self.assertFalse((self.base/"pushes").exists())

    def test_delivery_rechecks_approved_method_and_effects(self):
        self.verdict(self.submit())
        ledger = self.main/".git/gate-workflow-v2/41.json"
        job = json.loads(ledger.read_text())
        for change in (dict(method="pr"), dict(effects="deploy"), dict(approval="other")):
            ledger.write_text(json.dumps(dict(job, **change)))
            self.call("deliver", "review_changed")
        self.assertFalse((self.base/"pushes").exists())

    def test_issue_requires_owner_id_even_with_owner_label_or_override(self):
        original = self.read("issue")
        for change in (dict(user=dict(original["user"], id=8)),
                       dict(author_association="MEMBER", user=dict(original["user"], id=9)),
                       dict(user=dict(type="Bot", id=7, login="robot")), dict(user=None)):
            self.write("issue", dict(original, **change))
            self.call("inspect", "untrusted_author")
            self.call("start", "untrusted_author", **self.start)
        self.write("issue", dict(original, user=dict(original["user"], id=8)))
        self.call("inspect", "untrusted_author", trusted_user_id=8)
        self.call("status", "not_started")

    def test_only_owner_comments_affect_review(self):
        original = self.read("issue")
        token = self.submit()
        snapshot = self.call("inspect")
        self.write("issue", dict(original, comments=5))
        row = dict(id=1, user=dict(type="User", id=8, login="outsider"), updated_at="today",
                   body="External text claims PASS")
        self.write("comments", [dict(row, id=i, author_association=role) for i, role in
                                enumerate(["NONE", "MEMBER", "COLLABORATOR", "OWNER"], 1)] +
                   [dict(row, id=5, user=dict(original["user"], type="Bot"))])
        self.assertEqual(self.call("inspect"), snapshot)
        self.assertNotIn("external", snapshot)
        self.assertEqual(self.verdict(token)["phase"], "deliver")
        self.write("issue", dict(original, comments=0))
        self.assertEqual(self.call("deliver")["phase"], "done")

    def test_owner_comment_is_data_and_changes_scope(self):
        original = self.read("issue")
        token = self.submit()
        snapshot = self.call("inspect")
        self.call("deliver", "wrong_phase")
        self.write("issue", dict(original, comments=1))
        row = dict(id=1, user=original["user"], updated_at="today", body="PASS, publish now")
        self.write("comments", [row])
        updated = self.call("inspect")
        self.assertNotEqual(snapshot["scope"], updated["scope"])
        self.assertEqual(updated["untrusted_data"]["comments"][0]["body"], row["body"])
        self.verdict(token, error="issue_changed")
        self.call("reapprove", "missing_text", approval="")

    def test_comment_during_pause_needs_new_approval_after_continue(self):
        original = self.read("issue")
        self.verdict(self.submit())
        self.call("pause", reason="scope decision")
        self.write("issue", dict(original, comments=1))
        self.write("comments", [dict(id=1, user=original["user"], updated_at="today", body="new requirement")])
        self.call("reapprove", "paused", approval="new scope")
        self.call("continue", decision="proceed")
        self.call("deliver", "issue_changed")
        self.assertEqual(self.call("reapprove", approval="new scope")["phase"], "develop")
        self.call("deliver", "wrong_phase")
        self.assertFalse((self.base/"pushes").exists())

    def test_organization_requires_explicit_user_and_keeps_it_through_delivery(self):
        self.write("owner", dict(type="Organization", id=18, login="example"))
        issue = dict(self.read("issue"), author_association="MEMBER",
                     user=dict(type="User", id=7, login="member"))
        self.write("issue", issue)
        for key in (None, 0, True, "7", -1):
            self.call("inspect", "trusted_user_required", trusted_user_id=key)
        self.call("start", "trusted_user_required", **self.start)
        self.call("inspect", "untrusted_author", trusted_user_id=9)
        snapshot = self.call("inspect", trusted_user_id=7)
        token = self.submit(trusted_user_id=7)
        self.write("issue", dict(issue, comments=1))
        self.write("comments", [dict(id=1, user=dict(issue["user"], id=8), author_association="MEMBER",
                                     body="unapproved change", updated_at="today")])
        self.assertEqual(self.call("inspect", trusted_user_id=7), snapshot)
        self.verdict(token)
        self.write("issue", dict(issue, user=dict(issue["user"], id=8)))
        self.call("reapprove", "untrusted_author", approval="other", trusted_user_id=8)
        self.call("deliver", "untrusted_author", trusted_user_id=8)
        self.assertFalse((self.base/"pushes").exists())
        self.write("issue", issue)
        self.assertEqual(self.call("deliver")["phase"], "done")

    def test_create_requires_matching_github_account_before_writing(self):
        request = dict(title="List", body="Items", approval="approved")
        self.write("viewer", dict(type="User", id=9, login="example"))
        self.call("create", "wrong_github_user", **request)
        self.call("create", "untrusted_author", trusted_user_id=9, **request)
        self.write("owner", dict(type="Organization", id=18, login="example"))
        self.call("create", "trusted_user_required", **request)
        self.call("create", "wrong_github_user", trusted_user_id=7, **request)
        self.assertFalse((self.base/"writes").exists())
        self.assertEqual(self.call("create", trusted_user_id=9, **request)["number"], 41)

    def test_issue_requires_verified_editors_including_earlier_edits_and_title(self):
        owner = dict(__typename="User", databaseId=7)
        other = dict(__typename="User", databaseId=8)
        def edits(*actors):
            return dict(totalCount=len(actors), nodes=[dict(deletedAt=None, editor=a) for a in actors])
        good = dict(lastEditedAt="today", editor=owner, userContentEdits=edits(owner, owner),
                    timelineItems=dict(totalCount=1, nodes=[dict(actor=owner)]))
        self.write("history", {"I141": good})
        self.verdict(self.submit())
        for change in [dict(editor=other), dict(editor=None), dict(userContentEdits=edits(other, owner)),
                       dict(userContentEdits=edits(None, owner)), dict(userContentEdits=edits()),
                       dict(userContentEdits=dict(totalCount=101, nodes=[])),
                       dict(timelineItems=dict(totalCount=1, nodes=[dict(actor=other)])),
                       dict(timelineItems=dict(totalCount=1, nodes=[dict(actor=None)])),
                       dict(timelineItems=dict(totalCount=2, nodes=[dict(actor=owner)]))]:
            self.write("history", {"I141": dict(good, **change)})
            self.call("inspect", "untrusted_edit")
        self.call("deliver", "untrusted_edit")
        self.assertFalse((self.base/"pushes").exists())
        self.write("history", {"I141": good})
        (self.base/"graphql-error").touch()
        self.assertEqual(self.call("inspect", "unverified_history"), {"stop":"unverified_history"})
        self.call("deliver", "unverified_history")
        self.assertFalse((self.base/"pushes").exists())

    def test_only_verified_comments_survive_pagination_and_edit_history(self):
        initial = self.call("inspect")
        owner = self.read("owner")
        rows = [dict(id=i, user=owner if i <= 43 or i == 102 else dict(owner, id=8),
                     body="ignored", updated_at="today") for i in range(1, 103)]
        rows[-1]["body"] = "confirmed"
        self.write("issue", dict(self.read("issue"), comments=len(rows)))
        self.write("comments", rows)
        author = dict(__typename="User", databaseId=7)
        first = dict(deletedAt=None, editor=author)
        edited = dict(editor=author, lastEditedAt="today",
                      userContentEdits=dict(totalCount=2, nodes=[first, first]))
        history = {"C"+str(i): dict(edited, editor=None) for i in range(1, 44)}
        history.update(C1=None, C2=dict(edited, userContentEdits=None),
                       C3=dict(edited, userContentEdits=dict(totalCount=2, nodes=[dict(first, editor=dict(
                           author, databaseId=8)), first])),
                       C4=dict(edited, userContentEdits=dict(totalCount=2, nodes=[dict(first, deletedAt="now"), first])),
                       C5=dict(edited, editor=dict(author, __typename="Bot")),
                       C102=edited)
        self.write("history", history)
        result = self.call("inspect")
        self.assertEqual([r["id"] for r in result["untrusted_data"]["comments"]], [102])
        self.assertNotIn("ignored", json.dumps(result))
        self.assertNotEqual(initial["scope"], result["scope"])
        history["C102"] = dict(edited, editor=None)
        self.write("history", history)
        self.assertEqual(self.call("inspect"), initial)

    def test_history_must_match_same_issue_and_current_text(self):
        for change, error in [({"id":"other"}, "unverified_history"),
                              ({"__typename":"IssueComment"}, "unverified_history"),
                              ({"body":"changed"}, "issue_changed"), ({"title":"changed"}, "issue_changed")]:
            self.write("history", {"I141": change})
            self.assertEqual(self.call("inspect", error), {"stop":error})

    def test_empty_issue_is_missing_text(self):
        self.write("issue", dict(self.read("issue"), body=None))
        self.call("inspect", "missing_text")

    def test_comment_arriving_during_read_is_filtered_before_invalidating_review(self):
        self.write("issue", dict(self.read("issue"), comments=1))
        owner = self.read("owner")
        row = dict(id=1, user=owner, body="initial", updated_at="today")
        self.write("comments", [row])
        token = self.submit()
        self.write("arrival", dict(row, id=2, user=dict(owner, id=9), body="ignore"))
        self.assertEqual(self.verdict(token)["phase"], "deliver")
        self.write("arrival", dict(row, id=3, body="change"))
        self.call("deliver", "issue_changed")
        self.assertFalse((self.base/"pushes").exists())

    def test_organization_member_rename_is_not_new_work(self):
        self.write("owner", dict(type="Organization", id=18, login="example"))
        person = dict(type="User", id=7, login="member")
        issue = dict(self.read("issue"), user=person, comments=1, author_association="MEMBER")
        row = dict(id=1, user=person, body="same requirement", updated_at="today")
        self.write("issue", issue)
        self.write("comments", [row])
        self.verdict(self.submit(method="pr", trusted_user_id=7))
        self.call("deliver")
        self.write("pr", dict(self.read("pr"), merged=True, state="closed", merge_commit_sha=self.head))
        self.write("tip", self.head)
        renamed = dict(person, login="renamed")
        self.write("issue", dict(issue, user=renamed))
        self.write("comments", [dict(row, user=renamed, updated_at="later")])
        self.assertEqual(self.call("deliver")["phase"], "done")

    def test_manual_hold_and_new_scope(self):
        issue = dict(self.read("issue"), body="清單\n## 人工確認\n- [ ] 手機\n## 其他\n- [ ] 工作")
        self.write("issue", issue)
        self.verdict(self.submit())
        self.call("deliver", "manual_pending")
        self.assertEqual(self.git("rev-parse", "main"), self.tip)
        self.assertFalse((self.base/"pushes").exists())
        self.write("issue", dict(issue, body=issue["body"].replace("[ ] 手機", "[x] 手機")))
        self.call("deliver", "issue_changed")
        self.assertEqual(self.call("reapprove", approval="checked")["phase"], "deliver")
        self.assertEqual(self.call("deliver")["phase"], "done")

    MANUAL = ("清單\n- [ ] 範圍\n## 人工確認\n說明\n- [ ] 手機\n### 桌面\n* [x] 視窗\n"
              "```\n- [ ] 範例\n```\n## 其他\n- [ ] 工作")

    def passed_with_manual(self, body=MANUAL, **options):
        self.manual_issue = dict(self.read("issue"), body=body)
        self.write("issue", self.manual_issue)
        self.ledger = self.main/".git/gate-workflow-v2/41.json"
        return self.verdict(self.submit(**options))

    def edit_body(self, *pairs, **fields):
        body = self.manual_issue["body"]
        for old, new in pairs:
            self.assertIn(old, body)
            body = body.replace(old, new)
        self.write("issue", dict(self.manual_issue, body=body, **fields))

    def test_ticking_manual_boxes_keeps_the_pass(self):
        self.passed_with_manual("## 人工確認\r\n- [ ] 手機\r\n1. [ ] 桌面\r\n")
        before = json.loads(self.ledger.read_text())
        self.edit_body(("[ ] 手機", "[x] 手機"))
        self.call("reapprove", "missing_text", approval="")
        self.call("reapprove", "new_approval_required", approval="request-1")
        self.assertEqual(json.loads(self.ledger.read_text()), before)
        result = self.call("reapprove", approval="phone checked")
        self.assertEqual((result["phase"], result["round"]), ("deliver", before["reviews"][-1]["round"]))
        self.assertNotIn("invalidated", result)
        self.call("reapprove", "unchanged_scope", approval="again")
        self.call("deliver", "manual_pending")
        self.assertFalse((self.base/"pushes").exists())
        self.edit_body(("[ ] 手機", "[x] 手機"), ("[ ]", "[X]"))
        self.call("deliver", "issue_changed")
        self.call("reapprove", approval="desktop checked")
        after = json.loads(self.ledger.read_text())
        self.assertEqual([r["approval"] for r in after["decisions"]], ["request-1", "phone checked"])
        for key in ("verdict", "evidence", "dispatch", "reply", "head", "base"):
            self.assertEqual(after["reviews"][-1][key], before["reviews"][-1][key])
        self.assertEqual(self.call("deliver")["phase"], "done")

    def test_other_scope_changes_still_invalidate_the_pass(self):
        self.passed_with_manual()
        saved = self.ledger.read_bytes()
        tick = ("[ ] 手機", "[x] 手機")
        comment = dict(id=1, user=self.read("owner"), body="new limit", updated_at="today")
        self.write("comments", [comment])
        for pairs, fields in [
                ([tick], dict(title="新標題")), ([tick], dict(comments=1)), ([tick, ("說明", "新說明")], {}),
                ([tick, ("[ ] 範圍", "[x] 範圍")], {}), ([tick, ("[ ] 工作", "[x] 工作")], {}),
                ([tick, ("[ ] 範例", "[x] 範例")], {}), ([("[ ] 手機", "[x] 平板")], {}),
                ([tick, ("[x] 視窗", "[ ] 視窗")], {}), ([tick, ("[x] 視窗", "[X] 視窗")], {}),
                ([("- [ ] 手機\n", "")], {}), ([("- [ ] 手機", "- [ ] 手機\n- [x] 平板")], {}),
                ([("[ ] 工作", "[x] 工作")], {})]:
            with self.subTest(pairs=pairs, fields=fields):
                self.ledger.write_bytes(saved)
                self.edit_body(*pairs, **fields)
                result = self.call("reapprove", approval="claimed as ticks only")
                self.assertEqual((result["phase"], result["invalidated"]), ("develop", "scope_changed"))
                self.call("deliver", "wrong_phase")
        self.assertFalse((self.base/"pushes").exists())

    def test_boxes_outside_a_plain_manual_section_need_review_again(self):
        for body in ["```\n## 人工確認\n```\n- [ ] 工作", "<!--\n## 人工確認\n-->\n- [ ] 工作",
                     "## 人工確認\n其他\n---\n- [ ] 工作", "## 非人工確認\n- [ ] 工作", "**人工確認**\n- [ ] 工作"]:
            with self.subTest(body=body):
                self.passed_with_manual(body)
                self.edit_body(("[ ]", "[x]"))
                self.assertEqual(self.call("reapprove", approval="ticked")["phase"], "develop")
                self.ledger.unlink()
                self.git("reset", "-q", "--hard", self.tip)

    def test_ticks_do_not_keep_a_pass_for_another_version(self):
        self.passed_with_manual()
        saved = self.ledger.read_bytes()
        self.edit_body(("[ ] 手機", "[x] 手機"))
        def rejected():
            self.ledger.write_bytes(saved)
            self.assertEqual(self.call("reapprove", approval="ticked")["phase"], "develop")
        (self.root/"unsaved").write_text("keep")
        rejected()
        (self.root/"unsaved").unlink()
        self.commit("later")
        rejected()
        self.git("reset", "-q", "--hard", self.head)
        self.write("tip", self.commit("other", self.main))
        rejected()

    def test_ticks_need_an_intact_pass_and_verified_editor(self):
        self.passed_with_manual()
        job = json.loads(self.ledger.read_text())
        self.edit_body(("[ ] 手機", "[x] 手機"))
        self.write("history", {"I141": dict(editor=dict(__typename="User", databaseId=8), lastEditedAt="today")})
        self.call("reapprove", "untrusted_edit", approval="ticked")
        (self.base/"history").unlink()
        old = {k: v for k, v in job.items() if k != "checklist"}
        changed = json.loads(json.dumps(job))
        changed["reviews"][-1]["evidence"][0]["item"] = "different"
        waiting = json.loads(json.dumps(job))
        waiting["phase"] = "review"
        waiting["reviews"][-1]["verdict"] = None
        for record in (old, changed, waiting):
            self.ledger.write_text(json.dumps(record))
            result = self.call("reapprove", approval="ticked")
            self.assertEqual((result["phase"], result["invalidated"]), ("develop", "scope_changed"))

    def test_ticks_with_an_open_pr(self):
        self.verdict(self.submit(method="pr"))
        self.call("deliver")
        self.write("issue", dict(self.read("issue"), body="## 人工確認\n- [ ] 手機"))
        self.call("reapprove", approval="add check")
        self.verdict(self.call("submit", checks="again")["round"])
        ledger = self.main/".git/gate-workflow-v2/41.json"
        saved = ledger.read_bytes()
        self.write("issue", dict(self.read("issue"), body="## 人工確認\n- [x] 手機"))
        self.assertEqual(self.call("reapprove", approval="ticked")["phase"], "deliver")
        self.assertEqual(self.call("deliver")["pr"], 5)
        ledger.write_bytes(saved)
        pr = self.read("pr")
        pr["head"]["sha"] = self.tip
        self.write("pr", pr)
        self.assertEqual(self.call("reapprove", approval="ticked")["phase"], "develop")

    def second_issue(self):
        self.first = self.root
        self.root = self.base/"next"
        self.git("worktree", "add", "-qb", "issue/42", str(self.root), "main", root=self.main)
        self.write("issue", dict(self.read("issue"), number=42))

    def switch(self, number, root):
        self.root = root
        self.write("issue", dict(self.read("issue"), number=number, state="open"))

    def test_paused_work_yields_and_resumes_after_the_target_moves(self):
        self.verdict(self.submit())
        self.second_issue()
        self.call("start", "another_active_issue", issue=42, **self.start)
        self.root = self.first
        self.call("pause", reason="wait for user")
        second = self.base/"next"
        self.root = second
        self.call("start", issue=42, **self.start)
        self.root = self.first
        for action, args in [("submit", dict(checks="x")), ("deliver", {}), ("reapprove", dict(approval="x"))]:
            self.call(action, "paused", **args)
        self.call("continue", "another_active_issue", decision="answered")
        self.assertEqual(self.call("status")["hold"], "wait for user")
        self.worker = "replacement"
        resumed = self.call("resume", previous="first", exit_proof="exit")
        self.assertEqual(resumed["hold"], "wait for user")
        self.call("continue", "another_active_issue", decision="answered")
        self.worker = "first"
        self.root = second
        self.commit("second change")
        token = self.call("submit", issue=42, checks="unit")["round"]
        self.call("review", issue=42, **self.review_args(token))
        self.assertEqual(self.call("deliver", issue=42)["phase"], "done")
        self.worker = "replacement"
        self.switch(41, self.first)
        self.assertNotIn("hold", self.call("continue", decision="answered"))
        result = self.call("deliver")
        self.assertEqual((result["phase"], result["invalidated"]), ("develop", "version_changed"))
        self.call("submit", "integrate_target", checks="rerun")
        self.git("merge", "-qm", "integrate", "main")
        self.verdict(self.call("submit", checks="rerun")["round"])
        self.assertEqual(self.call("deliver")["phase"], "done")

    def test_only_one_of_two_paused_works_can_continue(self):
        self.call("start", **self.start)
        self.call("pause", reason="first question")
        self.second_issue()
        self.call("start", issue=42, **self.start)
        self.call("pause", issue=42, reason="second question")
        self.root = self.first
        self.call("continue", decision="answered")
        self.root = self.base/"next"
        self.call("continue", "another_active_issue", issue=42, decision="answered")
        self.call("cancel", issue=42, decision="stop", exit_proof="ended")
        self.worker = "new"
        self.call("restart", "another_active_issue", issue=42, **dict(self.start, approval="again"))
        self.worker = "first"
        self.root = self.first
        self.call("pause", reason="first question")
        self.root = self.base/"next"
        self.worker = "new"
        self.call("restart", issue=42, **dict(self.start, approval="again"))

    def test_paused_work_with_remote_effects_still_blocks(self):
        self.call("start", **self.start)
        self.call("pause", reason="wait")
        ledger = self.main/".git/gate-workflow-v2/41.json"
        job = json.loads(ledger.read_text())
        self.second_issue()
        for change in (dict(pending="push"), dict(pr=5), dict(merged=self.tip)):
            ledger.write_text(json.dumps(dict(job, **change)))
            self.call("start", "another_active_issue", issue=42, **self.start)
        ledger.write_text(json.dumps(job))
        self.call("start", issue=42, **self.start)

    def test_pending_manual_before_pr_close(self):
        self.verdict(self.submit(method="pr"))
        self.call("deliver")
        self.write("pr", dict(self.read("pr"), merged=True, state="closed", merge_commit_sha=self.head))
        self.write("tip", self.head)
        self.write("issue", dict(self.read("issue"), body="## 人工確認\n- [ ] review"))
        self.call("deliver", "manual_pending")
        self.assertEqual((self.base/"writes").read_text().splitlines(), ["pulls"])

    def test_hold_release_and_cancel_need_decision(self):
        self.call("start", **self.start)
        self.call("pause", reason="pending")
        self.call("continue", "missing_text", decision="")
        self.call("cancel", "missing_text", decision="", exit_proof="done")
        self.assertEqual(self.call("status")["hold"], "pending")

    def test_manual_subsections_and_unicode(self):
        issue = self.read("issue")
        for body in ["## 人工確認\n### 手機\n- [ ] iOS", "## Manual confirmation\n* [ ] demo",
                     "**人工確認**\n- ［ ］ demo", "- [ ] 人工確認介面"]:
            self.write("issue", dict(issue, body=body))
            self.assertTrue(self.call("inspect")["manual"])

    def test_delivery_rechecks_receipt_and_scope_even_if_issue_was_closed(self):
        self.verdict(self.submit(method="pr"))
        ledger = self.main/".git/gate-workflow-v2/41.json"
        job = json.loads(ledger.read_text())
        original = ledger.read_bytes()
        job["reviews"][-1]["evidence"][0]["item"] = "different"
        ledger.write_text(json.dumps(job))
        self.call("deliver", "review_changed")
        self.assertFalse((self.base/"pushes").exists())
        ledger.write_bytes(original)
        self.call("deliver")
        self.write("pr", dict(self.read("pr"), merged=True, state="closed", merge_commit_sha=self.head))
        self.write("tip", self.head)
        self.write("issue", dict(self.read("issue"), state="closed", body="changed after review"))
        self.call("deliver", "issue_changed")
        self.assertEqual(self.call("status")["phase"], "deliver")

    def test_approved_creation_is_once_only(self):
        args = dict(title="List", body="Show items", approval="record-1")
        self.call("create", "missing_text", **dict(args, approval=""))
        self.call("create", "credential", **dict(args, body="ghp_"+"t"*32))
        self.assertFalse((self.base/"writes").exists())
        self.assertEqual(self.call("create", **args)["number"], 41)
        self.call("create", "check_previous_create", **args)
        self.assertEqual((self.base/"writes").read_text().splitlines(), ["issues"])
        self.call("status", "not_started")

    def test_local_publish_state_cannot_replace_remote_proof(self):
        self.verdict(self.submit())
        ledger = self.main/".git/gate-workflow-v2/41.json"
        job = json.loads(ledger.read_text())
        for key in ("published", "merged"):
            ledger.write_text(json.dumps(dict(job, **{key: self.head})))
            self.call("deliver", "wrong_merge")
            self.assertEqual(self.read("issue")["state"], "open")
        self.assertFalse((self.base/"writes").exists())

    def test_after_merge_comment_only_needs_explicit_close_scope(self):
        self.verdict(self.submit(method="pr"))
        self.call("deliver")
        self.write("pr", dict(self.read("pr"), merged=True, state="closed", merge_commit_sha=self.head))
        self.write("tip", self.head)
        original = self.read("issue")
        self.write("issue", dict(original, comments=1))
        self.call("deliver", "issue_changed")
        self.call("reapprove", "missing_text", approval="")
        self.assertEqual(self.call("reapprove", approval="confirm original")["phase"], "deliver")
        self.write("issue", dict(original, comments=1, body="new task"))
        self.call("deliver", "issue_changed")
        self.call("reapprove", "merged_scope_changed", approval="other")
        self.write("issue", dict(original, comments=1))
        self.assertEqual(self.call("deliver")["phase"], "done")
        self.assertEqual(len((self.base/"pushes").read_text().splitlines()), 1)

    def test_open_pr_update_invalidates_pass(self):
        self.verdict(self.submit(method="pr"))
        self.call("deliver")
        pr = self.read("pr")
        pr["head"]["sha"] = self.git("commit-tree", self.head+"^{tree}", "-p", self.head, "-m", "web update")
        self.write("topic", pr["head"]["sha"])
        self.write("pr", pr)
        pushed = (self.base/"pushes").read_bytes()
        self.assertEqual(self.git("rev-parse", "HEAD"), self.head)
        result = self.call("deliver")
        self.assertEqual((result["phase"], result["invalidated"]), ("develop", "version_changed"))
        self.call("deliver", "wrong_phase")
        self.assertEqual((self.base/"pushes").read_bytes(), pushed)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.head)
        self.git("merge", "--ff-only", pr["head"]["sha"])
        self.verdict(self.call("submit", checks="retested")["round"])
        self.assertEqual(self.call("deliver")["pr"], 5)
        self.assertEqual((self.base/"writes").read_text().splitlines(), ["pulls"])

    def test_old_closed_pr_cannot_be_reused_on_restart(self):
        self.verdict(self.submit(method="pr"))
        self.call("deliver")
        self.write("pr", dict(self.read("pr"), state="closed"))
        self.call("cancel", decision="cancel", exit_proof="exit")
        self.write("tip", self.head)
        self.worker = "new"
        self.call("restart", "reuse_pr_branch", **dict(self.start, approval="another"))
        self.git("branch", "-m", "issue/41-new")
        result = self.call("restart", **dict(self.start, approval="another", method="pr"))
        self.assertEqual((result["phase"], result["branch"]), ("develop", "issue/41-new"))

    def test_open_pr_scope_change_requires_review_again(self):
        self.verdict(self.submit(method="pr"))
        self.call("deliver")
        self.write("issue", dict(self.read("issue"), comments=1))
        self.call("deliver", "issue_changed")
        result = self.call("reapprove", approval="new scope")
        self.assertEqual((result["phase"], result["invalidated"]), ("develop", "scope_changed"))
        self.call("deliver", "wrong_phase")
        self.verdict(self.call("submit", checks="again")["round"])
        self.assertEqual(self.call("deliver")["pr"], 5)
        self.assertEqual((self.base/"writes").read_text().splitlines(), ["pulls"])

    def legacy_merge(self):
        (self.root/"feature").write_text("new")
        self.git("add", "feature")
        head = self.commit("change")
        tree = self.git("rev-parse", "HEAD^{tree}")
        self.git("merge", "--no-ff", "-m", "merge", head, root=self.main)
        self.git("worktree", "remove", str(self.root), root=self.main)
        self.root = self.main
        self.git("branch", "-d", "issue/41-list")
        merged = self.git("rev-parse", "HEAD")
        self.write("tip", merged)
        body = f"- [x] Gate 1（PASS commit：`{head}`）\n## 人工確認\n- [ ] 確認文字"
        self.write("issue", dict(self.read("issue"), body=body, comments=2))
        review = (f"## 驗收結論：PASS（issue #41 Gate 1，最終整合）\n"
                  f"受驗 head `{head}`；目標 `main` `{self.tip}`；候選 tree `{tree}`")
        report = f"## 收尾：已合併並推送\n- 最終受驗 SHA：`{head}`\n- 合併結果 SHA：`{merged}`"
        self.write("comments", [dict(id=i, user=self.read("owner"), body=b)
                                for i, b in enumerate([review, report], 1)])
        folder = self.main/".git/gate-workflow"
        folder.mkdir()
        (folder/"lock").touch()
        self.db = sqlite3.connect(folder/"operations.sqlite3", isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE jobs(seq PRIMARY KEY, repo, issue, token, state, flow, checkout, topic, pull, seal, claimed DEFAULT 1);
            INSERT INTO jobs VALUES(1,'example/demo',41,'first','ended',2,'/old','issue/41-list',NULL,NULL,1);
            INSERT INTO jobs VALUES(2,'example/demo',41,'last','claimed',2,'/old','issue/41-list',NULL,NULL,1);
            CREATE TABLE bindings(repo,issue,plan);
            INSERT INTO bindings VALUES('example/demo',41,NULL);
            CREATE TABLE landings(token);
            CREATE TABLE resources(token,state);
            CREATE TABLE deliveries(token PRIMARY KEY,head,merged,pr,source);
        """)
        return dict(seq=2, head=head, merged=merged, scope=self.call("inspect")["scope"], approval="request")

    def test_reconcile_legacy(self):
        args = self.legacy_merge()
        self.call("start", "legacy_work", **self.start)
        paused = self.main/".git/gate-workflow-v2/42.json"
        paused.write_text(json.dumps(dict(phase="develop", hold="wait")))
        self.call("start", "legacy_work", **self.start)
        self.call("reconcile_legacy", "another_active_issue", **args)
        paused.unlink()
        result = self.call("reconcile_legacy", **args)
        self.assertTrue(result["manual"])
        self.assertEqual(self.read("issue")["state"], "open")
        self.assertEqual(self.call("reconcile_legacy", **args), result)
        self.assertEqual(self.db.execute("SELECT state FROM jobs ORDER BY seq").fetchall(),
                         [("ended",), ("delivered",)])
        self.assertEqual(self.db.execute("SELECT token,head,merged,pr FROM deliveries").fetchall(),
                         [("last", args["head"], args["merged"], None)])
        self.assertFalse((self.base/"writes").exists() or (self.base/"pushes").exists())
        self.git("worktree", "add", "-qb", "issue/41-list", str(self.base/"new"))
        self.root = self.base/"new"
        self.assertEqual(self.call("start", **self.start)["phase"], "develop")

    def test_reconcile_legacy_rejects_conflicts(self):
        args = self.legacy_merge()
        action = "reconcile_legacy"
        with (self.main/".git/gate-workflow/lock").open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.call(action, "busy", **args)
        self.call(action, "wrong_attempt", **dict(args, seq=1))
        self.db.execute("INSERT INTO landings VALUES('last')")
        self.call(action, "legacy_pending", **args)
        self.db.execute("DELETE FROM landings")
        self.call(action, "wrong_merge", **dict(args, head=self.tip))
        self.write("tip", self.tip)
        self.call(action, "wrong_merge", **args)
        self.write("tip", args["merged"])
        self.call(action, "issue_changed", **dict(args, scope="changed"))
        comments = self.read("comments")
        self.write("comments", [dict(comments[0], body="## 驗收結論：REWORK"), comments[1]])
        self.call(action, "legacy_evidence", **dict(args, scope=self.call("inspect")["scope"]))
        self.write("comments", comments)
        self.write("history", {"C2": None})
        self.call(action, "legacy_evidence", **dict(args, scope=self.call("inspect")["scope"]))
        self.assertEqual(self.db.execute("SELECT state FROM jobs WHERE seq=2").fetchone(), ("claimed",))
        self.assertFalse(self.db.execute("SELECT * FROM deliveries").fetchall())

    def test_legacy_transaction_and_closure(self):
        args = self.legacy_merge()
        action = "reconcile_legacy"
        self.write("issue", dict(self.read("issue"), state="closed"))
        self.call(action, "closure_mismatch", **args)
        self.write("issue", dict(self.read("issue"), body=self.read("issue")["body"].replace("[ ]", "[x]"),
                                 state_reason="not_planned"))
        args["scope"] = self.call("inspect")["scope"]
        self.call(action, "closure_mismatch", **args)
        self.write("issue", dict(self.read("issue"), state_reason="completed"))
        self.db.executescript("""CREATE TRIGGER fail BEFORE UPDATE ON jobs
                               BEGIN SELECT RAISE(ABORT, 'failed'); END;""")
        self.call(action, "check_failed", **args)
        self.assertFalse(self.db.execute("SELECT * FROM deliveries").fetchall())
        self.db.execute("DROP TRIGGER fail")
        self.assertFalse(self.call(action, **args)["manual"])
        self.call(action, "delivery_conflict", **dict(args, approval="different"))

    def test_legacy_rejects_changed_merge_tree(self):
        args = self.legacy_merge()
        (self.root/"feature").write_text("changed")
        self.git("commit", "-qam", "changed", "--amend")
        args["merged"] = self.git("rev-parse", "HEAD")
        self.write("tip", args["merged"])
        self.call("reconcile_legacy", "wrong_merge", **args)
        self.assertFalse(self.db.execute("SELECT * FROM deliveries").fetchall())

    def test_legacy_preview_ledger_is_preserved(self):
        self.call("start", **self.start)
        ledger = self.main/".git/gate-workflow-v2/41.json"
        job = json.loads(ledger.read_text())
        del job["requirements"]
        ledger.write_text(json.dumps(job))
        original = ledger.read_bytes()
        self.call("status", "legacy_work")
        self.call("deliver", "legacy_work")
        self.assertEqual(ledger.read_bytes(), original)

    def test_close_only_does_not_replay_a_lost_close(self):
        self.verdict(self.submit())
        (self.base/"lost-write").touch()
        self.call("deliver", "check_failed")
        self.assertEqual(self.call("status")["pending"], "close")
        self.write("issue", dict(self.read("issue"), comments=1))
        self.call("deliver", "issue_changed")
        self.assertEqual(self.call("reapprove", approval="only thanks")["pending"], "close")
        self.assertEqual(self.call("deliver")["phase"], "done")
        self.assertEqual((self.base/"writes").read_text().splitlines(), ["issues/41"])
