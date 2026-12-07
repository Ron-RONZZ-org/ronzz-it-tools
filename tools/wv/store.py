"""Content-addressed render cache and stylesheet cache."""

import hashlib
import json
import os
import sys
from pathlib import Path

from .client import WikiClient
from .errors import WikitextViewError


class Store:
    """Cache of rendered HTML keyed by path + content digest.

    Layout under the cache directory::

        index.json            path -> {digest, title, revid, rendered_at}
        <digest>.html         the full rendered document
        css/<sha1>.css        wiki stylesheets, fetched once
    """

    def __init__(self, directory: Path):
        self.dir = directory
        self.css_dir = directory / "css"
        self.css_dir.mkdir(parents=True, exist_ok=True)
        self.index_path = directory / "index.json"
        self.index: dict[str, dict] = self._load()

    def _load(self) -> dict[str, dict]:
        try:
            with open(self.index_path, encoding="utf-8") as handle:
                return json.load(handle)
        except FileNotFoundError:
            return {}
        except (json.JSONDecodeError, OSError) as error:
            # A corrupt index is recoverable (rerender); say so, do not hide it.
            print(f"warning: ignoring unreadable cache index: {error}", file=sys.stderr)
            return {}

    def _save(self) -> None:
        temporary = self.index_path.with_suffix(".tmp")
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(self.index, handle, indent=1, sort_keys=True)
        os.replace(temporary, self.index_path)

    def html_path(self, digest: str) -> Path:
        return self.dir / f"{digest}.html"

    def get(self, rel: str, digest: str) -> str | None:
        entry = self.index.get(rel)
        if not entry or entry.get("digest") != digest:
            return None
        try:
            return self.html_path(digest).read_text(encoding="utf-8")
        except OSError as error:
            print(f"warning: cache entry for {rel} unreadable: {error}", file=sys.stderr)
            return None

    def get_stale(self, rel: str) -> tuple[str, dict] | None:
        """Any previously rendered version of ``rel``, regardless of digest."""
        entry = self.index.get(rel)
        if not entry:
            return None
        try:
            return self.html_path(entry["digest"]).read_text(encoding="utf-8"), entry
        except OSError:
            return None

    def put(self, rel: str, digest: str, body: str, meta: dict) -> None:
        self.html_path(digest).write_text(body, encoding="utf-8")
        self.index[rel] = dict(meta, digest=digest)
        self._save()

    def stylesheet(self, url: str, client: WikiClient) -> str | None:
        name = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16] + ".css"
        target = self.css_dir / name
        if target.is_file():
            return name
        try:
            target.write_bytes(client.get_bytes(url))
        except WikitextViewError as error:
            # Non-fatal: the page still renders, unstyled. Report it.
            print(f"warning: stylesheet {url} not cached: {error}", file=sys.stderr)
            return None
        return name
