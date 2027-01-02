#!/usr/bin/env sh
set -eu

# PostgreSQL 每日备份脚本（默认保留最近 7 天）
# 可放入 crontab：0 3 * * * cd /path/to/paperforge-web && sh deploy/backup_pg.sh

BACKUP_DIR="${BACKUP_DIR:-./backups}"
KEEP_DAYS="${KEEP_DAYS:-7}"
PG_USER="${POSTGRES_USER:-paperforge}"
PG_DB="${POSTGRES_DB:-paperforge}"

mkdir -p "$BACKUP_DIR"
STAMP="$(date +%Y%m%d_%H%M%S)"
OUT_FILE="$BACKUP_DIR/pg_${STAMP}.sql.gz"
TMP_SQL="${OUT_FILE}.tmp.sql"
TMP_GZ="${OUT_FILE}.tmp.gz"

cleanup() {
    rm -f "$TMP_SQL" "$TMP_GZ"
}
trap cleanup EXIT INT TERM

if [ -f ".env.web" ]; then
    docker compose --env-file .env.web exec -T postgres sh -c 'pg_dump -U "${POSTGRES_USER:-paperforge}" "${POSTGRES_DB:-paperforge}"' > "$TMP_SQL"
else
    docker compose exec -T postgres sh -c 'pg_dump -U "${POSTGRES_USER:-paperforge}" "${POSTGRES_DB:-paperforge}"' > "$TMP_SQL"
fi

if [ ! -s "$TMP_SQL" ]; then
    echo "ERROR: pg_dump produced an empty backup file; aborting without deleting old backups." >&2
    exit 1
fi

gzip -c "$TMP_SQL" > "$TMP_GZ"
gzip -t "$TMP_GZ"
mv -f "$TMP_GZ" "$OUT_FILE"
rm -f "$TMP_SQL"

# Only prune old backups after the new backup archive is verified and committed
find "$BACKUP_DIR" -name "pg_*.sql.gz" -type f -mtime +"$KEEP_DAYS" -delete
echo "Backup saved: $OUT_FILE"
