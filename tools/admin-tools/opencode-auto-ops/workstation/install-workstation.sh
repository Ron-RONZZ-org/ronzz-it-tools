#!/usr/bin/env bash
# install-workstation.sh — install the opencode-auto-ops remote-admin side on a
# ronzz.ORG workstation. Run as root from a ronzz-it-tools checkout.
#
#   sudo ./install-workstation.sh [--dry-run]
#
# Creates the isolated opencode-auto-ops account, a loopback-only sshd on
# 127.0.0.1:2222, the forced-command gateway + root helper, and the reverse
# SSH tunnel service to ronzz-linux-server-2. When SSH access to the server
# exists (the normal case), it also registers this host's tunnel and ops-sshd
# public keys on the server automatically. The personal user (rongzhou) is
# never used to run these operations; managed files in its home are written
# by the root helper with ownership preserved.

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DRY_RUN=0
OPS_USER="opencode-auto-ops"
TARGET_USER="rongzhou"
HOST_NAME="$(hostname)"
SERVER_HOST="ronzz-linux-server-2"
TUNNEL_PORT="22001"
OPS_SSHD_PORT="2222"
SERVER_SSH_PORT="22"
TUNNEL_USER_ON_SERVER="opencode-auto-ops-tunnel"
OPS_PUBKEY_FILE="$SCRIPT_DIR/../ops_key.pub"
SERVER_HOST_KEY_FILE="$SCRIPT_DIR/../server/ssh_host_ed25519_key.pub"
SERVER_REPO="/opt/opencode/home/rongzhou/repo/ronzz-it-tools"
SSH_USER="${SUDO_USER:-$TARGET_USER}"
[ "$SSH_USER" != "root" ] || SSH_USER="$TARGET_USER"
SKIP_SERVER_REGISTER=0

usage() {
  sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
}
die() { printf 'install-workstation: %s\n' "$1" >&2; exit "${2:-1}"; }
say() { printf 'install-workstation: %s\n' "$1"; }
run() { printf '+ %s\n' "$*"; [ "$DRY_RUN" = 1 ] || "$@"; }

while [ "$#" -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --server-host) SERVER_HOST="${2:?--server-host needs a value}"; shift 2 ;;
    --tunnel-port) TUNNEL_PORT="${2:?--tunnel-port needs a value}"; shift 2 ;;
    --ops-sshd-port) OPS_SSHD_PORT="${2:?--ops-sshd-port needs a value}"; shift 2 ;;
    --target-user) TARGET_USER="${2:?--target-user needs a value}"; shift 2 ;;
    --host) HOST_NAME="${2:?--host needs a value}"; shift 2 ;;
    --ssh-user) SSH_USER="${2:?--ssh-user needs a value}"; shift 2 ;;
    --server-repo) SERVER_REPO="${2:?--server-repo needs a value}"; shift 2 ;;
    --skip-server-register) SKIP_SERVER_REGISTER=1; shift ;;
    --ops-pubkey) OPS_PUBKEY_FILE="${2:?--ops-pubkey needs a value}"; shift 2 ;;
    --server-host-key) SERVER_HOST_KEY_FILE="${2:?--server-host-key needs a value}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown argument: $1" ;;
  esac
done

[ "$(id -u)" -eq 0 ] || die "must run as root (use sudo)"
[[ "$HOST_NAME" =~ ^[a-z0-9][a-z0-9._-]*$ ]] || die "invalid host name: $HOST_NAME"
[[ "$SSH_USER" =~ ^[a-z_][a-z0-9_-]*$ ]] || die "invalid ssh user: $SSH_USER"
[[ "$SERVER_REPO" =~ ^[A-Za-z0-9._/@+-]+$ ]] || die "invalid server repo path: $SERVER_REPO"
[[ "$TUNNEL_PORT" =~ ^[0-9]{1,5}$ ]] || die "invalid tunnel port: $TUNNEL_PORT"
[[ "$OPS_SSHD_PORT" =~ ^[0-9]{1,5}$ ]] || die "invalid ops sshd port: $OPS_SSHD_PORT"
[[ "$SERVER_SSH_PORT" =~ ^[0-9]{1,5}$ ]] || die "invalid server SSH port: $SERVER_SSH_PORT"
[[ "$SERVER_HOST" =~ ^[A-Za-z0-9._-]+$ ]] || die "invalid server host: $SERVER_HOST"
[ -r "$OPS_PUBKEY_FILE" ] || die "ops public key not readable: $OPS_PUBKEY_FILE"
[ -r "$SERVER_HOST_KEY_FILE" ] || die "server host key not readable: $SERVER_HOST_KEY_FILE"

