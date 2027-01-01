# MCP auto-update

Deploys a new build of the MCP servers that run on `ronzz-linux-server-2`
when a commit lands on the default branch of their repository.

## How a deployment happens

```
commit on Forgejo (source of truth)
  → Forgejo push mirror → GitHub mirror (runs the Actions workflow)
  → workflow publishes ghcr.io/<org>/<repo>:sha-<commit>
  → workflow's deploy job SSHes to this host
  → forced command: sudo mcp-deploy-ssh "mcp-deploy <group> sha-<commit>"
  → mcp-deploy pulls the image, rewrites the compose pin to the digest,
    recreates only the affected service, waits for health, rolls back on failure
```

The `sha-` tag is what ties a running container to a commit: the image
carries `org.opencontainers.image.revision`, and the compose pin is the
image's digest, so `docker inspect <container>` names the exact commit that
is running.

## Files

| File | Purpose |
|---|---|
| `mcp-deploy` | container deploy: prune → pull → pin → `up -d --wait` → health → rollback |
| `mcp-deploy-ssh` | forced command of the CI key; checks the request against the allowlist |
| `mcp-deploy-freecad` | deploy of `freecad-mcp` (a git checkout + systemd unit, not a container) |
| `services.conf` | allowlist: which image, compose file and services each group may deploy |
| `install.sh` | installs the three scripts, the allowlist and the CI key |

## Install

```bash
ssh-keygen -t ed25519 -C "mcp-deploy@github-actions" -f ~/.ssh/mcp-deploy
scp ~/.ssh/mcp-deploy.pub <host>:/tmp/
ssh <host> 'cd /opt/opencode/home/rongzhou/repo/ronzz-it-tools/tools/admin-tools/mcp-auto-update && sudo ./install.sh --key /tmp/mcp-deploy.pub --user ubuntu'
```

The private key is stored as the `MCP_DEPLOY_SSH_KEY` secret of each MCP
repository; the public key lands in the deploy user's `authorized_keys` with

```
command="sudo -n /usr/local/sbin/mcp-deploy-ssh",restrict ssh-ed25519 …
```

so the key can only run the deploy tooling — never an arbitrary command.

## Allowlist

`/etc/mcp-deploy/services.conf` maps a group name to what it may deploy:

```
<group>|<image repository>|<compose file>|<services>
```

A CI job therefore says `mcp-deploy svg-mcp sha-345a9dc` and the host
decides the rest. Adding a service is one line; the CI job never names a
path.

## Repository side

Each MCP repository carries a `deploy` job next to its image job, gated on

- `vars.MCP_DEPLOY_ENABLED == 'true'`
- `vars.MCP_DEPLOY_HOST`, `vars.MCP_DEPLOY_USER`
- `secret.MCP_DEPLOY_SSH_KEY`

and it runs only for the default branch. The job is the same shape in every
repository:

```yaml
- name: Deploy to ronzz-linux-server-2
  env:
    SSH_PRIVATE_KEY: ${{ secrets.MCP_DEPLOY_SSH_KEY }}
    DEPLOY_HOST: ${{ vars.MCP_DEPLOY_HOST }}
    DEPLOY_USER: ${{ vars.MCP_DEPLOY_USER }}
    IMAGE: ghcr.io/ron-ronzz-org/<repo>
    TAG: sha-${{ github.sha }}
  run: |
    … ssh … "mcp-deploy <group> ${TAG}"
```

## Gotchas this tooling exists to avoid

- **A pin rewrite that matches nothing fails silently.** The compose pin is
  written in two shapes (`repo:tag@sha256:…` and `repo@sha256:…`); a `sed`
  pattern matching only one of them reports success and changes nothing.
  `mcp-deploy` matches both and then asserts the digest is in the file.
- **The compose project spans every compose file of its directory** (the `mcp` project at `/opt/mcp` is one file; the retired `openwebui` project carried four). `docker compose up` with only
  one of them changes the project's definition; `mcp-deploy` always passes
  the full set.
- **A digest pin cannot be updated by `docker compose pull`.** The pin has
  to be rewritten to the new digest first.
- **Every deploy leaves the replaced image behind.** The disk hit 100 %
  during a pull on 2027-01-01 because nothing pruned them. `mcp-deploy`
  now prunes all unused images and build cache under a host-wide `flock`
  (`/run/lock/mcp-deploy.lock`): before the pull when free space is below
  `DEPLOY_MIN_FREE_KB` (3 GiB default; it fails loudly if still short), and
  after every successful deploy (`docker image prune -af`, volumes never
  touched). A rollback therefore re-pulls the previous digest from ghcr.
- **A push mirror to GitHub must use the SSH user `git`.** With
  `ssh://github.com/…` git logs in as the local user and GitHub rejects the
  deploy key; the address has to be `ssh://git@github.com/…`.
