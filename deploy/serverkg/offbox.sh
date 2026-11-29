#!/bin/bash
# Off-box copy of ServerKG's nightly backups to Google Drive, encrypted. Installed as
# ~/server/offbox.sh; backup.sh (02:00) calls it as:  offbox.sh <backup-dir> <date>
#
# rclone remote "kg-crypt" (type crypt) wraps "kg-gdrive" (Google Drive, scope drive.file: rclone
# sees only the files it created). Names and contents are encrypted on ServerKG before upload, so
# Google only holds ciphertext. The crypt passwords are in ~/.config/rclone/rclone.conf (obscured)
# and in ~/server/offbox-crypt-keys.txt (mode 600). Keep a copy OFF ServerKG (password manager), or
# the copies cannot be read after losing ServerKG.
#
# Uploads to kg-crypt:serverkg/<date>/:
#   pg-<date>.sql.gz          kgf-postgres pg_dumpall (every app database: ERPNext, ConstructionERP,
#                             Keycloak, ...)
#   infra_monitor-<date>.dump
#   erpnext-<day>/            newest K Garden ERPNext backup (DB + files). It comes from the 02:30
#                             job, so at 02:00 this is the previous day's.
# Verifies the upload with cryptcheck and keeps REMOTE_DAYS days on Drive. Restore test:
# verify-offbox.sh.
set -uo pipefail
export PATH=/opt/homebrew/bin:/usr/local/bin:$PATH

REMOTE="kg-crypt:serverkg"
REMOTE_DAYS=30

BACKUP_DIR="${1:?usage: offbox.sh <backup-dir> <date>}"
DATE="${2:?usage: offbox.sh <backup-dir> <date>}"

command -v rclone >/dev/null || { echo "offbox: rclone missing"; exit 1; }
rclone listremotes | grep -qx "kg-crypt:" || { echo "offbox: remote kg-crypt not configured"; exit 1; }

rc=0
for f in "$BACKUP_DIR/pg-$DATE.sql.gz" "$BACKUP_DIR/infra_monitor-$DATE.dump"; do
	[ -f "$f" ] || { echo "offbox: missing $f"; rc=1; continue; }
	rclone copy --checksum "$f" "$REMOTE/$DATE/" || rc=1
done
erp=$(ls -1d "$BACKUP_DIR"/kgarden/erpnext-* 2>/dev/null | sort | tail -1)
if [ -n "$erp" ]; then
	rclone copy --checksum "$erp" "$REMOTE/$DATE/$(basename "$erp")/" || rc=1
else
	echo "offbox: no K Garden ERPNext backup found"
fi

# cryptcheck compares the local files' hashes with the encrypted copies.
rclone cryptcheck --one-way "$BACKUP_DIR" "$REMOTE/$DATE/" \
	--include "pg-$DATE.sql.gz" --include "infra_monitor-$DATE.dump" || rc=1

# Drop days older than REMOTE_DAYS on Drive.
rclone delete --min-age "${REMOTE_DAYS}d" "$REMOTE" && rclone rmdirs --leave-root "$REMOTE" || true
exit $rc
