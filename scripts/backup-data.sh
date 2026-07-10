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

for item in "$DATA_DIR"/*; do
  base="$(basename "$item")"
  if [[ "$base" == "backups" ]]; then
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
