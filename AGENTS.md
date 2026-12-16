# AGENTS.md — ronzz-it-tools

Local tooling for ronzz.ORG IT operations. Forgejo
(`forgejo.ronzz.org/ronzz-org/ronzz-it-tools`) is the source of truth; the
GitHub mirror (`Ron-RONZZ-org/ronzz-it-tools`) runs CI.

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
tools/opencode_mount_setup.py   # systemd user mount unit + Neovim init.lua block
tests/test_opencode_mount_setup.py
```

Sets up the fresh-machine `/mnt/opencode` SSHFS mount of the server
`/opt/opencode` anchor (`mnt-opencode.mount`) and appends the Neovim
`autoread`/`checktime` block when missing. Offers to install `sshfs` when it is
missing (`--install-deps` installs without prompting). No credentials are read
or stored; the default SSH identity path is used only when present, otherwise
SSH config resolves the host alias.

### Adding a tool

Add `bin/<tool>`, `tools/<tool>_*`, tests, a README row, and a
`RonzzIT:Runbook/<Tool>` page. Update `RonzzIT:Main` and the services table in
`~/shared-ronzz-nextcloud/docs/IT/AGENTS.md`.

## opencode-session-migrate

```
bin/opencode-session-migrate
tools/opencode_session_migrate.py        # export local DB → import server → verify
tests/test_opencode_session_migrate.py   # offline, runs in CI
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
