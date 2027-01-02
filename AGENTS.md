# AGENTS.md — ronzz-it-tools

Local tooling for ronzz.ORG IT operations. GitHub
(`Ron-RONZZ-org/ronzz-it-tools`) is the source of truth and runs CI (PRs, the
`unit` check); Forgejo (`forgejo.ronzz.org/ronzz-org/ronzz-it-tools`) keeps a
read-only pull mirror — never push to Forgejo.

## Scope

One tool per directory, each with its own runbook page on the internal wiki
(`RonzzIT:Runbook/...`). Tools here must:

- use the Python standard library where practical, or a single well-maintained
  dependency;
- never store or print credentials — the wiki is read anonymously;
- bind to `127.0.0.1` only;
- report failures with a specific exception type and a message the user can act
  on; no silent fallbacks.

## wikitext-view

```
bin/wview
tools/wikitext_view.py      # CLI: argument parsing and wiring only
tools/install-mathjax.sh    # pinned MathJax 4 install → tools/wv/vendor/ (gitignored)
tools/wv/client.py          # anonymous action=parse client
tools/wv/store.py           # content-addressed HTML + stylesheet cache
tools/wv/viewer.py          # title mapping, link rewriting, HTML documents
tools/wv/server.py          # loopback HTTP routes (+ /__static/ MathJax)
tools/wv/titles.py          # path <-> title helpers
tools/wv/errors.py          # exception hierarchy
tools/wv/static/            # committed MathJax loader/config JS
tools/wv/vendor/mathjax/    # installed MathJax tree (gitignored; never committed)
tests/test_units.py         # offline, runs in CI
tests/test_live_smoke.py    # WIKI_LIVE=1, hits wikibase.ronzz.org
```

### Invariants

1. **Never parse under a live page title.** `action=parse` receives
   `title=Sandbox:<path>`; a preview must not borrow a live page's identity
   (no sitelinked item, no gated namespace). Do not change this to
   `RonzzIT:<path>`.
2. **No credentials.** If a future page needs a gated transclusion, fail with a
   visible banner rather than adding a bot login.
3. **Bump `DIGEST_SCHEMA` in `tools/wv/titles.py` whenever the rendered
   output changes** (layout, link rewriting), or stale cache entries keep
   serving the old HTML.
4. **Caching is the rate-limit control.** A cached render must make zero API
   calls — `test_second_render_makes_no_api_calls` guards this.
5. **The root is per request, not per process.** `wview` resolves a page against
   `$PWD` (or `--root`/`$WIKITEXT_ROOT`) and puts the tree in the URL
   (`?root=<abs>`); the single daemon therefore serves any directory, and cache
   keys include the root (`test_same_rel_in_two_trees_does_not_collide_in_cache`).
   Do not reintroduce a hardcoded default tree or a start-time-only root.
6. **Link rewriting keeps the reader inside the tree** for known pages and
   sends everything else to the wiki in a new tab. Local links carry `?root=`.
7. **MathJax is local-only.** The page loads `/__static/mathjax-loader.js`
   (config mirroring the instance's SimpleMathJax: `$…$`/`$$…$$`, mhchem,
   AMS tags, NewCM font) and the pinned MathJax 4 tree under
   `tools/wv/vendor/mathjax/`, served from `/__static/mathjax/`. Never fetch
   MathJax from a CDN at runtime; re-install with `tools/install-mathjax.sh`.
   `MathJaxTests` guards the loader inclusion and the static route.
8. Every file stays under 500 lines; split by module when it grows.

## opencode-mount-setup

```
bin/opencode-mount-setup
tools/opencode/opencode_mount_setup.py   # systemd user mount unit + Neovim init.lua block
tests/test_opencode_mount_setup.py
```

Sets up the fresh-machine `/mnt/opencode` SSHFS mount of the server
`/opt/opencode` anchor (`mnt-opencode.mount`) and appends the Neovim
`autoread`/`checktime` block when missing. Offers to install `sshfs` when it is
missing (`--install-deps` installs without prompting). The mount defaults to
`allow_other` and ensures `user_allow_other` in `/etc/fuse.conf` (via sudo) so
root and local users can traverse it; `--no-allow-other` disables this. After
enabling the unit it checks the live mount options via `findmnt` and restarts
the unit if `allow_other` differs from the requested setting (even when the
unit file was already current), failing loudly if the restart does not take
effect. Restart is refused while the script's cwd is inside the mountpoint, and
a failed `systemctl --user restart` includes the unit status/journal commands
to find processes still using the mount. No credentials are read or stored; the default SSH identity path is
used only when present, otherwise SSH config resolves the host alias.

## git-remote-normalize

```
bin/git-remote-normalize
tools/git_remote_normalize.py   # remote/tracking normalization for a repo tree
tests/test_git_remote_normalize.py  # offline, runs in CI
```

Fixes workstation clones left behind by the 2026-12-30/2027-01-01 move of code
repos to GitHub: `origin` = GitHub (`Ron-RONZZ-org/<repo>`, source of truth),
`forgejo` = read-only pull mirror, a third-party upstream previously named
`origin` renamed `upstream`, duplicate `github` remote removed, and branch
upstreams on `origin/<branch>` where that branch exists (a branch missing on
origin is warned about, never forced). Forgejo-only repos (no GitHub repo) are
skipped. `--dry-run` changes nothing, `--no-fetch` skips the network fetch, and
the tool never pushes (`git push` to the Forgejo mirror fails with
`remote: mirror repository is read-only`).

