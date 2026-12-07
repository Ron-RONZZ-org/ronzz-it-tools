"""Offline unit tests: no network, no wiki, no credentials.

Run with:  python3 -m unittest discover -s tests -v
"""

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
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

    def test_internal_link_goes_local(self):
        out = self.viewer.rewrite_links('<a href="/wiki/RonzzIT:Runbook/A">x</a>')
        self.assertIn('href="/Runbook/A.wiki"', out)
        self.assertNotIn("target=", out)

    def test_sandbox_relative_link_goes_local(self):
        out = self.viewer.rewrite_links('<a href="/wiki/Sandbox:Runbook/A">x</a>')
        self.assertIn('href="/Runbook/A.wiki"', out)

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
        self.assertEqual(json.loads(body)["v"], digest_of(b"# x"))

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
