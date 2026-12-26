"""Offline tests for the opencode-auto-ops tunnel health check.

Run with:  python3 -m unittest discover -s tests -p 'test_opencode_auto_ops.py' -v
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HEALTH = REPO / "tools/admin-tools/opencode-auto-ops/server/health-check.sh"
AUTO_OPS = REPO / "tools/admin-tools/opencode-auto-ops"
INSTALLER = AUTO_OPS / "workstation/install-workstation.sh"
HELPER = AUTO_OPS / "workstation/libexec/opencode-auto-ops-helper"
HOOKS = AUTO_OPS / "workstation/hooks"

TCP_HEADER = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"


def tcp_line(port: int, listening: bool = True) -> str:
    state = "0A" if listening else "01"
    return (
        f"   0: 0100007F:{port:04X} 00000000:0000 {state} "
        "00000000:00000000 00:00000000 00000000     0        0 1 1 0000000000000000 100 0 0 10 0\n"
    )


class HealthCheckTests(unittest.TestCase):
    def run_check(self, tmp: Path, tcp: str, state: Path, hosts: str = "alpha 22001\nbeta 22002\n"):
        conf = tmp / "hosts.conf"
        conf.write_text("# registry\n" + hosts, encoding="utf-8")
        table = tmp / "tcp"
        table.write_text(TCP_HEADER + tcp, encoding="utf-8")
        env = dict(os.environ,
                   HOSTS_CONF=str(conf),
                   STATE_DIR=str(state),
                   PROC_NET_TCP=str(table),
                   LOG_TAG="opencode-auto-ops-health-test")
        return subprocess.run(["bash", str(HEALTH)], env=env, capture_output=True, text=True)

    def test_both_up(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            state = tmp / "state"
            r = self.run_check(tmp, tcp_line(22001) + tcp_line(22002), state)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("OK   alpha port=22001", r.stdout)
            self.assertIn("OK   beta port=22002", r.stdout)
            a = (state / "alpha").read_text()
            self.assertIn("status=up\n", a)
            self.assertIn("port=22001\n", a)
            self.assertRegex(a, r"up_since=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\n")
            self.assertIn("down_since=\n", a)

    def test_one_down_exits_nonzero(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            state = tmp / "state"
            r = self.run_check(tmp, tcp_line(22001), state)
            self.assertEqual(r.returncode, 1)
            self.assertIn("OK   alpha port=22001", r.stdout)
            self.assertIn("DOWN beta port=22002", r.stdout)
            b = (state / "beta").read_text()
            self.assertIn("status=down\n", b)
            self.assertIn("up_since=\n", b)
            self.assertRegex(b, r"down_since=\d{4}-")

    def test_listen_state_must_be_0a(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            state = tmp / "state"
            r = self.run_check(tmp, tcp_line(22001, listening=False) + tcp_line(22002), state)
            self.assertEqual(r.returncode, 1)
            self.assertIn("DOWN alpha", r.stdout)
            self.assertIn("OK   beta", r.stdout)

    def test_transitions_preserve_timestamps(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            state = tmp / "state"
            r = self.run_check(tmp, tcp_line(22001) + tcp_line(22002), state)
            self.assertEqual(r.returncode, 0, r.stderr)
            alpha = (state / "alpha").read_text()
            up_since = alpha.split("up_since=")[1].split("\n")[0]
            # alpha stays up, beta goes down
            r = self.run_check(tmp, tcp_line(22001), state)
            self.assertEqual(r.returncode, 1)
            alpha2 = (state / "alpha").read_text()
            self.assertEqual(alpha2.split("up_since=")[1].split("\n")[0], up_since)
            self.assertIn("down_since=\n", alpha2)
            beta = (state / "beta").read_text()
            down_since = beta.split("down_since=")[1].split("\n")[0]
            # beta still down -> down_since unchanged
            r = self.run_check(tmp, tcp_line(22001), state)
            self.assertEqual(r.returncode, 1)
            self.assertEqual((state / "beta").read_text().split("down_since=")[1].split("\n")[0],
                             down_since)

    def test_missing_registry_fails(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            table = tmp / "tcp"
            table.write_text(TCP_HEADER, encoding="utf-8")
            env = dict(os.environ, HOSTS_CONF=str(tmp / "nope"), STATE_DIR=str(tmp / "s"),
                       PROC_NET_TCP=str(table), LOG_TAG="t")
            r = subprocess.run(["bash", str(HEALTH)], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 2)
            self.assertIn("host registry not found", r.stderr)


class WorkstationHookTests(unittest.TestCase):
    """The tunnel hooks are files, not inline shell strings: an inline template
    with $1/$2 was expanded by the installer's own shell under set -u."""

    def test_hook_scripts_parse(self):
        for name in ("networkmanager-dispatcher", "systemd-sleep"):
            path = HOOKS / name
            self.assertTrue(path.is_file(), path)
            r = subprocess.run(["sh", "-n", str(path)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_installer_copies_hook_files(self):
        text = INSTALLER.read_text(encoding="utf-8")
        self.assertIn("install_hook networkmanager-dispatcher", text)
        self.assertIn("install_hook systemd-sleep", text)
        self.assertNotIn("NM_DISPATCH=", text)
        self.assertNotIn("SLEEP_HOOK=", text)

    def test_hooks_restart_tunnel_service(self):
        for name in ("networkmanager-dispatcher", "systemd-sleep"):
            text = (HOOKS / name).read_text(encoding="utf-8")
            self.assertIn("systemctl restart opencode-auto-ops-tunnel.service", text)


class DotfilesHookModeTests(unittest.TestCase):
    """The hook repair must cover every hook entry point and open the root-only
    checkout to the target user: the helper runs under umask 077, so git
    (running as rongzhou) otherwise gets EACCES on ~/.git-hooks and reports
    every hook name it tries as "not set as executable"."""

    def test_helper_opens_checkout_and_chmods_every_hook_entry_point(self):
        text = HELPER.read_text(encoding="utf-8")
        self.assertNotIn("git-hooks/pre-*", text)
        self.assertNotIn("git-hooks/post-*", text)
        self.assertIn('chmod 0755 "$DOTFILES_REPO_DIR" "$DOTFILES_REPO_DIR/git-hooks"', text)
        self.assertIn('"$DOTFILES_REPO_DIR"/git-hooks/*', text)
        self.assertIn("lib.sh) chmod 0644", text)

    def test_checkout_opened_for_target_user_with_expected_modes(self):
        # Reproduce the umask-077 checkout (0700 dirs, 0600 files) and run the
        # helper's chmod block against it.
        with tempfile.TemporaryDirectory() as d:
            checkout = Path(d)
            hooks = checkout / "git-hooks"
            hooks.mkdir()
            (hooks / "lib.sh").write_text("#!/bin/sh\n", encoding="utf-8")
            (hooks / "prepare-commit-msg").write_text("#!/bin/sh\n", encoding="utf-8")
            (hooks / "commit-msg").write_text("#!/bin/sh\n", encoding="utf-8")
            (hooks / "pre-commit").write_text("#!/bin/sh\n", encoding="utf-8")
            for p in hooks.iterdir():
                p.chmod(0o600)
            hooks.chmod(0o700)
            checkout.chmod(0o700)
            script = HELPER.read_text(encoding="utf-8")
            start = script.index('  chmod 0755 "$DOTFILES_REPO_DIR"')
            end = script.index("done", start) + len("done")
            block = script[start:end].replace("$DOTFILES_REPO_DIR", d)
            r = subprocess.run(["bash", "-c", 'die() { exit 1; }\n' + block],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(checkout.stat().st_mode & 0o777, 0o755)
            self.assertEqual(hooks.stat().st_mode & 0o777, 0o755)
            for name in ("prepare-commit-msg", "commit-msg", "pre-commit"):
                self.assertEqual((hooks / name).stat().st_mode & 0o777, 0o755, name)
            self.assertEqual((hooks / "lib.sh").stat().st_mode & 0o777, 0o644)


if __name__ == "__main__":
    unittest.main()
