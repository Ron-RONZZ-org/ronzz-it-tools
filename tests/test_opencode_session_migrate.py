"""Offline unit tests for opencode-session-migrate (no network, no credentials).

Run with:  python3 -m unittest discover -s tests -p 'test_opencode_session_migrate.py' -v
"""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Optional

TOOLS = Path(__file__).resolve().parents[1] / "tools" / "opencode"
sys.path.insert(0, str(TOOLS))

import opencode_session_migrate as osm  # noqa: E402

SESSION_ID = "ses_d83e007bbffeoLY4TbqxSgllk0"
TITLE = "svg-mcp prompt bugs and proposed fixes"
DIRECTORY = "/home/rongzhou/shared-ronzz-nextcloud/docs/IT"
MSG_IDS = ["msg_1", "msg_2"]


def export_doc(session_id=SESSION_ID, title=TITLE, directory=DIRECTORY, msg_ids=MSG_IDS):
    return json.dumps({
        "info": {
            "id": session_id,
            "title": title,
            "location": {"directory": directory},
        },
        "messages": [{"id": msg_id} for msg_id in msg_ids],
    })


class FakeRunner:
    def __init__(self, handler):
        self.calls = []
        self.handler = handler

    def __call__(self, cmd, *, input_text=None, timeout=300):
        self.calls.append((list(cmd), input_text))
        return self.handler(list(cmd), input_text)


