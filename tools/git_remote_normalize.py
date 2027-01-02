#!/usr/bin/env python3
"""Normalize git remotes of the ronzz.ORG repo tree after the GitHub move.

Since 2026-12-30/2027-01-01 GitHub is the source of truth for ronzz.ORG code
repos; Forgejo carries read-only pull mirrors. Old workstations still have
`origin` pointing at forgejo.ronzz.org (which rejects pushes: "mirror
repository is read-only"), duplicate `github` remotes, or branch upstreams
tracking Forgejo refs.

For every repository under --root (default ~/repo):

* `origin` becomes the GitHub remote (Ron-RONZZ-org/<repo>);
* a Forgejo remote is kept as `forgejo` (read-only pull mirror);
* a third-party upstream previously named `origin` is renamed `upstream`;
* a duplicate `github` remote is removed;
* branch upstreams tracking `github/*` or `forgejo/*` move to `origin/<branch>`
  when that branch exists on GitHub, otherwise a warning is printed.

Forgejo-only repositories (no GitHub remote and no GitHub repo) are skipped.
No push is ever made; with --no-fetch the tool only rewrites local config.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable, Sequence

DEFAULT_OWNER = "Ron-RONZZ-org"
FORGEJO_HOST = "forgejo.ronzz.org"


class RemoteNormalizeError(Exception):
    """Base error; messages say what to do next."""


class GitCommandError(RemoteNormalizeError):
    """A git command failed."""


class AmbiguousRemotesError(RemoteNormalizeError):
    """The remote layout cannot be fixed automatically."""


def gh_repo_exists(owner: str, name: str) -> bool:
    """True when owner/name is an existing GitHub repository."""
    try:
        proc = subprocess.run(
            ["gh", "repo", "view", f"{owner}/{name}", "--json", "name", "-q", ".name"],
            capture_output=True, text=True,
        )
    except FileNotFoundError as exc:
        raise RemoteNormalizeError(
            "gh is not installed; install GitHub CLI and run 'gh auth login', "
            "or pass --no-github-lookup to skip Forgejo-only detection"
        ) from exc
    if proc.returncode == 0:
        return True
    if "Could not resolve to a Repository" in proc.stderr or "not found" in proc.stderr.lower():
        return False
    raise RemoteNormalizeError(f"gh repo view {owner}/{name} failed: {proc.stderr.strip()}")


def is_owner_github(url: str | None, owner: str) -> bool:
    if not url:
        return False
    return re.search(rf"github\.com[:/]{re.escape(owner)}/", url) is not None


def is_forgejo(url: str | None) -> bool:
    return bool(url) and FORGEJO_HOST in url


def forgejo_repo_name(url: str) -> str:
    path = re.sub(r"^.*?" + re.escape(FORGEJO_HOST) + r"[:/]", "", url)
    return path.rstrip("/").removesuffix(".git").split("/")[-1]


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise GitCommandError(f"git {' '.join(args)} failed in {repo}: {proc.stderr.strip()}")
    return proc


def remote_url(repo: Path, name: str) -> str | None:
    proc = git(repo, "remote", "get-url", name, check=False)
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else None


def branches_with_upstream(repo: Path) -> list[tuple[str, str]]:
    proc = git(repo, "for-each-ref", "--format=%(refname:short)\t%(upstream:short)", "refs/heads/")
    out = []
    for line in proc.stdout.splitlines():
        branch, _, upstream = line.partition("\t")
        if upstream:
            out.append((branch, upstream))
    return out


def has_remote_branch(repo: Path, remote: str, branch: str) -> bool:
    return git(repo, "show-ref", "--verify", "--quiet", f"refs/remotes/{remote}/{branch}", check=False).returncode == 0


def set_upstream(repo: Path, branch: str, remote: str, target: str) -> None:
    git(repo, "config", f"branch.{branch}.remote", remote)
    git(repo, "config", f"branch.{branch}.merge", f"refs/heads/{target}")


class Normalizer:
    def __init__(self, owner: str, dry_run: bool, fetch: bool,
                 github_lookup: Callable[[str, str], bool]):
        self.owner = owner
        self.dry_run = dry_run
        self.fetch = fetch
        self.github_lookup = github_lookup

    def run(self, repo: Path) -> tuple[list[str], list[str]]:
        changes: list[str] = []
        warnings: list[str] = []

        def act(description: str, *cmd: str) -> None:
            changes.append(description)
            if not self.dry_run:
                git(repo, *cmd)

        origin = remote_url(repo, "origin")
        github = remote_url(repo, "github")
        forgejo = remote_url(repo, "forgejo")
        upstream = remote_url(repo, "upstream")

        # Resolve the GitHub URL that becomes origin.
        if is_owner_github(origin, self.owner):
            pass
        elif is_owner_github(github, self.owner):
            if origin is None:
                act("rename remote github -> origin", "remote", "rename", "github", "origin")
            elif is_forgejo(origin):
                if forgejo is None:
                    act("rename remote origin -> forgejo", "remote", "rename", "origin", "forgejo")
                else:
                    self._move_upstream(repo, "origin", "forgejo", changes, warnings)
                    act("remove duplicate forgejo remote origin", "remote", "remove", "origin")
                act("rename remote github -> origin", "remote", "rename", "github", "origin")
            else:
                if upstream is not None:
                    raise AmbiguousRemotesError(
                        f"{repo}: origin ({origin}) is not GitHub and an 'upstream' remote "
                        "already exists; resolve the remotes manually"
                    )
                act("rename third-party remote origin -> upstream", "remote", "rename", "origin", "upstream")
                act("rename remote github -> origin", "remote", "rename", "github", "origin")
        elif is_forgejo(origin):
            name = forgejo_repo_name(origin)
            if not self.github_lookup(self.owner, name):
                return [], [f"skip: Forgejo-only (no GitHub repo {self.owner}/{name})"]
            gh_url = f"https://github.com/{self.owner}/{name}.git"
            if forgejo is None:
                act("rename remote origin -> forgejo", "remote", "rename", "origin", "forgejo")
            else:
                self._move_upstream(repo, "origin", "forgejo", changes, warnings)
                act("remove duplicate forgejo remote origin", "remote", "remove", "origin")
            act(f"add GitHub remote origin ({gh_url})", "remote", "add", "origin", gh_url)
        else:
            return [], [f"skip: no GitHub remote (origin={origin or 'none'})"]

        # Drop a duplicate `github` remote when origin is already GitHub.
        if remote_url(repo, "origin") is not None and is_owner_github(remote_url(repo, "origin"), self.owner):
            if remote_url(repo, "github") is not None:
                self._move_upstream(repo, "github", "origin", changes, warnings)
                act("remove duplicate github remote", "remote", "remove", "github")

        # Fetch origin so the branch check sees the GitHub branches.
        if not self.dry_run and self.fetch:
            proc = git(repo, "fetch", "origin", "--prune", "-q", check=False)
            if proc.returncode != 0:
                raise GitCommandError(
                    f"git fetch origin failed in {repo}: {proc.stderr.strip()} "
                    "(use --no-fetch to skip the fetch)"
                )

        # Move branch upstreams off github/* and forgejo/* onto origin/<branch>.
        for branch, up in branches_with_upstream(repo):
            remote, _, target = up.partition("/")
            if remote not in ("github", "forgejo") or not target:
                continue
            if has_remote_branch(repo, "origin", target):
                changes.append(f"upstream {branch}: {remote}/{target} -> origin/{target}")
                if not self.dry_run:
                    set_upstream(repo, branch, "origin", target)
            else:
                warnings.append(
                    f"upstream {branch} tracks {up} but origin has no branch {target}; "
                    "leave as-is (delete or push the branch manually)"
                )
        return changes, warnings

    def _move_upstream(self, repo: Path, from_remote: str, to_remote: str,
                       changes: list[str], warnings: list[str]) -> None:
        for branch, up in branches_with_upstream(repo):
            remote, _, target = up.partition("/")
            if remote != from_remote or not target:
                continue
            if has_remote_branch(repo, to_remote, target):
                changes.append(f"upstream {branch}: {up} -> {to_remote}/{target}")
                if not self.dry_run:
                    set_upstream(repo, branch, to_remote, target)
            else:
                warnings.append(f"upstream {branch} tracks {up} but {to_remote} has no branch {target}")


def discover_repos(root: Path) -> list[Path]:
    if not root.is_dir():
        raise RemoteNormalizeError(f"root directory does not exist: {root}")
    repos = []
    for child in sorted(root.iterdir()):
        if child.is_dir() and (child / ".git").is_dir():
            repos.append(child)
    return repos


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="git-remote-normalize",
        description="Normalize git remotes: origin = GitHub source of truth, forgejo = read-only mirror.",
    )
    parser.add_argument("--root", default=str(Path.home() / "repo"),
                        help="directory containing the repo checkouts (default: ~/repo)")
    parser.add_argument("--owner", default=DEFAULT_OWNER, help=f"GitHub owner (default: {DEFAULT_OWNER})")
    parser.add_argument("--dry-run", action="store_true", help="print planned changes; change nothing")
    parser.add_argument("--no-fetch", action="store_true", help="do not fetch origin")
    parser.add_argument("--no-github-lookup", action="store_true",
                        help="never call gh; skip repos whose origin is a Forgejo URL only")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    lookup = (lambda owner, name: False) if args.no_github_lookup else gh_repo_exists
    normalizer = Normalizer(args.owner, args.dry_run, not args.no_fetch, lookup)
    try:
        repos = discover_repos(Path(args.root).expanduser())
    except RemoteNormalizeError as exc:
        print(f"git-remote-normalize: {exc}", file=sys.stderr)
        return 1

    changed = skipped = failed = 0
    for repo in repos:
        try:
            changes, warnings = normalizer.run(repo)
        except RemoteNormalizeError as exc:
            print(f"== {repo.name}: ERROR")
            print(f"  {exc}")
            failed += 1
            continue
        if any(msg.startswith("skip:") for msg in warnings):
            print(f"== {repo.name}: {warnings[0]}")
            skipped += 1
            continue
        print(f"== {repo.name}")
        if not changes and not warnings:
            print("  ok")
            continue
        if changes:
            changed += 1
        for msg in changes:
            print(f"  {'would ' if args.dry_run else ''}{msg}")
        for msg in warnings:
            print(f"  WARN: {msg}")
    print(f"checked {len(repos)} repos: {changed} changed, {skipped} skipped, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
