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
# The wiki's automatic translation bar links to /fr and /eo copies that do not
# exist for a local preview (and its red links tripped the banner).
LANGUAGE_BAR_RE = re.compile(r'<div class="languages-bar">.*?</div>',
                             re.DOTALL | re.IGNORECASE)


def _store_key(root: Path, rel: str) -> str:
    """Cache key: the same relative path may exist in several trees."""
    return f"{root}\x00{rel}"


class Viewer:
    def __init__(self, root: Path, client: WikiClient, store: Store,
                 wiki_server: str, mathjax_dir: str | Path | None = None):
        self.root = Path(root).resolve()
        if not self.root.is_dir():
            raise WikitextViewError(f"root is not a directory: {self.root}")
        self.client = client
        self.store = store
        self.wiki_server = wiki_server.rstrip("/")
        self.mathjax_dir = Path(mathjax_dir).resolve() if mathjax_dir else None
        self.mathjax = bool(
            self.mathjax_dir and (self.mathjax_dir / "tex-chtml.js").is_file())

    @property
    def shell_variant(self) -> str:
        """Cache variant: installing MathJax changes the rendered document."""
        return "mathjax" if self.mathjax else ""

    # -- filesystem -------------------------------------------------------- #

    def effective_root(self, root: str | Path | None = None) -> Path:
        """The tree a request is served from: an explicit absolute root or the
        default one the server was started with."""
        if root is None or str(root) == "":
            return self.root
        candidate = Path(root).expanduser()
        if not candidate.is_absolute():
            raise PathEscape(f"root must be an absolute path: {root!r}")
        candidate = candidate.resolve()
        if not candidate.is_dir():
            raise PathEscape(f"root is not a directory: {candidate}")
        return candidate

    def resolve(self, rel: str, root: str | Path | None = None) -> Path:
        base = self.effective_root(root)
        if not rel or Path(rel).is_absolute():
            raise PathEscape(f"refusing absolute or empty path: {rel!r}")
        rel = rel.strip("/")
        if not rel:
            raise PathEscape(f"refusing absolute or empty path: {rel!r}")
        candidate = (base / f"{rel}.wiki").resolve()
        if not candidate.is_relative_to(base):
            raise PathEscape(f"path escapes the root: {rel!r}")
        if not candidate.is_file():
            raise UnknownPage(f"no such page: {rel}.wiki")
        return candidate

    def list_pages(self, root: str | Path | None = None) -> list[str]:
        base = self.effective_root(root)
        suffix = ".wiki"
        return sorted(
            str(path.relative_to(base))[:-len(suffix)]
            for path in base.rglob(f"*{suffix}")
        )

    # -- rendering --------------------------------------------------------- #

    def render(self, rel: str, root: str | Path | None = None) -> dict:
        base = self.effective_root(root)
        path = self.resolve(rel, base)
        raw = path.read_bytes()
        digest = digest_of(raw, str(base), self.shell_variant)
        key = _store_key(base, rel)
        cached = self.store.get(key, digest)
        if cached is not None:
            entry = self.store.index[key]
            return {"html": cached, "digest": digest, "cached": True,
                    "title": entry.get("title", rel), "revid": entry.get("revid")}

        try:
            parse = self.client.parse(raw.decode("utf-8"), page_title(rel))
        except WikiUnreachable as error:
            return self._stale_render(key, rel, error)

        text = LANGUAGE_BAR_RE.sub("", parse.get("text", ""), count=1)
        body = self.rewrite_links(text, base)
        styles = self._cache_stylesheets(parse.get("headhtml", ""))
        banner = self._banner_for(text, parse.get("warnings"))
        title = display_title(rel, parse.get("displaytitle", ""))
        document = _shell(title, body, styles, banner, str(path), self.mathjax)
        self.store.put(key, digest, document,
                       {"title": title, "revid": parse.get("revid"),
                        "root": str(base), "rendered_at": _now()})
        return {"html": document, "digest": digest, "cached": False,
                "title": title, "revid": parse.get("revid")}

    def _stale_render(self, key: str, rel: str, error: WikiUnreachable) -> dict:
        stale = self.store.get_stale(key)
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

    def rewrite_links(self, body: str, root: str | Path | None = None) -> str:
        """Point internal links at the local tree, everything else at the wiki."""
        base = self.effective_root(root)
        known = set(self.list_pages(base))
        root_query = urllib.parse.quote(str(base), safe="")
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
                href = (f"/{urllib.parse.quote(rel, safe='/')}.wiki"
                        f"?root={root_query}")
                extra = ""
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
    def _banner_for(text: str, warnings: list | None) -> str:
        messages = []
        if warnings:
            messages.append("the wiki reported parse warnings")
        redlinks = len(re.findall(r'class="new"', text))
        if redlinks:
            messages.append(f"{redlinks} red link(s): the target page is not on the wiki")
        return "; ".join(messages)

    # -- index ------------------------------------------------------------- #

    def index_page(self, root: str | Path | None = None) -> str:
        base = self.effective_root(root)
        pages = self.list_pages(base)
        root_query = urllib.parse.quote(str(base), safe="")
        groups: dict[str, list[str]] = {}
        for rel in pages:
            group = rel.rsplit("/", 1)[0] if "/" in rel else ""
            groups.setdefault(group, []).append(rel)
        sections = []
        for group in sorted(groups):
            items = "\n".join(
                f'<li><a href="/{urllib.parse.quote(rel, safe="/")}.wiki'
                f'?root={root_query}">{html_lib.escape(rel)}</a></li>'
                for rel in groups[group])
            sections.append(f"<h2>{html_lib.escape(group or 'top level')}</h2>\n"
                            f"<ul>\n{items}\n</ul>")
        return wrap_document(
            "wikitext index",
            f"<h1>wikitext pages</h1><p>{len(pages)} pages under "
            f"<code>{html_lib.escape(str(base))}</code></p>"
            + "\n".join(sections))


# --------------------------------------------------------------------------- #
# HTML documents
# --------------------------------------------------------------------------- #

def _shell(title: str, body: str, styles: list[str], banner: str,
           source_path: str, mathjax: bool = False) -> str:
    links = "\n".join(f'<link rel="stylesheet" href="/__css/{name}">'
                      for name in styles)
    notice = (f'<div class="wv-banner">{html_lib.escape(banner)}</div>'
              if banner else "")
    # The placeholder lets a stale-cache render inject its own banner later.
    notice = notice or "<!--wv-notice-->"
    # The loader must run after the content is in the DOM (it is: this block
    # sits at the end of <body>) and before the live-reload poll.
    mathjax = ('<script src="/__static/mathjax-loader.js"></script>'
               if mathjax else "")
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
<div class="wv-bar"><code>{html_lib.escape(source_path)}</code></div>
{notice}
<div class="mw-parser-output">{body}</div>
</div>
{mathjax}
<script>
(() => {{
  const params = new URLSearchParams(location.search);
  const root = params.get('root') || '';
  const key = 'wv:' + location.pathname + location.search;
  const saved = sessionStorage.getItem(key);
  if (saved !== null) {{ sessionStorage.removeItem(key); window.scrollTo(0, +saved); }}
  const page = decodeURIComponent(location.pathname.replace(/^\\//, '')
                                            .replace(/\\.wiki$/, ''));
  let version = null;
  setInterval(async () => {{
    try {{
      const response = await fetch('/__version?p=' + encodeURIComponent(page)
                                   + (root ? '&root=' + encodeURIComponent(root) : ''));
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
