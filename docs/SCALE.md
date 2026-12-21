# 0.16 alpha · Single-node scale and recovery

## Findings

The lab ran on a shared k0s VM with four virtual CPUs, 5.8 GiB RAM, PostgreSQL 16 and local encrypted storage. The lab namespace had its own database, claims, keys and ingress policy. The regular review instance remained active. We used one API and one gateway, plus split workers and one through ten transfer pods.

[All 32 sample summaries](scale-results.csv) include p50, p95 and p99. Of 8,400 timed requests, 6,720 returned verified downloads or matching search results and 1,680 were expected anonymous denials. There were zero unexpected outcomes. Rates count successful operations only and divide by the elapsed time for the whole mixed batch.

| Million-entry sample | Concurrent clients | Transfer pods | Successful operations/s | Successful p95 |
| --- | ---: | ---: | ---: | ---: |
| Before session change | 16 | 1 | 145.91 | 179.33 ms |
| After session change | 16 | 1 | 191.60 | 98.67 ms |
| Replica sweep | 16 | 1 | 171.78 | 123.58 ms |
| Replica sweep | 16 | 4 | 185.53 | 103.08 ms |
| Replica sweep | 16 | 10 | 147.93 | 146.25 ms |

The baseline ran on alpha.1. PostgreSQL profiling showed 1,288 session updates modifying 1,288 rows. With alpha.2 and second-resolution conditional updates, 644 attempts modified six rows during the immediate follow-up. Validation still runs for every request. Alpha.3 adds the recovery fix below. The timings are short samples, with one run per configuration. The database, client and services share CPUs. Additional replicas did not consistently improve throughput. Do not infer a production pod count or saturation point from this sweep.

## Reproduce

1. Use a disposable namespace with PostgreSQL named **scale16**, an empty public schema dedicated to Uplink, local filesystem claims, internal-only lab HTTP and no other users. Enable pg_stat_statements on the source to inspect aggregate query times. Keep the application login non-superuser. Start release **lab** with one replica per HTTP tier, workerMode split, backups enabled and appropriate keys. Complete bootstrap rotation. Never use production credentials.
2. Run [catalog_scale.py](../tests/integration/catalog_scale.py) inside the same transfer pod for each sample. Mount the disposable rotated password in the test pod at /run/bench/password or provide SCALE_PASSWORD from a Kubernetes Secret. The harness expects a lab-web Service on 8080. Do not expose this benchmark over untrusted networks.
3. Start with an empty catalog. Run 100000 before 1000000. The fixture uses PostgreSQL bulk inserts and 1,000 distinct 1 KiB blobs, each shared by the logical paths of a repository. This exercises catalog cardinality and permissions, not physical object cardinality or normal ingestion speed.

```sh
# Inside a disposable transfer pod with the script copied to /tmp
export UPLINK_DISPOSABLE_DB=1
export SCALE_PASSWORD="$(cat /run/bench/password)"
for entries in 100000 1000000; do
  for clients in 1 4 8 16; do
    python /tmp/catalog_scale.py "$entries" --requests 200 --concurrency "$clients"
  done
done
```

4. For the replica sweep, keep the same million-entry database. Scale lab-transfer from one through ten in increments of one. Wait for rollout after each change. Use 300 requests at each of 4 and 16 concurrent clients. The test uses closed-loop concurrency with one shared authenticated session. It checks 60% file reads, 20% path searches and 20% anonymous denials. Setup, login and repository search are outside the timer. Samples record the operation, status, expected outcome and milliseconds in request submission order.
5. Monitor VM memory, PostgreSQL activity and pod resources. Stop if the work affects other releases. Archive results and retire the disposable environments separately from live data.

## Failure checks

With two backup pods, one acquired the database lock and one waited. Removing the owner let the waiting pod start. A single request produced one encrypted archive of 88,205,359 bytes. The first restore tried to recreate the profiling extension, which needs administrative privileges. Restricting online recovery to the public application schema let the restricted role restore all 1,000 repositories, 1,000,000 files and 1,000,000 lifecycle rows. Verification checked all 1,000 distinct file digests and recovered zero sessions. A separate upload and download matched the replication worker's mirror bytes and manifest hash.

## Remaining validation

Three-node storage and network behavior, node loss during writes, bounded database pooling, workload isolation, sustained fixed-rate tests, large transfers, multiple identities, cold upstream misses, real package clients and the 24-hour soak remain open. Measure CPU, memory, disk, network, queue depth and per-query costs continuously during those trials. Pod replacement on a healthy node is not a node-failure test.
