"""Offline unit tests: no network, no wiki, no credentials.

Run with:  python3 -m unittest discover -s tests -v
"""

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))

from wv.client import WikiClient                      # noqa: E402
from wv.errors import PathEscape, UnknownPage, WikiUnreachable  # noqa: E402
from wv.server import make_server                     # noqa: E402
from wv.store import Store                            # noqa: E402
from wv.titles import (digest_of, display_title, href_title, page_title,  # noqa: E402
                       rel_for_title)
from wv.viewer import Viewer                          # noqa: E402

MIRROR = Path("~/shared-ronzz-nextcloud/docs/IT/ronzz-it-runbooks/wikitext").expanduser()


def offline_viewer(tmp: Path) -> Viewer:
    client = WikiClient("http://127.0.0.1:9/api.php", offline=True)
    store = Store(tmp / "cache")
    return Viewer(tmp / "root", client, store, "https://wikibase.ronzz.org")


class TitleMappingTests(unittest.TestCase):
    def test_page_title_uses_sandbox(self):
        self.assertEqual(page_title("Runbook/Nvim"), "Sandbox:Runbook/Nvim")

    def test_rel_for_title_strips_known_prefixes(self):
        self.assertEqual(rel_for_title("RonzzIT:Runbook/Nvim"), "Runbook/Nvim")
        self.assertEqual(rel_for_title("Sandbox:Runbook/Nvim"), "Runbook/Nvim")
        self.assertEqual(rel_for_title("RonzzIT talk:Main"), "Main")

    def test_rel_for_title_rejects_other_namespaces(self):
        self.assertIsNone(rel_for_title("Template:Book"))
        self.assertIsNone(rel_for_title("Special:RecentChanges"))

    def test_round_trip_against_real_mirror(self):
        if not MIRROR.is_dir():
            self.skipTest("runbook mirror not present")
        pages = Viewer(MIRROR, WikiClient("http://127.0.0.1:9", offline=True),
                       Store(Path(tempfile.mkdtemp())), "https://wikibase.ronzz.org").list_pages()
        self.assertGreater(len(pages), 100)
        for rel in pages:
            self.assertEqual(rel_for_title(page_title(rel)), rel)

    def test_href_title(self):
        self.assertEqual(href_title("/wiki/RonzzIT%3ARunbook%2FNvim"),
                         "RonzzIT:Runbook/Nvim")
        self.assertEqual(href_title("/index.php?title=Main&action=edit"), "Main")
        self.assertIsNone(href_title("https://example.org/wiki/X"))
        self.assertIsNone(href_title("/static/app.js"))

    def test_display_title_hides_the_sandbox_prefix(self):
        self.assertEqual(display_title("Runbook/Nvim", "<i>Sandbox:Runbook/Nvim</i>"),
                         "Runbook/Nvim")
        self.assertEqual(display_title("Main", "RonzzIT:Main"), "RonzzIT:Main")
        self.assertEqual(display_title("Main", ""), "Main")

    def test_digest_is_stable_and_content_addressed(self):
        self.assertEqual(digest_of(b"abc"), digest_of(b"abc"))
        self.assertNotEqual(digest_of(b"abc"), digest_of(b"abd"))
        self.assertEqual(len(digest_of(b"abc")), 16)

    def test_digest_includes_the_tree(self):
        self.assertNotEqual(digest_of(b"abc"), digest_of(b"abc", "/one"))
        self.assertNotEqual(digest_of(b"abc", "/one"), digest_of(b"abc", "/two"))
        self.assertEqual(digest_of(b"abc", "/one"), digest_of(b"abc", "/one"))


class PathSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "root" / "Runbook").mkdir(parents=True)
        (self.tmp / "root" / "Main.wiki").write_text("hi", encoding="utf-8")
        (self.tmp / "root" / "Runbook" / "A.wiki").write_text("a", encoding="utf-8")
        (self.tmp / "secret.wiki").write_text("nope", encoding="utf-8")
        self.viewer = offline_viewer(self.tmp)

    def test_relative_path_resolves(self):
        self.assertTrue(self.viewer.resolve("Runbook/A").name == "A.wiki")

    def test_traversal_is_rejected(self):
        with self.assertRaises(PathEscape):
            self.viewer.resolve("../secret")
        with self.assertRaises(PathEscape):
            self.viewer.resolve("Runbook/../../secret")

    def test_absolute_path_is_rejected(self):
        with self.assertRaises(PathEscape):
            self.viewer.resolve("/etc/passwd")

    def test_missing_page(self):
        with self.assertRaises(UnknownPage):
            self.viewer.resolve("Nope")

    def test_list_pages(self):
        self.assertEqual(self.viewer.list_pages(), ["Main", "Runbook/A"])


class LinkRewriteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "root" / "Runbook").mkdir(parents=True)
        (self.tmp / "root" / "Main.wiki").write_text("", encoding="utf-8")
        (self.tmp / "root" / "Runbook" / "A.wiki").write_text("", encoding="utf-8")
        self.viewer = offline_viewer(self.tmp)
        self.root_query = urllib.parse.quote(str(self.viewer.root), safe="")

    def test_internal_link_goes_local(self):
        out = self.viewer.rewrite_links('<a href="/wiki/RonzzIT:Runbook/A">x</a>')
        self.assertIn(f'href="/Runbook/A.wiki?root={self.root_query}"', out)
        self.assertNotIn("target=", out)

    def test_sandbox_relative_link_goes_local(self):
        out = self.viewer.rewrite_links('<a href="/wiki/Sandbox:Runbook/A">x</a>')
        self.assertIn(f'href="/Runbook/A.wiki?root={self.root_query}"', out)

    def test_unmirrored_title_goes_to_wiki(self):
        out = self.viewer.rewrite_links('<a href="/wiki/Template:Book">x</a>')
        self.assertIn('href="https://wikibase.ronzz.org/wiki/Template:Book"', out)
        self.assertIn('target="_blank"', out)

    def test_unmirrored_sandbox_link_targets_the_live_title(self):
        out = self.viewer.rewrite_links('<a href="/wiki/Sandbox:Runbook/Missing">x</a>')
        self.assertIn('href="https://wikibase.ronzz.org/wiki/RonzzIT:Runbook/Missing"', out)
        self.assertNotIn("Sandbox:", out)

    def test_external_and_asset_links_untouched(self):
        for html in ('<a href="https://example.org/x">x</a>',
                     '<a href="/static/app.js">x</a>'):
            self.assertEqual(self.viewer.rewrite_links(html), html)

    def test_image_src_is_absolutised(self):
        out = self.viewer.rewrite_links('<img src="/images/a.png">')
        self.assertIn('src="https://wikibase.ronzz.org/images/a.png"', out)


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "root").mkdir()
        (self.tmp / "root" / "P.wiki").write_text("text", encoding="utf-8")
        self.viewer = offline_viewer(self.tmp)
        self.store = self.viewer.store

    def test_cache_round_trip(self):
        digest = digest_of(b"text")
        self.assertIsNone(self.store.get("P", digest))
        self.store.put("P", digest, "<html>one</html>", {"title": "P", "rendered_at": "now"})
        self.assertEqual(self.store.get("P", digest), "<html>one</html>")
        self.assertIsNone(self.store.get("P", digest_of(b"changed")))

    def test_stale_available_after_content_change(self):
        self.store.put("P", digest_of(b"old"), "<html>old</html>", {"title": "P"})
        stale = self.store.get_stale("P")
        self.assertIsNotNone(stale)
        self.assertEqual(stale[0], "<html>old</html>")

    def test_index_survives_corrupt_file(self):
        self.store.index_path.write_text("{not json", encoding="utf-8")
        self.assertEqual(Store(self.tmp / "cache").index, {})


