#!/usr/bin/env bash
# health-check.sh — check that every managed workstation's reverse-tunnel
# loopback port is listening, record last up/down transitions, log changes.
#
#   sudo /usr/local/libexec/opencode-auto-ops/health-check
#
# Reads /etc/opencode-auto-ops/hosts.conf, writes state to
# /run/opencode-auto-ops-health/<host> (status/port/up_since/down_since/
# last_ok), logs up/down transitions with logger tag opencode-auto-ops-health,
# and exits non-zero when any host is down (so the systemd unit is failed).
# Environment overrides (HOSTS_CONF, STATE_DIR, PROC_NET_TCP) exist for tests.

set -euo pipefail

HOSTS_CONF="${HOSTS_CONF:-/etc/opencode-auto-ops/hosts.conf}"
STATE_DIR="${STATE_DIR:-/run/opencode-auto-ops-health}"
PROC_NET_TCP="${PROC_NET_TCP:-/proc/net/tcp}"
LOG_TAG="${LOG_TAG:-opencode-auto-ops-health}"

die() { printf '%s: %s\n' "$LOG_TAG" "$1" >&2; exit 2; }
say() { printf '%s\n' "$*"; }
log() {
  if command -v logger >/dev/null 2>&1; then
    logger -t "$LOG_TAG" -- "$*" || true
  fi
}

[ -r "$HOSTS_CONF" ] || die "host registry not found: $HOSTS_CONF"
[ -r "$PROC_NET_TCP" ] || die "TCP table not readable: $PROC_NET_TCP"
mkdir -p "$STATE_DIR"
chmod 0755 "$STATE_DIR"

now="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

# /proc/net/tcp: field 2 is HEX_IP:HEX_PORT of the local address, field 4 is
# the socket state (0A = LISTEN). Ports are compared in uppercase hex.
LISTEN_HEX="$(awk 'NR > 1 && $4 == "0A" { split($2, a, ":"); print a[2] }' "$PROC_NET_TCP" | sort -u)"
state_field() {
  local file="$1" key="$2"
  awk -F= -v k="$key" '$1 == k { print $2; exit }' "$file" 2>/dev/null || true
}

down=0
while read -r host port _rest; do
  case "${host:-}" in ''|'#'*) continue ;; esac
  [[ "$port" =~ ^[0-9]{1,5}$ ]] || die "invalid port for host $host: $port"
  hex="$(printf '%04X' "$((10#${port}))")"
  state_file="$STATE_DIR/$host"
  prev="down"
  [ -f "$state_file" ] && prev="$(state_field "$state_file" status)"
  [ -n "$prev" ] || prev="down"
  if printf '%s\n' "$LISTEN_HEX" | grep -qx "$hex"; then
    up_since=""
    [ "$prev" = "up" ] && up_since="$(state_field "$state_file" up_since)"
    [ -n "$up_since" ] || up_since="$now"
    printf 'status=up\nport=%s\nup_since=%s\ndown_since=\nlast_ok=%s\n' \
      "$port" "$up_since" "$now" > "$state_file"
    [ "$prev" = "up" ] || log "host=$host port=$port status=up"
    say "OK   $host port=$port up since $up_since"
  else
    down_since=""
    [ "$prev" = "down" ] && down_since="$(state_field "$state_file" down_since)"
    [ -n "$down_since" ] || down_since="$now"
    printf 'status=down\nport=%s\nup_since=\ndown_since=%s\nlast_ok=\n' \
      "$port" "$down_since" > "$state_file"
    [ "$prev" = "down" ] || log "host=$host port=$port status=down"
    say "DOWN $host port=$port down since $down_since"
    down=1
  fi
done < "$HOSTS_CONF"

exit "$down"
