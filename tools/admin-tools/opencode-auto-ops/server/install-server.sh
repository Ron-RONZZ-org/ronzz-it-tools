#!/usr/bin/env bash
# install-server.sh — server-side setup for opencode-auto-ops reverse tunnels.
# Run as root on ronzz-linux-server-2 (or any server hosting the tunnel endpoint).
#
#   sudo ./install-server.sh --add-host ronzz-linux-libre=22001
#
# Idempotent. Creates the opencode-auto-ops-tunnel account, the restricted
# sshd Match block, the host/port registry, the server-side ops key, and
# installs /usr/local/bin/opencode-auto-ops.

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DRY_RUN=0
NO_NEXT_STEPS=0
ADD_HOSTS=()

usage() {
  printf '%s\n' \
    "Usage: sudo $0 [--dry-run] [--no-next-steps] [--add-host NAME=PORT ...]" \
    "" \
    "Server-side setup for opencode-auto-ops reverse tunnels."
}

die() { printf 'install-server: %s\n' "$1" >&2; exit "${2:-1}"; }
say() { printf 'install-server: %s\n' "$1"; }
run() {
  printf '+ %s\n' "$*"
  [ "$DRY_RUN" = 1 ] || "$@"
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --no-next-steps) NO_NEXT_STEPS=1; shift ;;
    --add-host)
      [ "$#" -ge 2 ] || die "--add-host needs NAME=PORT"
      ADD_HOSTS+=("$2"); shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown argument: $1" ;;
  esac
done

[ "$(id -u)" -eq 0 ] || die "must run as root"
command -v sshd >/dev/null 2>&1 || die "sshd is not installed"
command -v ssh-keygen >/dev/null 2>&1 || die "ssh-keygen is not installed"

TUNNEL_USER="opencode-auto-ops-tunnel"
CONFIG_DIR="/etc/opencode-auto-ops"
HOSTS_CONF="$CONFIG_DIR/hosts.conf"
KNOWN_HOSTS="$CONFIG_DIR/known_hosts"
OPS_PUBKEY="$CONFIG_DIR/ops_key.pub"
UBUNTU_HOME="/home/ubuntu"
OPS_KEY="$UBUNTU_HOME/.ssh/opencode_auto_ops_ed25519"
SSHD_DROPIN="/etc/ssh/sshd_config.d/60-opencode-auto-ops-tunnel.conf"
WRAPPER_DEST="/usr/local/bin/opencode-auto-ops"
WRAPPER_SRC="$SCRIPT_DIR/opencode-auto-ops"

[ -f "$WRAPPER_SRC" ] || die "wrapper source not found: $WRAPPER_SRC"

write_file() {
  local dest="$1" mode="$2" owner="$3" group="$4" content="$5"
  if [ -f "$dest" ] && [ "$(cat "$dest")" = "$content" ]; then
    say "unchanged $dest"
    return 0
  fi
  if [ "$DRY_RUN" = 1 ]; then
    say "[dry-run] would write $dest"
    return 0
  fi
  local tmp="${dest}.tmp.$$"
  printf '%s\n' "$content" > "$tmp"
  chmod "$mode" "$tmp"
  chown "$owner:$group" "$tmp"
  mv -f "$tmp" "$dest"
  say "wrote $dest"
}

# --- tunnel account --------------------------------------------------------
if getent passwd "$TUNNEL_USER" >/dev/null 2>&1; then
  say "account $TUNNEL_USER exists"
else
  run useradd --system --home-dir "/var/lib/$TUNNEL_USER" --shell /usr/sbin/nologin --comment "opencode-auto-ops reverse tunnel" "$TUNNEL_USER"
fi
run install -d -m 0755 -o "$TUNNEL_USER" -g "$TUNNEL_USER" "/var/lib/$TUNNEL_USER"
run install -d -m 0700 -o "$TUNNEL_USER" -g "$TUNNEL_USER" "/var/lib/$TUNNEL_USER/.ssh"
if [ ! -f "/var/lib/$TUNNEL_USER/.ssh/authorized_keys" ]; then
  run install -m 0600 -o "$TUNNEL_USER" -g "$TUNNEL_USER" /dev/null "/var/lib/$TUNNEL_USER/.ssh/authorized_keys"
fi

# --- config directory and host registry ------------------------------------
run install -d -m 0755 -o root -g root "$CONFIG_DIR"
if [ ! -f "$HOSTS_CONF" ]; then
  write_file "$HOSTS_CONF" 0644 root root "# opencode-auto-ops workstation registry: <host> <tunnel-loopback-port>"
