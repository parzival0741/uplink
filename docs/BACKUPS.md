# Backup and recovery

## Choose a dedicated backup disk

Use a separate encrypted disk or storage pool. Different PVC names can still share a filesystem and run out of space together. Confirm the underlying storage with the provisioner. On a single node check the device and available space with `kubectl exec deploy/uplink-worker -- df -h /app/data /backups`. A second disk on the same node does not cover node loss.

| Destination | Helm configuration |
| --- | --- |
| Existing claim | Set `backup.enabled=true`, `backup.claim` to the PVC name and `storage.backups.create=false` |
| Dynamic claim | Start with [backup-volume.yaml](../examples/backup-volume.yaml). Set `storage.backups.className` to a class backed by the dedicated pool and choose a size |
| Pre-created PV | Set `storage.backups.create=true`, `volumeName` to the PV name under that same section, and match its class, access mode and capacity. An empty class with a pinned PV explicitly disables default class assignment |

The worker alone mounts the backup claim. Grant UID 10001 write access. For a static local disk, mount it before starting Kubernetes, use a local PV with node affinity, reserve it with a claimRef and set its reclaim policy to Retain. Keep the disk unlock key and the backup Secret separately recoverable. Helm keeps generated PVCs on uninstall.

To move existing archives, pause scheduling and wait for pending jobs to finish. Prevent manual starts during migration. Copy the entire folder tree preserving names and permissions, sync and compare the files. Use a new claim name when changing volumes. Upgrade with the existing release settings plus the new backup values. Check the worker mounts, run a backup and restore to a fresh target before retiring the original copy. Job history stays in the database. Switching claims alone does not move archives.

### Test retention safely

Record the current configuration. Choose a new folder with automatic runs disabled and keep two snapshots. Run three sequential manual backups and wait for completion after each. Check for two files in the folder and one expired job, then restore each surviving archive separately. Compare the restored catalog, files and mirror with the source. Return to the previous folder and policy. The test folder stays outside that policy until deliberately revisited or retired.

## Configure online snapshots

The [secure example](../examples/secure-values.yaml) enables the backup worker. It requires a dedicated backup claim and a Secret with a key named key. Use a high-entropy, single-line random value. Keep an escrowed copy off-cluster. The API cannot reveal the key or write to arbitrary host paths.

1. Open **Backups → Configure** as an administrator. Enter a lowercase folder such as production. This resolves to /backups/production on the configured volume. To change the physical destination, change backup.claim in Helm.
2. Choose automatic backups, an interval of one, six, twelve or twenty-four hours and an anchor time in UTC. For example, a six-hour interval anchored at 02:15 runs at 02:15, 08:15, 14:15 and 20:15 UTC.
3. Choose how many successful snapshots to retain in that folder, from 1 to 365. Select **Save schedule**. Defaults are manual only, daily at 02:00 UTC and seven successful snapshots.
4. Choose **Back up now** and check the result. Size storage for the retained archives plus the next full archive and a catalog dump. Test restoration before discarding another source of recovery.

The worker checks every five seconds. It serializes backup jobs, coalesces missed intervals and marks interrupted jobs failed at restart. Retention removes known older archives in the current folder only after a new archive succeeds. Changing folders leaves earlier archives intact. Review the history after a failed run. A failed cleanup may require operator attention.

```mermaid
sequenceDiagram
  participant A as Admin or timer
  participant W as Backup worker
  participant P as PostgreSQL
  participant S as Package and registry storage
  participant V as Backup volume
  A->>W: Queue one job
  W->>P: Export repeatable-read snapshot
  P-->>W: Catalog dump and file digests
  W->>S: Read immutable bytes and registry files
  W->>V: Stream encrypted temporary archive
  alt Registry tags unchanged and encryption complete
    W->>V: Publish archive then expire older copies
    W->>P: Record completion
  else Capture failed or tag changed
    W->>P: Record failure and keep earlier copies
  end
```

