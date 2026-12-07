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
tools/wv/client.py          # anonymous action=parse client
tools/wv/store.py           # content-addressed HTML + stylesheet cache
tools/wv/viewer.py          # title mapping, link rewriting, HTML documents
tools/wv/server.py          # loopback HTTP routes
tools/wv/titles.py          # path <-> title helpers
tools/wv/errors.py          # exception hierarchy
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
5. **Link rewriting keeps the reader inside the mirror** for known pages and
   sends everything else to the wiki in a new tab.
6. Every file stays under 500 lines; split by module when it grows.

### Adding a tool

Add `bin/<tool>`, `tools/<tool>_*`, tests, a README row, and a
`RonzzIT:Runbook/<Tool>` page. Update `RonzzIT:Main` and the services table in
`~/shared-ronzz-nextcloud/docs/IT/AGENTS.md`.
