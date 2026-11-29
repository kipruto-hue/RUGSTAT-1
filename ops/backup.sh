#!/bin/bash
# Nightly: partitions + compressed pg_dump (keeps 14 days). Mac mini / STORAGE=postgres.
set -euo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"
set -a; [ -f .env ] && . ./.env; set +a
./.venv/bin/python -m rugstat maintenance
mkdir -p "${BACKUP_DIR:-$HOME/rugstat-backups}"
OUT="${BACKUP_DIR:-$HOME/rugstat-backups}/rugstat-$(date +%Y%m%d).dump"
pg_dump --format=custom --compress=6 --file "$OUT" "$DATABASE_URL"
find "${BACKUP_DIR:-$HOME/rugstat-backups}" -name 'rugstat-*.dump' -mtime +14 -delete
echo "backup written: $OUT"
