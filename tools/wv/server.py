"""Loopback HTTP server for rendered wikitext pages."""

import html as html_lib
import json
import mimetypes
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
STATIC_DIR = Path(__file__).resolve().parent / "static"


def _content_type(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in (".js", ".mjs"):
        return "text/javascript; charset=utf-8"
    if suffix == ".css":
        return "text/css; charset=utf-8"
    if suffix == ".json":
        return "application/json"
    if suffix == ".woff2":
        return "font/woff2"
    if suffix == ".woff":
        return "font/woff"
    if suffix == ".svg":
        return "image/svg+xml"
    return mimetypes.guess_type(path.name)[0] or "application/octet-stream"


class Handler(BaseHTTPRequestHandler):
    server_version = "wikitext-view/0.1"
    viewer: Viewer  # injected by make_server

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        split = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(split.path)
        query = urllib.parse.parse_qs(split.query)
        root = self._root(query)
        try:
            if path == "/__health":
                self._json({"ok": True, "api": 2, "root": str(self.viewer.root),
                            "cache": str(self.viewer.store.dir),
                            "mathjax": self.viewer.mathjax})
            elif path == "/__version":
                self._version(query, root)
            elif path.startswith("/__css/"):
                self._stylesheet(path[len("/__css/"):])
            elif path.startswith("/__static/"):
                self._static(path[len("/__static/"):])
            elif path in ("/", "/index.html"):
                self._html(200, self.viewer.index_page(root))
            elif path.endswith(".wiki"):
                self._html(200, self.viewer.render(path[1:-len(".wiki")], root)["html"])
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

    @staticmethod
    def _root(query: dict) -> str:
        return (query.get("root") or [""])[0]

    def _version(self, query: dict, root: str) -> None:
        rel = (query.get("p") or [""])[0]
        if not rel:
            raise UnknownPage("__version needs ?p=<path>")
        base = self.viewer.effective_root(root)
        digest = digest_of(self.viewer.resolve(rel, base).read_bytes(),
                           str(base), self.viewer.shell_variant)
        self._json({"v": digest})

    def _stylesheet(self, name: str) -> None:
        if not CSS_NAME_RE.match(name):
            raise PathEscape(f"rejected stylesheet name: {name!r}")
        target = self.viewer.store.css_dir / name
        if not target.is_file():
            raise UnknownPage(f"unknown stylesheet: {name}")
        self._send(200, "text/css; charset=utf-8", target.read_bytes())

    def _static(self, rel: str) -> None:
        if rel == "mathjax-loader.js":
            target = STATIC_DIR / rel
            if not target.is_file():
                raise UnknownPage(f"unknown static asset: {rel}")
            self._send(200, "text/javascript; charset=utf-8",
                       target.read_bytes(), cache="no-cache")
            return
        if rel.startswith("mathjax/"):
            base = self.viewer.mathjax_dir
            if base is None or not base.is_dir():
                raise UnknownPage(
                    "MathJax is not installed; run tools/install-mathjax.sh")
            target = (base / rel[len("mathjax/"):]).resolve()
            if not target.is_relative_to(base):
                raise PathEscape(f"rejected static path: {rel!r}")
            if not target.is_file():
                raise UnknownPage(f"unknown MathJax asset: {rel}")
            self._send(200, _content_type(target), target.read_bytes(),
                       cache="public, max-age=31536000, immutable")
            return
        raise UnknownPage(f"no static asset: {rel}")

    def _json(self, payload: dict) -> None:
        self._send(200, "application/json", json.dumps(payload).encode("utf-8"))

    def _html(self, status: int, body: str) -> None:
        self._send(status, "text/html; charset=utf-8", body.encode("utf-8"))

    def _error(self, status: int, title: str, detail: str) -> None:
        body = (f"<h1>{html_lib.escape(title)}</h1>"
                f"<p><code>{html_lib.escape(detail)}</code></p>"
                '<p><a href="/">back to the index</a></p>')
        self._html(status, wrap_document(title, body))

    def _send(self, status: int, content_type: str, body: bytes,
              cache: str = "no-store") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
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
