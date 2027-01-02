# ronzz-it-tools

Small, single-purpose IT tools for ronzz.ORG. Each tool is self-contained and
documented by its own runbook page on the internal wiki.

| Tool | What it does | Runbook |
|---|---|---|
| `wview` | Renders local `.wiki` files in the browser exactly as the wiki renders them | `RonzzIT:Runbook/RonzzITTools` |
| `git-remote-normalize` | Normalizes git remotes after the GitHub move: `origin` = GitHub source of truth, `forgejo` = read-only pull mirror, branch upstreams on `origin/<branch>` | `RonzzIT:Runbook/GitRemoteNormalize` |
| `opencode-session-migrate` | Moves opencode sessions from the local DB into the server-side opencode container (export → import → verify) | `RonzzIT:Runbook/OpenCodeSessionMigrate` |
| `opencode-mount-setup` | Sets up the `/mnt/opencode` SSHFS mount and Neovim buffer-refresh block on a new machine | `RonzzIT:Runbook/OpenCodeMount` |
| `opencode-client-install` | Installs/updates the opencode workstation client (`~/.opencode/bin/opencode`) from the public `client-binary` release asset of the fork image repo | `RonzzIT:Runbook/OpenCodeClient` |
| `opencode-auto-ops` | Server-side remote admin of workstations through a reverse SSH tunnel and forced-command gateway (`tools/admin-tools/opencode-auto-ops/`) | `RonzzIT:Runbook/OpenCodeAutoOps` |

## opencode-auto-ops

Administrative tooling under `tools/admin-tools/opencode-auto-ops/` for
configuring ronzz.ORG workstations from the server. The server wrapper
`/usr/local/bin/opencode-auto-ops <host> <command>` reaches each workstation
through its loopback reverse SSH tunnel; the workstation side is a single bash
installer plus a forced-command gateway and root helper. The installer
auto-registers the host and its public keys on the server over the existing
workstation SSH access (manual fallback with `--skip-server-register`). See
`tools/admin-tools/opencode-auto-ops/README.md` for the allowed commands
(apt pass-through, `status`, `logs`, `dotfiles check|apply`, `freecad`,
`freecad-ai`, `update-all`), the shared Forgejo release-asset manifest
(`artifacts` branch; latest + previous retention; `artifact-publish.py` on the
server), and setup/registration steps.

## wikitext-view / wview

`wikitext-view` is a loopback HTTP server that renders local `.wiki` files
through the live wiki's own parser, so the browser shows the page with
templates, parser functions and maths expanded — not raw markup.

```bash
wview                    # index of the current directory tree
wview path/to/file.wiki  # render that file (relative to $PWD)
wview Runbook/Nvim       # relative to the root (default: $PWD)
wview Nvim               # same, when the name is unique
wview --no-open Main     # print the URL only
wview --stop             # stop the server this tool started
```

- **Any local `.wiki` file.** A page is resolved against the current
  directory (or `--root`/`$WIKITEXT_ROOT`); a target outside the root uses its
  own directory as the tree. The root travels in the request URL, so a single
  daemon serves any number of directories without a restart.
- **Read-only and anonymous.** Pages are parsed with `action=parse` under a
  `Sandbox:<path>` title, so nothing is written, no live page identity is
  borrowed, and no credentials are used or needed.
- **Cached.** Renders are keyed by tree + content digest; re-opening a page
  makes zero API calls. With `--offline` the server serves cache only.
- **Live reload.** The page polls `/__version` once a second and reloads in
  place when the file changes, keeping scroll position.
- **Styles.** The wiki's own stylesheets are fetched once and served from
  `/__css/<name>`, so rendering works same-origin and offline afterwards.
- **Math.** TeX math is typeset client-side by MathJax (as on the wiki):
  `$…$`/`$$…$$` and the `<math>` tag. The pinned MathJax 4 tree is served
  locally from `/__static/mathjax/` — never a CDN. Install it once per
  environment with `tools/install-mathjax.sh` (see below).
- **Local chrome.** The top bar shows the rendered file's path, and the wiki's
  automatic language bar (`/fr`, `/eo`) is dropped — those copies do not exist
  for a local file.

### Requirements

Python 3.9+ (standard library only), `curl`, `xdg-open`. No third-party
Python packages, no credentials, no network write access.

### Install

```bash
git clone ssh://forgejo@forgejo.ronzz.org/ronzz-org/ronzz-it-tools.git
ln -s "$PWD/ronzz-it-tools/bin/wview" ~/.local/bin/wview
tools/install-mathjax.sh        # MathJax 4.1.3 + NewCM font, ~22 MB, gitignored
```

The tree defaults to the current working directory; override with `--root DIR`
or `$WIKITEXT_ROOT` (for example, to browse the runbook mirror:
`wview --root ~/shared-ronzz-nextcloud/docs/IT/ronzz-it-runbooks/wikitext`).

