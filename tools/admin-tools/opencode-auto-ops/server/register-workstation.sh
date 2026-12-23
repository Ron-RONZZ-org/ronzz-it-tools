#!/usr/bin/env bash
# register-workstation.sh — register a workstation's tunnel public key and its
# loopback ops-sshd host public key with the server tunnel endpoint.
# Run as root on the server after running install-workstation.sh on the host.
#
#   sudo ./register-workstation.sh --host ronzz-linux-libre --port 22001 \
#       --tunnel-pubkey /path/tunnel_ed25519.pub \
#       --ops-host-key /path/ssh_host_opencode_auto_ops_ed25519.pub

set -euo pipefail

TUNNEL_USER="opencode-auto-ops-tunnel"
AUTH_KEYS="${OPENCODE_AUTO_OPS_AUTH_KEYS:-/var/lib/$TUNNEL_USER/.ssh/authorized_keys}"
HOSTS_CONF="${OPENCODE_AUTO_OPS_HOSTS_CONF:-/etc/opencode-auto-ops/hosts.conf}"
KNOWN_HOSTS="${OPENCODE_AUTO_OPS_KNOWN_HOSTS:-/etc/opencode-auto-ops/known_hosts}"

HOST=""; PORT=""; TUNNEL_PUB=""; OPS_HOST_PUB=""

usage() {
  sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'
}
die() { printf 'register-workstation: %s\n' "$1" >&2; exit "${2:-1}"; }

while [ "$#" -gt 0 ]; do
  case "$1" in
    --host) HOST="${2:-}"; shift 2 ;;
    --port) PORT="${2:-}"; shift 2 ;;
    --tunnel-pubkey) TUNNEL_PUB="${2:-}"; shift 2 ;;
    --ops-host-key) OPS_HOST_PUB="${2:-}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown argument: $1" ;;
  esac
done

[ "$(id -u)" -eq 0 ] || die "must run as root"
[ -n "$HOST" ] && [ -n "$PORT" ] && [ -n "$TUNNEL_PUB" ] && [ -n "$OPS_HOST_PUB" ] || { usage; exit 2; }
[[ "$HOST" =~ ^[a-z0-9][a-z0-9._-]*$ ]] || die "invalid host name: $HOST"
[[ "$PORT" =~ ^[0-9]{1,5}$ ]] || die "invalid port: $PORT"
[ -r "$TUNNEL_PUB" ] || die "tunnel public key not readable: $TUNNEL_PUB"
[ -r "$OPS_HOST_PUB" ] || die "ops host key not readable: $OPS_HOST_PUB"
[ -f "$HOSTS_CONF" ] || die "missing $HOSTS_CONF (run install-server.sh first)"
awk -v h="$HOST" -v p="$PORT" '$1==h && $2==p {ok=1} END{exit !ok}' "$HOSTS_CONF" \
  || die "host $HOST is not registered as $PORT in $HOSTS_CONF"
other_host="$(awk -v h="$HOST" -v p="$PORT" '$1!=h && $2==p {print $1; exit}' "$HOSTS_CONF")"
[ -z "$other_host" ] || die "port $PORT is already assigned to host $other_host in $HOSTS_CONF"

extract_key() {
  local file="$1"
  awk 'NF >= 2 && $1 !~ /^#/ {print $1, $2; exit}' "$file"
}
key_comment() {
  local file="$1"
  awk 'NF >= 2 && $1 !~ /^#/ {c=""; for (i=3; i<=NF; i++) c = c (i>3 ? " " : "") $i; print c; exit}' "$file"
}
read -r t_type t_blob <<<"$(extract_key "$TUNNEL_PUB")"
read -r h_type h_blob <<<"$(extract_key "$OPS_HOST_PUB")"
[[ "$t_type" =~ ^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp[0-9]+)$ ]] || die "unsupported tunnel key type: $t_type"
[[ "$h_type" =~ ^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp[0-9]+)$ ]] || die "unsupported ops host key type: $h_type"
t_comment="$(key_comment "$TUNNEL_PUB")"
case "$t_comment" in
  "opencode-auto-ops tunnel "*)
    [ "$t_comment" = "opencode-auto-ops tunnel $HOST" ] \
      || die "tunnel public key comment '$t_comment' does not match host $HOST (expected 'opencode-auto-ops tunnel $HOST'); each workstation needs its own keypair"
    ;;
esac

install -d -m 0700 -o "$TUNNEL_USER" -g "$TUNNEL_USER" "$(dirname "$AUTH_KEYS")"
[ -f "$AUTH_KEYS" ] || install -m 0600 -o "$TUNNEL_USER" -g "$TUNNEL_USER" /dev/null "$AUTH_KEYS"
dup="$(awk -v blob="$t_blob" -v h="$HOST" 'index($0, blob) && $NF != h "-tunnel" {print $NF; exit}' "$AUTH_KEYS")"
[ -z "$dup" ] || die "tunnel public key is already registered to $dup; each workstation needs its own keypair (generate a new key on $HOST)"

tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
awk -v h="$HOST" -v blob="$t_blob" '$NF != h "-tunnel" && index($0, blob) == 0 {print}' "$AUTH_KEYS" > "$tmp"
printf 'restrict,port-forwarding,permitlisten="127.0.0.1:%s",command="/bin/false" %s %s %s-tunnel\n' \
  "$PORT" "$t_type" "$t_blob" "$HOST" >> "$tmp"
install -m 0600 -o "$TUNNEL_USER" -g "$TUNNEL_USER" "$tmp" "$AUTH_KEYS"

[ -f "$KNOWN_HOSTS" ] || install -m 0644 -o root -g root /dev/null "$KNOWN_HOSTS"
dup_host="$(awk -v blob="$h_blob" -v p="[127.0.0.1]:$PORT" 'index($0, blob) && $1 != p {print $1; exit}' "$KNOWN_HOSTS")"
[ -z "$dup_host" ] || die "ops-sshd host key is already registered for $dup_host; this workstation is likely a copy of another host (same /etc/ssh/ssh_host_opencode_auto_ops_ed25519 key). Remove /etc/ssh/ssh_host_opencode_auto_ops_ed25519* on $HOST and rerun its installer"
tmpk="$(mktemp)"
trap 'rm -f "$tmp" "$tmpk"' EXIT
awk -v p="[127.0.0.1]:$PORT" '$1 != p {print}' "$KNOWN_HOSTS" > "$tmpk"
printf '[127.0.0.1]:%s %s %s\n' "$PORT" "$h_type" "$h_blob" >> "$tmpk"
install -m 0644 -o root -g root "$tmpk" "$KNOWN_HOSTS"

printf 'registered %s tunnel port %s\n' "$HOST" "$PORT"
printf '  authorized_keys entry added; known_hosts entry [127.0.0.1]:%s added\n' "$PORT"
