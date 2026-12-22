# 0.16 · Scale and recovery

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

## Three-node KVM trial

Uplink 0.16.0-alpha.3 ran on three Ubuntu 24.04 guests with k0s v1.37.4+k0s.0 on one Ryzen 9 7900X3D host with 30 GiB RAM. Each guest had two vCPUs. The schedulable controller had 1,856 MiB and the two workers had 1,152 MiB each. The host was using swap. PostgreSQL 16 and shared NFS storage backed by a LUKS2 volume both depended on the controller. Only synthetic data crossed the isolated lab network over HTTP.

Repeat the catalog procedure above with two web pods, two API pods, one transfer per node, split maintenance and replication, and backups disabled. Run the client in the controller's transfer pod. At 100,000 entries the order was 4, 1, 8, 16 clients. At one million it was 1, 4, 8, 16. Each batch validated 120 downloads, 40 searches and 40 anonymous 401 responses. [Raw timings](three-node-samples.csv) cover 1,600 requests with zero unexpected outcomes. An earlier bootstrap attempt returned 502 while cross-node connections failed despite Ready pods. All 36 follow-up connection checks passed without intervention. The cause remains unresolved.

All latency columns use milliseconds. Overall percentiles include successful reads and searches. Rates exclude denials from the numerator.

| Entries | Clients | Seconds | Successes/s | p50 | p95 | p99 | Download p95 | Search p95 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100000 | 1 | 3.842 | 41.65 | 19.14 | 33.59 | 41.48 | 34.94 | 21.58 |
| 100000 | 4 | 1.637 | 97.72 | 34.58 | 46.05 | 58.98 | 46.05 | 45.51 |
| 100000 | 8 | 1.646 | 97.19 | 68.25 | 114.96 | 130.04 | 114.96 | 105.29 |
| 100000 | 16 | 1.464 | 109.29 | 124.26 | 161.63 | 176.82 | 163.0 | 151.13 |
| 1000000 | 1 | 6.837 | 23.4 | 19.35 | 103.29 | 158.59 | 26.68 | 148.76 |
| 1000000 | 4 | 3.269 | 48.94 | 29.84 | 250.09 | 334.13 | 42.76 | 328.08 |
| 1000000 | 8 | 3.152 | 50.76 | 43.56 | 556.23 | 587.42 | 68.09 | 585.03 |
| 1000000 | 16 | 3.797 | 42.14 | 72.46 | 1494.52 | 1607.44 | 191.13 | 1605.68 |

Search latency rose sharply at one million paths. Profile the search query and database reads under controlled memory conditions before drawing conclusions about scalability. The earlier single-node trial used different memory, storage and CPU allocations.

### Planned worker drain

1. Write a distinct 1 MiB payload directly through each transfer pod. Read all three through each pod. All nine comparisons passed, and each pod denied an anonymous read.
2. Send 50 distinct 1 MiB PUTs through lab-web to scale-0000 with a 250 ms pause between requests. After the first acknowledgments, drain tri-2 using kubectl drain with daemonsets ignored and disposable emptyDir deletion enabled. The worker hosted a web pod, a transfer pod and maintenance. All 50 responses were HTTP 200 without client retries.
3. Uncordon tri-2. The replacement transfer stayed on tri-1, so we deleted that replacement to trigger rescheduling. After confirming one running transfer per VM, read every uploaded file directly from each pod. All 150 byte comparisons passed and anonymous access returned 401 on each pod.

This covers planned maintenance. Unexpected loss during a write, controller failure and independent storage failover remain untested.

## 0.16.0-alpha.4 follow-up

The original substring query used a bitmap heap scan that touched 1,000 heap blocks to return ten matches in one PostgreSQL 16 plan. Paging the repository and path keys before joining for digest and metadata allowed an index-only scan followed by ten lookups. This depends on the planner and visibility map.

The [repeat samples](three-node-followup.csv) used the same client and fixture with 53 extra drain and cross-node records. We skipped the seed and checked the updated counts. All 480 reads, 160 searches and 160 anonymous denials matched. The short tests used a shared machine and warm caches. Percentiles are in milliseconds.

