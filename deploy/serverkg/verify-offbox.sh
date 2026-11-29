#!/bin/bash
# Restore test of the off-box copy. Downloads one day from Google Drive (rclone decrypts it), checks
# the files, and loads the kgf-postgres dump into a throw-away Postgres 16 container. The live
# databases are not touched.  Usage: verify-offbox.sh [date]   (default: newest day on Drive)
set -uo pipefail
export PATH=/opt/homebrew/bin:/usr/local/bin:$PATH DOCKER_CONTEXT=colima
REMOTE="kg-crypt:serverkg"
DAY=${1:-$(rclone lsf --dirs-only "$REMOTE" | sort | tail -1 | tr -d /)}
[ -n "$DAY" ] || { echo "no backup days on Drive"; exit 1; }
WORK=$(mktemp -d "$HOME/server/backups/.verify-XXXXXX")
trap 'docker rm -f kg-offbox-verify >/dev/null 2>&1; rm -rf "$WORK"' EXIT
echo "== day $DAY"
rclone copy "$REMOTE/$DAY" "$WORK" || exit 1
( cd "$WORK" && ls -l | sed 1d )
gzip -t "$WORK/pg-$DAY.sql.gz" && echo "pg dump: gzip OK"
docker run --rm -v "$WORK":/w postgres:16 pg_restore -l "/w/infra_monitor-$DAY.dump" >/dev/null && echo "infra_monitor dump: readable"
docker run -d --name kg-offbox-verify -e POSTGRES_PASSWORD="$(openssl rand -hex 12)" postgres:16 >/dev/null
for i in $(seq 1 30); do docker exec kg-offbox-verify pg_isready -U postgres >/dev/null 2>&1 && break; sleep 2; done
# the dump was taken as superuser "kgf"; create it so ownership statements apply
docker exec kg-offbox-verify psql -U postgres -qc "CREATE ROLE kgf SUPERUSER LOGIN" >/dev/null 2>&1
gunzip -c "$WORK/pg-$DAY.sql.gz" | docker exec -i kg-offbox-verify psql -U postgres -q >/dev/null 2>"$WORK/restore.err"
echo "restore errors: $(grep -c ERROR "$WORK/restore.err")"
docker exec kg-offbox-verify psql -U postgres -Atc "select datname from pg_database where not datistemplate and datname <> 'postgres' order by 1" | tr '\n' ' '; echo
for db in kgarden_erp kgf_construction kgarden_keycloak; do
	n=$(docker exec kg-offbox-verify psql -U postgres -d "$db" -Atc "select count(*) from information_schema.tables where table_schema not in ('pg_catalog','information_schema')" 2>/dev/null)
	echo "  $db: ${n:-missing} tables"
done
