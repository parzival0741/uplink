# Uplink work queue

| Priority | Deliverable | Acceptance check |
|---|---|---|
| 1 | Typed repositories and packages | See the format before opening a repository. Download a wheel with pip and query a hosted RPM with DNF. |
| 2 | Identity and authorization | Assign a policy per repository. Check that unauthorized identities cannot discover, read or publish packages through alternate endpoints. |
| 3 | Replication trust | Require an explicit receiver grant, verified TLS, checksum verification, revocation and safe retries. |
| 4 | Maintainability | Separate package, policy and replication code. Document service boundaries, operations and failure cases. |
| 5 | Repository lifecycle | Add upstream caching, RPM metadata signing, errata, immutable snapshots and staged promotion. |
| 6 | Stronger login and audit | Add provider discovery and key rollover, MFA through the identity provider, short-lived service credentials and tamper-resistant decision logs. |
| 7 | Scale | Benchmark mixed traffic at 1,000 repositories, add distributed object storage, bounded pools, resumable transfers and independent replication queues. |

## 0.5 progress

Implemented the first four slices for local hosting. Tested pip downloads, DNF queries, policy editing, JWT verification, key revocation and HTTPS delivery. Remote replication is a one-shot sender. Next prioritize signed RPM metadata, automated rotation, audit history, bounded background indexing and authenticated upstream caching. See OPERATIONS.md and REPLICATION.md for limits.

## 0.6 progress

Hosted, remote and virtual modes now support pip and DNF. The first cache release targets anonymous HTTPS upstreams and primary RPM metadata. Next add upstream credential references, bounded cache eviction, indexing metrics and signed snapshot promotion.

## 0.7 progress and next priorities

Groups, repository and artifact-type grants, LDAPS bind configuration, signed OAuth access tokens and an optional hosted OCI registry are in preview. See [engineering decisions and product research](ENGINEERING.md).

1. **Application visibility and monitoring**. Deliver [audit events, download heat maps and integrations](OBSERVABILITY.md). Reconcile users, automation clients, artifacts, response codes and bytes. Export metrics to Prometheus and Grafana, traces through OpenTelemetry and redacted security events to a SIEM.
2. **Docker, Helm and OCI**. Test Docker CLI and BuildKit through TLS. Add scoped registry tokens, isolated registry scaling, upstream caching and virtual namespaces. Verify offline pulls by digest. Follow with signatures, SBOMs, scanning, retention and garbage collection.
3. **Identity**. Add an effective-access simulator, path filters, directory test and sync, OIDC discovery with key rotation, MFA gateway guidance and short-lived workload credentials.
4. **Reliability**. Bound concurrency, introduce database pooling and migrations, exercise restore and failure injection, benchmark large transfers and migrate console modules to TypeScript.
5. **Wiki backlog triggered**. The documentation now exceeds ten Markdown pages including the README. Publish a searchable wiki index with rendered Mermaid diagrams, version links and an automated freshness check. Keep reviewed Markdown in Git as the source of truth.

## 0.8 operations backlog

- **High priority — backups and disaster recovery.** Manual encrypted cold backup and an isolated fixture restore are available. Agree on recovery point and time objectives, automate consistent database and volume snapshots, provision immutable off-site storage and key escrow, enforce approved retention, monitor freshness and run recurring restore drills. Require successful OCI and package pulls after restoration. See [recovery](BACKUPS.md).
- **Security evidence.** Extend [HTTP tests](TESTING.md) to full gateway and provider combinations, signed image verification, dependency scans, production TLS and independent review. Replace the bounded development server and add database pooling.
- **Chart lifecycle.** Add Kubernetes upgrade and rollback tests with populated data. Preserve selectors and settings across upgrades.

## 0.9 progress

Delivered online scheduled backups, retention, isolated restore, named policies, virtual OCI reads, hosted Maven and APT layouts, TLS-only chart configuration, claim provisioning, S3 and Azure package adapters, console charts, heat maps and aggregate Prometheus metrics.

Next verify live cloud identities, multi-node failure recovery and automated off-site key escrow. Add registry proxy caching, per-workload TLS identities, explicit per-policy revocation previews, indexed OCI inventory, signed image enforcement, long-term audit export and traces. The wiki task remains open.

## 0.11 storage lifecycle

[Storage](STORAGE.md#managing-storage-in-011) adds quotas, retention previews, protected files, repository recovery, volume warnings and optional collection of queued package blobs. Follow up with registry-aware tag and manifest retention, package-version grouping, external capacity notifications, cloud deletion tests and large-catalog benchmarks.

## 0.12 registry tags

Delivered [OCI tag protection and recovery](OCI.md#tag-lifecycle), per-image retirement rules, merged virtual tag listing and a full-upload fallback for container clients. Next evaluate indexed inventory, manifest reachability including multi-platform and signed artifacts, and a coordinated registry garbage collection maintenance window. Keep automatic physical deletion disabled until restore drills verify every reference type.

## 0.13 remote OCI cache

[Remote Docker and Helm pulls](OCI.md#remote-oci-cache) now use the package blob store. Next address indexed hosted tag inventory and read-only dependency inspection. Private registry credentials and proactive cache priming remain open.

## 0.14 inventory and cache inspection

[Inspect](OCI.md#inspecting-registry-storage) shows indexed hosted tag dependencies and shared bytes. Check cache detects missing remote descriptors. Follow up with signed referrers, cloud layer inspection, verified platform priming, multi-node inventory benchmarks and a separately reviewed registry reclamation plan.

## 0.15 private registries and operator visibility

Delivered [private upstream credentials](OCI.md#private-registry-credentials), live probes, appearance controls, backup diagnostics, duplicate mirror handling and interactive monitoring. Follow up with external registry token service allowlists, key rewrapping and off-site backup replication.