if [ ! -x /usr/sbin/sshd ]; then
  if [ "$DRY_RUN" = 1 ]; then
    say "[dry-run] would apt-get install openssh-server"
  else
    run env DEBIAN_FRONTEND=noninteractive apt-get update
    run env DEBIAN_FRONTEND=noninteractive apt-get install -y openssh-server
  fi
fi

for c in ssh ssh-keygen sshd sudo visudo systemctl git curl python3 awk install useradd usermod passwd getent ss; do
  command -v "$c" >/dev/null 2>&1 || die "required command not found: $c"
done

# The isolated ops account has no SSH config, so resolve the server hostname
# using the invoking SSH user's config (e.g. HostName -> public IP) and bake
# the effective target into the tunnel unit.
SSH_USER_HOME="$(getent passwd "$SSH_USER" | cut -d: -f6 || true)"
TUNNEL_SSH_HOST="$SERVER_HOST"
TUNNEL_SSH_PORT="$SERVER_SSH_PORT"
TUNNEL_SSH_JUMP=""
if [ -n "$SSH_USER_HOME" ] && [ -d "$SSH_USER_HOME" ] && command -v runuser >/dev/null 2>&1; then
  SSH_G="$(runuser -u "$SSH_USER" -- env HOME="$SSH_USER_HOME" ssh -G "$SERVER_HOST" 2>/dev/null || true)"
  resolved_host="$(awk '$1 == "hostname" {print $2; exit}' <<<"$SSH_G")"
  resolved_port="$(awk '$1 == "port" {print $2; exit}' <<<"$SSH_G")"
  resolved_jump="$(awk '$1 == "proxyjump" {print $2; exit}' <<<"$SSH_G")"
  [ -n "$resolved_host" ] && TUNNEL_SSH_HOST="$resolved_host"
  [ -n "$resolved_port" ] && TUNNEL_SSH_PORT="$resolved_port"
  if [ -n "$resolved_jump" ] && [ "$resolved_jump" != "none" ]; then
    TUNNEL_SSH_JUMP="$resolved_jump"
  fi
fi
[[ "$TUNNEL_SSH_HOST" =~ ^[A-Za-z0-9._:-]+$ ]] || die "invalid resolved tunnel host: $TUNNEL_SSH_HOST"
[[ "$TUNNEL_SSH_PORT" =~ ^[0-9]{1,5}$ ]] || die "invalid resolved tunnel port: $TUNNEL_SSH_PORT"
[[ -z "$TUNNEL_SSH_JUMP" || "$TUNNEL_SSH_JUMP" =~ ^[A-Za-z0-9._:@,+-]+$ ]] || die "invalid resolved tunnel proxyjump: $TUNNEL_SSH_JUMP"
if ! [[ "$TUNNEL_SSH_HOST" =~ ^[0-9.]+$ || "$TUNNEL_SSH_HOST" == *:* ]] \
    && ! getent hosts "$TUNNEL_SSH_HOST" >/dev/null 2>&1; then
  die "cannot resolve tunnel target '$TUNNEL_SSH_HOST' for $OPS_USER; pass --server-host with a resolvable hostname or configure HostName for $SSH_USER"
fi

read_key() { awk 'NF >= 2 && $1 !~ /^#/ {print $1 " " $2; exit}' "$1"; }
OPS_KEY_LINE="$(read_key "$OPS_PUBKEY_FILE")"
SERVER_KEY_LINE="$(read_key "$SERVER_HOST_KEY_FILE")"
[ -n "$OPS_KEY_LINE" ] || die "no key in $OPS_PUBKEY_FILE"
[ -n "$SERVER_KEY_LINE" ] || die "no key in $SERVER_HOST_KEY_FILE"
[[ "$OPS_KEY_LINE" =~ ^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp[0-9]+)\ .+ ]] || die "unsupported ops key type"
[[ "$SERVER_KEY_LINE" =~ ^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp[0-9]+)\ .+ ]] || die "unsupported server host key type"
OPS_KEY_BLOB="${OPS_KEY_LINE#* }"

