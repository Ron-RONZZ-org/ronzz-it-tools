"""Offline unit tests for opencode-mount-setup."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools" / "opencode"))

import opencode_mount_setup as oms  # noqa: E402


class SystemdEscapeTests(unittest.TestCase):
    def test_mnt_opencode(self):
        self.assertEqual(oms.systemd_escape_path("/mnt/opencode"), "mnt-opencode")
        self.assertEqual(oms.unit_filename("/mnt/opencode"), "mnt-opencode.mount")

    def test_hyphen_is_hex_escaped(self):
        self.assertEqual(
            oms.systemd_escape_path("/home/user/mnt/opencode-work"),
            "home-user-mnt-opencode\\x2dwork",
        )


class MountUnitTests(unittest.TestCase):
    def test_unit_fields(self):
        unit = oms.build_mount_unit(
            "ronzz-linux-server-2",
            "/opt/opencode",
            "/mnt/opencode",
            "/home/u/.ssh/opencode_ed25519",
        )
        self.assertIn("What=ronzz-linux-server-2:/opt/opencode\n", unit)
        self.assertIn("Where=/mnt/opencode\n", unit)
        self.assertIn("Type=fuse.sshfs\n", unit)
        self.assertIn("IdentityFile=/home/u/.ssh/opencode_ed25519,", unit)
        self.assertIn("fsname=opencode", unit)
        self.assertIn("WantedBy=default.target\n", unit)

    def test_unit_omits_identity_when_absent(self):
        unit = oms.build_mount_unit("host", "/opt/opencode", "/mnt/opencode", None)
        self.assertNotIn("IdentityFile=", unit)
        self.assertIn("Options=idmap=user,reconnect,", unit)

    def test_relative_path_is_made_absolute(self):
        unit = oms.build_mount_unit("host", "/opt/opencode", "relative/mnt", None)
        self.assertIn(f"Where={os.path.abspath('relative/mnt')}\n", unit)

    def test_allow_other_default_and_opt_out(self):
        unit = oms.build_mount_unit("host", "/opt/opencode", "/mnt/opencode", None)
        self.assertIn("default_permissions,allow_other,fsname=opencode", unit)
        strict = oms.build_mount_unit(
            "host", "/opt/opencode", "/mnt/opencode", None, allow_other=False
        )
        self.assertNotIn("allow_other", strict)
        self.assertIn("default_permissions,fsname=opencode", strict)


class ActiveMountOptionsTests(unittest.TestCase):
    def test_mount_option_enabled(self):
        self.assertTrue(oms.mount_option_enabled("rw,default_permissions,allow_other", "allow_other"))
        self.assertFalse(oms.mount_option_enabled("rw,allow_other_extra", "allow_other"))
        self.assertFalse(oms.mount_option_enabled("rw,default_permissions", "allow_other"))

    def test_restarts_when_live_options_are_stale(self):
        with mock.patch.object(
            oms, "cwd_inside_mount", return_value=False
        ), mock.patch.object(
            oms, "active_mount_options",
            side_effect=["rw,default_permissions", "rw,default_permissions,allow_other"],
        ), mock.patch.object(oms, "run_command") as run:
            changed = oms.ensure_active_mount_options("mnt-opencode.mount", "/mnt/opencode", True)
        self.assertTrue(changed)
        run.assert_called_once_with(
            ["systemctl", "--user", "restart", "mnt-opencode.mount"], dry_run=False
        )

    def test_no_restart_when_live_options_match(self):
        with mock.patch.object(
            oms, "active_mount_options", return_value="rw,default_permissions,allow_other"
        ), mock.patch.object(oms, "run_command") as run:
            changed = oms.ensure_active_mount_options("mnt-opencode.mount", "/mnt/opencode", True)
        self.assertFalse(changed)
        run.assert_not_called()

    def test_restarts_for_no_allow_other_when_present(self):
        with mock.patch.object(
            oms, "cwd_inside_mount", return_value=False
        ), mock.patch.object(
            oms, "active_mount_options",
            side_effect=["rw,default_permissions,allow_other", "rw,default_permissions"],
        ), mock.patch.object(oms, "run_command") as run:
            changed = oms.ensure_active_mount_options("mnt-opencode.mount", "/mnt/opencode", False)
        self.assertTrue(changed)
        run.assert_called_once_with(
            ["systemctl", "--user", "restart", "mnt-opencode.mount"], dry_run=False
        )

    def test_raises_if_option_still_missing_after_restart(self):
        with mock.patch.object(
            oms, "cwd_inside_mount", return_value=False
        ), mock.patch.object(
            oms, "active_mount_options", return_value="rw,default_permissions"
        ), mock.patch.object(oms, "run_command") as run:
            with self.assertRaises(oms.MountSetupError) as ctx:
                oms.ensure_active_mount_options("mnt-opencode.mount", "/mnt/opencode", True)
        self.assertIn("active mount options", str(ctx.exception))
        self.assertIn("observed: rw,default_permissions", str(ctx.exception))
        run.assert_called_once()

    def test_cwd_inside_mount(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            mount = Path(temp_dir) / "mnt" / "opencode"
            child = mount / "home" / "user"
            child.mkdir(parents=True)
            outside = Path(temp_dir) / "home"
            outside.mkdir()
            with mock.patch.object(oms.os, "getcwd", return_value=str(child)):
                self.assertTrue(oms.cwd_inside_mount(str(mount)))
            with mock.patch.object(oms.os, "getcwd", return_value=str(mount)):
                self.assertTrue(oms.cwd_inside_mount(str(mount)))
            with mock.patch.object(oms.os, "getcwd", return_value=str(outside)):
                self.assertFalse(oms.cwd_inside_mount(str(mount)))

    def test_restart_refuses_cwd_inside_mount(self):
        with mock.patch.object(
            oms, "cwd_inside_mount", return_value=True
        ), mock.patch.object(oms, "run_command") as run:
            with self.assertRaises(oms.MountSetupError) as ctx:
                oms.restart_unit("mnt-opencode.mount", "/mnt/opencode")
        self.assertIn("inside /mnt/opencode", str(ctx.exception))
        run.assert_not_called()

    def test_restart_failure_includes_diagnostics(self):
        with mock.patch.object(
            oms, "cwd_inside_mount", return_value=False
        ), mock.patch.object(
            oms, "run_command",
            side_effect=oms.MountSetupError(
                "command failed (1): systemctl --user restart mnt-opencode.mount\nJob failed."
            ),
        ):
            with self.assertRaises(oms.MountSetupError) as ctx:
                oms.restart_unit("mnt-opencode.mount", "/mnt/opencode")
        message = str(ctx.exception)
        self.assertIn("leave /mnt/opencode", message)
        self.assertIn("systemctl --user status mnt-opencode.mount --no-pager", message)
        self.assertIn("journalctl --user -u mnt-opencode.mount -n 30 --no-pager", message)


class FuseConfTests(unittest.TestCase):
    def test_detects_active_and_ignores_comments(self):
        conf = Path(tempfile.mkdtemp()) / "fuse.conf"
        conf.write_text("#user_allow_other\n", encoding="utf-8")
        self.assertFalse(oms.fuse_allow_other_enabled(str(conf)))
        conf.write_text("# comment\nuser_allow_other\n", encoding="utf-8")
        self.assertTrue(oms.fuse_allow_other_enabled(str(conf)))

    def test_appends_user_allow_other_when_missing(self):
        conf = Path(tempfile.mkdtemp()) / "fuse.conf"
        conf.write_text("", encoding="utf-8")
        with mock.patch.object(oms.os, "geteuid", return_value=1000), mock.patch.object(
            oms, "run_command"
        ) as run:
            changed = oms.ensure_fuse_allow_other(str(conf))
        self.assertTrue(changed)
        args = run.call_args[0][0]
        self.assertEqual(args[:3], ["sudo", "sh", "-c"])
        self.assertIn("user_allow_other", args[3])
        self.assertIn(str(conf), args[3])

    def test_existing_allow_other_is_noop(self):
        conf = Path(tempfile.mkdtemp()) / "fuse.conf"
        conf.write_text("user_allow_other\n", encoding="utf-8")
        with mock.patch.object(oms, "run_command") as run:
            self.assertFalse(oms.ensure_fuse_allow_other(str(conf)))
        run.assert_not_called()


class NvimBlockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_creates_init_when_missing(self):
        init = self.tmp / "nvim" / "init.lua"
        changed = oms.ensure_nvim_block(init, "/mnt/opencode")
        self.assertTrue(changed)
        text = init.read_text(encoding="utf-8")
        self.assertIn("local sshfs_mount_prefix = '/mnt/opencode/'", text)
        self.assertIn("vim.o.autoread = true", text)
        self.assertIn("sshfs_check_timer:start(0, 3000", text)

    def test_appends_without_clobbering_existing_content(self):
        init = self.tmp / "init.lua"
        init.write_text("vim.o.number = true\n", encoding="utf-8")
        changed = oms.ensure_nvim_block(init, "/mnt/opencode")
        self.assertTrue(changed)
        text = init.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("vim.o.number = true\n\n"))
        self.assertIn("sshfs_mount_prefix = '/mnt/opencode/'", text)

    def test_is_idempotent(self):
        init = self.tmp / "init.lua"
        self.assertTrue(oms.ensure_nvim_block(init, "/mnt/opencode"))
        first = init.read_text(encoding="utf-8")
        self.assertFalse(oms.ensure_nvim_block(init, "/mnt/opencode"))
        self.assertEqual(init.read_text(encoding="utf-8"), first)

    def test_custom_mountpoint_prefix(self):
        init = self.tmp / "init.lua"
        oms.ensure_nvim_block(init, "/mnt/work/")
        self.assertIn("local sshfs_mount_prefix = '/mnt/work/'", init.read_text(encoding="utf-8"))

    def test_dry_run_writes_nothing(self):
        init = self.tmp / "init.lua"
        self.assertTrue(oms.ensure_nvim_block(init, "/mnt/opencode", dry_run=True))
        self.assertFalse(init.exists())


class SshfsInstallTests(unittest.TestCase):
    def test_apt_install_command(self):
        with mock.patch.object(oms.os, "geteuid", return_value=1000), mock.patch.object(
            oms.shutil, "which", side_effect=lambda name: "/usr/bin/apt-get" if name == "apt-get" else None
        ):
            self.assertEqual(
                oms.sshfs_install_commands(),
                [["sudo", "apt-get", "install", "-y", "sshfs"]],
            )

    def test_root_omits_sudo(self):
        with mock.patch.object(oms.os, "geteuid", return_value=0), mock.patch.object(
            oms.shutil, "which", side_effect=lambda name: "/usr/bin/apt-get" if name == "apt-get" else None
        ):
            self.assertEqual(
                oms.sshfs_install_commands(),
                [["apt-get", "install", "-y", "sshfs"]],
            )

    def test_install_deps_installs_sshfs(self):
        state = {"installed": False}

        def fake_which(name):
            if name == "sshfs":
                return "/usr/bin/sshfs" if state["installed"] else None
            if name == "apt-get":
                return "/usr/bin/apt-get"
            return None

        def fake_run(command, dry_run=False):
            state["installed"] = True
            return subprocess.CompletedProcess(command, 0, "", "")

        with mock.patch.object(oms.os, "geteuid", return_value=1000), mock.patch.object(
            oms.shutil, "which", side_effect=fake_which
        ), mock.patch.object(oms, "run_command", side_effect=fake_run) as run:
            oms.ensure_sshfs(install_deps=True)
        run.assert_called_once_with(
            ["sudo", "apt-get", "install", "-y", "sshfs"], dry_run=False
        )
        self.assertTrue(state["installed"])

    def test_non_interactive_requires_install_deps(self):
        def fake_which(name):
            return "/usr/bin/apt-get" if name == "apt-get" else None

        with mock.patch.object(oms.shutil, "which", side_effect=fake_which), mock.patch.object(
            oms.sys.stdin, "isatty", return_value=False
        ):
            with self.assertRaises(oms.MountSetupError) as ctx:
                oms.ensure_sshfs(install_deps=False)
        self.assertIn("--install-deps", str(ctx.exception))

    def test_prompt_accepts_install(self):
        state = {"installed": False}

        def fake_which(name):
            if name == "sshfs":
                return "/usr/bin/sshfs" if state["installed"] else None
            if name == "apt-get":
                return "/usr/bin/apt-get"
            return None

        def fake_run(command, dry_run=False):
            state["installed"] = True
            return subprocess.CompletedProcess(command, 0, "", "")

        with mock.patch.object(oms.os, "geteuid", return_value=1000), mock.patch.object(
            oms.shutil, "which", side_effect=fake_which
        ), mock.patch.object(oms.sys.stdin, "isatty", return_value=True), mock.patch(
            "builtins.input", return_value="y"
        ), mock.patch.object(oms, "run_command", side_effect=fake_run) as run:
            oms.ensure_sshfs(install_deps=False)
        run.assert_called_once()
        self.assertTrue(state["installed"])

    def test_prompt_declines(self):
        def fake_which(name):
            return "/usr/bin/apt-get" if name == "apt-get" else None

        with mock.patch.object(oms.shutil, "which", side_effect=fake_which), mock.patch.object(
            oms.sys.stdin, "isatty", return_value=True
        ), mock.patch("builtins.input", return_value="n"), mock.patch.object(
            oms, "run_command"
        ) as run:
            with self.assertRaises(oms.MountSetupError):
                oms.ensure_sshfs(install_deps=False)
        run.assert_not_called()


class MountpointTests(unittest.TestCase):
    def test_creates_missing_writable_mountpoint(self):
        target = Path(tempfile.mkdtemp()) / "mnt" / "opencode"
        oms.ensure_mountpoint(str(target))
        self.assertTrue(target.is_dir())

    def test_existing_writable_mountpoint_is_kept(self):
        target = Path(tempfile.mkdtemp())
        oms.ensure_mountpoint(str(target))
        self.assertTrue(target.is_dir())


class CliTests(unittest.TestCase):
    def test_help(self):
        result = subprocess.run(
            [sys.executable, str(REPO / "tools" / "opencode" / "opencode_mount_setup.py"), "--help"],
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0)
        self.assertIn("SSHFS /mnt/opencode mount", result.stdout)

    def test_bad_remote_path(self):
        result = subprocess.run(
            [
                sys.executable,
                str(REPO / "tools" / "opencode" / "opencode_mount_setup.py"),
                "--remote-path",
                "relative",
                "--dry-run",
            ],
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("absolute path", result.stderr)


if __name__ == "__main__":
    unittest.main()
