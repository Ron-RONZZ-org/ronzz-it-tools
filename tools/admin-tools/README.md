# admin-tools

Administrative tools that configure or operate ronzz.ORG machines from the
server. Each subdirectory is a self-contained admin tool with its own README
and runbook page.

Tools here may need root on a target machine; they must keep credentials out
of the repository, validate every remote argument, and log actions.

| Tool | What it does | Runbook |
|---|---|---|
| `opencode-auto-ops/` | Remote administration of ronzz.ORG workstations over a reverse SSH tunnel with a forced-command gateway | `RonzzIT:Runbook/OpenCodeAutoOps` |
| `mcp-auto-update/` | Deploys a freshly built MCP server image on `ronzz-linux-server-2` from its repository's CI: digest pin rewrite, health gate, rollback | `RonzzIT:Runbook/MCPAutoUpdate` |
