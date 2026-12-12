"""wikitext-view: render local MediaWiki wikitext the way the wiki renders it.

Every ``.wiki`` file is parsed by the live wiki itself (``action=parse`` under
a ``Sandbox:<path>`` title) and served on 127.0.0.1, so the browser shows the
page with templates, parser functions and maths expanded.  Read-only and
anonymous: no credentials are used or needed.
"""

import argparse
import os
import sys
from pathlib import Path

from wv.client import WikiClient
from wv.errors import WikitextViewError
from wv.server import make_server, write_pidfile
from wv.store import Store
from wv.viewer import Viewer

DEFAULT_API = "https://wikibase.ronzz.org/api.php"
DEFAULT_SERVER = "https://wikibase.ronzz.org"
DEFAULT_ROOT = "."
DEFAULT_PORT = 8737
DEFAULT_CACHE = os.environ.get("WIKITEXT_CACHE", "~/.cache/wikitext-view")
DEFAULT_MATHJAX = str(Path(__file__).resolve().parent / "wv" / "vendor" / "mathjax")


def build_viewer(args: argparse.Namespace) -> Viewer:
    client = WikiClient(api_url=args.api, offline=args.offline)
    store = Store(Path(os.path.expanduser(args.cache_dir)))
    return Viewer(Path(os.path.expanduser(args.root)), client, store, args.server,
                  mathjax_dir=args.mathjax_dir)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Serve rendered local wikitext on 127.0.0.1.",
        epilog="Point a browser at http://127.0.0.1:<port>/ to browse the tree.")
    parser.add_argument("--root", default=os.environ.get("WIKITEXT_ROOT", DEFAULT_ROOT),
                        help="default directory containing the .wiki tree (default: cwd)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--api", default=os.environ.get("WIKI_API", DEFAULT_API))
    parser.add_argument("--server", default=os.environ.get("WIKI_SERVER", DEFAULT_SERVER),
                        help="wiki origin used to absolutise links and stylesheets")
    parser.add_argument("--cache-dir", default=DEFAULT_CACHE)
    parser.add_argument("--mathjax-dir",
                        default=os.environ.get("WVIEW_MATHJAX", DEFAULT_MATHJAX),
                        help="installed MathJax tree served at /__static/mathjax/")
    parser.add_argument("--pidfile", default=None,
                        help="write the server PID here (used by the wview wrapper)")
    parser.add_argument("--offline", action="store_true",
                        help="serve cached renders only; never call the wiki")
    args = parser.parse_args(argv)

    viewer = build_viewer(args)
    if not viewer.mathjax:
        print(f"warning: MathJax not found at {viewer.mathjax_dir}; TeX math "
              "will render as raw text. Run tools/install-mathjax.sh.",
              file=sys.stderr)
    server = make_server(viewer, args.port)
    write_pidfile(Path(os.path.expanduser(args.pidfile)) if args.pidfile else None)

    print(f"wikitext-view: {len(viewer.list_pages())} pages from {viewer.root}",
          file=sys.stderr)
    print(f"wikitext-view: http://127.0.0.1:{args.port}/", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("wikitext-view: stopped", file=sys.stderr)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except WikitextViewError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(1)
