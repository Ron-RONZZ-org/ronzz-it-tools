"""Render a mirror file to a standalone HTML document."""

import html as html_lib
import re
import time
import urllib.parse
from pathlib import Path

from .client import WikiClient
from .errors import PathEscape, UnknownPage, WikiUnreachable, WikitextViewError
from .store import Store
from .titles import (digest_of, display_title, href_title, page_title,
                     rel_for_title)

ANCHOR_RE = re.compile(r"<a\b[^>]*>", re.IGNORECASE)
IMG_SRC_RE = re.compile(r'(src=")(/[^"]+")', re.IGNORECASE)
STYLESHEET_RE = re.compile(r'<link\b[^>]*rel="stylesheet"[^>]*>', re.IGNORECASE)
HREF_ATTR_RE = re.compile(r'href="([^"]+)"', re.IGNORECASE)


class Viewer:
    def __init__(self, root: Path, client: WikiClient, store: Store,
                 wiki_server: str):
        self.root = root.resolve()
        if not self.root.is_dir():
            raise WikitextViewError(f"mirror root is not a directory: {self.root}")
        self.client = client
        self.store = store
        self.wiki_server = wiki_server.rstrip("/")

    # -- filesystem -------------------------------------------------------- #

    def resolve(self, rel: str) -> Path:
        if not rel or Path(rel).is_absolute():
            raise PathEscape(f"refusing absolute or empty path: {rel!r}")
        rel = rel.strip("/")
        if not rel:
            raise PathEscape(f"refusing absolute or empty path: {rel!r}")
        candidate = (self.root / f"{rel}.wiki").resolve()
        if not candidate.is_relative_to(self.root):
            raise PathEscape(f"path escapes mirror root: {rel!r}")
        if not candidate.is_file():
            raise UnknownPage(f"no such page: {rel}.wiki")
        return candidate

    def list_pages(self) -> list[str]:
        suffix = ".wiki"
        return sorted(
            str(path.relative_to(self.root))[:-len(suffix)]
            for path in self.root.rglob(f"*{suffix}")
        )

    # -- rendering --------------------------------------------------------- #

    def render(self, rel: str) -> dict:
        path = self.resolve(rel)
        raw = path.read_bytes()
        digest = digest_of(raw)
        cached = self.store.get(rel, digest)
        if cached is not None:
            entry = self.store.index[rel]
            return {"html": cached, "digest": digest, "cached": True,
                    "title": entry.get("title", rel), "revid": entry.get("revid")}

        try:
            parse = self.client.parse(raw.decode("utf-8"), page_title(rel))
        except WikiUnreachable as error:
            return self._stale_render(rel, error)

        body = self.rewrite_links(parse.get("text", ""))
        styles = self._cache_stylesheets(parse.get("headhtml", ""))
        banner = self._banner_for(parse)
        title = display_title(rel, parse.get("displaytitle", ""))
        document = _shell(title, body, styles, banner, digest)
        self.store.put(rel, digest, document,
                       {"title": title, "revid": parse.get("revid"),
                        "rendered_at": _now()})
        return {"html": document, "digest": digest, "cached": False,
                "title": title, "revid": parse.get("revid")}

    def _stale_render(self, rel: str, error: WikiUnreachable) -> dict:
        stale = self.store.get_stale(rel)
        if stale is None:
            raise error
        body, entry = stale
        banner = (f"wiki unreachable ({error}) — showing the render cached "
                  f"{entry.get('rendered_at', 'earlier')}")
        document = body.replace("<!--wv-notice-->",
                                f'<div class="wv-banner">{html_lib.escape(banner)}'
                                "</div>", 1)
        return {"html": document, "digest": entry["digest"], "cached": True,
                "title": entry.get("title", rel), "revid": entry.get("revid")}

    def _cache_stylesheets(self, headhtml: str) -> list[str]:
        names = []
        for tag in STYLESHEET_RE.findall(headhtml):
            match = HREF_ATTR_RE.search(tag)
            if not match:
                continue
            url = urllib.parse.urljoin(self.wiki_server + "/",
                                       html_lib.unescape(match.group(1)))
            name = self.store.stylesheet(url, self.client)
            if name:
                names.append(name)
        return names

    def rewrite_links(self, body: str) -> str:
        """Point internal links at the local mirror, everything else at the wiki."""
        known = set(self.list_pages())
        body = IMG_SRC_RE.sub(
            lambda m: f"{m.group(1)}{self.wiki_server}{m.group(2)}", body)

        def rewrite(anchor: str) -> str:
            match = HREF_ATTR_RE.search(anchor)
            if not match:
                return anchor
            title = href_title(html_lib.unescape(match.group(1)))
            if title is None:
                return anchor
            rel = rel_for_title(title)
            if rel is not None and rel in known:
                href, extra = f"/{rel}.wiki", ""
            else:
                # A real page that is not mirrored: link the live title, never
                # the Sandbox preview title the parser generated.
                live = f"RonzzIT:{rel}" if rel is not None else title
                href = (f"{self.wiki_server}/wiki/"
                        + urllib.parse.quote(live.replace(" ", "_"), safe="/:"))
                extra = ' target="_blank" rel="noopener"'
            rebuilt = anchor[:match.start(1)] + href + anchor[match.end(1):]
            if extra and "target=" not in rebuilt:
                rebuilt = rebuilt[:-1] + extra + ">"
            return rebuilt

        return ANCHOR_RE.sub(lambda m: rewrite(m.group(0)), body)

    @staticmethod
    def _banner_for(parse: dict) -> str:
        messages = []
        if parse.get("warnings"):
            messages.append("the wiki reported parse warnings")
        redlinks = len(re.findall(r'class="new"', parse.get("text", "")))
        if redlinks:
            messages.append(f"{redlinks} red link(s): the target page is not on the wiki")
        return "; ".join(messages)

    # -- index ------------------------------------------------------------- #

    def index_page(self) -> str:
        pages = self.list_pages()
        groups: dict[str, list[str]] = {}
        for rel in pages:
            group = rel.rsplit("/", 1)[0] if "/" in rel else ""
            groups.setdefault(group, []).append(rel)
        sections = []
        for group in sorted(groups):
            items = "\n".join(
                f'<li><a href="/{rel}.wiki">{html_lib.escape(rel)}</a></li>'
                for rel in groups[group])
            sections.append(f"<h2>{html_lib.escape(group or 'top level')}</h2>\n"
                            f"<ul>\n{items}\n</ul>")
        return wrap_document(
            "wikitext index",
            f"<h1>wikitext mirror</h1><p>{len(pages)} pages under "
            f"<code>{html_lib.escape(str(self.root))}</code></p>"
            + "\n".join(sections))


