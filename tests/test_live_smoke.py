"""Live smoke test against the real wiki. Opt-in:

    WIKI_LIVE=1 python3 -m unittest tests.test_live_smoke -v

It renders three mirror pages through wikibase.ronzz.org and checks that
(a) parser functions are expanded, (b) a second render performs zero API
calls, and (c) stylesheets are cached locally.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))

from wv.client import WikiClient   # noqa: E402
from wv.store import Store         # noqa: E402
from wv.viewer import Viewer       # noqa: E402

MIRROR = Path(os.environ.get(
    "WIKITEXT_ROOT",
    "~/shared-ronzz-nextcloud/docs/IT/ronzz-it-runbooks/wikitext")).expanduser()

PAGES = ["Runbook/Nvim", "Wikibase/Reference", "Log/Letter/2026-11"]


@unittest.skipUnless(os.environ.get("WIKI_LIVE") == "1", "set WIKI_LIVE=1 to hit the wiki")
class LiveRenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not MIRROR.is_dir():
            raise unittest.SkipTest(f"mirror not found: {MIRROR}")
        cls.cache = Path(tempfile.mkdtemp())
        cls.client = WikiClient("https://wikibase.ronzz.org/api.php")
        cls.viewer = Viewer(MIRROR, cls.client, Store(cls.cache),
                            "https://wikibase.ronzz.org")

    def test_pages_render(self):
        for rel in PAGES:
            with self.subTest(page=rel):
                page = self.viewer.render(rel)
                self.assertFalse(page["cached"])
                self.assertIn("mw-parser-output", page["html"])
                self.assertGreater(len(page["html"]), 5000)
                self.assertTrue(list((self.cache / "css").glob("*.css")))

    def test_parser_function_is_expanded(self):
        page = self.viewer.render("Runbook/Nvim")
        body = page["html"].split('<div class="mw-parser-output">', 1)[1]
        self.assertNotIn("{{#content", body)
        self.assertNotIn("{{#", body.split("</div>")[0][:20000])

    def test_second_render_makes_no_api_calls(self):
        self.viewer.render("Runbook/Nvim")
        before = self.client.calls
        page = self.viewer.render("Runbook/Nvim")
        self.assertTrue(page["cached"])
        self.assertEqual(self.client.calls, before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