OPS_USER_HOME="/home/$OPS_USER"
STATE_DIR="/var/lib/opencode-auto-ops"
CONFIG_DIR="/etc/opencode-auto-ops"
LIBEXEC_DIR="/usr/local/libexec/opencode-auto-ops"
SSHD_CONF="/etc/ssh/sshd_config_opencode_auto_ops"
SSHD_HOSTKEY="/etc/ssh/ssh_host_opencode_auto_ops_ed25519"
AUTH_FILE="$OPS_USER_HOME/.ssh/authorized_keys"
TUNNEL_KEY="$OPS_USER_HOME/.ssh/tunnel_ed25519"

write_file() {
  local dest="$1" mode="$2" owner="$3" group="$4" content="$5"
  if [ -f "$dest" ] && [ "$(cat "$dest")" = "$content" ]; then
    say "unchanged $dest"; return 0
  fi
  if [ "$DRY_RUN" = 1 ]; then say "[dry-run] would write $dest"; return 0; fi
  local tmp="${dest}.tmp.$$"
  printf '%s\n' "$content" > "$tmp"
  chmod "$mode" "$tmp"; chown "$owner:$group" "$tmp"
  mv -f "$tmp" "$dest"
  say "wrote $dest"
}

# --- account and directories ----------------------------------------------
if id "$OPS_USER" >/dev/null 2>&1; then
  say "account $OPS_USER exists"
else
  run useradd --create-home --home-dir "$OPS_USER_HOME" --shell /bin/bash --user-group --comment "opencode remote auto ops" "$OPS_USER"
fi
# useradd leaves the password field locked ("!"); with UsePAM no the loopback
# sshd rejects pubkey logins for a locked account ("account is locked"). Set an
# unusable-password marker "*" so pubkey auth works without enabling passwords.
if [ "$DRY_RUN" = 1 ]; then
  say "[dry-run] would ensure $OPS_USER account is unlocked (password '*')"
else
  case "$(passwd -S "$OPS_USER" 2>/dev/null | awk '{print $2}')" in
    L)
      say "unlocking $OPS_USER for pubkey auth (password set to '*')"
      run usermod -p '*' "$OPS_USER"
      ;;
  esac
fi
run install -d -m 0750 -o "$OPS_USER" -g "$OPS_USER" "$OPS_USER_HOME"
run install -d -m 0700 -o "$OPS_USER" -g "$OPS_USER" "$OPS_USER_HOME/.ssh"
run install -d -m 0755 -o root -g root "$STATE_DIR"
run install -d -m 0700 -o root -g root "$STATE_DIR/backups" "$STATE_DIR/staging"
run install -d -m 0755 -o root -g root "$STATE_DIR/repos"
run install -d -m 0755 -o root -g root "$CONFIG_DIR"
run install -d -m 0755 -o root -g root "$LIBEXEC_DIR"

# --- configuration ---------------------------------------------------------
WORKSTATION_CONF="TARGET_USER=$TARGET_USER
DOTFILES_REPO=https://forgejo.ronzz.org/ronzz-org/ronzz-dotfiles.git
DOTFILES_BRANCH=main
ARTIFACT_MANIFEST_URL=https://forgejo.ronzz.org/ronzz-org/ronzz-it-tools/raw/branch/artifacts/manifest.json"
write_file "$CONFIG_DIR/workstation.conf" 0644 root root "$WORKSTATION_CONF"

# --- gateway and root helper ----------------------------------------------
for src in opencode-auto-ops-gateway opencode-auto-ops-helper opencode-auto-ops-update-all opencode-auto-ops-manifest; do
  [ -f "$SCRIPT_DIR/libexec/$src" ] || die "missing libexec source: $SCRIPT_DIR/libexec/$src"
  dest="$LIBEXEC_DIR/${src#opencode-auto-ops-}"
  if [ -f "$dest" ] && cmp -s "$SCRIPT_DIR/libexec/$src" "$dest"; then
    say "unchanged $dest"
  else
    run install -m 0755 -o root -g root "$SCRIPT_DIR/libexec/$src" "$dest"
  fi
