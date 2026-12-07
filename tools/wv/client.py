"""Anonymous, read-only MediaWiki API client (action=parse only)."""

import json
import urllib.error
import urllib.parse
import urllib.request

from .errors import ParseRejected, WikiUnreachable

USER_AGENT = "ronzz-it-tools/0.1 (wikitext-view; read-only)"


class WikiClient:
    """Calls ``action=parse`` for arbitrary text under a chosen title.

    No credentials are used: the preview title lives in the main namespace, so
    the parse needs no gated-namespace permission. ``calls`` counts API
    requests so tests can assert that cached renders make none.
    """

    def __init__(self, api_url: str, offline: bool = False,
                 timeout: int = 60, retries: int = 2):
        self.api_url = api_url
        self.offline = offline
        self.timeout = timeout
        self.retries = retries
        self.calls = 0

    def parse(self, text: str, title: str) -> dict:
        """Return the action=parse payload for ``text`` under ``title``."""
        body = self._request({
            "action": "parse",
            "text": text,
            "title": title,
            "prop": "text|headhtml|displaytitle",
            "useskin": "vector",
            "disableeditsection": "1",
            "disabletoc": "1",
            "format": "json",
            "formatversion": "2",
        })
        try:
            data = json.loads(body)
        except json.JSONDecodeError as error:
            raise ParseRejected(f"wiki returned non-JSON: {error}") from error
        if "error" in data:
            error = data["error"]
            raise ParseRejected(
                f"{error.get('code', 'error')}: {error.get('info', 'no detail')}")
        if "parse" not in data:
            raise ParseRejected("wiki response has no parse section")
        return data["parse"]

    def get_bytes(self, url: str) -> bytes:
        """Fetch a stylesheet from the wiki origin."""
        return self._open(urllib.request.Request(
            url, headers={"User-Agent": USER_AGENT}))

    def _request(self, params: dict) -> bytes:
        if self.offline:
            raise WikiUnreachable("offline mode: API calls are disabled")
        payload = urllib.parse.urlencode(params).encode("utf-8")
        request = urllib.request.Request(
            self.api_url, data=payload,
            headers={"User-Agent": USER_AGENT,
                     "Content-Type": "application/x-www-form-urlencoded"},
        )
        last: WikiUnreachable | None = None
        for _ in range(self.retries + 1):
            try:
                return self._open(request)
            except WikiUnreachable as error:
                last = error
        assert last is not None
        raise last

    def _open(self, request: urllib.request.Request) -> bytes:
        if self.offline:
            raise WikiUnreachable("offline mode: API calls are disabled")
        self.calls += 1
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            raise WikiUnreachable(
                f"wiki returned HTTP {error.code}: {error.reason}") from error
        except (urllib.error.URLError, TimeoutError) as error:
            raise WikiUnreachable(f"wiki unreachable: {error}") from error
