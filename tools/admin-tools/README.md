# admin-tools

Administrative tools that configure or operate ronzz.ORG machines from the
server. Each subdirectory is a self-contained admin tool with its own README
and runbook page.

Tools here may need root on a target machine; they must keep credentials out
of the repository, validate every remote argument, and log actions.

| Tool | What it does | Runbook |
|---|---|---|
| `opencode-auto-ops/` | Remote administration of ronzz.ORG workstations over a reverse SSH tunnel with a forced-command gateway | `RonzzIT:Runbook/OpenCodeAutoOps` |