# --------------------------------------------------------------------------- #
# HTML documents
# --------------------------------------------------------------------------- #

def _shell(title: str, body: str, styles: list[str], banner: str,
           digest: str) -> str:
    links = "\n".join(f'<link rel="stylesheet" href="/__css/{name}">'
                      for name in styles)
    notice = (f'<div class="wv-banner">{html_lib.escape(banner)}</div>'
              if banner else "")
    # The placeholder lets a stale-cache render inject its own banner later.
    notice = notice or "<!--wv-notice-->"
    return f"""<!doctype html>
<html lang="en" dir="ltr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html_lib.escape(title)}</title>
{links}
<style>
body {{ margin: 0; background: #fff; color: #202122;
        font-family: -apple-system, "Segoe UI", "Noto Sans", sans-serif; }}
.wv-shell {{ max-width: 1100px; margin: 0 auto; padding: 1.25rem 2rem 4rem; }}
.wv-banner {{ background: #fee7e6; border: 1px solid #d73333; color: #7a1a1a;
              padding: .6rem .9rem; border-radius: 4px; margin-bottom: 1rem;
              font-size: .875rem; }}
.wv-bar {{ font-size: .75rem; color: #72777d; border-bottom: 1px solid #eaecf0;
           padding-bottom: .5rem; margin-bottom: 1.25rem; }}
</style>
</head>
<body>
<div class="wv-shell">
<div class="wv-bar">wikitext-view · {html_lib.escape(title)} · <code>{digest}</code></div>
{notice}
<div class="mw-parser-output">{body}</div>
</div>
<script>
(() => {{
  const key = 'wv:' + location.pathname;
  const saved = sessionStorage.getItem(key);
  if (saved !== null) {{ sessionStorage.removeItem(key); window.scrollTo(0, +saved); }}
  const page = decodeURIComponent(location.pathname.replace(/^\\//, '')
                                            .replace(/\\.wiki$/, ''));
  let version = null;
  setInterval(async () => {{
    try {{
      const response = await fetch('/__version?p=' + encodeURIComponent(page));
      if (!response.ok) return;
      const current = (await response.json()).v;
      if (version === null) {{ version = current; }}
      else if (current !== version) {{
        sessionStorage.setItem(key, String(window.scrollY));
        location.reload();
      }}
    }} catch (error) {{ /* server restarting: keep polling */ }}
  }}, 1000);
}})();
</script>
</body>
</html>
"""


def wrap_document(title: str, body: str) -> str:
    return (f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
            f"<title>{html_lib.escape(title)}</title>"
            "<style>body{font-family:-apple-system,'Segoe UI','Noto Sans',sans-serif;"
            "max-width:900px;margin:2rem auto;padding:0 1.5rem;line-height:1.5}"
            "h2{margin-top:1.75rem;font-size:1rem;color:#54595d}"
            "a{color:#3366cc;text-decoration:none}a:hover{text-decoration:underline}"
            "code{background:#f8f9fa;padding:.1rem .3rem;border-radius:3px}</style>"
            f"</head><body>{body}</body></html>\n")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