| Clients | Successful operations/s | p50 | p95 | p99 | Search p95 |
|---:|---:|---:|---:|---:|---:|
| 1 | 46.45 | 17.92 | 23.0 | 26.37 | 22.57 |
| 4 | 91.64 | 36.87 | 55.15 | 69.77 | 50.18 |
| 8 | 92.27 | 74.98 | 116.62 | 141.6 | 114.98 |
| 16 | 93.13 | 143.06 | 211.75 | 227.98 | 215.89 |

In a separate process in a transfer pod we held 12 PostgreSQL connections. Attempt 13 hit the configured limit. Releasing the connections allowed a new query to succeed. Worker session locks retain their dedicated connections.

### Failure findings

During an incomplete overwrite we paused the third guest. Both the worker and the controller went NotReady. Three gateway reads failed DNS resolution before the original bytes became readable again. Disconnecting the third guest LAN for 70 seconds also caused DNS failures. This environment did not establish uninterrupted availability.

A 2 GiB transfer stalled with approximately 156 MiB staged. The controller ran both the NFS server and a client. Kernel stacks showed NFS server threads blocked during memory reclaim waiting for NFS writeback. Database and gateway probes still passed. Alpha.5 adds a bounded background volume health check and an optional [transfer node selector](HELM.md#readiness-and-storage).

### 0.16.0-alpha.5 recovery and large transfer

We stopped the lab workloads, checkpointed PostgreSQL and stopped the database before restarting the controller. NFS shutdown stalled. After stopping the VM and saving a disk copy, we restarted the three guests and unlocked the original encrypted volume. The controller still hosted PostgreSQL and NFS. Both transfer pods ran on separate workers via `transferNodeSelector`.

The catalog contained 1,000 repositories and 1,000,056 paths. All 1,056 distinct physical blobs matched the recorded SHA-256 values. Both transfers returned the 53 original cross-node and planned-drain files byte for byte and each rejected an anonymous request. The interrupted staging files were still present outside the catalog. Investigate safe cleanup of abandoned writes.

A fresh 2,147,483,648-byte upload through the gateway returned HTTP 200 in 16.31 seconds. Source, stored file and downloaded bytes matched SHA-256 `1b43e07a4874cbfeeff94d36d30c2e528bf8a1487864cb9a622104c091e148f8`. Total elapsed time including disk verification and download was 38.17 seconds. This single successful run used a different topology from the failed transfer.

In a separate disposable local test, authenticated pip and DNF clients retrieved hosted and cached wheels and RPMs through virtual repositories with cold client caches after the origin stopped. The browser test opened both the repository details and cache decision in Logs. Restricted access returned the expected 403. These client checks used SQLite and a local TLS upstream.

### Paced runs

In the disposable transfer pod after seeding, use the same environment as the catalog trial. Run the following command for a 24-hour sample. Preserve stdout as JSON lines. Each line records a completed operation, response status, validation and latency in milliseconds. The final summary counts skipped slots and errors. A missing summary is an incomplete test.

```sh
python /tmp/catalog_scale.py 1000000 --seconds 86400 --rate 2 --concurrency 8
```

## Endurance result

The 24-hour alpha.5 trial ran from 21 December 2026 at 18:25 UTC to 22 December at 18:25 UTC. All 172,800 scheduled operations ran with no unexpected responses and no skipped slots. Of those, 103,680 matched the expected file content, 34,560 returned matching search results and 34,560 rejected anonymous reads with HTTP 401. Successful request p50, p95 and p99 were 27.06, 44.17 and 56.20 ms. [Hourly results](endurance-0.16.csv) use consecutive groups of 7,200 completed requests.

First to last hour median available guest memory changed from 672 to 647 MiB on the controller, 542 to 507 MiB on worker 2 and 505 to 458 MiB on worker 3. Guest memory includes page cache and other processes. These readings cannot isolate a leak. A parallel series of 15-second samples at 10, 30, 60 and 90 requests/s returned 2,849 correct responses. The client skipped one slot at 90/s. Do not treat 90/s as a validated sustained rate.

See [release qualification](VERIFICATION.md#0160-release-qualification) for the subsequent failure tests. Further trials should include sustained writes, multiple identities, upstream misses, physical object cardinality, database saturation and independent failure domains.
