#!/usr/bin/env python3
"""Install or update the opencode workstation client from the public release asset.

The opencode TUI (follow output, reply actions, web-interface command) is compiled
into the client binary, so workstations need the fork build, not only the server
image. The fork CI publishes Linux binaries as the assets of the rolling
`client-binary` release in Ron-RONZZ-org/opencode; its `manifest.json` names the
latest build and its SHA-256 checksums.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

MANIFEST_URL = (
    "https://github.com/Ron-RONZZ-org/opencode/releases/download/client-binary/manifest.json"
)
MANIFEST_SCHEMA = 1
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
DEFAULT_TIMEOUT = 60
CHUNK_SIZE = 1024 * 1024


class ClientInstallError(Exception):
    """Base error for the client installer; messages are user-actionable."""


class UnsupportedArchError(ClientInstallError):
    """The host architecture has no published client binary."""


class ManifestError(ClientInstallError):
    """The release manifest or checksum file is missing or malformed."""


class DownloadError(ClientInstallError):
    """The client binary or checksum could not be fetched."""


class ChecksumError(ClientInstallError):
    """The downloaded binary does not match its published SHA-256."""


class InstallError(ClientInstallError):
    """The binary could not be installed or verified."""


@dataclass(frozen=True)
class Target:
    tag: str
    version: str
    arch: str
    filename: str
    sha256: str
    url: str | None


def default_bin_dir() -> Path:
    return Path.home() / ".opencode" / "bin"


def host_arch() -> str:
    if platform.system() != "Linux":
        raise UnsupportedArchError(
            f"this tool installs Linux clients only (host is {platform.system()}); "
            "run it on the workstation"
        )
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64"):
        return "linux-x64"
    if machine in ("aarch64", "arm64"):
        return "linux-arm64"
    raise UnsupportedArchError(f"no published client binary for architecture {machine!r}")


def validate_sha256(value: str, label: str) -> str:
    digest = value.strip().lower()
    if not SHA256_RE.match(digest):
        raise ManifestError(f"{label}: not a SHA-256 hex digest: {value!r}")
    return digest


def fetch_text(url: str, timeout: int = DEFAULT_TIMEOUT) -> str:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise DownloadError(f"GET {url} failed: HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise DownloadError(f"GET {url} failed: {exc}") from exc


def load_manifest(manifest_url: str) -> dict:
    try:
        data = json.loads(fetch_text(manifest_url))
    except json.JSONDecodeError as exc:
        raise ManifestError(f"{manifest_url}: invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ManifestError(f"{manifest_url}: manifest must be a JSON object")
    if data.get("schema") != MANIFEST_SCHEMA:
        raise ManifestError(
            f"{manifest_url}: unsupported manifest schema {data.get('schema')!r} "
            f"(expected {MANIFEST_SCHEMA})"
        )
    for key in ("version", "tag", "assets"):
        if key not in data:
            raise ManifestError(f"{manifest_url}: manifest is missing {key!r}")
    if not isinstance(data["assets"], dict):
        raise ManifestError(f"{manifest_url}: manifest 'assets' must be an object")
    return data


def manifest_base(manifest_url: str) -> str:
    base, _, _ = manifest_url.rpartition("/")
    if not base:
        raise ManifestError(f"cannot derive an asset base URL from {manifest_url!r}")
    return base


def safe_asset_name(filename: str) -> str:
    if not filename or "/" in filename or "\\" in filename or filename in (".", ".."):
        raise ManifestError(f"invalid asset filename in release: {filename!r}")
    return filename


def asset_url(manifest_url: str, filename: str) -> str:
    return f"{manifest_base(manifest_url)}/{urllib.parse.quote(filename)}"


def resolve_target(args: argparse.Namespace, arch: str) -> Target:
    if args.from_file:
        if not args.sha256:
            raise ChecksumError("--from-file requires --sha256 HEX (no unverified install)")
        path = Path(args.from_file).expanduser().resolve()
        if not path.is_file():
            raise DownloadError(f"no such file: {path}")
        digest = validate_sha256(args.sha256, "--sha256")
        label = args.version or "local"
        return Target(
            tag=label,
            version=args.version or "unknown",
            arch=arch,
            filename=path.name,
            sha256=digest,
            url=path.as_uri(),
        )
    if args.sha256:
        raise ClientInstallError("--sha256 is only valid together with --from-file")
    base = manifest_base(args.manifest_url)
    if args.version:
        tag = args.version
        filename = safe_asset_name(f"opencode-{tag}-{arch}")
        sha_url = f"{base}/{urllib.parse.quote(filename)}.sha256"
        text = fetch_text(sha_url).strip()
        if not text:
            raise ManifestError(f"{sha_url}: empty checksum file")
        digest = validate_sha256(text.split()[0], sha_url)
        return Target(
            tag=tag,
            version=tag.split("-", 1)[0],
            arch=arch,
            filename=filename,
            sha256=digest,
            url=f"{base}/{urllib.parse.quote(filename)}",
        )
    manifest = load_manifest(args.manifest_url)
    asset = manifest["assets"].get(arch)
    if not isinstance(asset, dict):
        raise ManifestError(f"manifest has no asset for {arch!r} (available: {sorted(manifest['assets'])})")
    filename = safe_asset_name(str(asset.get("file", "")))
    digest = validate_sha256(str(asset.get("sha256", "")), f"manifest asset {arch}")
    return Target(
        tag=str(manifest["tag"]),
        version=str(manifest["version"]),
        arch=arch,
        filename=filename,
        sha256=digest,
        url=asset_url(args.manifest_url, filename),
    )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def reported_version(binary: Path) -> str | None:
    try:
        result = subprocess.run(
            [str(binary), "--version"],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"warning: {binary} --version failed: {exc}", file=sys.stderr)
        return None
    if result.returncode != 0:
        print(
            f"warning: {binary} --version exited {result.returncode}: {result.stderr.strip()}",
            file=sys.stderr,
        )
        return None
    line = result.stdout.strip().splitlines()
    return line[0].strip() if line else None


def download(url: str, dest_dir: Path, timeout: int = DEFAULT_TIMEOUT) -> Path:
    fd, name = tempfile.mkstemp(prefix=".opencode-client-", dir=dest_dir)
    dest = Path(name)
    try:
        with os.fdopen(fd, "wb") as out:
            try:
                with urllib.request.urlopen(url, timeout=timeout) as response:
                    while True:
                        chunk = response.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        out.write(chunk)
            except urllib.error.HTTPError as exc:
                raise DownloadError(f"GET {url} failed: HTTP {exc.code}") from exc
            except (urllib.error.URLError, OSError) as exc:
                raise DownloadError(f"GET {url} failed: {exc}") from exc
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    return dest


def verify_download(downloaded: Path, target: Target) -> None:
    actual = sha256_file(downloaded)
    if actual != target.sha256:
        downloaded.unlink(missing_ok=True)
        raise ChecksumError(
            f"{target.filename}: checksum mismatch (expected {target.sha256}, got {actual})"
        )


def install(target: Target, bin_dir: Path, dry_run: bool, no_backup: bool) -> int:
    current = bin_dir / "opencode"
    new_version = reported_version(current) if current.exists() else None
    if current.exists() and sha256_file(current) == target.sha256:
        shown = new_version or target.version
        print(f"opencode client already up to date: {shown} ({target.sha256[:12]})")
        return 0
    backup_name = f"opencode.{new_version or 'unknown'}.bak"
    if dry_run:
        action = "replace" if current.exists() else "install"
        print(f"would {action} {current}")
        print(f"  target: {target.tag} ({target.arch}), sha256 {target.sha256[:12]}")
        print(f"  source: {target.url}")
        if current.exists() and not no_backup:
            print(f"  backup: {bin_dir / backup_name}")
        return 0
    bin_dir.mkdir(parents=True, exist_ok=True)
    backup: Path | None = None
    if current.exists() and not no_backup:
        backup = bin_dir / backup_name
        shutil.copy2(current, backup)
        print(f"backed up {current} -> {backup}")
    assert target.url is not None
    downloaded = download(target.url, bin_dir)
    verify_download(downloaded, target)
    os.chmod(downloaded, 0o755)
    os.replace(downloaded, current)
    print(f"installed {current} from {target.url}")
    version_output = reported_version(current)
    if version_output is None:
        if backup is not None:
            shutil.copy2(backup, current)
            print(f"restored {current} from {backup}", file=sys.stderr)
        raise InstallError(f"{current} --version failed after install; previous binary restored")
    print(f"opencode client {version_output} installed ({target.tag}, sha256 {target.sha256[:12]})")
    if target.version != "unknown" and target.version not in version_output:
        print(
            f"warning: binary reports {version_output!r}, manifest version is {target.version!r}",
            file=sys.stderr,
        )
    print("Restart the TUI to use the new client (the server is unchanged).")
    return 0


def check(target: Target, bin_dir: Path) -> int:
    current = bin_dir / "opencode"
    if not current.exists():
        print(f"installed: none ({current} missing)")
        print(f"latest: {target.tag} {target.version} ({target.arch}, sha256 {target.sha256[:12]})")
        return 0
    current_sha = sha256_file(current)
    current_version = reported_version(current) or "unknown"
    print(f"installed: {current_version} (sha256 {current_sha[:12]})")
    print(f"latest: {target.tag} {target.version} ({target.arch}, sha256 {target.sha256[:12]})")
    if current_sha == target.sha256:
        print("status: up to date")
    else:
        print("status: update available (run opencode-client-install)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opencode-client-install",
        description="Install or update the opencode workstation client from the public release asset.",
    )
    parser.add_argument("--version", metavar="TAG", help="install a specific build tag (e.g. 2.7.0-stamp-a66d58f)")
    parser.add_argument("--check", action="store_true", help="show installed vs latest; change nothing")
    parser.add_argument("--dry-run", action="store_true", help="print planned actions without writing")
    parser.add_argument("--manifest-url", default=MANIFEST_URL, help=f"release manifest URL (default: {MANIFEST_URL})")
    parser.add_argument("--from-file", metavar="PATH", help="offline install from a local binary (requires --sha256)")
    parser.add_argument("--sha256", metavar="HEX", help="expected SHA-256 for --from-file")
    parser.add_argument("--bin-dir", metavar="DIR", help="install directory (default: ~/.opencode/bin)")
    parser.add_argument("--no-backup", action="store_true", help="do not back up the current binary")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        arch = host_arch()
        target = resolve_target(args, arch)
        bin_dir = Path(args.bin_dir).expanduser() if args.bin_dir else default_bin_dir()
        if args.check:
            return check(target, bin_dir)
        return install(target, bin_dir, args.dry_run, args.no_backup)
    except ClientInstallError as exc:
        print(f"opencode-client-install: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
