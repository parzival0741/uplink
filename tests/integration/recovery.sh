#!/usr/bin/env bash
# Disposable PostgreSQL only. Creates unique test databases and retains them for inspection.
set -euo pipefail
umask 077
: "${STAGING_DIR:?}" "${PGUSER:?}"
[[ ${UPLINK_DISPOSABLE_DB:-} == 1 ]] || exit 2
export PGDATABASE=drill_$(openssl rand -hex 5)
export OFFLINE_CONFIRMED=yes
run=$(mktemp -d "$STAGING_DIR/test.XXXXXXXX")
export DATA_DIR="$run/data" MIRROR_DIR="$run/mirror" BACKUP_KEY_FILE="$run/key" RESTORE_DIR="$run/restored"
export GNUPGHOME="$run/keyring"
mkdir -p "$DATA_DIR/registry" "$MIRROR_DIR" "$GNUPGHOME"
openssl rand -hex 32 >"$BACKUP_KEY_FILE"
digest=$(printf 'artifact' | sha256sum | cut -d' ' -f1)
printf 'artifact' >"$DATA_DIR/$digest"
printf 'tag' >"$DATA_DIR/registry/link"
printf 'manifest' >"$MIRROR_DIR/manifest"

sql() {
    if [[ -n ${POSTGRES_POD:-} ]]; then
        kubectl -n "${NAMESPACE:?}" exec -i "$POSTGRES_POD" -- psql -XAt -v ON_ERROR_STOP=1 -U "$PGUSER" -d "$1"
    else
        psql -XAt -v ON_ERROR_STOP=1 -U "$PGUSER" -d "$1"
    fi
}
sql postgres <<SQL
CREATE DATABASE $PGDATABASE;
CREATE DATABASE restore_$PGDATABASE;
SQL
sql "$PGDATABASE" <<SQL
CREATE TABLE files(digest text);
INSERT INTO files VALUES ('$digest');
CREATE TABLE sessions(id text);
INSERT INTO sessions VALUES ('must-expire');
CREATE TABLE clients AS SELECT * FROM sessions;
CREATE TABLE receivers AS SELECT * FROM sessions;
CREATE TABLE teams(team text);
INSERT INTO teams VALUES ('devs');
SQL
archive=$run/backup.gpg
bash scripts/recovery.sh backup "$archive"
if bash scripts/recovery.sh backup "$archive"; then exit 1; fi
export PGDATABASE=restore_$PGDATABASE
head -c 80 "$archive" > "$run/truncated.gpg"
if bash scripts/recovery.sh restore "$run/truncated.gpg"; then exit 1; fi
[[ ! -e $RESTORE_DIR ]]
bash scripts/recovery.sh restore "$archive"
diff -r "$DATA_DIR" "$RESTORE_DIR/data"
diff -r "$MIRROR_DIR" "$RESTORE_DIR/mirror"
[[ $(sql "$PGDATABASE" <<< 'SELECT team FROM teams') == devs ]]
[[ $(sql "$PGDATABASE" <<< 'SELECT count(*) FROM (SELECT * FROM sessions UNION ALL SELECT * FROM clients UNION ALL SELECT * FROM receivers) AS credentials') == 0 ]]
if bash scripts/recovery.sh restore "$archive"; then exit 1; fi
echo "PASS encrypted cold recovery, credential exclusion, integrity and overwrite checks"
