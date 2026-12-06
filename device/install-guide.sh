#!/usr/bin/env bash
# Install the kitchen gadget's guide into the musegadget package.
#
# The Linux SDK has no config file for the device guide: `musegadget run` reads
# `musegadget/data/guide.md` from the installed package (device_guide.default_guide)
# and registers it as `device.guide`, and sends it inside the device model at
# link.register. So the guide is replaced where the package lives — and AN
# UPGRADE REBUILDS THAT VENV, so re-run this after `bash install.sh`.
#
#   sudo bash install-guide.sh            # install guide.md from this directory
#   sudo bash install-guide.sh --restore  # put the original back
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
SOURCE=$SCRIPT_DIR/guide.md
MAX_BYTES=4096

[ "$(id -u)" -eq 0 ] || { echo "run this with sudo" >&2; exit 1; }

TARGET=$(find /opt/musegadget -path '*/musegadget/data/guide.md' -print -quit 2>/dev/null || true)
[ -n "$TARGET" ] || {
  echo "could not find musegadget/data/guide.md under /opt/musegadget" >&2
  echo "is musegadget installed with install.sh?" >&2
  exit 1
}
BACKUP=$TARGET.original

if [ "${1:-}" = "--restore" ]; then
  [ -f "$BACKUP" ] || { echo "no backup at $BACKUP" >&2; exit 1; }
  install -m 0644 -o root -g root "$BACKUP" "$TARGET"
  echo "restored $TARGET from backup"
else
  [ -f "$SOURCE" ] || { echo "missing $SOURCE" >&2; exit 1; }
  size=$(wc -c < "$SOURCE")
  if [ "$size" -lt 1 ] || [ "$size" -gt "$MAX_BYTES" ]; then
    echo "$SOURCE is $size bytes; device.guide must be 1-$MAX_BYTES" >&2
    exit 1
  fi
  [ -f "$BACKUP" ] || install -m 0644 -o root -g root "$TARGET" "$BACKUP"
  install -m 0644 -o root -g root "$SOURCE" "$TARGET"
  echo "installed $SOURCE ($size bytes) as $TARGET"
fi

if systemctl cat musegadget >/dev/null 2>&1; then
  systemctl restart musegadget
  sleep 2
  echo "--- log ---"
  journalctl -u musegadget -n 6 --no-pager || true
fi
echo
echo "Confirm on the gadget: 'musegadget info' shows the device; ask Muse"
echo "\"what can this device do?\" and it should describe the kitchen, the"
echo "Hermes hand-off and the two predictable answers."
