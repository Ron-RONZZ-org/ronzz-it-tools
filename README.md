# opencode-auto-ops artifacts (manifest branch)

This orphan branch holds `manifest.json`: the approved shared artifact index
for `opencode-auto-ops` workstations. Release assets live in this repository's
Releases, tagged `freecad-<version>` and `freecad-ai-<shortsha>`.

Do not edit by hand; use
`tools/admin-tools/opencode-auto-ops/server/artifact-publish.py` on the server.
Retention: latest + 1 previous release per kind.
