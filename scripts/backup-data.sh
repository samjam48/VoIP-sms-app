#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DATA_DIR="$ROOT/data"
BACKUP_ROOT="$DATA_DIR/backups"
KEEP_BACKUPS="${KEEP_BACKUPS:-8}"
DATE="$(date +%Y-%m-%d)"
DEST="$BACKUP_ROOT/$DATE"

if [[ ! -d "$DATA_DIR" ]]; then
  echo "No data directory at $DATA_DIR — nothing to back up." >&2
  exit 0
fi

mkdir -p "$BACKUP_ROOT"

if [[ -d "$DEST" ]]; then
  echo "Backup already exists for $DATE — skipping."
  exit 0
fi

mkdir -p "$DEST"

# Drop leftover temps from interrupted atomic writes (not part of real data).
find "$DATA_DIR" -maxdepth 1 -type f -name '*.tmp' -delete 2>/dev/null || true

for item in "$DATA_DIR"/*; do
  [[ -e "$item" ]] || continue
  base="$(basename "$item")"
  if [[ "$base" == "backups" || "$base" == *.tmp ]]; then
    continue
  fi
  cp -R "$item" "$DEST/"
done

echo "Backed up data to $DEST"

backups=($(find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d | sort))
while (( ${#backups[@]} > KEEP_BACKUPS )); do
  rm -rf "${backups[0]}"
  backups=("${backups[@]:1}")
done