def proc(cmd, returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(list(cmd), returncode, stdout, stderr)


class MigrateHappyPathTests(unittest.TestCase):
    def make_migrator(self):
        state = {"remote_exists": False, "imported": None}

        def handler(cmd, input_text):
            if cmd[0] != "ssh":
                self.assertEqual(cmd[1:], ["--standalone", "session", "export", SESSION_ID])
                return proc(cmd, stdout=export_doc())
            remote = cmd[-1]
            if "cat > " in remote:
                state["staged"] = input_text
                return proc(cmd)
            if "session import" in remote:
                self.assertIn("--directory " + DIRECTORY, remote)
                self.assertIn("session import", remote)
                state["imported"] = remote
                state["remote_exists"] = True
                return proc(cmd, stdout=f"Imported session: {SESSION_ID}\n")
            if "session export" in remote:
                if not state["remote_exists"]:
                    return proc(cmd, returncode=1, stderr="SessionNotFound")
                return proc(cmd, stdout=state.get("remote_doc", export_doc()))
            if "rm -f " in remote:
                state["cleaned"] = True
                return proc(cmd)
            self.fail(f"unexpected remote command: {remote}")

        runner = FakeRunner(handler)
        migrator = osm.Migrator(binary="/usr/bin/true", runner=runner)
        return migrator, runner, state

    def test_happy_path_imports_and_verifies(self):
        migrator, runner, state = self.make_migrator()
        result = migrator.migrate(SESSION_ID)
        self.assertFalse(result.dry_run)
        self.assertEqual(result.session_id, SESSION_ID)
        self.assertEqual(result.message_count, 2)
        self.assertEqual(result.title, TITLE)
        self.assertEqual(result.directory, DIRECTORY)
        self.assertEqual(json.loads(state["staged"])["info"]["id"], SESSION_ID)
        self.assertTrue(state["cleaned"])
        # local export first, then remote existence check, upload, import, verify export, cleanup
        remote_cmds = [call[0][-1] for call in runner.calls if call[0][0] == "ssh"]
        self.assertEqual(len(remote_cmds), 5)
        self.assertIn("session export", remote_cmds[0])
        self.assertIn("cat > ", remote_cmds[1])
        self.assertIn("session import", remote_cmds[2])
        self.assertIn("session export", remote_cmds[3])
        self.assertIn("rm -f ", remote_cmds[4])

    def test_existing_session_requires_replace(self):
        migrator, runner, state = self.make_migrator()
        state["remote_exists"] = True
        with self.assertRaises(osm.SessionExistsError) as ctx:
            migrator.migrate(SESSION_ID)
        self.assertIn("--replace", str(ctx.exception))

    def test_replace_deletes_before_import(self):
        migrator, runner, state = self.make_migrator()
        state["remote_exists"] = True

        original_handler = runner.handler

        def handler(cmd, input_text):
            if cmd[0] == "ssh" and "session delete" in cmd[-1]:
                state["deleted"] = True
                state["remote_exists"] = False
                return proc(cmd)
            return original_handler(cmd, input_text)

        runner.handler = handler
        result = migrator.migrate(SESSION_ID, replace=True)
        self.assertTrue(state["deleted"])
        self.assertEqual(result.message_count, 2)

    def test_dry_run_does_not_touch_server(self):
        migrator, runner, state = self.make_migrator()
        result = migrator.migrate(SESSION_ID, dry_run=True)
        self.assertTrue(result.dry_run)
        self.assertEqual(result.directory, DIRECTORY)
        self.assertTrue(all(call[0][0] != "ssh" for call in runner.calls))

    def test_directory_override_is_used_and_verified(self):
        override = "/home/rongzhou/kodo/repo"
        state = {"remote_exists": False}

        def handler(cmd, input_text):
            if cmd[0] != "ssh":
                return proc(cmd, stdout=export_doc())
            remote = cmd[-1]
            if "cat > " in remote:
                return proc(cmd)
            if "session import" in remote:
                self.assertIn("--directory " + override, remote)
                state["remote_exists"] = True
                state["remote_doc"] = export_doc(directory=override)
                return proc(cmd, stdout=f"Imported session: {SESSION_ID}\n")
            if "session export" in remote:
                if not state["remote_exists"]:
                    return proc(cmd, returncode=1)
                return proc(cmd, stdout=state["remote_doc"])
            if "rm -f " in remote:
                return proc(cmd)
            self.fail(remote)

        migrator = osm.Migrator(binary="/usr/bin/true", runner=FakeRunner(handler))
        result = migrator.migrate(SESSION_ID, directory=override)
        self.assertEqual(result.directory, override)

    def test_verification_detects_message_mismatch(self):
        state = {"remote_exists": False}

        def handler(cmd, input_text):
            if cmd[0] != "ssh":
                return proc(cmd, stdout=export_doc())
            remote = cmd[-1]
            if "cat > " in remote:
                return proc(cmd)
            if "session import" in remote:
                state["remote_exists"] = True
                return proc(cmd, stdout=f"Imported session: {SESSION_ID}\n")
            if "session export" in remote:
                if not state["remote_exists"]:
                    return proc(cmd, returncode=1)
                return proc(cmd, stdout=export_doc(msg_ids=["msg_1"]))
            if "rm -f " in remote:
                state["cleaned"] = True
                return proc(cmd)
            self.fail(remote)

        migrator = osm.Migrator(binary="/usr/bin/true", runner=FakeRunner(handler))
        with self.assertRaises(osm.VerificationError) as ctx:
            migrator.migrate(SESSION_ID)
        self.assertIn("message ids differ", str(ctx.exception))
        self.assertTrue(state["cleaned"])

    def test_missing_location_requires_directory_flag(self):
        migrator = osm.Migrator(
            binary="/usr/bin/true",
            runner=FakeRunner(lambda cmd, input_text: proc(cmd, stdout=export_doc(directory=""))),
        )
        with self.assertRaises(osm.ConfigError):
            migrator.migrate(SESSION_ID)

    def test_local_export_failure_is_actionable(self):
        migrator = osm.Migrator(
            binary="/usr/bin/true",
            runner=FakeRunner(lambda cmd, input_text: proc(cmd, returncode=2, stderr="boom")),
        )
        with self.assertRaises(osm.LocalExportError) as ctx:
            migrator.export_local(SESSION_ID)
        self.assertIn("boom", str(ctx.exception))


class ParseExportTests(unittest.TestCase):
    def test_parse_valid_export(self):
        data = osm.parse_export(export_doc(), SESSION_ID)
        self.assertEqual(data.message_ids, MSG_IDS)
        self.assertEqual(data.directory, DIRECTORY)

    def test_parse_rejects_session_id_mismatch(self):
        with self.assertRaises(osm.FormatError):
            osm.parse_export(export_doc(session_id="ses_other"), SESSION_ID)

    def test_parse_rejects_message_without_id(self):
        with self.assertRaises(osm.FormatError):
            osm.parse_export(export_doc(msg_ids=["msg_1", ""]), SESSION_ID)


class CliTests(unittest.TestCase):
    def test_parser_accepts_multiple_sessions_and_flags(self):
        args = osm.build_parser().parse_args(
            ["--replace", "--directory", "/x", "--ssh", "host", "ses_a", "ses_b"]
        )
        self.assertEqual(args.session_ids, ["ses_a", "ses_b"])
        self.assertTrue(args.replace)
        self.assertEqual(args.directory, "/x")
        self.assertEqual(args.ssh, "host")

    def test_discover_binary_accepts_executable_override(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "opencode"
            binary.write_text("#!/bin/sh\nexit 0\n")
            binary.chmod(0o755)
            self.assertEqual(osm.discover_binary(str(binary)), str(binary))

    def test_discover_binary_missing_raises_config_error(self):
        with self.assertRaises(osm.ConfigError):
            osm.discover_binary("/nonexistent/opencode")


if __name__ == "__main__":
    unittest.main()
