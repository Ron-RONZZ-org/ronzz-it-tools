"""Loopback HTTP server for rendered wikitext pages."""

import html as html_lib
import json
import os
import re
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .errors import (ParseRejected, PathEscape, PortUnavailable, UnknownPage,
                     WikiUnreachable, WikitextViewError)
from .titles import digest_of
from .viewer import Viewer, wrap_document

CSS_NAME_RE = re.compile(r"^[0-9a-f]{16}\.css$")


class Handler(BaseHTTPRequestHandler):
    server_version = "wikitext-view/0.1"
    viewer: Viewer  # injected by make_server

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        split = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(split.path)
        query = urllib.parse.parse_qs(split.query)
        try:
            if path == "/__health":
                self._json({"ok": True, "root": str(self.viewer.root),
                            "cache": str(self.viewer.store.dir)})
            elif path == "/__version":
                self._version(query)
            elif path.startswith("/__css/"):
                self._stylesheet(path[len("/__css/"):])
            elif path in ("/", "/index.html"):
                self._html(200, self.viewer.index_page())
            elif path.endswith(".wiki"):
                self._html(200, self.viewer.render(path[1:-len(".wiki")])["html"])
            else:
                raise UnknownPage(f"no route for {path}")
        except PathEscape as error:
            self._error(404, "path rejected", str(error))
        except UnknownPage as error:
            self._error(404, "not found", str(error))
        except ParseRejected as error:
            self._error(502, "the wiki rejected this page", str(error))
        except WikiUnreachable as error:
            self._error(503, "wiki unreachable", str(error))
        except OSError as error:
            # Cache dir removed under us, disk full, permissions: report it.
            self._error(500, "filesystem error", str(error))
        except WikitextViewError as error:
            self._error(500, "viewer error", str(error))

    def _version(self, query: dict) -> None:
        rel = (query.get("p") or [""])[0]
        if not rel:
            raise UnknownPage("__version needs ?p=<path>")
        self._json({"v": digest_of(self.viewer.resolve(rel).read_bytes())})

    def _stylesheet(self, name: str) -> None:
        if not CSS_NAME_RE.match(name):
            raise PathEscape(f"rejected stylesheet name: {name!r}")
        target = self.viewer.store.css_dir / name
        if not target.is_file():
            raise UnknownPage(f"unknown stylesheet: {name}")
        self._send(200, "text/css; charset=utf-8", target.read_bytes())

    def _json(self, payload: dict) -> None:
        self._send(200, "application/json", json.dumps(payload).encode("utf-8"))

    def _html(self, status: int, body: str) -> None:
        self._send(status, "text/html; charset=utf-8", body.encode("utf-8"))

    def _error(self, status: int, title: str, detail: str) -> None:
        body = (f"<h1>{html_lib.escape(title)}</h1>"
                f"<p><code>{html_lib.escape(detail)}</code></p>"
                '<p><a href="/">back to the index</a></p>')
        self._html(status, wrap_document(title, body))

    def _send(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("  %s %s\n" % (self.address_string(), fmt % args))


def make_server(viewer: Viewer, port: int) -> ThreadingHTTPServer:
    """Bind 127.0.0.1:port only; a foreign process on the port is a hard error."""
    handler = type("BoundHandler", (Handler,), {"viewer": viewer})
    try:
        return ThreadingHTTPServer(("127.0.0.1", port), handler)
    except OSError as error:
        raise PortUnavailable(
            f"cannot bind 127.0.0.1:{port} — {error}; "
            "is another process using it?") from error


def write_pidfile(path: Path | None) -> None:
    if path is None:
        return
    path.write_text(str(os.getpid()), encoding="utf-8")
    atexit_cleanup(path)


def atexit_cleanup(path: Path) -> None:
    import atexit
    atexit.register(lambda: path.unlink(missing_ok=True))