class OfflineClientTests(unittest.TestCase):
    def test_offline_client_makes_no_calls(self):
        client = WikiClient("http://127.0.0.1:9/api.php", offline=True)
        with self.assertRaises(WikiUnreachable):
            client.parse("x", "Sandbox:X")
        self.assertEqual(client.calls, 0)

    def test_render_without_cache_raises(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "root").mkdir()
        (tmp / "root" / "P.wiki").write_text("x", encoding="utf-8")
        with self.assertRaises(WikiUnreachable):
            offline_viewer(tmp).render("P")


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "root").mkdir()
        (self.tmp / "root" / "P.wiki").write_text("# x", encoding="utf-8")
        self.viewer = offline_viewer(self.tmp)
        self.server = make_server(self.viewer, 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def get(self, path: str) -> tuple[int, bytes]:
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{self.port}{path}", timeout=5) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def test_health(self):
        status, body = self.get("/__health")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["ok"])

    def test_index_lists_pages(self):
        status, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn(b'/P.wiki', body)

    def test_version(self):
        status, body = self.get("/__version?p=P")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["v"],
                         digest_of(b"# x", str(self.viewer.root)))

    def test_render_failure_is_reported_not_blank(self):
        status, body = self.get("/P.wiki")
        self.assertEqual(status, 503)
        self.assertIn(b"wiki unreachable", body)

    def test_traversal_over_http(self):
        for path in ("/../etc/passwd.wiki", "/%2e%2e/secret.wiki"):
            status, _ = self.get(path)
            self.assertEqual(status, 404, path)

    def test_bad_stylesheet_name(self):
        status, _ = self.get("/__css/notacss.txt")
        self.assertEqual(status, 404)


class StubClient:
    """In-memory parser: no network, deterministic HTML for shell tests."""

    def __init__(self, text: str | None = None, warnings: list | None = None):
        self.calls = 0
        self.offline = False
        self.text = text
        self.warnings = warnings or []

    def parse(self, text: str, title: str) -> dict:
        self.calls += 1
        return {"text": self.text if self.text is not None else f"<p>{text}</p>",
                "headhtml": "", "displaytitle": title, "revid": 1,
                "warnings": self.warnings}

    def get_bytes(self, url: str) -> bytes:
        return b""


class RootSelectionTests(unittest.TestCase):
    """One server must render a file from whichever tree the request names."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.a = self.tmp / "a"
        self.b = self.tmp / "b"
        for root, text in ((self.a, "from a"), (self.b, "from b")):
            root.mkdir()
            (root / "Same.wiki").write_text(text, encoding="utf-8")
            (root / "Peer.wiki").write_text("peer", encoding="utf-8")
        self.viewer = Viewer(self.a, StubClient(),
                             Store(self.tmp / "cache"), "https://wikibase.ronzz.org")
        self.server = make_server(self.viewer, 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def get(self, path: str) -> tuple[int, bytes]:
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{self.port}{path}", timeout=5) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def test_render_uses_the_requested_tree(self):
        a_query = urllib.parse.quote(str(self.a), safe="")
        b_query = urllib.parse.quote(str(self.b), safe="")
        _, body_a = self.get(f"/Same.wiki?root={a_query}")
        _, body_b = self.get(f"/Same.wiki?root={b_query}")
        self.assertIn(b"from a", body_a)
        self.assertIn(b"from b", body_b)
        self.assertNotEqual(body_a, body_b)

    def test_same_rel_in_two_trees_does_not_collide_in_cache(self):
        self.viewer.render("Same")
        self.viewer.render("Same", self.b)
        self.assertEqual(len(self.viewer.store.index), 2)

    def test_relative_root_is_rejected(self):
        status, _ = self.get("/Same.wiki?root=relative/dir")
        self.assertEqual(status, 404)

    def test_unknown_root_is_rejected(self):
        status, _ = self.get("/Same.wiki?root=/nonexistent/wview")
        self.assertEqual(status, 404)

    def test_index_lists_the_requested_tree(self):
        b_query = urllib.parse.quote(str(self.b), safe="")
        status, body = self.get(f"/?root={b_query}")
        self.assertEqual(status, 200)
        self.assertIn(f"root={b_query}".encode(), body)


LANGUAGE_BAR = (
    '<div class="languages-bar"><p><b>Languages:</b> '
    '<a class="mw-selflink selflink">English</a> · '
    '<a href="/index.php?title=Sandbox:P/fr&amp;action=edit&amp;redlink=1"'
    ' class="new">français</a></p></div>'
)


class ShellChromeTests(unittest.TestCase):
    """The preview chrome: no language bar, the real file path on top."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "root").mkdir()
        (self.tmp / "root" / "P.wiki").write_text("plain", encoding="utf-8")

    def viewer(self, text: str) -> Viewer:
        return Viewer(self.tmp / "root", StubClient(text=text),
                      Store(self.tmp / "cache"), "https://wikibase.ronzz.org")

    def test_language_bar_is_stripped(self):
        html = self.viewer(LANGUAGE_BAR + "<p>body</p>").render("P")["html"]
        self.assertNotIn("languages-bar", html)
        self.assertNotIn("français", html)
        self.assertIn("<p>body</p>", html)

    def test_language_bar_red_links_do_not_warn(self):
        html = self.viewer(LANGUAGE_BAR + "<p>body</p>").render("P")["html"]
        self.assertNotIn("red link", html)

    def test_top_bar_shows_the_local_file_path(self):
        html = self.viewer("<p>body</p>").render("P")["html"]
        path = (self.tmp / "root" / "P.wiki").resolve()
        self.assertIn(f"<code>{path}</code>", html)
        self.assertNotIn("wikitext-view ·", html)


