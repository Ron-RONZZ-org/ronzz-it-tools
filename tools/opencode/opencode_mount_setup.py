#!/usr/bin/env python3
"""Set up the opencode SSHFS workspace mount and Neovim refresh block.

A fresh workstation mounts the server's /opt/opencode anchor at /mnt/opencode
with a systemd user mount unit, then appends the Neovim autoread/checktime block
to init.lua when it is not already present.
"""

from __future__ import annotations

import argparse
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_REMOTE_HOST = "ronzz-linux-server-2"
DEFAULT_REMOTE_PATH = "/opt/opencode"
DEFAULT_MOUNTPOINT = "/mnt/opencode"
DEFAULT_IDENTITY_CANDIDATES = (
    "~/Syncthing/oci/ssh-key-2025-11-27.key",
)
DEFAULT_FUSE_CONF = "/etc/fuse.conf"


class MountSetupError(Exception):
    """Fatal setup error with an actionable message for the user."""


def systemd_escape_path(path: str) -> str:
    """Return the systemd unit name stem for an absolute path (no suffix)."""
    normalized = os.path.abspath(path).strip("/")
    if not normalized:
        return "-"
    out = []
    for ch in normalized:
        if ch == "/":
            out.append("-")
        elif ch.isalnum() or ch in "._":
            out.append(ch)
        else:
            out.append(f"\\x{ord(ch):02x}")
    return "".join(out)


def unit_filename(mountpoint: str) -> str:
    return f"{systemd_escape_path(mountpoint)}.mount"


def resolve_identity_file(explicit: str | None) -> str | None:
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise MountSetupError(f"identity file not found: {path}")
        return str(path)
    for candidate in DEFAULT_IDENTITY_CANDIDATES:
        path = Path(candidate).expanduser()
        if path.is_file():
            return str(path)
    return None