Application writes continue. The database dump and referenced package digests share a [PostgreSQL snapshot](https://www.postgresql.org/docs/current/app-pgdump.html). The worker reads full content, including package bytes from the configured blob provider. The registry has a separate consistency boundary. The worker compares current tag links before and after reading it, excludes in-flight uploads and fails the job if the tag map differs. This does not provide an atomic cross-store snapshot. For a coordinated freeze across every registry operation use storage snapshots or the cold procedure below.

The backup includes accounts, password verifiers, policies, package metadata, immutable bytes, upstream metadata, registry storage and the mirror. It excludes sessions, machine keys, telemetry history and job history. Secrets, external database roles, provider credentials, deployment configuration and CA keys require independent protection. Encrypt the backup volume because pg_dump uses temporary plaintext staging. The exported file is GnuPG AES-256 encrypted.

## Restore an online archive to a new k0s release

Online recovery restores Uplink objects in the public schema. Provision infrastructure extensions separately with the database administrator. Keep unrelated schemas out of the application database. Use 0.16.0-alpha.3 or later to restore a dump containing an operator-managed profiling extension.

1. Use an isolated namespace and a new PostgreSQL database named with a restore prefix. Use a database role with schema creation rights, distinct empty data and mirror directories, a read-only copy of the archive volume, the original backup key, and matching certificate trust. Do not run application pods against this target yet.
2. Adapt the [restore Job](../examples/restore-job.yaml) with the correct image, claims, archive path, Secret names and database trust bundle. Copy the selected archive to source.gpg if using the sample path. When using object storage supply the target backend settings to the Job. Select an empty destination separate from the live container or bucket.
3. Run the Job and check its completion before installing the new release.

```bash
kubectl -n recovery apply -f examples/restore-job.yaml
kubectl -n recovery wait --for=condition=complete job/uplink-restore --timeout=60m
kubectl -n recovery logs job/uplink-restore
helm upgrade --install recovery charts/uplink -n recovery -f recovery-values.yaml --atomic --wait
```

The Job verifies GnuPG integrity before restoring PostgreSQL, checks SHA-256 on catalog bytes and registry blobs, verifies machine credentials were omitted, disables the restored schedule and marks replicated repositories for mirror reconciliation. If any check fails, quarantine the partial target. Retry with fresh volumes and a new empty database. Keep the source serving until the new deployment passes client tests.

4. Check users and groups, download known packages with clean clients, compare image and chart digests, confirm read-only policies and verify mirror state. Reissue machine keys. Approve any replication destinations and new backup schedule separately. Change DNS only after a successful review.
5. Export independently protected copies to a distinct failure domain. Local retention cannot protect against loss of the node or theft of administrator credentials. Periodically rehearse recovery and measure completed restore time. See [CISA guidance](https://www.cisa.gov/stopransomware/ransomware-guide) and [the lab results](VERIFICATION.md).

## Legacy cold archives

The following procedure uses scripts/recovery.sh and a different archive layout. Use it only with its matching restore command. The script assumes PostgreSQL and filesystem package storage. Cloud object data is outside those cold archives.

### Create a cold archive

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

### Restore a cold archive

Verify the trusted archive and checksum first. Never restore an untrusted PostgreSQL dump. Use an empty, separately provisioned database named restore_* and a nonexistent destination directory. Use the same protected staging and key settings. Disable outbound replication and external sign-in during review.

```bash
export PGDATABASE=restore_uplink RESTORE_DIR=/encrypted/recovered
bash scripts/recovery.sh restore "$archive"
```

The script checks archive integrity, restores the dump in one transaction, compares catalog row counts and verifies the SHA-256 of every distinct catalog file. On failure quarantine the partial restore and retry with fresh targets. Provision the correct UID, GID and permissions for recovered storage before mounting it. Check accounts and grants, reissue machine keys, test known downloads with pip, DNF, Helm and container clients, compare registry digests, and check mirror manifests. Record elapsed time and data loss before approving any cutover.


### Trash and retention

Online archives include package digests referenced only by Trash. A PostgreSQL advisory lock coordinates the snapshot with physical collection. Pending collection jobs are excluded. After restoration, review retention and purge settings before re-enabling automation. Older snapshots may predate storage accounting. Allow the worker to measure their files. Trash and package protection cannot replace an independent backup.

## Backup diagnostics and capacity

Use **Backups → View backup logs** or **Monitoring → Logs → Activity → Backup jobs**. Each row reports the job ID, trigger identity, time, status, destination folder and result. The 24-hour monitoring view also includes failed jobs under Errors and fallbacks. Backups retains the latest 20 runs independent of that time filter. Older runs may have an unknown trigger. A successful HTTP request to enqueue work is independent of its eventual result.

The worker estimates required space before encryption. Keep room for all retained snapshots, one replacement, the catalog dump, cloud staging and ongoing writes. Retention runs only after a new archive succeeds. Capacity on a shared filesystem may be lower than the PVC size suggests. The estimate cannot reserve capacity against concurrent writes.

From 0.15, an online archive stores matching package and local mirror bytes once. The worker verifies the two hashes and writes a mirror-copy entry. Restore with a 0.15 or newer restore job. The extractor creates and verifies an independent mirror file. Older archives containing complete mirror files remain supported. Plan separate restoration capacity for both copies. Keep the [registry credential key](HELM.md#registry-credential-key) available for recovery.
