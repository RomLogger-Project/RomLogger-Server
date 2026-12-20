#!/usr/bin/env bash
# Daily logical backup of the production product DB (S5-B). Read-only on the DB.
#
#   ROMLOGGER_DIR=/opt/romlogger BACKUP_DIR=/var/backups/romlogger \
#   AGE_RECIPIENT=age1... KEEP=7 scripts/ops/romlogger_backup.sh
#
# * Encryption is REQUIRED: without AGE_RECIPIENT (an age public key) or without the
#   `age` binary the script fails before dumping and leaves existing backups untouched.
#   Plaintext output exists only for synthetic CI/Lab data and must be requested with
#   ROMLOGGER_BACKUP_PLAINTEXT_FOR_SYNTHETIC_TEST=1 (never set this in production).
# * pg_dump -Fc inside the db container (same PG16 client as the server) is written to a
#   .partial file, verified with pg_restore --list, encrypted with age, then moved to its
#   final name with mv -n (an existing generation is never overwritten). Plaintext and
#   partial files are removed on every exit path.
# * Only generations of the same kind this script creates are pruned (encrypted runs prune
#   romlogger_*.dump.age only), newest KEEP kept, and only after a successful new backup.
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

plaintext=0
if [ -n "${AGE_RECIPIENT:-}" ]; then
  command -v age >/dev/null || { echo "age is not installed; refusing to back up unencrypted" >&2; exit 2; }
elif [ "${ROMLOGGER_BACKUP_PLAINTEXT_FOR_SYNTHETIC_TEST:-}" = "1" ]; then
  plaintext=1
  echo "WARNING: plaintext backup (synthetic test mode)" >&2
else
  echo "AGE_RECIPIENT is not set; refusing to write an unencrypted backup (existing backups kept)" >&2
  exit 2
fi

compose=(docker compose -f "$ROMLOGGER_DIR/compose.production.yaml" --env-file "$ROMLOGGER_DIR/.env.production")
mkdir -p "$BACKUP_DIR"
ts="$(date -u +%Y%m%dT%H%M%S.%NZ)"   # nanoseconds: two runs never share a name
partial="$BACKUP_DIR/.romlogger_${ts}.dump.partial"
final=""
trap 'rm -f "$partial" ${final:+"$final.partial"}' EXIT

"${compose[@]}" exec -T db pg_dump -U romlogger -d romlogger --format=custom > "$partial"
[ -s "$partial" ] || { echo "backup is empty" >&2; exit 1; }
"${compose[@]}" exec -T db pg_restore --list < "$partial" > /dev/null

if [ "$plaintext" -eq 0 ]; then
  final="$BACKUP_DIR/romlogger_${ts}.dump.age"
  src="$final.partial"
  age -r "$AGE_RECIPIENT" -o "$src" "$partial"
  pattern='romlogger_*.dump.age'
else
  final="$BACKUP_DIR/romlogger_${ts}.dump"
  src="$partial"
  pattern='romlogger_*.dump'
fi
# Never overwrite an existing generation (mv -n), and fail loudly if the name was taken.
[ ! -e "$final" ] || { echo "refusing to overwrite $(basename "$final")" >&2; exit 1; }
mv -n "$src" "$final"
[ ! -e "$src" ] || { echo "refusing to overwrite $(basename "$final")" >&2; exit 1; }
echo "backup ok: $(basename "$final") $(stat -c %s "$final") bytes"

# Prune older generations of the same kind (newest KEEP are kept).
mapfile -t old < <(find "$BACKUP_DIR" -maxdepth 1 -type f -name "$pattern" -printf '%T@ %p\n' \
  | sort -rn | awk -v keep="$KEEP" 'NR>keep {sub(/^[^ ]+ /,""); print}')
for f in "${old[@]}"; do rm -f -- "$f"; echo "pruned: $(basename "$f")"; done
