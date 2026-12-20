#!/usr/bin/env bash
# Daily logical backup of the production product DB (S5-B). Read-only on the DB.
#
#   ROMLOGGER_DIR=/opt/romlogger BACKUP_DIR=/var/backups/romlogger \
#   AGE_RECIPIENT=age1... KEEP=7 scripts/ops/romlogger_backup.sh
#
# * pg_dump -Fc inside the db container (same PG16 client as the server), written to a
#   .partial file, verified with pg_restore --list, then (optionally) encrypted with
#   `age` to a public-key recipient and renamed. The plaintext dump is removed after
#   encryption. Only files this script created (romlogger_*.dump[.age]) are pruned, and
#   only after a successful new backup; KEEP is at least 1.
# * Copying BACKUP_DIR off the VM (rclone/rsync/restic to storage you control) is a
#   separate step: without it a VM loss also loses the backups.
# * Prints file name and size only; never secrets or data.
set -euo pipefail
umask 077

: "${ROMLOGGER_DIR:?set ROMLOGGER_DIR (directory with compose.production.yaml and .env.production)}"
: "${BACKUP_DIR:?set BACKUP_DIR}"
KEEP="${KEEP:-7}"
case "$KEEP" in ''|*[!0-9]*) echo "KEEP must be a positive integer" >&2; exit 2;; esac
[ "$KEEP" -ge 1 ] || { echo "KEEP must be >= 1" >&2; exit 2; }

compose=(docker compose -f "$ROMLOGGER_DIR/compose.production.yaml" --env-file "$ROMLOGGER_DIR/.env.production")
mkdir -p "$BACKUP_DIR"
ts="$(date -u +%Y%m%dT%H%M%S.%NZ)"   # nanoseconds: two runs never share a name
partial="$BACKUP_DIR/.romlogger_${ts}.dump.partial"
final=""
trap 'rm -f "$partial" ${final:+"$final.partial"}' EXIT

"${compose[@]}" exec -T db pg_dump -U romlogger -d romlogger --format=custom > "$partial"
[ -s "$partial" ] || { echo "backup is empty" >&2; exit 1; }
"${compose[@]}" exec -T db pg_restore --list < "$partial" > /dev/null

if [ -n "${AGE_RECIPIENT:-}" ]; then
  final="$BACKUP_DIR/romlogger_${ts}.dump.age"
  src="$final.partial"
  age -r "$AGE_RECIPIENT" -o "$src" "$partial"
else
  final="$BACKUP_DIR/romlogger_${ts}.dump"
  src="$partial"
fi
# Never overwrite an existing generation (mv -n), and fail loudly if the name was taken.
[ ! -e "$final" ] || { echo "refusing to overwrite $(basename "$final")" >&2; exit 1; }
mv -n "$src" "$final"
[ ! -e "$src" ] || { echo "refusing to overwrite $(basename "$final")" >&2; exit 1; }
echo "backup ok: $(basename "$final") $(stat -c %s "$final") bytes"

# Prune older generations created by this script (newest KEEP are kept).
mapfile -t old < <(find "$BACKUP_DIR" -maxdepth 1 -type f \
  \( -name 'romlogger_*.dump' -o -name 'romlogger_*.dump.age' \) -printf '%T@ %p\n' \
  | sort -rn | awk -v keep="$KEEP" 'NR>keep {sub(/^[^ ]+ /,""); print}')
for f in "${old[@]}"; do rm -f -- "$f"; echo "pruned: $(basename "$f")"; done
