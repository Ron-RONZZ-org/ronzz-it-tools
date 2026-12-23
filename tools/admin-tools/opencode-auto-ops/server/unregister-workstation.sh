#!/usr/bin/env bash
# unregister-workstation.sh — remove a workstation registration from the
# server: its hosts.conf line, its tunnel public key line in authorized_keys
# and its loopback ops-sshd host key pin in known_hosts.
#
#   sudo ./unregister-workstation.sh --host ronzz-linux-libre
#
# The workstation itself is not touched (stop/disable its tunnel service
# there). Use this to drop a stale or renamed registration.

set -euo pipefail

CONFIG_DIR="${OPENCODE_AUTO_OPS_CONFIG_DIR:-/etc/opencode-auto-ops}"
TUNNEL_USER="${OPENCODE_AUTO_OPS_TUNNEL_USER:-opencode-auto-ops-tunnel}"
AUTH_KEYS="${OPENCODE_AUTO_OPS_AUTH_KEYS:-/var/lib/$TUNNEL_USER/.ssh/authorized_keys}"
HOSTS_CONF="${OPENCODE_AUTO_OPS_HOSTS_CONF:-$CONFIG_DIR/hosts.conf}"
KNOWN_HOSTS="${OPENCODE_AUTO_OPS_KNOWN_HOSTS:-$CONFIG_DIR/known_hosts}"

HOST=""

usage() {
  printf '%s\n' \
    "Usage: sudo $0 --host NAME" \
    "" \
    "Remove a workstation from hosts.conf, authorized_keys and known_hosts."
}
die() { printf 'unregister-workstation: %s\n' "$1" >&2; exit "${2:-1}"; }

while [ "$#" -gt 0 ]; do
  case "$1" in
    --host) HOST="${2:-}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown argument: $1" ;;
  esac
done

[ "$(id -u)" -eq 0 ] || die "must run as root"
[ -n "$HOST" ] || { usage; exit 2; }
[[ "$HOST" =~ ^[a-z0-9][a-z0-9._-]*$ ]] || die "invalid host name: $HOST"
[ -r "$HOSTS_CONF" ] || die "missing $HOSTS_CONF"

line="$(awk -v h="$HOST" '/^[[:space:]]*#/ || NF < 2 {next} $1 == h {print $1, $2; exit}' "$HOSTS_CONF")"
[ -n "$line" ] || die "host $HOST is not registered in $HOSTS_CONF"
port="${line#* }"
[[ "$port" =~ ^[0-9]{1,5}$ ]] || die "invalid port for $HOST: $port"

tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT

if [ -f "$AUTH_KEYS" ]; then
  awk -v c="$HOST-tunnel" '$NF != c {print}' "$AUTH_KEYS" > "$tmp"
  owner="$(stat -c '%u:%g' "$AUTH_KEYS")"
  install -m 0600 -o "${owner%%:*}" -g "${owner##*:}" "$tmp" "$AUTH_KEYS"
fi
if [ -f "$KNOWN_HOSTS" ]; then
  awk -v p="[127.0.0.1]:$port" '$1 != p {print}' "$KNOWN_HOSTS" > "$tmp"
  install -m 0644 -o root -g root "$tmp" "$KNOWN_HOSTS"
fi
awk -v h="$HOST" '/^[[:space:]]*#/ {print; next} NF >= 2 && $1 == h {next} {print}' "$HOSTS_CONF" > "$tmp"
install -m 0644 -o root -g root "$tmp" "$HOSTS_CONF"

printf 'unregistered %s (port %s): removed hosts.conf line, authorized_keys line, known_hosts entry\n' "$HOST" "$port"