`tools/install-mathjax.sh` installs the pinned MathJax 4.1.3 + NewCM font into
`tools/wv/vendor/mathjax/` (gitignored; checksums pinned to the npm tarballs).
Without it the server logs a warning and math stays raw; override the location
with `--mathjax-dir DIR` or `$WVIEW_MATHJAX`.


### Tests

```bash
python3 -m unittest discover -s tests -p 'test_units.py' -v   # offline
WIKI_LIVE=1 python3 -m unittest tests.test_live_smoke -v      # hits the wiki
```

## opencode-session-migrate

Moves an opencode v2 session from the desktop's database into the server-side
opencode container, keeping the session ID and location. It exports locally
(`opencode --standalone session export`), uploads the JSON to the container,
imports it (`session import --directory`), then re-exports from the server and
verifies message IDs, title and directory.

```bash
opencode-session-migrate SESSION_ID                  # migrate one session
opencode-session-migrate --dry-run SESSION_ID        # validate the local export only
opencode-session-migrate --replace SESSION_ID        # delete an existing server copy first
opencode-session-migrate --directory /home/rongzhou/kodo/repo SESSION_ID
```

- Defaults match the ronzz.ORG deployment: ssh `ronzz-linux-server-2`,
  container `opencode`, server URL `http://127.0.0.1:4096`, remote temp dir
  `/home/rongzhou/tmp`, local binary `~/.opencode/bin/opencode`.
- No credentials are read or printed: remote commands run via `ssh` +
  `docker exec`, where `OPENCODE_PASSWORD` is already in the container env.
  The local temp JSON is 0600 and the remote temp file is removed in a
  `finally` block.
- Fails with an actionable error if the session already exists on the server
  (use `--replace`), if the server import fails, or if verification differs.

Runbook: `RonzzIT:Runbook/OpenCodeSessionMigrate`.

### Install

```bash
ln -s "$PWD/ronzz-it-tools/bin/opencode-session-migrate" ~/.local/bin/opencode-session-migrate
```

## opencode-mount-setup

Creates the systemd user mount unit that mounts the server's `/opt/opencode`
layout anchor at `/mnt/opencode` over SSHFS, and appends the Neovim
`autoread`/`checktime` block to `init.lua` when it is missing.

```bash
opencode-mount-setup                      # set up for ronzz-linux-server-2:/opt/opencode -> /mnt/opencode
opencode-mount-setup --dry-run            # print planned actions without writing/enabling
opencode-mount-setup --remote-host HOST --mountpoint /mnt/opencode
opencode-mount-setup --identity-file ~/.ssh/opencode_ed25519
opencode-mount-setup --nvim-init ~/.config/nvim/init.lua
opencode-mount-setup --install-deps        # install sshfs without prompting when missing
opencode-mount-setup --no-allow-other      # keep the mount private to the mounting user
```

Requires `sshfs` (Debian/Ubuntu: `sudo apt install sshfs`). If `sshfs` is
missing the script offers to install it interactively (apt-get/dnf/zypper/pacman
supported); pass `--install-deps` to install without prompting, or decline and
install it manually. Also requires a working SSH host alias (default
`ronzz-linux-server-2`) and a writable mountpoint; if `/mnt/opencode` does not
exist the script creates it with `sudo`. By default the mount options include
`allow_other` so **root and all local users** can traverse the mount (needed
for `sudo bash …` over `/mnt/opencode`); the script ensures
`user_allow_other` is set in `/etc/fuse.conf` with `sudo`. `--no-allow-other`
opts out. Re-running is idempotent: the unit is rewritten only when its content
differs, the Neovim block is inserted once, and the **live** mount options
(`findmnt -o OPTIONS`) are checked against the expected `allow_other` setting —
a stale mount is restarted even when the unit file is already current. The
final output reports `active: allow_other=yes|no`. A restart is refused with a
clear message if the script's current directory is inside the mountpoint
(leave the mount first, e.g. `cd ~`), and a failed systemd restart includes the
<code>systemctl --user status</code> / <code>journalctl --user -u</code> commands
to diagnose processes still using the mount.

## Layout

```
bin/wview                                # the one-command wrapper
bin/opencode-session-migrate             # session migration wrapper
bin/opencode-mount-setup                 # SSHFS mount + Neovim block setup wrapper
tools/wikitext_view.py                   # CLI entry point
tools/opencode/opencode_session_migrate.py  # export/import/verify opencode sessions
tools/opencode/opencode_mount_setup.py   # systemd unit + Neovim init.lua block setup
tools/admin-tools/opencode-auto-ops/     # workstation remote admin (server + bash workstation installer)
tools/install-mathjax.sh                 # pinned MathJax install (gitignored vendor tree)
tools/wv/                                # client, cache, viewer, HTTP server
tools/wv/static/                         # committed MathJax loader (config for the page)
tools/wv/vendor/mathjax/                 # installed MathJax 4 tree (gitignored)
tests/                                   # offline unit tests + gated live smoke test
```

## License

MIT.
