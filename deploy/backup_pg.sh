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

docker compose exec -T postgres pg_dump -U "$PG_USER" "$PG_DB" | gzip > "$OUT_FILE"
find "$BACKUP_DIR" -name "pg_*.sql.gz" -type f -mtime +"$KEEP_DAYS" -delete
echo "Backup saved: $OUT_FILE"
