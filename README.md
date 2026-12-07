# ronzz-it-tools

Small, single-purpose IT tools for ronzz.ORG. Each tool is self-contained and
documented by its own runbook page on the internal wiki.

| Tool | What it does | Runbook |
|---|---|---|
| `wview` | Renders local `.wiki` files in the browser exactly as the wiki renders them | `RonzzIT:Runbook/RonzzITTools` |

## wikitext-view / wview

`wikitext-view` is a loopback HTTP server that renders every `.wiki` file in a
mirror tree through the live wiki's own parser, so the browser shows the page
with templates, parser functions and maths expanded — not raw markup.

```bash
wview                    # index of the whole tree
wview Runbook/Nvim       # render one page and open it
wview Nvim               # same, when the name is unique
wview --no-open Main     # print the URL only
wview --stop             # stop the server this tool started
```

- **Read-only and anonymous.** Pages are parsed with `action=parse` under a
  `Sandbox:<path>` title, so nothing is written, no live page identity is
  borrowed, and no credentials are used or needed.
- **Cached.** Renders are keyed by content digest; re-opening a page makes
  zero API calls. With `--offline` the server serves cache only.
- **Live reload.** The page polls `/__version` once a second and reloads in
  place when the file changes, keeping scroll position.
- **Styles.** The wiki's own stylesheets are fetched once and served from
  `/__css/<name>`, so rendering works same-origin and offline afterwards.

### Requirements

Python 3.9+ (standard library only), `curl`, `xdg-open`. No third-party
packages, no credentials, no network write access.

### Install

```bash
git clone ssh://forgejo@forgejo.ronzz.org/ronzz-org/ronzz-it-tools.git
ln -s "$PWD/ronzz-it-tools/bin/wview" ~/.local/bin/wview
```

The mirror root defaults to
`~/shared-ronzz-nextcloud/docs/IT/ronzz-it-runbooks/wikitext`; override with
`--root` or `$WIKITEXT_ROOT`.

### Tests

```bash
python3 -m unittest discover -s tests -p 'test_units.py' -v   # offline
WIKI_LIVE=1 python3 -m unittest tests.test_live_smoke -v      # hits the wiki
```

## Layout

```
bin/wview                  # the one-command wrapper
tools/wikitext_view.py     # CLI entry point
tools/wv/                  # client, cache, viewer, HTTP server
tests/                     # offline unit tests + gated live smoke test
```

## License

MIT.
