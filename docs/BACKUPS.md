# Backup and recovery

**Current status** — The chart does not schedule backups. Operators must run the [cold backup utility](../scripts/recovery.sh) or use their own coordinated database and volume protection. The single-node lab has no scheduled Uplink backup job. Replication can propagate changes and covers selected artifacts only. It cannot reconstruct the catalog or an earlier point in time.

## Recovery set

```mermaid
flowchart LR
  A[Stop writes and background work] --> B[PostgreSQL custom dump]
  A --> C[Artifact volume including registry and cache]
  A --> D[Mirror volume]
  B --> E[Encrypted archive]
  C --> E
  D --> E
  E --> F[Independent immutable storage]
  F --> G[Isolated restore and digest checks]
  H[Escrowed keys and deployment configuration] --> G
  G --> I[Client and permission checks before cutover]
```

The tool targets a dedicated PostgreSQL database with Uplink tables in public, plus two mounted POSIX volumes. It includes accounts, password verifiers, groups, policies, metadata, registry files and mirror contents. It excludes active sessions, download keys and replica receiver keys. Reissue them after recovery. Separately protect deployment values, image versions, PostgreSQL roles, Kubernetes secrets, TLS material, disk keys and the backup passphrase. SQLite evaluation installs are outside this procedure.

## Cold backup

1. Drain ingress, finish uploads and stop all web, API, transfer, worker and external writes. Confirm all pods have terminated. Keep PostgreSQL available. Record replica counts and image versions. The script requires an operator acknowledgment and cannot freeze the cluster.
2. Use a trusted host with Bash, GNU tar and coreutils, GnuPG and matching PostgreSQL clients. Use protected PostgreSQL credentials such as a mode 0600 passfile. Alternatively set POSTGRES_POD and NAMESPACE for kubectl exec in a database pod with local authentication. Use a securely generated high-entropy single-line key file from a secret store.
3. Use encrypted scratch space outside both volumes. Budget at least twice the total volume and dump size for staging plus space for the output. The output must be a new file. Do not put the key in the archive or source tree.

```bash
export PGUSER=uplink PGDATABASE=uplink
export DATA_DIR=/mnt/data MIRROR_DIR=/mnt/mirror
export BACKUP_KEY_FILE=/run/secrets/backup-key STAGING_DIR=/encrypted/scratch
export OFFLINE_CONFIRMED=yes
archive=/encrypted/export/uplink-$(date -u +%Y%m%dT%H%M%SZ).gpg
bash scripts/recovery.sh backup "$archive" > "$archive.sha256"
sha256sum -c "$archive.sha256"
```

Restart the recorded workloads and check readiness. Copy completed archives to independent, immutable storage with restricted credentials. Protect the checksum separately. Monitor job failures, capacity and time since last verified backup. Failed or interrupted runs can leave sensitive staging files or incomplete output. Inspect before reuse.

## Restore in isolation

Verify the trusted archive and checksum first. Never restore an untrusted PostgreSQL dump. Use an empty, separately provisioned database named restore_* and a nonexistent destination directory. Use the same protected staging and key settings. Disable outbound replication and external sign-in during review.

```bash
export PGDATABASE=restore_uplink RESTORE_DIR=/encrypted/recovered
bash scripts/recovery.sh restore "$archive"
```

The script checks archive integrity, restores the dump in one transaction, compares catalog row counts and verifies the SHA-256 of every distinct catalog file. On failure quarantine the partial restore and retry with fresh targets. Provision the correct UID, GID and permissions for recovered storage before mounting it. Check accounts and grants, reissue machine keys, test known downloads with pip, DNF, Helm and container clients, compare registry digests, and check mirror manifests. Record elapsed time and data loss before approving any cutover.

## Maintenance plan

Proposed starting targets pending owner approval are daily backups, 30 daily and 12 monthly recovery points, and a quarterly isolated restore. No automatic expiry is enabled. Maintain an offline copy with independently protected keys. For smaller recovery windows add PostgreSQL base backups and continuous WAL archiving coordinated with versioned artifact snapshots. A logical dump alone cannot provide point-in-time recovery.

[Recovery drill](../tests/integration/recovery.sh) uses disposable PostgreSQL and synthetic data. It verifies byte comparisons, expired credential exclusion, damaged archive rejection and overwrite refusal. It does not restore the running lab.

See [PostgreSQL dump guidance](https://www.postgresql.org/docs/current/app-pgdump.html), [continuous archiving](https://www.postgresql.org/docs/current/continuous-archiving.html) and [CISA recovery guidance](https://www.cisa.gov/stopransomware/ransomware-guide).