done

# --- isolated account authorized_keys --------------------------------------
AUTH_LINE="restrict,command=\"$LIBEXEC_DIR/gateway\" $OPS_KEY_LINE opencode-auto-ops"
if [ ! -f "$AUTH_FILE" ]; then
  run install -m 0600 -o "$OPS_USER" -g "$OPS_USER" /dev/null "$AUTH_FILE"
fi
if ! grep -Fq "$OPS_KEY_BLOB" "$AUTH_FILE" 2>/dev/null; then
  if [ "$DRY_RUN" = 1 ]; then
    say "[dry-run] would add ops key to $AUTH_FILE"
  else
    printf '%s\n' "$AUTH_LINE" >> "$AUTH_FILE"
    say "added ops key to $AUTH_FILE"
  fi
fi
run chown "$OPS_USER:$OPS_USER" "$AUTH_FILE"
run chmod 0600 "$AUTH_FILE"

# --- loopback-only sshd ----------------------------------------------------
if [ ! -f "$SSHD_HOSTKEY" ]; then
  if [ "$DRY_RUN" = 1 ]; then
    say "[dry-run] would generate $SSHD_HOSTKEY"
  else
    ssh-keygen -q -t ed25519 -N "" -C "opencode-auto-ops sshd host key" -f "$SSHD_HOSTKEY"
    chmod 0600 "$SSHD_HOSTKEY"; chown root:root "$SSHD_HOSTKEY" "$SSHD_HOSTKEY.pub"
  fi
fi

SSHD_CONTENT="# Managed by ronzz-it-tools tools/admin-tools/opencode-auto-ops/workstation/install-workstation.sh
Port $OPS_SSHD_PORT
ListenAddress 127.0.0.1
HostKey $SSHD_HOSTKEY
PidFile /run/opencode-auto-ops-sshd.pid
PubkeyAuthentication yes
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
AllowUsers $OPS_USER
AuthorizedKeysFile $AUTH_FILE
AllowTcpForwarding no
AllowAgentForwarding no
X11Forwarding no
PermitTTY no
UseDNS no
UsePAM no
Subsystem sftp internal-sftp"
write_file "$SSHD_CONF" 0644 root root "$SSHD_CONTENT"

SSHD_UNIT="[Unit]
Description=opencode-auto-ops loopback sshd (127.0.0.1:$OPS_SSHD_PORT)
After=network.target

[Service]
Type=simple
ExecStartPre=/usr/bin/install -d -m 0755 -o root -g root /run/sshd
ExecStart=/usr/sbin/sshd -D -f $SSHD_CONF
Restart=on-failure

[Install]
WantedBy=multi-user.target"
write_file /etc/systemd/system/opencode-auto-ops-sshd.service 0644 root root "$SSHD_UNIT"

# --- service known_hosts (server host key pin) -----------------------------
write_file "$CONFIG_DIR/known_hosts" 0644 root root "$SERVER_HOST $SERVER_KEY_LINE"

# --- tunnel key and reverse tunnel service ---------------------------------
# The key comment names this host; a keypair copied from another host is
# regenerated so two workstations can never share an authorized_keys blob
# (sshd honours only the first matching line and refuses the other host's port).
TUNNEL_KEY_COMMENT="$OPS_USER tunnel $HOST_NAME"
tunnel_key_ok=0
if [ -f "$TUNNEL_KEY" ] && [ -f "$TUNNEL_KEY.pub" ]; then
  have_comment="$(awk 'NF >= 2 && $1 !~ /^#/ {c=""; for (i=3; i<=NF; i++) c = c (i>3 ? " " : "") $i; print c; exit}' "$TUNNEL_KEY.pub")"
  [ "$have_comment" = "$TUNNEL_KEY_COMMENT" ] && tunnel_key_ok=1
fi
if [ "$tunnel_key_ok" != 1 ]; then
  if [ "$DRY_RUN" = 1 ]; then
    say "[dry-run] would generate $TUNNEL_KEY ($TUNNEL_KEY_COMMENT)"
  else
    rm -f "$TUNNEL_KEY" "$TUNNEL_KEY.pub"
    runuser -u "$OPS_USER" -- ssh-keygen -q -t ed25519 -N "" -C "$TUNNEL_KEY_COMMENT" -f "$TUNNEL_KEY"
    chmod 0600 "$TUNNEL_KEY"
    chown "$OPS_USER:$OPS_USER" "$TUNNEL_KEY" "$TUNNEL_KEY.pub"
    say "generated $TUNNEL_KEY ($TUNNEL_KEY_COMMENT)"
  fi
