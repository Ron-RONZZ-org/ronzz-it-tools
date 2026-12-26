# opencode-auto-ops

Remote administration of ronzz.ORG workstations from the server-side opencode
agent, using a reverse SSH tunnel and a forced-command gateway. No inbound port
is opened on the workstation; the workstation dials a persistent tunnel to
`ronzz-linux-server-2`.

## Layout

```
ops_key.pub                         public key of the server->workstation ops key (private key on server)
server/
  install-server.sh                 server setup (tunnel account, sshd Match, registry, ops key, wrapper, health timer)
  register-workstation.sh           add a workstation's tunnel pubkey + ops-sshd host key
  unregister-workstation.sh         remove a workstation's registry, tunnel key and host-key pin
  health-check.sh                   tunnel health check (installed as /usr/local/libexec/opencode-auto-ops/health-check)
  artifact-publish.py               download/verify once on server, publish Forgejo release asset + manifest
  opencode-auto-ops                 server CLI wrapper (installed to /usr/local/bin/opencode-auto-ops)
  ssh_host_ed25519_key.pub          server host public key pinned by workstation tunnels
workstation/
  install-workstation.sh            single bash installer for a workstation (run as root)
  hooks/
    networkmanager-dispatcher       installed as /etc/NetworkManager/dispatcher.d/90-opencode-auto-ops-tunnel
    systemd-sleep                   installed as /usr/lib/systemd/system-sleep/opencode-auto-ops-tunnel
  libexec/
    opencode-auto-ops-gateway       forced command; parses SSH_ORIGINAL_COMMAND
    opencode-auto-ops-helper        root-only fixed procedures
    opencode-auto-ops-manifest      approved artifact manifest reader
    opencode-auto-ops-update-all    all-in-one update runner (apt + dotfiles + FreeCAD + freecad-ai)
```

All scripts are bash; no third-party dependencies. Nothing here stores or
prints secret values (the server ops private key lives at
`/home/ubuntu/.ssh/opencode_auto_ops_ed25519`, mode 0600, and the workstation
tunnel private key lives in `/home/opencode-auto-ops/.ssh/tunnel_ed25519`, mode
0600).

## Architecture

- **Workstation -> server:** `opencode-auto-ops-tunnel.service` runs
  `ssh -NT -R 127.0.0.1:<port>:127.0.0.1:2222 opencode-auto-ops-tunnel@ronzz-linux-server-2`.
  The server account is restricted with an sshd `Match` block and an
  `authorized_keys` entry: `restrict,port-forwarding,permitlisten="127.0.0.1:<port>",command="/bin/false"`.
  Keepalives on both ends (`ServerAliveInterval 10` / `ClientAliveInterval 10`,
  count 3) detect a dead path in ~30 s and release the server loopback port.
  The unit never gives up: `StartLimitIntervalSec=0` (no start-rate lockout)
  and a bounded exponential restart delay (`RestartSec=3`, `RestartSteps=5`,
  `RestartMaxDelaySec=10` → 3 s → ~4.5 s → ~6.7 s → 10 s cap). Three helpers
  make it recover on its own when the host is turned back on or its link
  returns: a NetworkManager dispatcher hook (restart on `up`/DHCP/vpn-up), a
  `systemd-sleep` post-resume hook, and a 2-minute `opencode-auto-ops-tunnel-kick.timer`
  safety net (`systemctl start opencode-auto-ops-tunnel`). The server installs
  a 5-minute `opencode-auto-ops-health.timer` that runs `health-check.sh`:
  it reads `hosts.conf`, checks the loopback ports in `/proc/net/tcp`, writes
  `status`/`up_since`/`down_since`/`last_ok` to `/run/opencode-auto-ops-health/<host>`
  and logs up/down transitions (`logger -t opencode-auto-ops-health`), exiting
  non-zero when any host is down.
  Each workstation has its own tunnel keypair; the installer regenerates one
  whose comment is not `opencode-auto-ops tunnel <host>` and
  `register-workstation.sh` refuses a key blob already registered to another
  host, an ops-sshd host key already pinned for another port (a copied
  `/etc/ssh/ssh_host_opencode_auto_ops_ed25519`), or a port already assigned
  to another host. `unregister-workstation.sh --host NAME` removes a stale or
  renamed host (hosts.conf line, authorized_keys line, known_hosts pin).
