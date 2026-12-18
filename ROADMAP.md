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
