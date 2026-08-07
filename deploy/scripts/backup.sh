#!/bin/sh
# Ticket 14: daily backup — a logical Postgres dump + a volume snapshot.
#
# Usage: ./deploy/scripts/backup.sh [backup_dir]
#   backup_dir defaults to ./backups (created if missing).
#
# To automate daily, add a cron entry on the Docker host, e.g.:
#   0 3 * * * cd /path/to/tracker-api && ./deploy/scripts/backup.sh >> /var/log/tracker-backup.log 2>&1

set -eu

BACKUP_DIR="${1:-./backups}"
DATE="$(date +%F)"
POSTGRES_USER="${POSTGRES_USER:-tracker}"
POSTGRES_DB="${POSTGRES_DB:-tracker}"
VOLUME_NAME="tracker-api_tracker-db-data"

mkdir -p "${BACKUP_DIR}"

echo "==> Logical dump (pg_dump) of '${POSTGRES_DB}'..."
docker compose exec -T db pg_dump -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" \
    > "${BACKUP_DIR}/dump-${DATE}.sql"
echo "    wrote ${BACKUP_DIR}/dump-${DATE}.sql"

echo "==> Volume snapshot of '${VOLUME_NAME}'..."
docker run --rm \
    -v "${VOLUME_NAME}:/data:ro" \
    -v "$(cd "${BACKUP_DIR}" && pwd):/backup" \
    alpine \
    tar czf "/backup/volume-${DATE}.tar.gz" -C / data
echo "    wrote ${BACKUP_DIR}/volume-${DATE}.tar.gz"

echo "==> Done. Restore the logical dump with:"
echo "    docker compose exec -T db psql -U ${POSTGRES_USER} -d ${POSTGRES_DB} < ${BACKUP_DIR}/dump-${DATE}.sql"
