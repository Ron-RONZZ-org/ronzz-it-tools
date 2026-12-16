#!/usr/bin/env python3
"""opencode-session-migrate — move opencode sessions from the local DB to the server.

Exports one or more sessions from the local opencode v2 database
(`opencode --standalone session export`), imports them into the opencode
container on the server (`opencode --server ... session import`) preserving the
session ID and location, and verifies the imported transcript message by
message.

Runs locally; talks to the server only through `ssh` + `docker exec`, so no
credentials or API keys are read, printed, or stored. The temporary JSON file
lives 0600 in a private temp directory locally and is deleted on the server in
a `finally` block.

Usage:
    opencode-session-migrate [options] SESSION_ID [SESSION_ID ...]

Examples:
    opencode-session-migrate ses_d83e007bbffeoLY4TbqxSgllk0
    opencode-session-migrate --dry-run ses_d83e007bbffeoLY4TbqxSgllk0
    opencode-session-migrate --replace ses_d83e007bbffeoLY4TbqxSgllk0
    opencode-session-migrate --directory /home/rongzhou/kodo/repo ses_x
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

DEFAULT_SSH = "ronzz-linux-server-2"
DEFAULT_CONTAINER = "opencode"
DEFAULT_SERVER_URL = "http://127.0.0.1:4096"
DEFAULT_REMOTE_TMP = "/home/rongzhou/tmp"
DEFAULT_TIMEOUT = 300
DEFAULT_BIN = "~/.opencode/bin/opencode"


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class MigrationError(Exception):
    """Base class for all actionable migration failures."""


class ConfigError(MigrationError):
    """Bad local configuration (missing binary, no destination directory)."""


class LocalExportError(MigrationError):
    """Could not export or parse the session from the local database."""


class RemoteCommandError(MigrationError):
    """A command on the server (ssh/docker/opencode) failed."""


class SessionExistsError(MigrationError):
    """The session ID already exists on the server."""


class VerificationError(MigrationError):
    """The imported session does not match the local export."""


class FormatError(MigrationError):
    """An exported session document is not valid opencode session JSON."""


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class SessionData:
    session_id: str
    title: str
    directory: str
    message_ids: list[str]
    raw: str

    @property
    def message_count(self) -> int:
        return len(self.message_ids)


@dataclass
class MigrationResult:
    session_id: str
    title: str
    directory: str
    message_count: int
    dry_run: bool = False


def parse_export(raw: str, expected_id: str) -> SessionData:
    """Parse an `opencode session export` document and validate its shape."""
    try:
        doc = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise FormatError(f"session export is not valid JSON: {exc}") from exc
    if not isinstance(doc, dict):
        raise FormatError("session export document must be a JSON object")
    info = doc.get("info")
    messages = doc.get("messages")
    if not isinstance(info, dict) or not isinstance(messages, list):
        raise FormatError("session export must contain an 'info' object and a 'messages' list")
    session_id = info.get("id")
    if session_id != expected_id:
        raise FormatError(f"exported session id {session_id!r} does not match requested {expected_id!r}")
    title = info.get("title") or ""
    location = info.get("location")
    directory = location.get("directory") if isinstance(location, dict) else None
    if not isinstance(directory, str) or not directory:
        directory = ""
    message_ids = []
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            raise FormatError(f"message #{index} is not an object")
        message_id = message.get("id")
        if not isinstance(message_id, str) or not message_id:
            raise FormatError(f"message #{index} has no id — cannot verify the migration")
        message_ids.append(message_id)
    return SessionData(session_id, title, directory, message_ids, raw)


# ---------------------------------------------------------------------------
# Migrator
# ---------------------------------------------------------------------------


def run_command(cmd: Sequence[str], *, input_text: Optional[str] = None,
                timeout: int = DEFAULT_TIMEOUT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(cmd),
        input=input_text,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def discover_binary(override: Optional[str]) -> str:
    """Resolve the local opencode binary (same lookup as the desktop setup)."""
    candidates = []
    if override:
        candidates.append(override)
    else:
        env_bin = os.environ.get("OPENCODE_BIN")
        if env_bin:
            candidates.append(env_bin)
        candidates.extend([DEFAULT_BIN, "opencode"])
    for candidate in candidates:
        path = os.path.expanduser(candidate)
        if os.sep in path:
            resolved = Path(path).resolve()
            if resolved.is_file() and os.access(resolved, os.X_OK):
                return str(resolved)
        else:
            found = shutil.which(path)
            if found:
                return found
    raise ConfigError(
        "local opencode v2 binary not found (tried $OPENCODE_BIN, ~/.opencode/bin/opencode, PATH); pass --bin"
    )


class Migrator:
    def __init__(
        self,
        *,
        binary: str,
        ssh_host: str = DEFAULT_SSH,
        container: str = DEFAULT_CONTAINER,
        server_url: str = DEFAULT_SERVER_URL,
        remote_tmp: str = DEFAULT_REMOTE_TMP,
        timeout: int = DEFAULT_TIMEOUT,
        runner: Callable[..., subprocess.CompletedProcess[str]] = run_command,
    ) -> None:
        self.binary = binary
        self.ssh_host = ssh_host
        self.container = container
        self.server_url = server_url
        self.remote_tmp = remote_tmp.rstrip("/") or "/"
        self.timeout = timeout
        self.runner = runner

    # -- local ----------------------------------------------------------------

    def export_local(self, session_id: str) -> SessionData:
        cmd = [self.binary, "--standalone", "session", "export", session_id]
        proc = self.runner(cmd, timeout=self.timeout)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise LocalExportError(
                f"local export of {session_id} failed (exit {proc.returncode}): {detail or 'no output'}"
            )
        try:
            return parse_export(proc.stdout, session_id)
        except FormatError as exc:
            raise LocalExportError(f"local export of {session_id} is invalid: {exc}") from exc

    # -- remote ---------------------------------------------------------------

    def _ssh(self, remote_argv: Sequence[str], *, input_text: Optional[str] = None) -> subprocess.CompletedProcess[str]:
        cmd = ["ssh", "-o", "BatchMode=yes", self.ssh_host, shlex.join(remote_argv)]
        try:
            return self.runner(cmd, input_text=input_text, timeout=self.timeout)
        except subprocess.TimeoutExpired as exc:
            raise RemoteCommandError(f"ssh command timed out after {self.timeout}s: {shlex.join(cmd)}") from exc

    def _opencode_remote(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self._ssh([
            "docker", "exec", self.container,
            "opencode", "--server", self.server_url, *args,
        ])

    def remote_export(self, session_id: str) -> Optional[str]:
        """Return the raw remote export, or None when the session does not exist there."""
        proc = self._opencode_remote("session", "export", session_id)
        if proc.returncode != 0:
            return None
        return proc.stdout

    def push(self, raw: str, remote_path: str) -> None:
        script = f"umask 077; cat > {shlex.quote(remote_path)}"
        proc = self._ssh(
            ["docker", "exec", "-i", self.container, "sh", "-c", script],
            input_text=raw,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise RemoteCommandError(
                f"failed to upload session JSON to {self.ssh_host}:{self.container}:{remote_path}: "
                f"{detail or 'no output'}"
            )

    def import_remote(self, directory: str, remote_path: str) -> None:
        proc = self._ssh([
            "docker", "exec", "-w", directory, self.container,
            "opencode", "--server", self.server_url,
            "session", "import", "--directory", directory, remote_path,
        ])
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise RemoteCommandError(
                f"import into {self.ssh_host}:{self.container} failed (exit {proc.returncode}): "
                f"{detail or 'no output'}"
            )

    def delete_remote(self, session_id: str) -> None:
        proc = self._opencode_remote("session", "delete", session_id)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise RemoteCommandError(
                f"delete of {session_id} on {self.ssh_host}:{self.container} failed: {detail or 'no output'}"
            )

    def cleanup_remote(self, remote_path: str) -> None:
        proc = self._ssh(["docker", "exec", self.container, "rm", "-f", remote_path])
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            print(
                f"opencode-session-migrate: warning: could not remove remote temp file {remote_path}: "
                f"{detail or 'no output'}",
                file=sys.stderr,
            )

    # -- migration ------------------------------------------------------------

    def migrate(
        self,
        session_id: str,
        *,
        directory: Optional[str] = None,
        replace: bool = False,
        dry_run: bool = False,
    ) -> MigrationResult:
        local = self.export_local(session_id)
        destination = directory or local.directory
        if not destination:
            raise ConfigError(
                f"session {session_id} has no location.directory; pass --directory <server directory>"
            )
        if dry_run:
            return MigrationResult(session_id, local.title, destination, local.message_count, dry_run=True)

        existing = self.remote_export(session_id)
        if existing is not None:
            if not replace:
                raise SessionExistsError(
                    f"session {session_id} already exists on {self.ssh_host}:{self.container}; "
                    "use --replace to delete and re-import it"
                )
            self.delete_remote(session_id)

        remote_path = f"{self.remote_tmp}/.oc-migrate-{session_id}-{secrets.token_hex(4)}.json"
        try:
            self.push(local.raw, remote_path)
            self.import_remote(destination, remote_path)
            remote_raw = self.remote_export(session_id)
            if remote_raw is None:
                raise VerificationError(
                    f"import reported success but {session_id} cannot be exported from "
                    f"{self.ssh_host}:{self.container}"
                )
            try:
                remote = parse_export(remote_raw, session_id)
            except FormatError as exc:
                raise VerificationError(f"server export of {session_id} is invalid: {exc}") from exc
            self._verify(local, remote, destination)
            return MigrationResult(session_id, local.title, destination, local.message_count)
        finally:
            self.cleanup_remote(remote_path)

    @staticmethod
    def _verify(local: SessionData, remote: SessionData, destination: str) -> None:
        problems = []
        if remote.message_ids != local.message_ids:
            problems.append(
                f"message ids differ (local {local.message_count}, remote {remote.message_count})"
            )
        if remote.title != local.title:
            problems.append(f"title differs (local {local.title!r}, remote {remote.title!r})")
        if remote.directory != destination:
            problems.append(f"directory differs (expected {destination!r}, remote {remote.directory!r})")
        if problems:
            raise VerificationError("imported session failed verification: " + "; ".join(problems))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opencode-session-migrate",
        description=(
            "Export opencode sessions from the local DB and import them into the server-side "
            "opencode container, preserving session IDs and verifying the transcript."
        ),
        epilog=(
            "No credentials are read or printed: remote commands run through ssh + docker exec "
            "inside the container, where OPENCODE_PASSWORD is already in the environment."
        ),
    )
    parser.add_argument("session_ids", nargs="+", metavar="SESSION_ID",
                        help="opencode session ID(s) to migrate")
    parser.add_argument("--ssh", default=DEFAULT_SSH, metavar="HOST",
                        help=f"SSH destination of the opencode server host (default: {DEFAULT_SSH})")
    parser.add_argument("--container", default=DEFAULT_CONTAINER, metavar="NAME",
                        help=f"docker container running opencode (default: {DEFAULT_CONTAINER})")
    parser.add_argument("--server-url", default=DEFAULT_SERVER_URL, metavar="URL",
                        help=f"server URL inside the container (default: {DEFAULT_SERVER_URL})")
    parser.add_argument("--remote-tmp", default=DEFAULT_REMOTE_TMP, metavar="DIR",
                        help=f"writable temp dir inside the container (default: {DEFAULT_REMOTE_TMP})")
    parser.add_argument("--directory", default=None, metavar="DIR",
                        help="destination directory on the server (default: the session's location.directory)")
    parser.add_argument("--replace", action="store_true",
                        help="delete an existing session with the same ID on the server before importing")
    parser.add_argument("--dry-run", action="store_true",
                        help="export/validate locally and print the plan; do not touch the server")
    parser.add_argument("--bin", default=None, metavar="PATH",
                        help="local opencode v2 binary (default: $OPENCODE_BIN, ~/.opencode/bin/opencode, PATH)")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, metavar="SECONDS",
                        help=f"per-command timeout (default: {DEFAULT_TIMEOUT})")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        binary = discover_binary(args.bin)
    except ConfigError as exc:
        print(f"opencode-session-migrate: {exc}", file=sys.stderr)
        return 1
    migrator = Migrator(
        binary=binary,
        ssh_host=args.ssh,
        container=args.container,
        server_url=args.server_url,
        remote_tmp=args.remote_tmp,
        timeout=args.timeout,
    )
    failures = 0
    for session_id in args.session_ids:
        try:
            result = migrator.migrate(
                session_id,
                directory=args.directory,
                replace=args.replace,
                dry_run=args.dry_run,
            )
        except MigrationError as exc:
            print(f"opencode-session-migrate: {session_id}: {exc}", file=sys.stderr)
            failures += 1
            continue
        verb = "would migrate" if result.dry_run else "migrated"
        print(
            f"{verb} {result.session_id}: {result.message_count} messages, "
            f"{result.title!r}, directory {result.directory}"
        )
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
