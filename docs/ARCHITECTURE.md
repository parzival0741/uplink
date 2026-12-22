# How Uplink works

## Which service handles my request?

```mermaid
flowchart TD
  User[Console or package client] --> Edge[Web gateway]
  Edge -->|Sign in, catalog, settings| API[Management API]
  Edge -->|Files, indexes, receive| Transfer[Transfer replicas]
  Edge -->|Container images and charts| Registry[Distribution]
  Registry -. authorization via gateway .-> Transfer
```

Only the gateway faces clients. The gateway checks each registry request with a transfer replica before forwarding bytes to Distribution. Existing authenticated package requests can continue through transfer replicas during an API outage. The registry scales with the number of web pods. See [registry sequence](OCI.md) and [TLS boundaries](TLS.md).

## Where does data live?

```mermaid
flowchart TD
  A[API] -->|Accounts, settings| DB[(PostgreSQL)]
  T[Transfers] -->|Paths, permissions, hashes| DB
  T -->|Immutable bytes| B[(Filesystem, S3 or Azure Blob)]
  T -->|Stage and index| V[(Shared data PVC)]
  R[Distribution] -->|Images, manifests and charts| V
```

The data PVC remains necessary in object mode. Storage and deployment choices are covered in [storage](STORAGE.md). The worker handles [replication](REPLICATION.md), [online backups](BACKUPS.md) and telemetry cleanup. Each has a separate diagram.

## Background work in split mode

```mermaid
flowchart LR
    DB[(PostgreSQL)] -->|pending copies and peer rules| R[Replication]
    DB -->|retention and index tasks| I[Maintenance]
    DB -->|queued jobs and catalog snapshot| B[Backup]
    R -->|write| M[(Mirror)]
    M -->|read only| B
    D[(Artifact data)] --> B
    D --> I
    D --> R
    B --> A[(Encrypted archives)]
```

Each role owns a distinct session lock. A second pod waits before starting the same work. The API and transfer services continue to serve requests during a role restart. See [worker deployment](HELM.md#background-workers) for migration and availability limits.

## From publish to install

```mermaid
sequenceDiagram
  actor Writer
  participant T as Transfer
  participant S as Storage
  participant P as Catalog
  actor Reader
  Writer->>T: Upload package
  T->>P: Check publish access
  T->>S: Stage, hash and validate bytes
  T->>P: Recheck access and commit path with digest
  T-->>Writer: SHA-256
  Reader->>T: Request package
  T->>P: Check read access and resolve digest
  T->>S: Open verified content
  T-->>Reader: Stream package bytes
```

A rejected or interrupted publish cannot create an authorized catalog entry. Object uploads may leave unreferenced data if the final commit fails. Plan a lifecycle policy for orphan cleanup.

RPM metadata is generated on the first index request after the set of files changes. A per-repository filesystem lock serializes generation. Checksum-named metadata is published before repomd.xml. Existing checksum files remain available for older clients. This preview scans the repository and retains old metadata. Large installations should move indexing to a bounded job queue and add retention.

## Code map and language choices

| Module | Responsibility |
|---|---|
| server.py | Database setup, routing, catalog and filesystem mirror |
| sessions.py, trust.py | Passwords, session lifecycle and signed token checks |
| policies.py | Effective access, revision checks and scoped credential lifecycle |
| transfers.py | Streaming, content addressing, immutable paths and receive handling |
| packages.py | Python project names, Simple API and RPM indexes |
| peers.py | Scheduled HTTPS push and pull, grant verification and transfer status |
| replicate.py | One-shot HTTPS mirror sender |
| index and signin HTML, CSS, JS | Document structure, presentation and browser interaction |

Keep Python for the catalog and protocol adapters while the model changes quickly. Replace the development HTTP server with a bounded production service and database pool before exposing it. Measure throughput, tail latency, CPU, memory and open database connections under concurrent transfers before rewriting. If transfer workers saturate first, compare Go streaming against the same clients and storage. A faster language will not fix shared volume contention or serial RPM indexing.

HTML is the browser document format. Separate CSS and JavaScript are adequate for the current console. TypeScript becomes useful as policy and package forms share more state. Keep the authorization decisions on the server regardless of the UI framework.

## Remote package request

```mermaid
flowchart TD
  A[pip or DNF] --> B[Virtual repository]
  B --> C{Allowed on every member?}
  C -->|No| D[403]
  C -->|Yes| E{Hosted package?}
  E -->|Yes| F[Stream local blob]
  E -->|No| G{Cached file?}
  G -->|Yes| F
  G -->|No| H{Origin reachable and enabled?}
  H -->|No| I[Unavailable]
  H -->|Yes| J[Verify TLS, SHA-256 and format]
  J -->|Pass| K[Publish immutable cache entry]
  J -->|Fail| I
  K --> F
```

sources.py stores the mode, immutable origin identity and ordered membership. indexes.py builds client-facing metadata from hosted content and shared upstream snapshots. upstream.py checks outbound destinations and streams responses into temporary storage. A per-digest lock avoids duplicate downloads across transfer pods. See [configuration and limits](REMOTE.md).

## Diagram index

- The service, transfer and remote-package flows above describe the file and package tiers.
- [Identity enrollment and authorization](ACCESS.md) covers providers.py, sessions.py, trust.py, policies.py and the admin.js forms.
- [Registry request sequence](OCI.md) covers registry.py, the internal authorization subrequest and Distribution.
- [Replication trust](REPLICATION.md) covers downstream permission and integrity checks.
- [Monitoring pipeline](OBSERVABILITY.md) shows the console and exporter paths. See [engineering direction](ENGINEERING.md) for the next refactoring steps.
- [Recovery set](BACKUPS.md) covers online capture, independent storage and isolated restore.