class MathJaxTests(unittest.TestCase):
    """The shell must load the vendored MathJax, and the server must serve it."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "root").mkdir()
        (self.tmp / "root" / "P.wiki").write_text("$x^2$", encoding="utf-8")
        self.mathjax = self.tmp / "mathjax"
        (self.mathjax / "fonts").mkdir(parents=True)
        (self.mathjax / "tex-chtml.js").write_text("/* mjx */", encoding="utf-8")
        (self.mathjax / "fonts" / "x.woff2").write_bytes(b"font")
        self.viewer = Viewer(self.tmp / "root", StubClient(),
                             Store(self.tmp / "cache"),
                             "https://wikibase.ronzz.org",
                             mathjax_dir=self.mathjax)
        self.server = make_server(self.viewer, 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def get(self, path: str) -> tuple[int, bytes, str]:
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{self.port}{path}", timeout=5) as response:
                return (response.status, response.read(),
                        response.headers.get("Content-Type", ""))
        except urllib.error.HTTPError as error:
            return error.code, error.read(), error.headers.get("Content-Type", "")

    def test_shell_loads_the_mathjax_loader(self):
        html = self.viewer.render("P")["html"]
        self.assertIn('<script src="/__static/mathjax-loader.js"></script>', html)

    def test_shell_omits_the_loader_without_mathjax(self):
        viewer = Viewer(self.tmp / "root", StubClient(),
                        Store(self.tmp / "cache2"),
                        "https://wikibase.ronzz.org")
        self.assertNotIn("/__static/mathjax-loader.js", viewer.render("P")["html"])

    def test_loader_is_served(self):
        status, body, content_type = self.get("/__static/mathjax-loader.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", content_type)
        self.assertIn(b"/__static/mathjax/tex-chtml.js", body)
        self.assertIn(b"['$', '$']", body)
        self.assertIn(b"['$$', '$$']", body)

    def test_mathjax_asset_is_served(self):
        status, body, content_type = self.get("/__static/mathjax/tex-chtml.js")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"/* mjx */")
        self.assertIn("javascript", content_type)

    def test_font_is_served_with_its_type(self):
        status, body, content_type = self.get("/__static/mathjax/fonts/x.woff2")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"font")
        self.assertEqual(content_type, "font/woff2")

    def test_static_traversal_is_rejected(self):
        status, _, _ = self.get("/__static/mathjax/%2e%2e/secret")
        self.assertEqual(status, 404)

    def test_missing_asset(self):
        status, _, _ = self.get("/__static/mathjax/nope.js")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