- **Server -> workstation:** `/usr/local/bin/opencode-auto-ops <host> <command> [args...]`
  looks up the host's loopback port in `/etc/opencode-auto-ops/hosts.conf`,
  connects as `opencode-auto-ops@127.0.0.1` through the tunnel, and pins the
  workstation ops-sshd host key in `/etc/opencode-auto-ops/known_hosts`.
- **Workstation entry:** a dedicated loopback-only sshd
  (`/etc/ssh/sshd_config_opencode_auto_ops`, `127.0.0.1:2222`) accepts only
  `opencode-auto-ops`. Its `authorized_keys` forces
  `/usr/local/libexec/opencode-auto-ops/gateway`. The gateway parses
  `SSH_ORIGINAL_COMMAND` and dispatches only the allowlisted commands below.
- **Privileges:** `opencode-auto-ops` is isolated from `rongzhou` and has no
  general sudo. sudoers allows exactly the three apt commands and the
  root-owned helper `/usr/local/libexec/opencode-auto-ops/helper`. The helper
  re-validates every argument and never runs a shell on remote input. Files in
  `/home/rongzhou` are written by the root helper with `rongzhou:rongzhou`
  ownership preserved — no process runs as `rongzhou`.
- **One ops key for all hosts:** the private key is on the server
  (`ubuntu`); every workstation's `opencode-auto-ops` authorized_keys holds the
  matching public key (`ops_key.pub`) with the forced command. Each workstation
  has its own tunnel keypair and its own tunnel loopback port.

## Allowed commands

```
apt list --upgradable
apt-get update
apt-get install --only-upgrade -y <package>...
status
logs <unit> [lines]
dotfiles check
dotfiles apply
freecad status
freecad update <version> <sha256>
freecad-ai status
freecad-ai update <ref>
update-all
```

- `apt-get` commands are executed directly (no `pkg` wrapper). The gateway
  validates package-name tokens and constructs the exact argv; raw output is
  returned. sudoers allows only `/usr/bin/apt-get update` and
  `/usr/bin/apt-get install --only-upgrade -y *` no other apt operations.
- `logs` is limited to an allowlist of systemd units (`opencode-auto-ops-tunnel`,
  `opencode-auto-ops-sshd`, `apt-daily`, `apt-daily-upgrade`, `dpkg`,
  `unattended-upgrades`, `systemd-journald`), max 500 lines.
- `dotfiles check|apply` fetches `ronzz-dotfiles` (`main`) into a root-managed
  clone under `/var/lib/opencode-auto-ops/repos/ronzz-dotfiles`, cleans
  untracked files (`git clean -fdx`; stale lefthook shims cannot linger in
  `git-hooks/`), opens the root-owned checkout to the target user (`0755` on
  the clone and `git-hooks/` dirs, `0755` on every hook entry point — including
  `prepare-commit-msg` — and `0644` on `lib.sh`; the helper runs under
  `umask 077`), manages
  `~rongzhou/.git-hooks` -> `git-hooks/` and
  `core.hooksPath`, and applies file entries from an optional `deploy.tsv`
  manifest in that repo (`<repo-relative-source><TAB><path-relative-to-/home/rongzhou>`;
  absolute paths, `..`, `.ssh/`, `.gnupg/` are refused). Every changed file is
  backed up under `/var/lib/opencode-auto-ops/backups/dotfiles-<timestamp>/`.
- `freecad update <version> <sha256>`: refuses if FreeCAD is running for
  `rongzhou`; looks up `<version>` in the approved Forgejo artifact manifest
  (`<sha256>` must match `arch: x86_64`), downloads the AppImage from the
  Forgejo release asset, verifies SHA256, runs the mandatory offscreen smoke
  test (`FreeCAD.Version()`), installs it to
  `~/Applications/FreeCAD_<version>-Linux-x86_64.AppImage` (or the legacy
  `-py311` name), and points the `~/Applications/FreeCAD.AppImage` symlink at
  it. After a successful update (or when the target is already installed),
  other `~/Applications/FreeCAD_*.AppImage` files are deleted.
  If the target version is already installed with the same sha256 it skips the
  download and smoke test (reports already installed).