fi

TUNNEL_SSH_OPTIONS="-o HostName=$TUNNEL_SSH_HOST -o HostKeyAlias=$SERVER_HOST -o CheckHostIP=no -p $TUNNEL_SSH_PORT"
if [ -n "$TUNNEL_SSH_JUMP" ]; then
  TUNNEL_SSH_OPTIONS="$TUNNEL_SSH_OPTIONS -J $TUNNEL_SSH_JUMP"
fi
TUNNEL_UNIT="[Unit]
Description=opencode-auto-ops reverse SSH tunnel to $SERVER_HOST ($TUNNEL_SSH_HOST)
After=network-online.target
Wants=network-online.target
# Never give up: no start-rate limit (StartLimitBurst/Interval would put a
# long outage into failed(start-limit-hit) and stop retrying); the bounded
# 3s -> 10s exponential restart delay below is the only backoff.
StartLimitIntervalSec=0

[Service]
User=$OPS_USER
Group=$OPS_USER
ExecStart=/usr/bin/ssh -NT -i $TUNNEL_KEY $TUNNEL_SSH_OPTIONS -o BatchMode=yes -o IdentitiesOnly=yes -o ConnectTimeout=10 -o TCPKeepAlive=yes -o ServerAliveInterval=10 -o ServerAliveCountMax=3 -o ExitOnForwardFailure=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=$CONFIG_DIR/known_hosts -R 127.0.0.1:$TUNNEL_PORT:127.0.0.1:$OPS_SSHD_PORT $TUNNEL_USER_ON_SERVER@$SERVER_HOST
Restart=always
RestartSec=3
RestartSteps=5
RestartMaxDelaySec=10

[Install]
WantedBy=multi-user.target"
write_file /etc/systemd/system/opencode-auto-ops-tunnel.service 0644 root root "$TUNNEL_UNIT"

# --- network-up, resume and periodic-kick helpers --------------------------
# These make the tunnel recover on its own when the workstation is powered
# back on, resumed from suspend, or its link comes up.
if [ -d /etc/NetworkManager ]; then
  run install -d -m 0755 -o root -g root /etc/NetworkManager/dispatcher.d
  NM_DISPATCH="""#!/bin/sh
# Managed by ronzz-it-tools tools/admin-tools/opencode-auto-ops/workstation/install-workstation.sh
# Restart the reverse tunnel as soon as a network link comes up.
case "$2" in
  up|dhcp4-change|dhcp6-change|vpn-up)
    [ -x /bin/systemctl ] && /bin/systemctl restart opencode-auto-ops-tunnel.service >/dev/null 2>&1 || true
    ;;
esac
"""
  write_file /etc/NetworkManager/dispatcher.d/90-opencode-auto-ops-tunnel 0755 root root "$NM_DISPATCH"
else
  say "NetworkManager not present; skipping dispatcher hook"
fi

SLEEP_HOOK="""#!/bin/sh
# Managed by ronzz-it-tools tools/admin-tools/opencode-auto-ops/workstation/install-workstation.sh
# Restart the reverse tunnel after resume from suspend/hibernate.
if [ "$1" = "post" ]; then
  case "$2" in
    suspend|hibernate|hybrid-sleep|suspend-then-hibernate)
      [ -x /bin/systemctl ] && /bin/systemctl restart opencode-auto-ops-tunnel.service >/dev/null 2>&1 || true
      ;;
  esac
fi
"""
if [ -d /usr/lib/systemd/system-sleep ]; then
  write_file /usr/lib/systemd/system-sleep/opencode-auto-ops-tunnel 0755 root root "$SLEEP_HOOK"
else
  say "systemd system-sleep directory not present; skipping resume hook"
fi

KICK_SERVICE="[Unit]
Description=Kick the opencode-auto-ops reverse tunnel if it is not running