fi
for entry in "${ADD_HOSTS[@]:-}"; do
  [ -n "$entry" ] || continue
  [[ "$entry" == *=* ]] || die "--add-host expects NAME=PORT: $entry"
  hname="${entry%%=*}"; hport="${entry#*=}"
  [[ "$hname" =~ ^[a-z0-9][a-z0-9._-]*$ ]] || die "invalid host name: $hname"
  [[ "$hport" =~ ^[0-9]{1,5}$ ]] || die "invalid port: $hport"
  if grep -Eq "^[[:space:]]*$hname[[:space:]]+" "$HOSTS_CONF"; then
    if awk -v h="$hname" -v p="$hport" '$1==h && $2==p {ok=1} END{exit !ok}' "$HOSTS_CONF"; then
      say "host $hname -> $hport already registered"
    else
      die "host $hname already registered with a different port; edit $HOSTS_CONF"
    fi
  else
    if [ "$DRY_RUN" = 1 ]; then
      say "[dry-run] would register $hname $hport"
    else
      printf '%s %s\n' "$hname" "$hport" >> "$HOSTS_CONF"
      say "registered $hname -> $hport"
    fi
  fi
done
if [ ! -f "$KNOWN_HOSTS" ]; then
  run install -m 0644 -o root -g root /dev/null "$KNOWN_HOSTS"
fi

# --- sshd Match block for the tunnel account ------------------------------
SSHD_CONTENT="# Managed by ronzz-it-tools tools/admin-tools/opencode-auto-ops/server/install-server.sh
Match User $TUNNEL_USER
    PasswordAuthentication no
    KbdInteractiveAuthentication no
    PubkeyAuthentication yes
    AllowTcpForwarding remote
    AllowAgentForwarding no
    X11Forwarding no
    PermitTTY no
    ForceCommand /bin/false
    # Reap dead tunnel sessions quickly (30 s) so a stale session cannot hold
    # the loopback listen port and block the workstation's reconnect.
    ClientAliveInterval 10
    ClientAliveCountMax 3"
if [ -f "$SSHD_DROPIN" ] && [ "$(cat "$SSHD_DROPIN")" = "$SSHD_CONTENT" ]; then
  say "unchanged $SSHD_DROPIN"
else
  if [ "$DRY_RUN" = 1 ]; then
    say "[dry-run] would write $SSHD_DROPIN"
  else
    backup=""
    if [ -f "$SSHD_DROPIN" ]; then
      backup="${SSHD_DROPIN}.bak.$$"
      cp -p "$SSHD_DROPIN" "$backup"
    fi
    printf '%s\n' "$SSHD_CONTENT" > "$SSHD_DROPIN"
    chmod 0644 "$SSHD_DROPIN"; chown root:root "$SSHD_DROPIN"
    if ! sshd -t; then
      if [ -n "$backup" ]; then mv -f "$backup" "$SSHD_DROPIN"; else rm -f "$SSHD_DROPIN"; fi
      die "sshd -t failed after writing $SSHD_DROPIN; restored previous state"
    fi
    [ -z "$backup" ] || rm -f "$backup"
    say "wrote $SSHD_DROPIN"
  fi
fi
if [ "$DRY_RUN" != 1 ] && command -v systemctl >/dev/null 2>&1; then
  systemctl reload ssh 2>/dev/null || systemctl reload sshd 2>/dev/null || true
fi
if [ "$DRY_RUN" != 1 ]; then
  alive="$(sshd -T -C user="$TUNNEL_USER",host=localhost,addr=127.0.0.1 2>/dev/null \
    | awk '$1=="clientaliveinterval"{i=$2} $1=="clientalivecountmax"{c=$2} END{print i"/"c}')"
  if [ "$alive" = "10/3" ]; then
    say "tunnel session keepalive effective: ClientAliveInterval 10, ClientAliveCountMax 3"
  else
    say "warning: sshd reports ClientAliveInterval/CountMax $alive for $TUNNEL_USER (expected 10/3)"
  fi
fi

# --- server ops key (server -> workstation opencode-auto-ops) -------------
if [ ! -f "$OPS_KEY" ]; then
  run install -d -m 0700 -o ubuntu -g ubuntu "$UBUNTU_HOME/.ssh"
  if [ "$DRY_RUN" = 1 ]; then
    say "[dry-run] would generate $OPS_KEY"
  else
    runuser -u ubuntu -- ssh-keygen -q -t ed25519 -N "" -C "opencode-auto-ops server ops key" -f "$OPS_KEY"
    say "generated $OPS_KEY"
  fi
else
  say "ops key exists: $OPS_KEY"
fi
if [ -f "$OPS_KEY.pub" ]; then
  if [ "$DRY_RUN" = 1 ]; then
    say "[dry-run] would copy $OPS_KEY.pub -> $OPS_PUBKEY"
  else
    install -m 0644 -o root -g root "$OPS_KEY.pub" "$OPS_PUBKEY"
    say "ops public key: $OPS_PUBKEY"
  fi