- `freecad-ai update <ref>`: separate verb. Resolves `<ref>` (branch/tag/commit
  or commit prefix) in the approved manifest, downloads the release tarball
  from Forgejo, verifies SHA256, checks the archive's `.git` HEAD equals the
  manifest commit, then atomically replaces `~rongzhou/.local/share/freecad-ai`
  (backup under `/var/lib/opencode-auto-ops/backups/freecad-ai-<timestamp>/`)
  and refreshes the FreeCAD `Mod/freecad-ai` symlink. Unit tests run once on
  the server at publish time; workstations do not download from GitHub or the
  freecad-ai repo. Skipped if the installed commit and working tree already
  match.
- `update-all`: runs every approved update in one pass with sectioned output
  and a final summary: apt index + upgrade all upgradable installed packages,
  `dotfiles apply`, latest approved FreeCAD artifact, latest approved
  freecad-ai artifact. Run it as
  `opencode-auto-ops <host> update-all` from the server.
- No arbitrary shell, no file transfer, no service restarts, no new package
  installation, no removals, no autoremove, no reboot.

## Shared artifacts (Forgejo release assets)

Artifacts are downloaded and verified **once on the server** and published as
Forgejo release assets in `ronzz-org/ronzz-it-tools`:

- Manifest index: branch `artifacts`, file `manifest.json`, public raw URL
  `https://forgejo.ronzz.org/ronzz-org/ronzz-it-tools/raw/branch/artifacts/manifest.json`
  (workstations configure it as `ARTIFACT_MANIFEST_URL` in
  `/etc/opencode-auto-ops/workstation.conf`).
- FreeCAD AppImage release tag `freecad-<version>`, assets
  `FreeCAD_<version>-Linux-x86_64-py311.AppImage` + `manifest.json`.
- freecad-ai release tag `freecad-ai-<shortsha>`, assets
  `freecad-ai-<shortsha>.tar.gz` (clone including `.git`) + `manifest.json`.
- Retention: **latest + 1 previous** release per kind; publisher deletes older
  releases and tags. Workstations fail clearly if a version/ref was pruned.
- Server-side verification: FreeCAD AppImage downloaded from the official
  GitHub release URL and SHA256-verified; freecad-ai clone checked out at the
  ref and `tests/unit/test_deepseek_v4.py` run once on the server (publish
  aborts on failure). Workstation still performs the mandatory FreeCAD offscreen
  smoke test; apt continues to fetch from upstream mirrors per workstation (no
  apt caching).

Publish from the server (token read from the tea config, never printed):

```bash
cd /opt/opencode/home/rongzhou/repo/ronzz-it-tools
python3 tools/admin-tools/opencode-auto-ops/server/artifact-publish.py list
python3 tools/admin-tools/opencode-auto-ops/server/artifact-publish.py \
  freecad 1.1.4 f6dc6ba676e5ac96a565ebc8d657232f94c6158e85b4352141bd1a46f6b43434
python3 tools/admin-tools/opencode-auto-ops/server/artifact-publish.py freecad-ai main
```

The repository's Nginx vhost allows release asset uploads up to `1G`
(`client_max_body_size 1G`; was 512M — the FreeCAD AppImage is ~821 MB).

For `freecad`, `artifact-publish.py` resolves the x86_64 AppImage filename and
download URL from the GitHub release's asset list (upstream renamed it from
`FreeCAD_<v>-Linux-x86_64-py311.AppImage` for 1.1.4 to
`FreeCAD_<v>-Linux-x86_64.AppImage` for 26.3). The workstation smoke test
normalizes trailing `.0` components when comparing `FreeCAD.Version()` against
the requested version (26.3.0 reports as 26.3).

## Server setup (already applied on ronzz-linux-server-2)

```bash
sudo tools/admin-tools/opencode-auto-ops/server/install-server.sh \
  --add-host ronzz-linux-libre=22001
```

Idempotent. Installs:

- system user `opencode-auto-ops-tunnel` with its `.ssh/authorized_keys`
- `/etc/ssh/sshd_config.d/60-opencode-auto-ops-tunnel.conf` (Match block;
  `sshd -t` validated before reload)
- `/etc/opencode-auto-ops/hosts.conf` (`<host> <loopback-port>`), `known_hosts`,
  `ops_key.pub`
- `/home/ubuntu/.ssh/opencode_auto_ops_ed25519{,.pub}` (generated once)
- `/usr/local/bin/opencode-auto-ops`

