"""Offline unit tests for opencode-client-install (no network, no credentials).

Run with:  python3 -m unittest discover -s tests -p 'test_opencode_client_install.py' -v
"""

import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools" / "opencode"))

import opencode_client_install as oci  # noqa: E402

TAG = "2.7.0-stamp-abcdef1"
VERSION = "2.7.0"


def fake_binary(version="2.7.0", fail=False):
    body = "#!/bin/sh\nexit 1\n" if fail else f"#!/bin/sh\necho {version}\n"
    return body.encode()


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def make_release(root: Path, arch="linux-x64", tag=TAG, version=VERSION, content=None,
                 sha_override=None, schema=1):
    release = root / "release"
    release.mkdir(parents=True, exist_ok=True)
    content = content if content is not None else fake_binary()
    filename = f"opencode-{tag}-{arch}"
    (release / filename).write_bytes(content)
    digest = sha_override or sha256_bytes(content)
    (release / f"{filename}.sha256").write_text(f"{digest}  {filename}\n")
    manifest = {
        "schema": schema,
        "version": version,
        "tag": tag,
        "commit": "a66d58f7d5cb28202e19904ee3f0a99e9a0c6d4c",
        "assets": {arch: {"file": filename, "sha256": digest, "size": len(content)}},
    }
    (release / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return (release / "manifest.json").as_uri()


def run_main(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = oci.main(argv)
    return code, out.getvalue(), err.getvalue()


class ArchTests(unittest.TestCase):
    def test_x86_64(self):
        with mock.patch.object(oci.platform, "system", return_value="Linux"), \
             mock.patch.object(oci.platform, "machine", return_value="x86_64"):
            self.assertEqual(oci.host_arch(), "linux-x64")

    def test_amd64(self):
        with mock.patch.object(oci.platform, "system", return_value="Linux"), \
             mock.patch.object(oci.platform, "machine", return_value="amd64"):
            self.assertEqual(oci.host_arch(), "linux-x64")

    def test_arm64(self):
        with mock.patch.object(oci.platform, "system", return_value="Linux"), \
             mock.patch.object(oci.platform, "machine", return_value="aarch64"):
            self.assertEqual(oci.host_arch(), "linux-arm64")

    def test_unsupported_machine(self):
        with mock.patch.object(oci.platform, "system", return_value="Linux"), \
             mock.patch.object(oci.platform, "machine", return_value="s390x"):
            with self.assertRaises(oci.UnsupportedArchError):
                oci.host_arch()


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="oci-test-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.bin_dir = self.tmp / "bin"
        patcher = mock.patch.object(oci, "host_arch", return_value="linux-x64")
        patcher.start()
        self.addCleanup(patcher.stop)

    def current(self):
        return self.bin_dir / "opencode"

    def test_fresh_install_from_manifest(self):
        manifest = make_release(self.tmp)
        code, out, err = run_main(["--manifest-url", manifest, "--bin-dir", str(self.bin_dir)])
        self.assertEqual(code, 0, err)
        self.assertTrue(self.current().exists())
        self.assertEqual(self.current().read_bytes(), fake_binary())
        self.assertEqual(self.current().stat().st_mode & 0o777, 0o755)
        self.assertIn("installed", out)
        self.assertIn(TAG, out)

    def test_update_backs_up_previous_binary(self):
        self.bin_dir.mkdir(parents=True)
        old = fake_binary("2.5.1")
        self.current().write_bytes(old)
        os.chmod(self.current(), 0o755)
        manifest = make_release(self.tmp)
        code, out, err = run_main(["--manifest-url", manifest, "--bin-dir", str(self.bin_dir)])
        self.assertEqual(code, 0, err)
        backup = self.bin_dir / "opencode.2.5.1.bak"
        self.assertTrue(backup.exists())
        self.assertEqual(backup.read_bytes(), old)
        self.assertEqual(self.current().read_bytes(), fake_binary())
        self.assertIn("backed up", out)

    def test_checksum_mismatch_leaves_existing_untouched(self):
        self.bin_dir.mkdir(parents=True)
        old = fake_binary("2.5.1")
        self.current().write_bytes(old)
        manifest = make_release(self.tmp, sha_override="0" * 64)
        code, out, err = run_main(["--manifest-url", manifest, "--bin-dir", str(self.bin_dir)])
        self.assertEqual(code, 1)
        self.assertIn("checksum mismatch", err)
        self.assertEqual(self.current().read_bytes(), old)
        self.assertEqual(list(self.bin_dir.glob(".opencode-client-*")), [])

    def test_already_up_to_date_is_a_noop(self):
        manifest = make_release(self.tmp)
        self.assertEqual(run_main(["--manifest-url", manifest, "--bin-dir", str(self.bin_dir)])[0], 0)
        code, out, err = run_main(["--manifest-url", manifest, "--bin-dir", str(self.bin_dir)])
        self.assertEqual(code, 0, err)
        self.assertIn("already up to date", out)
        self.assertEqual(list(self.bin_dir.glob("*.bak")), [])

    def test_check_reports_update_without_writing(self):
        self.bin_dir.mkdir(parents=True)
        old = fake_binary("2.5.1")
        self.current().write_bytes(old)
        os.chmod(self.current(), 0o755)
        manifest = make_release(self.tmp)
        code, out, err = run_main(["--manifest-url", manifest, "--bin-dir", str(self.bin_dir), "--check"])
        self.assertEqual(code, 0, err)
        self.assertIn("update available", out)
        self.assertIn("2.5.1", out)
        self.assertEqual(self.current().read_bytes(), old)

    def test_check_reports_up_to_date(self):
        manifest = make_release(self.tmp)
        run_main(["--manifest-url", manifest, "--bin-dir", str(self.bin_dir)])
        code, out, err = run_main(["--manifest-url", manifest, "--bin-dir", str(self.bin_dir), "--check"])
        self.assertEqual(code, 0, err)
        self.assertIn("status: up to date", out)

    def test_dry_run_makes_no_changes(self):
        manifest = make_release(self.tmp)
        code, out, err = run_main(
            ["--manifest-url", manifest, "--bin-dir", str(self.bin_dir), "--dry-run"]
        )
        self.assertEqual(code, 0, err)
        self.assertFalse(self.bin_dir.exists())
        self.assertIn("would install", out)

    def test_pinned_version_uses_sha_asset(self):
        old_tag = "2.7.0-stamp-0000000"
        manifest = make_release(self.tmp, tag=TAG)
        make_release(self.tmp, tag=old_tag, content=fake_binary("2.7.0"))
        code, out, err = run_main(
            ["--manifest-url", manifest, "--version", old_tag, "--bin-dir", str(self.bin_dir)]
        )
        self.assertEqual(code, 0, err)
        self.assertIn(old_tag, out)
        self.assertEqual(self.current().read_bytes(), fake_binary())

    def test_pinned_version_missing_asset_fails(self):
        manifest = make_release(self.tmp)
        code, out, err = run_main(
            ["--manifest-url", manifest, "--version", "2.7.0-stamp-deadbee", "--bin-dir", str(self.bin_dir)]
        )
        self.assertEqual(code, 1)
        self.assertIn("deadbee", err)
        self.assertIn("failed", err)
        self.assertFalse(self.current().exists())

    def test_from_file_requires_sha256(self):
        local = self.tmp / "opencode-local"
        local.write_bytes(fake_binary())
        code, out, err = run_main(["--from-file", str(local), "--bin-dir", str(self.bin_dir)])
        self.assertEqual(code, 1)
        self.assertIn("--from-file requires --sha256", err)
        self.assertFalse(self.current().exists())

    def test_from_file_installs_with_sha256(self):
        local = self.tmp / "opencode-local"
        local.write_bytes(fake_binary())
        digest = sha256_bytes(fake_binary())
        code, out, err = run_main(
            ["--from-file", str(local), "--sha256", digest, "--bin-dir", str(self.bin_dir)]
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(self.current().read_bytes(), fake_binary())

    def test_invalid_manifest_schema_fails(self):
        manifest = make_release(self.tmp, schema=2)
        code, out, err = run_main(["--manifest-url", manifest, "--bin-dir", str(self.bin_dir)])
        self.assertEqual(code, 1)
        self.assertIn("schema", err)

    def test_unsupported_arch_fails_cleanly(self):
        manifest = make_release(self.tmp)
        with mock.patch.object(oci.platform, "system", return_value="Linux"), \
             mock.patch.object(oci.platform, "machine", return_value="s390x"), \
             mock.patch.object(oci, "host_arch", side_effect=oci.UnsupportedArchError("no binary")):
            code, out, err = run_main(["--manifest-url", manifest, "--bin-dir", str(self.bin_dir)])
        self.assertEqual(code, 1)
        self.assertIn("no binary", err)

    def test_post_install_verification_failure_restores_backup(self):
        self.bin_dir.mkdir(parents=True)
        old = fake_binary("2.5.1")
        self.current().write_bytes(old)
        os.chmod(self.current(), 0o755)
        manifest = make_release(self.tmp, content=fake_binary(fail=True))
        code, out, err = run_main(["--manifest-url", manifest, "--bin-dir", str(self.bin_dir)])
        self.assertEqual(code, 1)
        self.assertIn("restored", err)
        self.assertEqual(self.current().read_bytes(), old)


if __name__ == "__main__":
    unittest.main()
