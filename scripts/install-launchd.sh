#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
AGENTS_DIR="$HOME/Library/LaunchAgents"

mkdir -p "$AGENTS_DIR" "$ROOT/logs"
chmod +x "$ROOT/scripts/run.sh" "$ROOT/scripts/backup-data.sh"

install_plist() {
  local template="$1"
  local label="$2"
  local dest="$AGENTS_DIR/$label.plist"

  sed "s|__PROJECT_ROOT__|$ROOT|g" "$template" > "$dest"
  echo "Installed $dest"
}

install_plist "$ROOT/launchd/com.samjam.aa-sms.plist" "com.samjam.aa-sms"
install_plist "$ROOT/launchd/com.samjam.aa-sms-backup.plist" "com.samjam.aa-sms-backup"

launchctl bootout "gui/$(id -u)/com.samjam.aa-sms" 2>/dev/null || true
launchctl bootout "gui/$(id -u)/com.samjam.aa-sms-backup" 2>/dev/null || true

launchctl bootstrap "gui/$(id -u)" "$AGENTS_DIR/com.samjam.aa-sms.plist"
launchctl bootstrap "gui/$(id -u)" "$AGENTS_DIR/com.samjam.aa-sms-backup.plist"

launchctl kickstart -k "gui/$(id -u)/com.samjam.aa-sms"

echo "Service started. Open http://127.0.0.1:5050 or curl http://127.0.0.1:5050/healthz"