[Service]
Type=oneshot
ExecStart=/bin/systemctl start opencode-auto-ops-tunnel.service"
write_file /etc/systemd/system/opencode-auto-ops-tunnel-kick.service 0644 root root "$KICK_SERVICE"

KICK_TIMER="[Unit]
Description=Periodic safety kick for the opencode-auto-ops reverse tunnel

[Timer]
OnCalendar=*:0/2
AccuracySec=10s
Unit=opencode-auto-ops-tunnel-kick.service

[Install]
WantedBy=timers.target"
write_file /etc/systemd/system/opencode-auto-ops-tunnel-kick.timer 0644 root root "$KICK_TIMER"

# --- sudoers: only the exact apt commands and the root helper --------------
APT_GET="$(command -v apt-get || echo /usr/bin/apt-get)"
SUDOERS_FILE="/etc/sudoers.d/opencode-auto-ops"
SUDOERS_CONTENT="# Managed by ronzz-it-tools tools/admin-tools/opencode-auto-ops/workstation/install-workstation.sh
$OPS_USER ALL=(root) NOPASSWD: $APT_GET update
$OPS_USER ALL=(root) NOPASSWD: $APT_GET install --only-upgrade -y *
$OPS_USER ALL=(root) NOPASSWD: $LIBEXEC_DIR/helper"
if [ "$DRY_RUN" = 1 ]; then
  say "[dry-run] would write $SUDOERS_FILE"
else
  tmp_sudo="$(mktemp "$STATE_DIR/backups/sudoers.XXXXXX")"
  printf '%s\n' "$SUDOERS_CONTENT" > "$tmp_sudo"
  chmod 0440 "$tmp_sudo"
  visudo -cf "$tmp_sudo" >/dev/null || { rm -f "$tmp_sudo"; die "generated sudoers file failed visudo validation"; }
  if [ -f "$SUDOERS_FILE" ] && cmp -s "$tmp_sudo" "$SUDOERS_FILE"; then
    rm -f "$tmp_sudo"; say "unchanged $SUDOERS_FILE"
  else
    chown root:root "$tmp_sudo"; mv -f "$tmp_sudo" "$SUDOERS_FILE"; say "wrote $SUDOERS_FILE"
  fi
fi

# --- validate, enable, verify ----------------------------------------------
if [ "$DRY_RUN" = 1 ]; then
  if [ "$SKIP_SERVER_REGISTER" = 1 ]; then
    say "[dry-run] would skip server registration"
  else
    say "[dry-run] would auto-register $HOST_NAME:$TUNNEL_PORT on $SERVER_HOST as $SSH_USER (repo $SERVER_REPO)"
  fi
  say "dry run complete; no changes made"
  exit 0
fi
# sshd -t requires the privilege separation directory; on fresh installs the
# system sshd service may not have started yet, so create it first.
run install -d -m 0755 -o root -g root /run/sshd
sshd -t -f "$SSHD_CONF" || die "sshd config validation failed: $SSHD_CONF"
systemctl daemon-reload
systemctl enable --now opencode-auto-ops-sshd.service
systemctl enable opencode-auto-ops-tunnel.service >/dev/null 2>&1 || true
systemctl enable --now opencode-auto-ops-tunnel-kick.timer
# The tunnel is restarted only after the server registration below succeeds:
# restarting before the key is on the server makes sshd refuse it and systemd
# spin on "Permission denied" every few seconds.
ss -tlnp 2>/dev/null | grep -F "127.0.0.1:$OPS_SSHD_PORT " >/dev/null \
  || say "warning: no listener found on 127.0.0.1:$OPS_SSHD_PORT"

# --- auto-register on the server (uses the existing workstation -> server SSH) ---
manual_register_help() {
  cat <<EOF
Ops sshd host key public:
$(cat "$SSHD_HOSTKEY.pub")
Tunnel public key:
$(cat "$TUNNEL_KEY.pub")

On the server (with ronzz-it-tools checked out), run:
  sudo $SERVER_REPO/tools/admin-tools/opencode-auto-ops/server/register-workstation.sh \\
    --host $HOST_NAME --port $TUNNEL_PORT \\
    --tunnel-pubkey <path-to-tunnel_ed25519.pub> \\
    --ops-host-key <path-to-ssh_host_opencode_auto_ops_ed25519.pub>
EOF
}

