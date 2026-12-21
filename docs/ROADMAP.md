# Uplink roadmap to 1.0

**0.16.0-alpha.5 · in progress.** The review deployment remains on 0.15.1. These are proposed milestones with acceptance criteria, not delivery dates. Track evidence in [Verification](VERIFICATION.md) and use [Change control](CHANGES.md) for each release.

## What works today

- Hosted packages, metadata, group and repository policies, local accounts, LDAPS binds and gateway-supplied JWTs. Hosted Maven releases and signed APT snapshots have narrower coverage than the other formats.
- Remote and virtual Python, RPM and OCI repositories. Private OCI upstream credentials, tag inspection, lifecycle controls and Linux amd64 offline pulls from warm caches.
- Selective push and pull for supported hosted files. OCI replication remains open.
- Separate API, transfer, gateway and worker deployments. Prometheus metrics, download heat maps, searchable event details, dark mode, storage quotas and retention.
- Online encrypted backups to a dedicated claim. Single-node testing recovered both retained archives. This does not demonstrate site recovery or multi-node availability.

## Before the next shared deployment

Require review and passing checks on main. Confirm confidential vulnerability reporting, encrypted cluster Secrets, TLS between services and PostgreSQL, separate recovery key custody and a tested restore. Rehearse database migrations without superuser access. Keep loopback exceptions confined to the lab. Review the [security boundaries](SECURITY.md).

## 0.16 · Scale and failure recovery

Completed the [single-node catalog and worker trials](SCALE.md). Split deployments, session update tuning, a one-to-ten replica sweep and restricted restore are in the alpha. The [three-node trial](SCALE.md#three-node-kvm-trial) covered catalog reads and a planned worker drain. Alpha.4 improved million-entry search latency and bounded PostgreSQL sessions. Alpha.5 adds volume readiness and transfer placement. Recheck interruption recovery after DNS failures and a stalled NFS mount. Endurance remains open.

1. Establish repeatable single-node and three-node baselines. Seed 1,000 repositories and 100,000 artifacts, then repeat at one million. Include small files, multi-GiB transfers, authenticated package clients, cache misses and metadata searches.
2. Measure fixed and rising offered load with one through ten transfer replicas. Report throughput, p50/p95/p99 latency, errors, saturation, CPU, memory, network, I/O, database connections and slow queries. Distinguish expected denials from successful delivery.
3. Separate backup, replication and indexing work. Verify bounded queues, idempotent retries, interruption recovery and no duplicate jobs. Profile the database and test bounded connections.
4. Drain and lose a node during active transfers. Verify acknowledged data and permissions after recovery. Run 24 hours of mixed load and publish the limits, raw measurements, hardware and reproducible commands.

## Remaining milestones

| Release | Acceptance evidence |
|---|---|
| 0.17 · Identity | Browser OIDC, issuer key rollover, LDAP group sync, short-lived service identities, access simulation, throttling and tamper-resistant audit export. Test revocation and failed-provider behavior. |
| 0.18 · Packages | Complete Maven and APT proxy and virtual workflows, npm and NuGet. Verify native clients, private upstream access and offline installs. Test signed RPM metadata, errata and snapshots. |
| 0.19 · Replication | OCI and Helm transfers, event triggers, topology, bandwidth controls, reconciliation, conflict and deletion policies, loop prevention and revocation tests. |
| 0.20 · Supply chain | Quarantine, SBOMs, signature and license checks, vulnerability decisions, recorded exceptions and blocked-download explanations. |
| 0.21 · Storage and recovery | Live S3 and Azure tests, safe registry reclamation, key rewrapping, immutable off-site copies and independent site recovery against agreed time and data-loss limits. |
| 0.22 · Build lifecycle | Build records, provenance, immutable promotion, signed webhooks with replay protection and retries. |
| 0.23 · Administration | Templates, bulk edits, advanced search, saved views, dashboards and traces. Publish a versioned wiki index from reviewed docs. |
| 0.24 · Availability | Fail over PostgreSQL, scale registry separately, demonstrate rolling upgrades and rollback on populated multi-node storage. |
| 0.25 · Release candidate | Independent security review, full endpoint and client matrix, migration exercises, 72-hour endurance test, signed images, SBOM and reproducible chart release. |
| 1.0 · Stable | Publish supported APIs, compatibility and support windows, upgrade and recovery procedures, residual risks and approval evidence. Resolve release blockers before tagging. |

Future format candidates include Go, Cargo, Terraform, Ansible, RubyGems, Conan and Composer. Prioritize them using observed client demand.
