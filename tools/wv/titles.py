"""Mapping between mirror paths, wiki titles and content digests.

The mirror stores ``wikitext/<path>.wiki`` for the wiki page
``RonzzIT:<path>`` (see ``sync_runbooks.py`` in the ronzz-it-runbooks repo).
A preview is parsed under ``Sandbox:<path>`` instead, so it never borrows a
live page's identity.
"""

import hashlib
import html as html_lib
import re
import urllib.parse

TITLE_PREFIXES = ("Sandbox:", "RonzzIT talk:", "RonzzIT:")
SANDBOX_PREFIX = "Sandbox:"
TAG_RE = re.compile(r"<[^>]+>")
# Bump when the rendered document shape changes, so old cache entries miss.
DIGEST_SCHEMA = b"wv5"


def page_title(rel: str) -> str:
    """'Runbook/Nvim' -> 'Sandbox:Runbook/Nvim'."""
    return "Sandbox:" + rel.replace("_", " ")


def rel_for_title(title: str) -> str | None:
    """'RonzzIT:Runbook/Nvim' -> 'Runbook/Nvim'; None for other namespaces."""
    name = title.replace("_", " ").strip()
    for prefix in TITLE_PREFIXES:
        if name.startswith(prefix):
            name = name[len(prefix):]
            break
    else:
        return None
    return re.sub(r"\s+", "_", name.strip())


def href_title(href: str) -> str | None:
    """Extract the wiki title from a same-origin /wiki/ or /index.php link."""
    split = urllib.parse.urlsplit(href)
    if split.netloc:
        return None
    if split.path.startswith("/wiki/"):
        return urllib.parse.unquote(split.path[len("/wiki/"):]).replace("_", " ")
    if split.path.endswith("/index.php"):
        values = urllib.parse.parse_qs(split.query).get("title")
        if values:
            return urllib.parse.unquote(values[0]).replace("_", " ")
    return None


def digest_of(data: bytes, root: str = "", variant: str = "") -> str:
    """Short stable content digest, used as the cache key and reload token.

    ``root`` and ``variant`` are mixed in when given: identical bytes rendered
    under two trees (or with/without the MathJax loader) produce different
    HTML, so both must be part of the key.
    """
    digest = hashlib.sha256(DIGEST_SCHEMA)
    for label, value in ((b"root", root), (b"variant", variant)):
        if value:
            digest.update(b"\x00" + label + b"\x00")
            digest.update(value.encode("utf-8"))
            digest.update(b"\x00")
    digest.update(data)
    return digest.hexdigest()[:16]


def display_title(rel: str, displaytitle: str) -> str:
    """Tab title: the wiki's own displaytitle, minus the Sandbox: preview prefix."""
    text = plain_text(displaytitle)
    if text.startswith(SANDBOX_PREFIX):
        text = text[len(SANDBOX_PREFIX):].strip()
    return text or rel


def plain_text(fragment: str) -> str:
    """Strip tags from displaytitle for use in <title>."""
    return html_lib.unescape(TAG_RE.sub("", fragment)).strip()