fi

# --- server-side wrapper ---------------------------------------------------
if [ -f "$WRAPPER_DEST" ] && cmp -s "$WRAPPER_SRC" "$WRAPPER_DEST"; then
  say "unchanged $WRAPPER_DEST"
else
  if [ "$DRY_RUN" = 1 ]; then
    say "[dry-run] would install $WRAPPER_DEST"
  else
    install -m 0755 -o root -g root "$WRAPPER_SRC" "$WRAPPER_DEST"
    say "installed $WRAPPER_DEST"
  fi
fi

# --- tunnel health check + timer -------------------------------------------
HEALTH_SRC="$SCRIPT_DIR/health-check.sh"
HEALTH_DEST="/usr/local/libexec/opencode-auto-ops/health-check"
[ -f "$HEALTH_SRC" ] || die "health-check source not found: $HEALTH_SRC"
if [ -f "$HEALTH_DEST" ] && cmp -s "$HEALTH_SRC" "$HEALTH_DEST"; then
  say "unchanged $HEALTH_DEST"
else
  if [ "$DRY_RUN" = 1 ]; then
    say "[dry-run] would install $HEALTH_DEST"
  else
    install -d -m 0755 -o root -g root /usr/local/libexec/opencode-auto-ops
    install -m 0755 -o root -g root "$HEALTH_SRC" "$HEALTH_DEST"
    say "installed $HEALTH_DEST"
  fi
fi

HEALTH_SERVICE="[Unit]
Description=opencode-auto-ops tunnel health check

[Service]
Type=oneshot
ExecStart=$HEALTH_DEST"
if [ -f /etc/systemd/system/opencode-auto-ops-health.service ] \
    && [ "$(cat /etc/systemd/system/opencode-auto-ops-health.service)" = "$HEALTH_SERVICE" ]; then
  say "unchanged /etc/systemd/system/opencode-auto-ops-health.service"
else
  if [ "$DRY_RUN" = 1 ]; then
    say "[dry-run] would write /etc/systemd/system/opencode-auto-ops-health.service"
  else
    printf '%s\n' "$HEALTH_SERVICE" > /etc/systemd/system/opencode-auto-ops-health.service
    chmod 0644 /etc/systemd/system/opencode-auto-ops-health.service
    chown root:root /etc/systemd/system/opencode-auto-ops-health.service
    say "wrote /etc/systemd/system/opencode-auto-ops-health.service"
  fi
fi

HEALTH_TIMER="[Unit]
Description=Periodic opencode-auto-ops tunnel health check

[Timer]
OnBootSec=60
OnUnitActiveSec=300
AccuracySec=30s
Unit=opencode-auto-ops-health.service

[Install]
WantedBy=timers.target"
if [ -f /etc/systemd/system/opencode-auto-ops-health.timer ] \
    && [ "$(cat /etc/systemd/system/opencode-auto-ops-health.timer)" = "$HEALTH_TIMER" ]; then
  say "unchanged /etc/systemd/system/opencode-auto-ops-health.timer"
else
  if [ "$DRY_RUN" = 1 ]; then
    say "[dry-run] would write /etc/systemd/system/opencode-auto-ops-health.timer"
  else
    printf '%s\n' "$HEALTH_TIMER" > /etc/systemd/system/opencode-auto-ops-health.timer
    chmod 0644 /etc/systemd/system/opencode-auto-ops-health.timer
    chown root:root /etc/systemd/system/opencode-auto-ops-health.timer
    say "wrote /etc/systemd/system/opencode-auto-ops-health.timer"
  fi
fi
if [ "$DRY_RUN" != 1 ] && command -v systemctl >/dev/null 2>&1; then
  systemctl daemon-reload
  systemctl enable --now opencode-auto-ops-health.timer
fi

if [ "$DRY_RUN" = 1 ]; then
  say "dry run complete"
  exit 0
fi

if [ "$NO_NEXT_STEPS" != 1 ]; then
cat <<EOF

Server-side setup complete.

Next steps:
1. Copy the ops public key into the ronzz-it-tools checkout:
     cat $OPS_KEY.pub > tools/admin-tools/opencode-auto-ops/ops_key.pub
2. Run tools/admin-tools/opencode-auto-ops/workstation/install-workstation.sh
   on each workstation as root.
3. On the server, register the workstation's two printed public keys:
     sudo $(dirname "$0")/register-workstation.sh \\
       --host <host> --port <port> \\
       --tunnel-pubkey <file> --ops-host-key <file>
EOF
fi