if [ "$SKIP_SERVER_REGISTER" = 1 ]; then
  say "skipping server registration (--skip-server-register)"
  manual_register_help
  say "tunnel not restarted; after registering the key on the server run: systemctl restart opencode-auto-ops-tunnel.service"
elif [ "$DRY_RUN" = 1 ]; then
  say "[dry-run] would auto-register $HOST_NAME:$TUNNEL_PORT on $SERVER_HOST as $SSH_USER (repo $SERVER_REPO)"
  manual_register_help
else
  SSH_USER_HOME="$(getent passwd "$SSH_USER" | cut -d: -f6)"
  [ -n "$SSH_USER_HOME" ] && [ -d "$SSH_USER_HOME" ] || die "SSH user home not found: $SSH_USER"
  command -v runuser >/dev/null 2>&1 || die "runuser not found; use --skip-server-register for manual setup"
  ssh_as_user() {
    runuser -u "$SSH_USER" -- env HOME="$SSH_USER_HOME" ssh \
      -o BatchMode=yes -o ConnectTimeout=10 "$SERVER_HOST" "$@"
  }
  say "auto-registering $HOST_NAME (port $TUNNEL_PORT) on $SERVER_HOST as $SSH_USER"
  if ! ssh_as_user true >/dev/null 2>&1; then
    say "ERROR: cannot SSH to $SERVER_HOST as $SSH_USER" >&2
    manual_register_help >&2
    exit 1
  fi
  remote_script_dir="$SERVER_REPO/tools/admin-tools/opencode-auto-ops/server"
  if ! ssh_as_user "test -x '$remote_script_dir/install-server.sh' -a -x '$remote_script_dir/register-workstation.sh'"; then
    say "ERROR: server scripts not found at $remote_script_dir on $SERVER_HOST" >&2
    manual_register_help >&2
    exit 1
  fi
  remote_tmp="/tmp/opencode-auto-ops-register-$HOST_NAME-$$"
  ssh_as_user "umask 077 && mkdir -p '$remote_tmp'"
  ssh_as_user "cat > '$remote_tmp/tunnel.pub'" < "$TUNNEL_KEY.pub"
  ssh_as_user "cat > '$remote_tmp/ops-host.pub'" < "$SSHD_HOSTKEY.pub"
  cleanup_remote_tmp() { ssh_as_user "rm -rf '$remote_tmp'" >/dev/null 2>&1 || true; }
  if ! ssh_as_user "sudo -n '$remote_script_dir/install-server.sh' --no-next-steps --add-host '$HOST_NAME=$TUNNEL_PORT'"; then
    cleanup_remote_tmp
    die "server install-server.sh --add-host failed"
  fi
  if ! ssh_as_user "sudo -n '$remote_script_dir/register-workstation.sh' --host '$HOST_NAME' --port '$TUNNEL_PORT' --tunnel-pubkey '$remote_tmp/tunnel.pub' --ops-host-key '$remote_tmp/ops-host.pub'"; then
    cleanup_remote_tmp
    die "server register-workstation.sh failed"
  fi
  cleanup_remote_tmp
  systemctl restart opencode-auto-ops-tunnel.service
  probe_output=""
  for attempt in 1 2 3 4 5; do
    sleep 2
    if probe_output="$(ssh_as_user "timeout 15 opencode-auto-ops '$HOST_NAME' status" 2>&1)"; then
      say "registered and verified: opencode-auto-ops $HOST_NAME status succeeds"
      probe_output=""
      break
    fi
    if [ "$attempt" = 5 ]; then
      tunnel_state="$(systemctl is-active opencode-auto-ops-tunnel.service 2>/dev/null || true)"
      say "warning: registration succeeded, but the status probe did not succeed yet"
      say "  tunnel service on this workstation: ${tunnel_state:-unknown} (systemctl status opencode-auto-ops-tunnel.service --no-pager -l)"
      if [ -n "$probe_output" ]; then
        printf '  probe output: %s\n' "$probe_output" >&2
      fi
      say "  diagnose on this workstation: sudo journalctl -u opencode-auto-ops-tunnel.service -n 30 --no-pager"
      say "  diagnose on the server: opencode-auto-ops $HOST_NAME status"
    fi
  done
fi

say "workstation setup complete"
