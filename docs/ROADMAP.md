# Uplink roadmap to 1.0

**0.16.1 · sign-in availability.** The review deployment remains on 0.15.1. These are proposed milestones with acceptance criteria, not delivery dates. Track evidence in [Verification](VERIFICATION.md) and use [Change control](CHANGES.md) for each release.

## What works today

- Hosted packages, metadata, group and repository policies, local accounts, LDAPS binds and gateway-supplied JWTs. Hosted Maven releases and signed APT snapshots have narrower coverage than the other formats.
- Remote and virtual Python, RPM and OCI repositories. Private OCI upstream credentials, tag inspection, lifecycle controls and Linux amd64 offline pulls from warm caches.
- Selective push and pull for supported hosted files. OCI replication remains open.
- Separate API, transfer, gateway and worker deployments. Prometheus metrics, download heat maps, searchable event details, dark mode, storage quotas and retention.
- Online encrypted backups to a dedicated claim. Single-node testing recovered both retained archives. The three-node lab recovered from a temporary NFS outage. Independent site recovery remains open.

## Before the next shared deployment

Require review and passing checks on main. Confirm confidential vulnerability reporting, encrypted cluster Secrets, TLS between services and PostgreSQL, separate recovery key custody and a tested restore. Rehearse database migrations without superuser access. Keep loopback exceptions confined to the lab. Review the [security boundaries](SECURITY.md).

## 0.16.1 · Sign-in availability

Priority for the 0.16 line. Require fresh logins, authenticated reads and anonymous denials during abrupt worker loss. See [test results](VERIFICATION.md#0161-sign-in-failover) and [required deployment settings](HELM.md#keeping-sign-in-reachable-during-worker-loss). Verify external ingress behavior before claiming end-to-end failover.

## 0.16 · Scale and failure recovery

See the [scale trials](SCALE.md) and [release qualification](VERIFICATION.md#0160-release-qualification). Uplink now separates background tasks, bounds PostgreSQL connections per process and tests storage readiness. We exercised one million paths, planned drains, unplanned worker loss, storage interruption and a 24-hour read workload.

Follow-up work before 1.0 includes reducing the routing gap when a node fails, detecting abandoned staging files safely, qualifying independent database and storage failover, and measuring sustained mixed writes and multiple identities at saturation. The fixed-rate trial used two transfer replicas. The one-to-ten sweep used closed-loop clients.

## 0.17 · Identity in progress

The [browser sign-in preview](ACCESS.md#browser-openid-connect-preview) adds optional OpenID Connect and signing key rotation for enrolled readers. The first acceptance run used a disposable TLS issuer. Before release, verify a real provider and multi-replica callback, review the authentication changes independently and test throughput and outage behavior under load.

## Remaining milestones

| Release | Acceptance evidence |
|---|---|
| 0.17 · Identity | Real-provider OIDC qualification, gateway key rollover, LDAP group sync, short-lived service identities, access simulation, throttling and tamper-resistant audit export. Test revocation and failed-provider behavior. |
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
