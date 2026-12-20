#!/bin/bash
# Install the MCP auto-update deploy tooling on this host.
#
#   sudo ./install.sh --key /path/to/mcp-deploy.pub [--user ubuntu]
#
# Installs:
#   /usr/local/sbin/mcp-deploy         container image deploy (pull, pin, up, health, rollback)
#   /usr/local/sbin/mcp-deploy-ssh     forced command wrapper for the CI SSH key
#   /usr/local/sbin/mcp-deploy-freecad git-based deploy for the freecad-mcp unit
#   /etc/mcp-deploy/services.conf      allowlist of deployable MCP services
#
# and adds the given public key to the user's authorized_keys with the forced
# command, so the CI key can only run the deploy tooling.

set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
KEY=""
USER_NAME="ubuntu"

usage() {
	echo "usage: install.sh --key <public-key-path> [--user <name>]" >&2
	exit 2
}

while [ "$#" -gt 0 ]; do
	case "$1" in
	--key)
		KEY="${2:-}"
		shift 2
		;;
	--user)
		USER_NAME="${2:-}"
		shift 2
		;;
	-h | --help) usage ;;
	*) echo "unknown argument: $1" >&2; usage ;;
	esac
done

[ -n "$KEY" ] || usage
[ -f "$KEY" ] || { echo "public key not found: $KEY" >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)" >&2; exit 1; }

install -m 0755 "$SRC_DIR/mcp-deploy" /usr/local/sbin/mcp-deploy
install -m 0755 "$SRC_DIR/mcp-deploy-ssh" /usr/local/sbin/mcp-deploy-ssh
install -m 0755 "$SRC_DIR/mcp-deploy-freecad" /usr/local/sbin/mcp-deploy-freecad
install -d -m 0755 /etc/mcp-deploy
install -m 0644 "$SRC_DIR/services.conf" /etc/mcp-deploy/services.conf

AUTH_KEYS="$(getent passwd "$USER_NAME" | cut -d: -f6)/.ssh/authorized_keys"
install -d -m 0700 -o "$USER_NAME" -g "$USER_NAME" "$(dirname "$AUTH_KEYS")"
touch "$AUTH_KEYS"
chown "$USER_NAME:$USER_NAME" "$AUTH_KEYS"
chmod 0600 "$AUTH_KEYS"

# Replace any earlier entry for this key, then add the forced-command one.
KEY_BLOB="$(awk '{print $2}' "$KEY")"
python3 - "$AUTH_KEYS" "$KEY_BLOB" <<'PY'
import sys

path, blob = sys.argv[1], sys.argv[2]
with open(path, encoding="utf-8") as handle:
    lines = handle.readlines()
kept = [line for line in lines if blob not in line]
# sudo strips SSH_ORIGINAL_COMMAND, so the forced command hands the requested
# command to the wrapper as an argument instead.
entry = (
    'command="sudo -n /usr/local/sbin/mcp-deploy-ssh \\"$SSH_ORIGINAL_COMMAND\\"",'
    "restrict ssh-ed25519 " + blob + " mcp-deploy@github-actions\n"
)
with open(path, "w", encoding="utf-8") as handle:
    handle.writelines(kept)
    handle.write(entry)
print("authorized_keys updated")
PY

echo "installed:"
echo "  /usr/local/sbin/mcp-deploy"
echo "  /usr/local/sbin/mcp-deploy-ssh"
echo "  /usr/local/sbin/mcp-deploy-freecad"
echo "  /etc/mcp-deploy/services.conf"
echo "authorized_keys entry for $USER_NAME:"
grep -c "mcp-deploy@github-actions" "$AUTH_KEYS" | sed 's/^/  entries: /'
