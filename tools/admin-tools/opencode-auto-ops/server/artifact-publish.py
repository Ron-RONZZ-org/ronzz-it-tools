#!/usr/bin/env python3
"""Publish shared workstation artifacts to Forgejo releases.

Downloads an artifact once on the server, verifies its SHA256, uploads it as a
Forgejo release asset, and updates the artifact manifest on the `artifacts`
branch of the ronzz-it-tools repository. Workstations read the manifest and
fetch the release asset instead of contacting upstream per host.

Usage:
    artifact-publish.py freecad <version> <sha256>
    artifact-publish.py freecad-ai <ref>
    artifact-publish.py list

Retention: latest + 1 previous release per artifact kind (freecad, freecad-ai).
The Forgejo token is read from the tea config file (never printed); default
path is the server secrets location, override with --token-file or
FORGEJO_TOKEN_FILE.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO = "ronzz-org/ronzz-it-tools"
BASE_URL = "https://forgejo.ronzz.org"
API = f"{BASE_URL}/api/v1"
ARTIFACT_BRANCH = "artifacts"
MANIFEST_FILE = "manifest.json"
KEEP = 2
DEFAULT_TOKEN_FILE = (
    "/opt/opencode/home/rongzhou/.local/share/opencode/.secrets/tea/config.yml"
)
FREECAD_RELEASE_API = (
    "https://api.github.com/repos/FreeCAD/FreeCAD/releases/tags/{version}"
)
FREECAD_AI_REPO = "https://forgejo.ronzz.org/ronzz-org/freecad-ai.git"
DEFAULT_FREECAD_AI_PYTHON = "/opt/opencode/sw/venvs/freecad-ai/bin/python"


class PublishError(Exception):
    """Actionable publishing failure."""


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def resolve_freecad_asset(version: str) -> tuple[str, str]:
    """Return (filename, download_url) of the x86_64 AppImage for a release.

    The asset filename changed upstream (1.1.4 used
    FreeCAD_<v>-Linux-x86_64-py311.AppImage; 26.3 uses
    FreeCAD_<v>-Linux-x86_64.AppImage), so read the release's asset list
    instead of hardcoding one name.
    """
    url = FREECAD_RELEASE_API.format(version=urllib.parse.quote(version, safe=""))
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "opencode-auto-ops-artifact-publish",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as resp:
            payload = json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raise PublishError(f"GitHub releases API for FreeCAD {version} failed: HTTP {exc.code}")
    except (urllib.error.URLError, json.JSONDecodeError) as exc:
        raise PublishError(f"GitHub releases API for FreeCAD {version} failed: {exc}")
    assets = payload.get("assets") or []
    matches = [
        a for a in assets
        if isinstance(a.get("name"), str)
        and a["name"].startswith(f"FreeCAD_{version}-")
        and "-Linux-x86_64" in a["name"]
        and a["name"].endswith(".AppImage")
        and isinstance(a.get("browser_download_url"), str)
    ]
    if len(matches) > 1:
        legacy = f"FreeCAD_{version}-Linux-x86_64-py311.AppImage"
        matches = [a for a in matches if a["name"] == legacy]
    if len(matches) != 1:
        names = ", ".join(str(a.get("name")) for a in assets) or "none"
        raise PublishError(
            f"expected one x86_64 Linux AppImage asset for FreeCAD {version}; found {names}"
        )
    return matches[0]["name"], matches[0]["browser_download_url"]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_token(path: Path) -> str:
    if not path.is_file():
        raise PublishError(f"token file not found: {path}")
    text = path.read_text()
    match = re.search(r"^\s*token:\s*['\"]?([^'\"\s]+)", text, re.MULTILINE)
    if not match:
        raise PublishError(f"no Forgejo token found in {path}")
    return match.group(1)


def api(
    method: str,
    path: str,
    token: str,
    payload: dict | None = None,
    allow_404: bool = False,
) -> dict | list | None:
    url = API + path
    headers = {"Authorization": f"token {token}", "Accept": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = resp.read()
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")
        if allow_404 and exc.code == 404:
            return None
        raise PublishError(f"Forgejo API {method} {path} failed: HTTP {exc.code}: {body[:400]}")
    except urllib.error.URLError as exc:
        raise PublishError(f"Forgejo API {method} {path} failed: {exc.reason}")
    if not body:
        return None
    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise PublishError(f"Forgejo API {method} {path} returned invalid JSON: {exc}")


def curl_download(url: str, dest: Path, timeout: int = 1800) -> None:
    cmd = [
        "curl", "--fail", "--location", "--silent", "--show-error",
        "--retry", "3", "--connect-timeout", "20", "--max-time", str(timeout),
        "-o", str(dest), url,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise PublishError(f"download failed: {url}: {result.stderr.strip()[:500]}")


def upload_asset(token: str, release_id: int, name: str, path: Path) -> dict | None:
    """Upload one release asset via curl; token passed in a 0600 header file."""
    header_fd, header_path = tempfile.mkstemp(prefix="oao-header-")
    try:
        os.chmod(header_path, 0o600)
        with os.fdopen(header_fd, "w") as fh:
            fh.write(f"Authorization: token {token}\n")
        url = (
            f"{API}/repos/{REPO}/releases/{release_id}/assets"
            f"?name={urllib.parse.quote(name)}"
        )
        cmd = [
            "curl", "--fail", "--silent", "--show-error", "-X", "POST",
            "-H", f"@{header_path}", "-F", f"attachment=@{path}", url,
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            raise PublishError(
                f"release asset upload failed ({name}): {result.stderr.strip()[:500]}"
            )
        try:
            return json.loads(result.stdout) if result.stdout.strip() else None
        except json.JSONDecodeError:
            return None
    finally:
        try:
            os.unlink(header_path)
        except OSError:
            pass


def release_asset_url(tag: str, filename: str) -> str:
    return (
        f"{BASE_URL}/{REPO}/releases/download/"
        f"{urllib.parse.quote(tag)}/{urllib.parse.quote(filename)}"
    )


def delete_release(token: str, tag: str) -> None:
    release = api("GET", f"/repos/{REPO}/releases/tags/{urllib.parse.quote(tag)}",
                  token, allow_404=True)
    if release:
        api("DELETE", f"/repos/{REPO}/releases/{release['id']}", token,
            allow_404=True)
    api("DELETE", f"/repos/{REPO}/tags/{urllib.parse.quote(tag)}", token,
        allow_404=True)


def prune_release(token: str, entry: dict) -> None:
    tag = entry.get("tag")
    if not tag:
        return
    if not (tag.startswith("freecad-") or tag.startswith("freecad-ai-")):
        raise PublishError(f"refusing to delete unexpected tag: {tag}")
    delete_release(token, tag)
    print(f"pruned old release {tag}")


def get_manifest(token: str) -> tuple[dict, str]:
    data = api(
        "GET",
        f"/repos/{REPO}/contents/{MANIFEST_FILE}?ref={ARTIFACT_BRANCH}",
        token, allow_404=True,
    )
    if not data:
        raise PublishError(
            f"manifest not found on branch {ARTIFACT_BRANCH} of {REPO}; create it first"
        )
    content = base64.b64decode(data["content"]).decode()
    manifest = json.loads(content)
    manifest.pop("_sha", None)
    manifest.setdefault("schema", 1)
    manifest.setdefault("artifacts", {})
    manifest["artifacts"].setdefault("freecad", [])
    manifest["artifacts"].setdefault("freecad-ai", [])
    return manifest, data["sha"]


def save_manifest(token: str, manifest: dict, sha: str | None, message: str) -> None:
    manifest["updated"] = now_iso()
    content = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    payload = {
        "branch": ARTIFACT_BRANCH,
        "message": message,
        "content": base64.b64encode(content.encode()).decode(),
    }
    if sha:
        payload["sha"] = sha
        api("PUT", f"/repos/{REPO}/contents/{MANIFEST_FILE}", token, payload)
    else:
        api("POST", f"/repos/{REPO}/contents/{MANIFEST_FILE}", token, payload)


def update_kind_list(token: str, manifest: dict, manifest_sha: str, kind: str,
                     entry: dict, key: str, value: str, message: str) -> None:
    old_list = manifest["artifacts"].get(kind, [])
    new_list = [entry] + [e for e in old_list if e.get(key) != value]
    kept, removed = new_list[:KEEP], new_list[KEEP:]
    manifest["artifacts"][kind] = kept
    save_manifest(token, manifest, manifest_sha, message)
    for old in removed:
        prune_release(token, old)


def publish_freecad(args, token: str, manifest: dict, manifest_sha: str,
                    temp_root: Path) -> None:
    version, sha = args.version, args.sha256.lower()
    if not re.fullmatch(r"[0-9][A-Za-z0-9._-]*", version):
        raise PublishError(f"invalid FreeCAD version: {version}")
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise PublishError("sha256 must be 64 lowercase hex characters")
    filename, source_url = resolve_freecad_asset(version)
    tag = f"freecad-{version}"

    artifact = temp_root / filename
    print(f"downloading {source_url}")
    curl_download(source_url, artifact)
    actual = sha256_file(artifact)
    if actual != sha:
        raise PublishError(f"sha256 mismatch for {filename}: expected {sha}, got {actual}")
    size = artifact.stat().st_size
    print(f"verified {filename}: {size} bytes, sha256 {sha}")

    delete_release(token, tag)
    release = api(
        "POST", f"/repos/{REPO}/releases", token,
        {
            "tag_name": tag,
            "name": f"FreeCAD {version} (workstation AppImage)",
            "body": f"Pinned workstation artifact for opencode-auto-ops.\n\n"
                    f"- filename: `{filename}`\n- sha256: `{sha}`\n- source: {source_url}",
            "draft": False,
            "prerelease": False,
        },
    )
    if not release or "id" not in release:
        raise PublishError(f"unexpected reaction creating release {tag}")
    release_id = release["id"]

    upload_asset(token, release_id, filename, artifact)
    entry = {
        "kind": "freecad",
        "version": version,
        "filename": filename,
        "arch": "x86_64",
        "sha256": sha,
        "size": size,
        "tag": tag,
        "asset_url": release_asset_url(tag, filename),
        "source_url": source_url,
        "published": now_iso(),
        "verification": "sha256-verified-on-server; offscreen-smoke-test-on-workstation",
    }
    entry_file = temp_root / "manifest.json"
    entry_file.write_text(json.dumps(entry, indent=2, sort_keys=True) + "\n")
    upload_asset(token, release_id, "manifest.json", entry_file)

    update_kind_list(token, manifest, manifest_sha, "freecad", entry,
                     "version", version, f"artifacts: publish freecad {version}")
    print(f"published freecad {version} -> {entry['asset_url']}")


def resolve_ref(clone: Path, ref: str) -> str:
    candidates = [f"origin/{ref}", f"refs/tags/{ref}", ref]
    for candidate in candidates:
        result = subprocess.run(
            ["git", "-C", str(clone), "rev-parse", "--verify", "--quiet",
             f"{candidate}^{{commit}}"],
            capture_output=True, text=True,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    raise PublishError(f"ref not found in {FREECAD_AI_REPO}: {ref}")


def publish_freecad_ai(args, token: str, manifest: dict, manifest_sha: str,
                       temp_root: Path) -> None:
    ref = args.ref
    if not re.fullmatch(r"[A-Za-z0-9._/-]+", ref) or ".." in ref or ref.startswith("-"):
        raise PublishError(f"invalid ref: {ref}")
    clone_parent = temp_root / "src"
    clone_parent.mkdir()
    clone = clone_parent / "freecad-ai"
    result = subprocess.run(
        ["git", "clone", "--quiet", "--no-checkout", FREECAD_AI_REPO, str(clone)],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise PublishError(f"git clone failed: {result.stderr.strip()[:500]}")
    commit = resolve_ref(clone, ref)
    result = subprocess.run(
        ["git", "-C", str(clone), "checkout", "--quiet", "--detach", commit],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise PublishError(f"git checkout failed: {result.stderr.strip()[:500]}")
    short = commit[:12]
    test_file = clone / "tests" / "unit" / "test_deepseek_v4.py"
    if not test_file.is_file():
        raise PublishError(f"unit test missing in {ref}: tests/unit/test_deepseek_v4.py")

    python = Path(os.environ.get("FREECAD_AI_PYTHON", DEFAULT_FREECAD_AI_PYTHON))
    if not python.is_file() or not os.access(python, os.X_OK):
        raise PublishError(f"freecad-ai test interpreter not executable: {python}")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(clone / "src")
    print(f"running unit test on server for {ref} ({commit})")
    result = subprocess.run(
        [str(python), "-m", "pytest", "-q", "tests/unit/test_deepseek_v4.py"],
        cwd=clone, env=env, capture_output=True, text=True, timeout=300,
    )
    if result.returncode != 0:
        tail = (result.stdout + "\n" + result.stderr)[-1500:]
        raise PublishError(f"unit test failed for {ref}: {tail}")
    print(result.stdout.strip().splitlines()[-1] if result.stdout.strip() else "tests passed")

    filename = f"freecad-ai-{short}.tar.gz"
    tag = f"freecad-ai-{short}"
    archive = temp_root / filename
    result = subprocess.run(
        ["tar", "-C", str(clone_parent), "-czf", str(archive), "freecad-ai"],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise PublishError(f"tar failed: {result.stderr.strip()[:500]}")
    sha = sha256_file(archive)
    size = archive.stat().st_size

    delete_release(token, tag)
    release = api(
        "POST", f"/repos/{REPO}/releases", token,
        {
            "tag_name": tag,
            "name": f"freecad-ai {ref} @ {short}",
            "body": f"Pinned freecad-ai workbench snapshot for opencode-auto-ops.\n\n"
                    f"- ref: `{ref}`\n- commit: `{commit}`\n- sha256: `{sha}`\n"
                    f"- server unit test: `tests/unit/test_deepseek_v4.py` passed",
            "draft": False,
            "prerelease": False,
        },
    )
    if not release or "id" not in release:
        raise PublishError(f"unexpected reaction creating release {tag}")
    release_id = release["id"]

    upload_asset(token, release_id, filename, archive)
    entry = {
        "kind": "freecad-ai",
        "ref": ref,
        "commit": commit,
        "short": short,
        "filename": filename,
        "tag": tag,
        "sha256": sha,
        "size": size,
        "asset_url": release_asset_url(tag, filename),
        "source_repo": FREECAD_AI_REPO,
        "unit_tests": "passed",
        "published": now_iso(),
    }
    entry_file = temp_root / "manifest.json"
    entry_file.write_text(json.dumps(entry, indent=2, sort_keys=True) + "\n")
    upload_asset(token, release_id, "manifest.json", entry_file)

    update_kind_list(token, manifest, manifest_sha, "freecad-ai", entry,
                     "commit", commit, f"artifacts: publish freecad-ai {ref} ({short})")
    print(f"published freecad-ai {ref} {short} -> {entry['asset_url']}")


def cmd_list(token: str) -> None:
    manifest, _ = get_manifest(token)
    print(f"manifest updated: {manifest.get('updated', '?')}")
    for kind in ("freecad", "freecad-ai"):
        entries = manifest["artifacts"].get(kind, [])
        print(f"{kind}: {len(entries)} retained")
        for entry in entries:
            ident = entry.get("version") or f"{entry.get('ref')}@{entry.get('short')}"
            print(f"  {ident}  sha256={entry.get('sha256')}  tag={entry.get('tag')}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--token-file",
                        default=os.environ.get("FORGEJO_TOKEN_FILE", DEFAULT_TOKEN_FILE))
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_fc = sub.add_parser("freecad")
    p_fc.add_argument("version")
    p_fc.add_argument("sha256")
    p_ai = sub.add_parser("freecad-ai")
    p_ai.add_argument("ref")
    sub.add_parser("list")
    args = parser.parse_args()

    try:
        token = read_token(Path(args.token_file))
        if args.cmd == "list":
            cmd_list(token)
            return 0
        with tempfile.TemporaryDirectory(prefix="opencode-auto-ops-publish-") as td:
            temp_root = Path(td)
            manifest, manifest_sha = get_manifest(token)
            if args.cmd == "freecad":
                publish_freecad(args, token, manifest, manifest_sha, temp_root)
            elif args.cmd == "freecad-ai":
                publish_freecad_ai(args, token, manifest, manifest_sha, temp_root)
            else:
                raise PublishError(f"unknown command: {args.cmd}")
        return 0
    except PublishError as exc:
        print(f"artifact-publish: {exc}", file=sys.stderr)
        return 1
    except subprocess.TimeoutExpired as exc:
        print(f"artifact-publish: command timed out: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
