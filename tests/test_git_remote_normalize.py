"""Offline unit tests for git-remote-normalize (no network, no credentials).

Run with:  python3 -m unittest discover -s tests -p 'test_git_remote_normalize.py' -v
"""

import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))

import git_remote_normalize as grn  # noqa: E402

OWNER = "Ron-RONZZ-org"
GH = "https://github.com/Ron-RONZZ-org/demo.git"
FG_SSH = "ssh://forgejo@forgejo.ronzz.org/ronzz-org/demo.git"
FG_HTTPS = "https://forgejo.ronzz.org/ronzz-org/demo.git"
UPSTREAM = "https://github.com/someone/demo.git"


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr}")
    return proc.stdout


class RepoCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="grn-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = self.tmp / "demo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "-c", "user.email=t@example.org", "-c", "user.name=T",
            "commit", "--allow-empty", "-m", "init")

    def add_remote(self, name: str, url: str) -> None:
        git(self.repo, "remote", "add", name, url)

    def set_ref(self, ref: str) -> None:
        git(self.repo, "update-ref", ref, "HEAD")

    def track(self, branch: str, remote: str, target: str) -> None:
        git(self.repo, "config", f"branch.{branch}.remote", remote)
        git(self.repo, "config", f"branch.{branch}.merge", f"refs/heads/{target}")

    def run_normalizer(self, *, dry_run=False, lookup=True, owner=OWNER):
        normalizer = grn.Normalizer(owner, dry_run, fetch=False, github_lookup=lambda o, n: lookup)
        return normalizer.run(self.repo)

    def remote_url(self, name: str):
        proc = subprocess.run(["git", "-C", str(self.repo), "remote", "get-url", name],
                              capture_output=True, text=True)
        return proc.stdout.strip() if proc.returncode == 0 else None

    def config(self, key: str):
        proc = subprocess.run(["git", "-C", str(self.repo), "config", "--get", key],
                              capture_output=True, text=True)
        return proc.stdout.strip() if proc.returncode == 0 else None


class NormalizeTests(RepoCase):
    def test_forgejo_origin_moves_to_github(self):
        self.add_remote("origin", FG_SSH)
        self.add_remote("github", GH)
        self.set_ref("refs/remotes/origin/main")
        self.set_ref("refs/remotes/github/main")
        self.track("main", "origin", "main")

        changes, warnings = self.run_normalizer()

        self.assertEqual(self.remote_url("origin"), GH)
        self.assertEqual(self.remote_url("forgejo"), FG_SSH)
        self.assertIsNone(self.remote_url("github"))
        self.assertEqual(self.config("branch.main.remote"), "origin")
        self.assertEqual(self.config("branch.main.merge"), "refs/heads/main")
        self.assertEqual(warnings, [])
        self.assertTrue(changes)

    def test_only_github_remote_is_renamed_to_origin(self):
        self.add_remote("github", GH)
        self.set_ref("refs/remotes/github/main")
        self.track("main", "github", "main")

        self.run_normalizer()

        self.assertEqual(self.remote_url("origin"), GH)
        self.assertIsNone(self.remote_url("github"))
        self.assertEqual(self.config("branch.main.remote"), "origin")

    def test_duplicate_github_remote_removed(self):
        self.add_remote("origin", GH)
        self.add_remote("github", GH)
        self.set_ref("refs/remotes/origin/main")
        self.set_ref("refs/remotes/github/main")
        self.track("main", "github", "main")

        self.run_normalizer()

        self.assertEqual(self.remote_url("origin"), GH)
        self.assertIsNone(self.remote_url("github"))
        self.assertEqual(self.config("branch.main.remote"), "origin")
        self.assertEqual(self.config("branch.main.merge"), "refs/heads/main")

    def test_third_party_origin_renamed_upstream(self):
        self.add_remote("origin", UPSTREAM)
        self.add_remote("github", GH)
        self.add_remote("forgejo", FG_SSH)
        self.set_ref("refs/remotes/origin/main")
        self.set_ref("refs/remotes/github/main")
        self.set_ref("refs/remotes/forgejo/main")
        self.track("main", "forgejo", "main")

        self.run_normalizer()

        self.assertEqual(self.remote_url("upstream"), UPSTREAM)
        self.assertEqual(self.remote_url("origin"), GH)
        self.assertEqual(self.remote_url("forgejo"), FG_SSH)
        self.assertEqual(self.config("branch.main.remote"), "origin")

    def test_forgejo_only_repo_skipped(self):
        self.add_remote("origin", FG_SSH)
        self.set_ref("refs/remotes/origin/main")
        self.track("main", "origin", "main")

        changes, warnings = self.run_normalizer(lookup=False)

        self.assertEqual(changes, [])
        self.assertTrue(any(w.startswith("skip:") for w in warnings))
        self.assertEqual(self.remote_url("origin"), FG_SSH)
        self.assertIsNone(self.remote_url("forgejo"))

    def test_forgejo_origin_mapped_when_github_repo_exists(self):
        self.add_remote("origin", FG_HTTPS)
        self.set_ref("refs/remotes/origin/main")

        changes, warnings = self.run_normalizer(lookup=True)

        self.assertEqual(self.remote_url("origin"), GH)
        self.assertIn(FG_HTTPS.removeprefix("https://"), self.remote_url("forgejo"))
        self.assertEqual(warnings, [])

    def test_dry_run_changes_nothing(self):
        self.add_remote("origin", FG_SSH)
        self.add_remote("github", GH)
        self.set_ref("refs/remotes/origin/main")
        self.set_ref("refs/remotes/github/main")
        self.track("main", "origin", "main")
        before = git(self.repo, "config", "--local", "--list")

        changes, _ = self.run_normalizer(dry_run=True)

        self.assertTrue(changes)
        self.assertEqual(git(self.repo, "config", "--local", "--list"), before)

    def test_second_run_is_noop(self):
        self.add_remote("origin", FG_SSH)
        self.add_remote("github", GH)
        self.set_ref("refs/remotes/origin/main")
        self.set_ref("refs/remotes/github/main")
        self.track("main", "origin", "main")

        self.run_normalizer()
        changes, warnings = self.run_normalizer()

        self.assertEqual(changes, [])
        self.assertEqual(warnings, [])

    def test_branch_missing_on_origin_warns(self):
        self.add_remote("origin", GH)
        self.add_remote("forgejo", FG_SSH)
        self.set_ref("refs/remotes/origin/main")
        self.set_ref("refs/remotes/forgejo/ronzz/deploy")
        git(self.repo, "branch", "ronzz/deploy")
        self.track("ronzz/deploy", "forgejo", "ronzz/deploy")

        changes, warnings = self.run_normalizer()

        self.assertEqual(changes, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("origin has no branch ronzz/deploy", warnings[0])
        self.assertEqual(self.config("branch.ronzz/deploy.remote"), "forgejo")

    def test_missing_root_fails_in_main(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = grn.main(["--root", str(self.tmp / "does-not-exist")])
        self.assertEqual(code, 1)
        self.assertIn("does not exist", err.getvalue())

    def test_main_runs_on_tree(self):
        self.add_remote("origin", FG_SSH)
        self.add_remote("github", GH)
        self.set_ref("refs/remotes/origin/main")
        self.set_ref("refs/remotes/github/main")
        self.track("main", "origin", "main")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = grn.main(["--root", str(self.tmp), "--no-fetch", "--no-github-lookup"])
        self.assertEqual(code, 0)
        self.assertIn("1 changed", out.getvalue())
        self.assertEqual(self.remote_url("origin"), GH)


if __name__ == "__main__":
    unittest.main()