## Workstation setup (run on each workstation as root)

The workstation needs a ronzz-it-tools checkout containing
`ops_key.pub` and `server/ssh_host_ed25519_key.pub`.

```bash
sudo tools/admin-tools/opencode-auto-ops/workstation/install-workstation.sh --dry-run
sudo tools/admin-tools/opencode-auto-ops/workstation/install-workstation.sh
```

The installer is idempotent and creates:

- user `opencode-auto-ops` (home `/home/opencode-auto-ops`, isolated from
  `rongzhou`, password field set to `*`: `useradd`'s locked `!` marker is
  rejected by the loopback sshd because it runs with `UsePAM no` — `*` keeps
  password login impossible while allowing pubkey auth), root-owned
  `/usr/local/libexec/opencode-auto-ops/{gateway,helper}`,
  `/etc/opencode-auto-ops/workstation.conf`
- loopback-only sshd unit `opencode-auto-ops-sshd.service` on
  `127.0.0.1:2222` (own host key
  `/etc/ssh/ssh_host_opencode_auto_ops_ed25519`) plus the forced-command
  authorized_keys entry
- reverse tunnel unit `opencode-auto-ops-tunnel.service` and a per-host tunnel
  key at `/home/opencode-auto-ops/.ssh/tunnel_ed25519`
- pinned server host key in `/etc/opencode-auto-ops/known_hosts`
- `/etc/sudoers.d/opencode-auto-ops` (validated with `visudo -cf`)
- `/run/sshd` before the `sshd -t -f` validation (fresh Ubuntu
  `openssh-server` installs do not create it until the system sshd service runs)

**Automatic server registration.** When the workstation's user has SSH access
to `ronzz-linux-server-2` (the normal setup), the installer automatically:
copies the two public keys to the server, runs
`install-server.sh --add-host <host>=<port>` (idempotent), runs
`register-workstation.sh`, restarts the tunnel, and verifies
`opencode-auto-ops <host> status` from the server. It runs the SSH transport as
`${SUDO_USER:-rongzhou}` (or `--ssh-user`) so the existing workstation SSH
config and key are used. Because the isolated `opencode-auto-ops` account has
no SSH config, the installer resolves the effective server target via
`ssh -G <server-host>` as that user (`HostName`, `Port`, `ProxyJump`) and bakes
`HostName`/`HostKeyAlias`/`-p`/`-J` into the tunnel unit; the alias itself must
still resolve for the ops user or be replaced by a resolvable `--server-host`.
The server `install-server.sh` is called with `--no-next-steps` so the manual
next-steps footer is not printed during auto-registration. Options: `--host NAME`,
`--ssh-user USER`, `--server-repo /path/on/server/ronzz-it-tools` (default
`/opt/opencode/home/rongzhou/repo/ronzz-it-tools`), `--skip-server-register`.

If SSH access is unavailable or registration is skipped, it prints the two
public keys and the manual server command; the manual fallback is:

```bash
sudo tools/admin-tools/opencode-auto-ops/server/register-workstation.sh \
  --host ronzz-linux-libre --port 22001 \
  --tunnel-pubkey <path-to-tunnel_ed25519.pub> \
  --ops-host-key <path-to-ssh_host_opencode_auto_ops_ed25519.pub>
```

Then verify from the server:

```bash
opencode-auto-ops --list-hosts
opencode-auto-ops ronzz-linux-libre status
```

## Adding another workstation

1. Pick the next loopback port (e.g. `22002`).
2. Run on the host as root: `install-workstation.sh --tunnel-port 22002`
   (it registers the host and keys on the server automatically over SSH; pass
   `--skip-server-register` for a manual fallback).

## Security notes

- The server tunnel listener and the workstation ops sshd bind loopback only;
  verify with `ss -tlnp`.
- Gateway and helper are root-owned and not writable by `opencode-auto-ops`.
- The root helper writes specific managed paths in `/home/rongzhou` and sets
  ownership to `rongzhou`; it never executes commands as `rongzhou`.
- All invocations are logged to journald (`opencode-auto-ops-gateway`,
  `opencode-auto-ops-helper`, server `opencode-auto-ops`).
- `--only-upgrade` is upgrade-only; apt rollback is not available from the
  tool (keep old `.deb` packages / consider a Timeshift snapshot separately).