### Adding a tool

Add `bin/<tool>`, `tools/<tool>_*` (or `tools/admin-tools/<tool>/` for admin
tools), tests, a README row, and a `RonzzIT:Runbook/<Tool>` page. Update
`RonzzIT:Main` and the services table in
`~/shared-ronzz-nextcloud/docs/IT/AGENTS.md`.

## opencode-auto-ops (admin-tools)

```
tools/admin-tools/opencode-auto-ops/server/opencode-auto-ops       # server CLI wrapper
tools/admin-tools/opencode-auto-ops/server/install-server.sh       # server setup (idempotent; includes health timer)
tools/admin-tools/opencode-auto-ops/server/register-workstation.sh # register tunnel + ops host keys
tools/admin-tools/opencode-auto-ops/server/unregister-workstation.sh # remove a host registration
tools/admin-tools/opencode-auto-ops/server/health-check.sh         # tunnel health check (5-min timer)
tools/admin-tools/opencode-auto-ops/server/artifact-publish.py     # publish approved FreeCAD/freecad-ai release assets
tools/admin-tools/opencode-auto-ops/workstation/install-workstation.sh # single bash installer
tools/admin-tools/opencode-auto-ops/workstation/hooks/networkmanager-dispatcher # link-up tunnel restart hook
tools/admin-tools/opencode-auto-ops/workstation/hooks/systemd-sleep # post-resume tunnel restart hook
tools/admin-tools/opencode-auto-ops/workstation/libexec/opencode-auto-ops-gateway
tools/admin-tools/opencode-auto-ops/workstation/libexec/opencode-auto-ops-helper
tools/admin-tools/opencode-auto-ops/workstation/libexec/opencode-auto-ops-manifest
tools/admin-tools/opencode-auto-ops/workstation/libexec/opencode-auto-ops-update-all
```

Remote workstation administration over a loopback reverse SSH tunnel and a
forced-command gateway. Keep the invariants in that directory's README:
`opencode-auto-ops` is isolated from `rongzhou`; operations either run as
`opencode-auto-ops` or through the root helper (never `sudo -u rongzhou`);
only the exact `apt-get update` / `apt-get install --only-upgrade -y <pkg...>`
commands are exposed; no arbitrary shell or file transfer; the tunnel and
loopback sshd bind `127.0.0.1` only; helper writes to `/home/rongzhou` preserve
ownership; scripts are bash and validated with `bash -n` in CI.
`freecad`/`freecad-ai` updates consume the approved Forgejo release-asset
manifest on the `artifacts` branch of this repo (latest + 1 previous; no
upstream fetch per workstation; FreeCAD smoke test remains mandatory; apt
fetches upstream per workstation), and `update-all` runs apt + dotfiles +
FreeCAD + freecad-ai in one pass.
The tunnel unit never enters a start-limit lockout (`StartLimitIntervalSec=0`;
bounded 3 s → 10 s restart delay) and recovers on its own via network-up,
resume and 2-minute kick helpers; the server health check writes state under
`/run/opencode-auto-ops-health/` and exits non-zero when a host is down.

## opencode-client-install

```
bin/opencode-client-install
tools/opencode/opencode_client_install.py  # download, verify, back up, install
tests/test_opencode_client_install.py      # offline, runs in CI
```

Installs/updates the opencode workstation client (`~/.opencode/bin/opencode`)
from the public `client-binary` release of `Ron-RONZZ-org/opencode`: the fork
CI (`.github/workflows/fork-docker-image.yml`) publishes
`opencode-<2.7.0-stamp-sha7>-linux-x64|linux-arm64` binaries plus their
`.sha256` and a rolling `manifest.json`. The TUI features (follow output, Copy
response, Open in web) live in the client binary, so the workstation needs this
fork build even though the server image is private and unchanged. Invariants:
verify the SHA-256 before installing (no unverified installs; `--from-file`
requires `--sha256`), back up the current binary to `opencode.<old>.bak`, install
atomically, and restore the backup if `--version` fails afterwards. Workstations
are glibc: `linux-x64` is the baseline build (no AVX2 requirement).

## opencode-session-migrate

```
bin/opencode-session-migrate
tools/opencode/opencode_session_migrate.py  # export local DB → import server → verify
tests/test_opencode_session_migrate.py      # offline, runs in CI
```

### Invariants

1. **No credentials.** Remote commands run through `ssh` + `docker exec`; the
   container already holds `OPENCODE_PASSWORD`. Never read or print secrets.
2. **Preserve the session ID.** Export with `--standalone session export`,
   import with `session import --directory`; the server keeps the ID.
3. **Verify after import.** Re-export from the server and compare message IDs,
   title and destination directory; fail with `VerificationError` on drift.
4. **Existing server sessions are not overwritten silently.** Refuse unless
   `--replace` is passed (deletes the server session first). `--dry-run` never
   touches the server.
5. **Clean up the remote temp file** in `finally` (warning only if removal
   fails); local JSON lives 0600 in memory only.