def build_mount_unit(
    remote_host: str,
    remote_path: str,
    mountpoint: str,
    identity_file: str | None,
    allow_other: bool = True,
) -> str:
    remote = f"{remote_host}:{remote_path}"
    identity = f"IdentityFile={identity_file}," if identity_file else ""
    allow_other_opt = "allow_other," if allow_other else ""
    options = (
        "idmap=user,"
        f"{identity}"
        "reconnect,ServerAliveInterval=15,ServerAliveCountMax=3,"
        "cache=yes,kernel_cache,dir_cache=yes,default_permissions,"
        f"{allow_other_opt}fsname=opencode"
    )
    return (
        "[Unit]\n"
        f"Description=SSHFS mount of server {remote_path} (opencode work root)\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n"
        "\n"
        "[Mount]\n"
        f"What={remote}\n"
        f"Where={os.path.abspath(mountpoint)}\n"
        "Type=fuse.sshfs\n"
        f"Options={options}\n"
        "TimeoutSec=30\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def nvim_block(mountpoint: str) -> str:
    prefix = mountpoint.rstrip("/") + "/"
    return f"""-- Refresh buffers when the remote opencode agent edits files over SSHFS.
-- inotify does not cross FUSE, so rely on FocusGained + a periodic :checktime,
-- limited to buffers under the SSHFS mount.
vim.o.autoread = true
local sshfs_mount_prefix = '{prefix}'
vim.api.nvim_create_autocmd('FocusGained', {{
  desc = 'Reload SSHFS-mounted buffers changed by the remote agent',
  callback = function()
    if vim.fn.mode() == 'c' then
      return
    end
    local name = vim.api.nvim_buf_get_name(0)
    if vim.startswith(name, sshfs_mount_prefix) then
      vim.cmd('silent! checktime')
    end
  end,
}})
local sshfs_check_timer = vim.uv.new_timer()
sshfs_check_timer:start(0, 3000, vim.schedule_wrap(function()
  if vim.fn.mode() == 'c' then
    return
  end
  local has_sshfs_buffer = false
  for _, bufnr in ipairs(vim.api.nvim_list_bufs()) do
    if vim.api.nvim_buf_is_loaded(bufnr)
        and vim.startswith(vim.api.nvim_buf_get_name(bufnr), sshfs_mount_prefix) then
      has_sshfs_buffer = true
      break
    end
  end
  if has_sshfs_buffer then
    vim.cmd('silent! checktime')
  end
end)))
"""


def write_if_changed(path: Path, content: str, dry_run: bool = False) -> bool:
    if path.exists():
        current = path.read_text(encoding="utf-8")
        if current == content:
            return False
    if dry_run:
        print(f"[dry-run] write {path}")
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return True


def ensure_nvim_block(init_path: Path, mountpoint: str, dry_run: bool = False) -> bool:
    block = nvim_block(mountpoint)
    if init_path.exists():
        current = init_path.read_text(encoding="utf-8")
        if "sshfs_mount_prefix" in current and "sshfs_check_timer" in current:
            return False
        separator = "\n" if current.endswith("\n") else "\n\n"
        new_content = current + separator + block
    else:
        new_content = block
    return write_if_changed(init_path, new_content, dry_run=dry_run)


def sshfs_install_commands() -> list[list[str]] | None:
    """Return package-manager commands that install sshfs, or None if unknown."""
    prefix = [] if os.geteuid() == 0 else ["sudo"]
    if shutil.which("apt-get"):
        return [prefix + ["apt-get", "install", "-y", "sshfs"]]
    if shutil.which("dnf"):
        return [prefix + ["dnf", "install", "-y", "fuse-sshfs"]]
    if shutil.which("zypper"):
        return [prefix + ["zypper", "--non-interactive", "install", "sshfs"]]
    if shutil.which("pacman"):
        return [prefix + ["pacman", "-S", "--needed", "--noconfirm", "sshfs"]]
    return None


def display_command(commands: list[list[str]]) -> str:
    return " && ".join(" ".join(command) for command in commands)


def prompt_yes_no(question: str) -> bool:
    if not sys.stdin.isatty():
        return False
    try:
        answer = input(f"{question} [y/N] ")
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes")


def ensure_sshfs(install_deps: bool, dry_run: bool = False) -> None:
    if dry_run or shutil.which("sshfs"):
        return
    commands = sshfs_install_commands()
    if commands is None:
        raise MountSetupError(
            "sshfs is not installed and no supported package manager was found; "
            "install sshfs manually and rerun"
        )
    hint = display_command(commands)
    if install_deps:
        accepted = True
    else:
        if not sys.stdin.isatty():
            raise MountSetupError(
                f"sshfs is not installed; install it first (e.g. {hint}) or rerun with --install-deps"
            )
        accepted = prompt_yes_no(
            f"sshfs is not installed. Install it now with `{hint}`?"
        )
    if not accepted:
        raise MountSetupError(
            f"sshfs is required to mount /mnt/opencode; install it first (e.g. {hint}) and rerun"
        )
    for command in commands:
        run_command(command, dry_run=dry_run)
    if not shutil.which("sshfs"):
        raise MountSetupError(
            "installed sshfs but it is still not found in PATH; check the package manager output and rerun"
        )


def run_command(args: list[str], dry_run: bool = False) -> subprocess.CompletedProcess[str]:
    if dry_run:
        print("[dry-run] " + " ".join(args))
        return subprocess.CompletedProcess(args, 0, "", "")
    try:
        result = subprocess.run(args, text=True, capture_output=True)
    except OSError as exc:
        raise MountSetupError(f"cannot run {args[0]}: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise MountSetupError(
            f"command failed ({result.returncode}): {' '.join(args)}"
            + (f"\n{detail}" if detail else "")
        )
    return result


def ensure_mountpoint(mountpoint: str, dry_run: bool = False) -> None:
    path = Path(os.path.abspath(mountpoint))
    if path.is_dir():
        if not os.access(path, os.W_OK | os.X_OK):
            raise MountSetupError(
                f"mountpoint is not writable by {os.environ.get('USER', 'current user')}: {path}"
            )
        return
    if dry_run:
        print(f"[dry-run] mkdir -p {path}")
        return
    try:
        path.mkdir(parents=True, exist_ok=True)
    except PermissionError:
        if not shutil.which("sudo"):
            raise MountSetupError(
                f"cannot create {path} (permission denied) and sudo is not available; "
                f"create it first with sudo mkdir -p {path} && sudo chown \"$USER\":\"$(id -gn)\" {path}"
            ) from None
        run_command(["sudo", "mkdir", "-p", str(path)])
        run_command(["sudo", "chown", f"{os.getuid()}:{os.getgid()}", str(path)])
    if not os.access(path, os.W_OK | os.X_OK):
        raise MountSetupError(f"mountpoint is not writable by the current user: {path}")


def fuse_allow_other_enabled(path: str = DEFAULT_FUSE_CONF) -> bool:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return False
    return any(
        line.strip() == "user_allow_other"
        for line in text.splitlines()
        if not line.lstrip().startswith("#")
    )


def ensure_fuse_allow_other(path: str = DEFAULT_FUSE_CONF, dry_run: bool = False) -> bool:
    """Enable user_allow_other in fuse.conf when needed; returns True if changed."""
    if fuse_allow_other_enabled(path):
        return False
    quoted = shlex.quote(path)
    shell = f"grep -qx 'user_allow_other' {quoted} 2>/dev/null || echo user_allow_other >> {quoted}"
    command = ["sh", "-c", shell] if os.geteuid() == 0 else ["sudo", "sh", "-c", shell]
    run_command(command, dry_run=dry_run)
    return True


def active_mount_options(mountpoint: str) -> str | None:
    """Return the live mount options from findmnt, or None if not mounted."""
    result = subprocess.run(
        ["findmnt", "-n", "-o", "OPTIONS", "--mountpoint", mountpoint],
        text=True, capture_output=True,
    )
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return result.stdout.strip()


def mount_option_enabled(options: str, option: str) -> bool:
    return option in {part.strip() for part in options.split(",") if part.strip()}


def cwd_inside_mount(mountpoint: str) -> bool:
    """Return True when the current working directory is inside mountpoint."""
    mount = Path(os.path.realpath(mountpoint))
    cwd = Path(os.path.realpath(os.getcwd()))
    return cwd == mount or mount in cwd.parents


def restart_unit(unit: str, mountpoint: str, dry_run: bool = False) -> None:
    """Restart a mount unit with actionable diagnostics on failure."""
    if not dry_run and cwd_inside_mount(mountpoint):
        raise MountSetupError(
            f"cannot restart {unit}: current directory {os.getcwd()} is inside {mountpoint}; "
            f"leave the mount first (e.g. cd ~), close any shells/editors with files under "
            f"{mountpoint}, and rerun"
        )
    try:
        run_command(["systemctl", "--user", "restart", unit], dry_run=dry_run)
    except MountSetupError as exc:
        raise MountSetupError(
            f"{exc}\n"
            f"the mount could not be restarted (likely still in use); leave {mountpoint} "
            f"(cd outside it and close shells/editors using files under it), then rerun. "
            f"inspect: systemctl --user status {unit} --no-pager; "
            f"journalctl --user -u {unit} -n 30 --no-pager"
        ) from exc


def ensure_active_mount_options(unit: str, mountpoint: str, allow_other: bool,
                                dry_run: bool = False) -> bool:
    """Make the live mount options match the allow_other setting.

    Returns True when the mount had to be restarted. Raises MountSetupError if
    the option still differs after a restart.
    """
    options = active_mount_options(mountpoint)
    if options is None:
        raise MountSetupError(f"cannot inspect active mount options for {mountpoint}")
    current = mount_option_enabled(options, "allow_other")
    if current == allow_other:
        return False
    restart_unit(unit, mountpoint, dry_run=dry_run)
    if dry_run:
        return True
    options = active_mount_options(mountpoint)
    if options is None or mount_option_enabled(options, "allow_other") != allow_other:
        expected = "allow_other" if allow_other else "no allow_other"
        observed = options if options is not None else "<not mounted>"
        raise MountSetupError(
            f"active mount options for {mountpoint} do not match expected ({expected}); "
            f"observed: {observed}; inspect: systemctl --user status {unit} --no-pager and "
            f"journalctl --user -u {unit} -n 30 --no-pager"
        )
    return True


def enable_unit(unit: str, mountpoint: str, dry_run: bool = False,
                restart: bool = False) -> None:
    run_command(["systemctl", "--user", "daemon-reload"], dry_run=dry_run)
    run_command(["systemctl", "--user", "enable", "--now", unit], dry_run=dry_run)
    if restart:
        restart_unit(unit, mountpoint, dry_run=dry_run)
    if dry_run:
        return
    result = subprocess.run(
        ["systemctl", "--user", "is-active", "--quiet", unit],
        text=True,
        capture_output=True,
    )
    if result.returncode != 0:
        raise MountSetupError(
            f"{unit} did not become active; inspect: systemctl --user status {unit} "
            f"and journalctl --user -u {unit}"
        )
    mounted = subprocess.run(
        ["findmnt", "-n", "--mountpoint", mountpoint],
        text=True,
        capture_output=True,
    )
    if mounted.returncode != 0:
        raise MountSetupError(
            f"{unit} is active but {mountpoint} is not mounted; "
            f"check systemctl --user status {unit}"
        )


def default_nvim_init() -> Path:
    config_home = os.environ.get("XDG_CONFIG_HOME") or "~/.config"
    return Path(config_home).expanduser() / "nvim" / "init.lua"


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Set up the SSHFS /mnt/opencode mount and Neovim autoread block on a new machine.",
        epilog=(
            "Requires sshfs; if it is missing the script offers to install it (or pass "
            "--install-deps to install without prompting). The SSH host alias must resolve "
            "(default: ronzz-linux-server-2) and the host tree must exist at the remote path "
            "(default: /opt/opencode)."
        ),
    )
    parser.add_argument("--remote-host", default=DEFAULT_REMOTE_HOST)
    parser.add_argument("--remote-path", default=DEFAULT_REMOTE_PATH)
    parser.add_argument("--mountpoint", default=DEFAULT_MOUNTPOINT)
    parser.add_argument(
        "--identity-file",
        default=None,
        help=(
            "SSH private key path; default: use ~/Syncthing/oci/ssh-key-2025-11-27.key if "
            "present, otherwise rely on ~/.ssh/config"
        ),
    )
    parser.add_argument(
        "--nvim-init",
        default=None,
        help="Neovim init.lua path (default: $XDG_CONFIG_HOME/nvim/init.lua or ~/.config/nvim/init.lua)",
    )
    parser.add_argument("--skip-nvim", action="store_true", help="do not touch init.lua")
    parser.add_argument(
        "--no-allow-other",
        dest="allow_other",
        action="store_false",
        help=(
            "do not add allow_other to the sshfs options (default: add it so root and "
            "all local users can traverse the mount; requires user_allow_other in "
            "/etc/fuse.conf)"
        ),
    )
    parser.set_defaults(allow_other=True)
    parser.add_argument("--no-enable", action="store_true", help="write files but do not run systemctl")
    parser.add_argument(
        "--install-deps",
        action="store_true",
        help="install missing system packages (sshfs) without prompting",
    )
    parser.add_argument("--dry-run", action="store_true", help="print planned actions without writing or enabling")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        mountpoint = os.path.abspath(os.path.expanduser(args.mountpoint))
        remote_path = args.remote_path
        if not remote_path.startswith("/"):
            raise MountSetupError("--remote-path must be an absolute path")
        if not args.dry_run and not args.no_enable:
            if not shutil.which("systemctl"):
                raise MountSetupError("systemctl is not available")
            if not shutil.which("findmnt"):
                raise MountSetupError("findmnt is not available")
        if not args.dry_run and not args.no_enable:
            ensure_sshfs(install_deps=args.install_deps, dry_run=args.dry_run)
        identity_file = resolve_identity_file(args.identity_file)
        unit = unit_filename(mountpoint)
        unit_path = Path(os.environ.get("XDG_CONFIG_HOME") or "~/.config").expanduser() / "systemd" / "user" / unit
        unit_content = build_mount_unit(
            args.remote_host, remote_path, mountpoint, identity_file,
            allow_other=args.allow_other,
        )
        fuse_changed = False
        if args.allow_other:
            fuse_changed = ensure_fuse_allow_other(dry_run=args.dry_run)

        ensure_mountpoint(mountpoint, dry_run=args.dry_run)
        wrote_unit = write_if_changed(unit_path, unit_content, dry_run=args.dry_run)
        nvim_changed = False
        if not args.skip_nvim:
            init_path = Path(args.nvim_init).expanduser() if args.nvim_init else default_nvim_init()
            nvim_changed = ensure_nvim_block(init_path, mountpoint, dry_run=args.dry_run)
        restarted_for_options = False
        if not args.no_enable:
            enable_unit(unit, mountpoint, dry_run=args.dry_run, restart=wrote_unit)
            if not args.dry_run:
                restarted_for_options = ensure_active_mount_options(
                    unit, mountpoint, args.allow_other, dry_run=args.dry_run
                )

        print(f"unit: {unit_path} ({'updated' if wrote_unit else 'already current'})")
        if restarted_for_options:
            print("mount: restarted to apply active options")
        if args.allow_other:
            print(f"fuse: {DEFAULT_FUSE_CONF} ({'user_allow_other added' if fuse_changed else 'user_allow_other already present'})")
        if not args.skip_nvim:
            init_path = Path(args.nvim_init).expanduser() if args.nvim_init else default_nvim_init()
            print(f"nvim: {init_path} ({'block added' if nvim_changed else 'block already present'})")
        if not args.no_enable and not args.dry_run:
            live_options = active_mount_options(mountpoint) or ""
            print(f"mounted: {mountpoint} -> {args.remote_host}:{remote_path}")
            print(f"active: allow_other={'yes' if mount_option_enabled(live_options, 'allow_other') else 'no'}")
            print(f"check: {mountpoint}/home/rongzhou and {mountpoint}/tmp")
        return 0
    except MountSetupError as exc:
        print(f"opencode-mount-setup: error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
