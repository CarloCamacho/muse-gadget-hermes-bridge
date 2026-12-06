#!/usr/bin/env bash
# Install the Hermes hand-off for a Muse gadget onto the machine running musegadget.
#
#   sudo bash install.sh --hass-url https://ha.example.com --token-file ./hass.token
#   sudo bash install.sh --hass-url https://ha.example.com      # prompts for the token
#
# Installs three drop-in commands (home.state, hermes.escalate, hermes.collect)
# and restarts musegadget so Muse re-registers with them.
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
BIN_DIR=/usr/local/bin
CONF_DIR=/etc/musegadget
CONF_FILE=$CONF_DIR/hermes.env
CMDS_DIR=$CONF_DIR/commands.d
JOB_DIR=/var/lib/muse-hermes/jobs
HASS_URL=${HASS_URL:-}
ACK=${HERMES_ACK:-}
TOKEN_FILE=
ASSUME_YES=0

usage() {
  cat <<'USAGE'
Usage: sudo bash install.sh --hass-url URL [--token-file PATH] [--ack TEXT] [--yes]

  --hass-url URL     Home Assistant base URL (or set HASS_URL in the environment).
  --token-file PATH  File holding a long-lived HA access token (one line).
                     Without it, you are prompted for the token.
  --ack TEXT         What Muse says while Hermes is working.
                     Default: "Let me check with Hermes on that."
  --yes              Don't ask for confirmation before writing.
USAGE
}

while [ $# -gt 0 ]; do
  case $1 in
    --hass-url) HASS_URL=${2:?}; shift 2 ;;
    --token-file) TOKEN_FILE=${2:?}; shift 2 ;;
    --ack) ACK=${2:?}; shift 2 ;;
    --yes) ASSUME_YES=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

[ "$(id -u)" -eq 0 ] || { echo "run this with sudo" >&2; exit 1; }
[ -n "$HASS_URL" ] || { echo "--hass-url is required (e.g. https://ha.example.com)" >&2; exit 1; }
command -v systemctl >/dev/null || { echo "systemctl not found; this targets a systemd host" >&2; exit 1; }
[ -n "$ACK" ] || ACK="Let me check with Hermes on that."

if systemctl cat musegadget >/dev/null 2>&1; then
  RUN_AS=$(systemctl show -p User --value musegadget || true)
else
  echo "warning: no musegadget service found — installing files only" >&2
  RUN_AS=
fi
[ -n "${RUN_AS:-}" ] || RUN_AS=root
RUN_GROUP=$(id -gn "$RUN_AS" 2>/dev/null || echo "$RUN_AS")

echo "Muse gadget account : $RUN_AS ($RUN_GROUP)"
echo "Home Assistant      : $HASS_URL"
echo "Commands            : home.state, hermes.escalate, hermes.collect"
echo "Acknowledgement     : $ACK"
echo "Credentials         : $CONF_FILE  (root:$RUN_GROUP 0640)"
echo "Job state           : $JOB_DIR    ($RUN_AS)"

if [ "$ASSUME_YES" -ne 1 ]; then
  printf 'Continue? [y/N] '
  read -r reply
  case $reply in [yY]*) ;; *) echo "aborted"; exit 1 ;; esac
fi

# 1. Credentials -------------------------------------------------------------
if [ -n "$TOKEN_FILE" ]; then
  TOKEN=$(tr -d '\r\n' < "$TOKEN_FILE")
else
  printf 'Paste a long-lived Home Assistant token: '
  # shellcheck disable=SC2162
  read -rs TOKEN
  printf '\n'
fi
[ -n "$TOKEN" ] || { echo "empty token" >&2; exit 1; }

install -d -m 0755 "$CONF_DIR"
install -d -m 0755 "$CMDS_DIR"
umask 077
tmp=$(mktemp "$CONF_DIR/.hermes.env.XXXXXX")
{
  printf 'HASS_URL=%s\n' "$HASS_URL"
  printf 'HASS_TOKEN=%s\n' "$TOKEN"
  printf 'HA_HERMES_AGENT=conversation.extended_openai_conversation\n'
  printf 'HERMES_ACK=%s\n' "$ACK"
} > "$tmp"
chown root:"$RUN_GROUP" "$tmp"
chmod 0640 "$tmp"
mv -f "$tmp" "$CONF_FILE"
unset TOKEN

# 2. The bridge programs -----------------------------------------------------
for prog in muse-home-state.py muse-hermes-job.py muse-hermes-ask.py; do
  [ -f "$SCRIPT_DIR/$prog" ] || continue
  install -m 0755 -o root -g root "$SCRIPT_DIR/$prog" "$BIN_DIR/$prog"
done

# 3. Job directory the detached worker writes into ---------------------------
install -d -m 0750 -o "$RUN_AS" -g "$RUN_GROUP" /var/lib/muse-hermes
install -d -m 0750 -o "$RUN_AS" -g "$RUN_GROUP" "$JOB_DIR"

# 4. Command definitions -----------------------------------------------------
# musegadget only accepts files owned by root and writable only by root.
for def in home.state.json hermes.escalate.json hermes.collect.json; do
  install -m 0644 -o root -g root "$SCRIPT_DIR/commands.d/$def" "$CMDS_DIR/$def"
done
# The one-shot blocking variant was superseded by escalate + collect.
if [ -f "$CMDS_DIR/hermes.ask.json" ]; then
  rm -f "$CMDS_DIR/hermes.ask.json"
  echo "removed the superseded hermes.ask.json"
fi
chown root:root "$CMDS_DIR" "$CONF_DIR"
chmod 0755 "$CMDS_DIR"

# 5. Restart so the service re-reads commands.d and re-registers -------------
if systemctl cat musegadget >/dev/null 2>&1; then
  echo
  echo "Restarting musegadget..."
  systemctl restart musegadget || true
  sleep 3
  echo "--- last log lines ---"
  journalctl -u musegadget -n 15 --no-pager || true
  echo
  echo "Look for: commands from $CMDS_DIR: hermes.collect, hermes.escalate, home.state"
  echo "then:     registered with the Muse"
fi

cat <<EOF

Done. Smoke-test on this machine with:

  sudo -u $RUN_AS env MUSE_HOME_CONF=$CONF_FILE MUSE_JOB_DIR=$JOB_DIR \\
    sh -c 'echo "{}" | /usr/bin/python3 $BIN_DIR/muse-home-state.py'

  sudo -u $RUN_AS env MUSE_HOME_CONF=$CONF_FILE MUSE_JOB_DIR=$JOB_DIR \\
    sh -c 'echo "{\\"question\\":\\"who is home?\\"}" | /usr/bin/python3 $BIN_DIR/muse-hermes-job.py escalate'

  # then, a second or two later:
  sudo -u $RUN_AS env MUSE_HOME_CONF=$CONF_FILE MUSE_JOB_DIR=$JOB_DIR \\
    sh -c 'echo "{}" | /usr/bin/python3 $BIN_DIR/muse-hermes-job.py collect'

EOF
