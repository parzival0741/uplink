#!/usr/bin/env bash
# Cold PostgreSQL + POSIX volume backup. See docs/BACKUPS.md before running.
set -euo pipefail
umask 077

die() { echo "$*" >&2; exit 1; }
[[ $# == 2 ]] || die "usage: bash scripts/recovery.sh backup|restore ARCHIVE.gpg"
: "${PGDATABASE:?}" "${PGUSER:?}" "${BACKUP_KEY_FILE:?}" "${STAGING_DIR:?}"
[[ -s $BACKUP_KEY_FILE && -d $STAGING_DIR ]] || die "Missing key or staging directory"
[[ $PGDATABASE =~ ^[A-Za-z0-9_]+$ ]] || die "Specify a simple database name"
[[ ${OFFLINE_CONFIRMED:-} == yes ]] || die "Stop every writer before proceeding"
archive=$(realpath -m "$2")
stage=$(mktemp -d "$STAGING_DIR/uplink.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT

# Optional pod execution keeps PostgreSQL credentials inside the cluster.
pg() {
    local tool=$1
    shift
    if [[ -n ${POSTGRES_POD:-} ]]; then
        kubectl -n "${NAMESPACE:?}" exec -i "$POSTGRES_POD" -- "$tool" -U "$PGUSER" -d "$PGDATABASE" "$@"
    else
        "$tool" -U "$PGUSER" -d "$PGDATABASE" "$@"
    fi
}
crypt() {
    gpg --batch --no-symkey-cache --pinentry-mode loopback --passphrase-file "$BACKUP_KEY_FILE" "$@"
}

case $1 in
backup)
    data=$(realpath -e "${DATA_DIR:?}")
    mirror=$(realpath -e "${MIRROR_DIR:?}")
    [[ -d $data && -d $mirror && ! -e $archive ]] || die "Invalid volumes or existing archive"
    for volume in "$data" "$mirror"; do
        [[ $(realpath "$stage")/ != "$volume/"* && $archive != "$volume/"* &&
           $(realpath "$BACKUP_KEY_FILE") != "$volume/"* ]] || die "Keep key, staging and output outside volumes"
    done
    pg psql -XAt -v ON_ERROR_STOP=1 -c 'SELECT count(*) FROM files' > "$stage/file-count"
    pg pg_dump -Fc --exclude-table-data=public.sessions --exclude-table-data=public.clients \
        --exclude-table-data=public.receivers --exclude-table-data=public.peers --exclude-table-data=public.exports --exclude-table-data=public.candidates > "$stage/catalog.dump"
    (cd "$data" && tar -cf - .) >"$stage/data.tar"
    (cd "$mirror" && tar -cf - .) >"$stage/mirror.tar"
    tar -C "$stage" -cf - catalog.dump file-count data.tar mirror.tar |
        crypt --symmetric --cipher-algo AES256 --compress-algo none -o "$stage/encrypted"
    # Publish only complete archives. Refuse to replace an earlier recovery point.
    cp --no-clobber "$stage/encrypted" "$archive"
    cmp "$stage/encrypted" "$archive"
    sha256sum "$archive"
    ;;
restore)
    : "${RESTORE_DIR:?}"
    [[ ! -e $RESTORE_DIR && $PGDATABASE == restore_* ]] || die "Require a new directory and restore_* database"
    [[ $(pg psql -XAt -v ON_ERROR_STOP=1 -c "SELECT count(*) FROM pg_class WHERE relnamespace='public'::regnamespace") == 0 ]] || die "Database is not empty"
    # pipefail and GPG integrity verification must succeed before any restore.
    crypt --decrypt "$archive" | tar -C "$stage" -xf - catalog.dump file-count data.tar mirror.tar
    mkdir -m 700 "$RESTORE_DIR"
    for volume in data mirror; do
        mkdir "$RESTORE_DIR/$volume"
        tar --no-same-owner -C "$RESTORE_DIR/$volume" -xf "$stage/$volume.tar"
    done
    pg pg_restore --single-transaction --no-owner --no-privileges < "$stage/catalog.dump"
    [[ $(pg psql -XAt -v ON_ERROR_STOP=1 -c 'SELECT count(*) FROM files') == "$(cat "$stage/file-count")" ]] || die "File count mismatch"
    if [[ -n $(pg psql -XAt -v ON_ERROR_STOP=1 -c "SELECT to_regclass('public.tag_rules')") ]]; then
        pg psql -XAt -v ON_ERROR_STOP=1 -c 'UPDATE tag_rules SET automatic=0'
    fi
    hashes='SELECT DISTINCT digest FROM files'
    if [[ -n $(pg psql -XAt -v ON_ERROR_STOP=1 -c "SELECT to_regclass('public.discarded_files')") ]]; then
        pg psql -XAt -v ON_ERROR_STOP=1 -c 'UPDATE limits SET automatic=0; UPDATE space SET purge=0, sampled=0, collector=0'
        hashes='SELECT digest FROM files UNION SELECT digest FROM discarded_files'
    fi
    pg psql -XAt -v ON_ERROR_STOP=1 -c "$hashes" |
        while IFS= read -r digest; do
            [[ $digest =~ ^[0-9a-f]{64}$ ]] || die "Invalid digest"
            printf '%s  %s\n' "$digest" "$RESTORE_DIR/data/$digest" | sha256sum --check --status
        done
    echo "Verified catalog count and file digests. Check OCI clients, permissions and mirror before promotion."
    ;;
*) die "Expected backup or restore" ;;
esac
