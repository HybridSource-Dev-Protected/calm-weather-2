#!/usr/bin/env bash
# Nightly wrapper around backup_calm.py: back up, then prune old archives.
# The passphrase lives in a 0600 file outside the repo:
#   ~/.config/calm/backup.env   ->   CALM_BACKUP_PASSPHRASE=...
# Pruning only happens after a successful backup, so a broken job never
# deletes the last good copy.
# If ~/.config/calm/nas.env exists, the new archive is also copied to the NAS.
set -euo pipefail
umask 077
REPO="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${CALM_BACKUP_DIR:-$HOME/calm-backups}"
KEEP_DAYS="${CALM_BACKUP_KEEP_DAYS:-14}"
set -a; . "${CALM_BACKUP_ENV:-$HOME/.config/calm/backup.env}"; set +a
mkdir -p "$OUT"
python3 "$REPO/scripts/backup_calm.py" --out-dir "$OUT"
find "$OUT" -maxdepth 1 -type f \( -name 'calm-*.tar.gz.enc' -o -name 'calm-*.manifest.json' \) -mtime +"$KEEP_DAYS" -delete
NAS_ENV="${CALM_NAS_ENV:-$HOME/.config/calm/nas.env}"
if [ -f "$NAS_ENV" ]; then
  set -a; . "$NAS_ENV"; set +a
  "$REPO/scripts/nas_copy.sh" "$(ls -1 "$OUT"/calm-*.tar.gz.enc | sort | tail -1)"
fi
