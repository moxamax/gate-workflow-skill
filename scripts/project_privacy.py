"""Publication checks for maintaining this repository. Not installed with the skill."""
from contextlib import nullcontext
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
PROJECT = "moxamax/gate-workflow-skill"
sys.path.insert(0, str(ROOT / "skills/gate-workflow/scripts"))
import privacy


def repository(root):
    if root != ROOT or Path(privacy.git(root, "rev-parse", "--show-toplevel").decode().strip()).resolve() != ROOT:
        raise privacy.Blocked("wrong_repository")
    origin = privacy.git(root, "remote", "get-url", "origin").decode().strip().removesuffix(".git")
    if origin.lower() not in {prefix + PROJECT for prefix in
                              ("https://github.com/", "git@github.com:", "ssh://git@github.com/")}:
        raise privacy.Blocked("wrong_repository")
    return PROJECT


def guard_github(root, repo, action, data, number):
    if action == "pr":
        check_branch(data["head"].split(":")[-1].removeprefix("refs/heads/"))
    elif action == "edit-pr":
        check_branch(privacy.gh_read(root, f"repos/{repo}/pulls/{number}")["head"]["ref"])
    return nullcontext()


def check_branch(branch):
    if branch.startswith("issue/"):
        raise privacy.Blocked("reserved_branch")


def guard_push(root, repo, data):
    check_branch(data["branch"])
    # Old work stays on its original refs. No ticket, SQL or installed skill is needed.
    if privacy.git(root, "for-each-ref", "--format=%(refname)", "refs/heads/issue/"):
        base = privacy.gh_read(root, f"repos/{repo}/commits/main")["sha"]
        if not re.fullmatch("[0-9a-f]{40}", base):
            raise privacy.Blocked("invalid_base")
        pending = privacy.git(root, "rev-list", "--branches=issue/*", "--not", base).splitlines()
        proposed = privacy.git(root, "rev-list", data["head"], "--not", base).splitlines()
        if set(pending).intersection(proposed):
            raise privacy.Blocked("unreleased_issue")


if __name__ == "__main__":
    sys.exit(privacy.main(repository, guard_github, guard_push))
