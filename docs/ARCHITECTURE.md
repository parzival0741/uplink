# How Uplink works

## Request routing

```mermaid
flowchart LR
  Browser[Browser] --> Web[Nginx gateway]
  Clients[pip, DNF, curl] --> Web
  Web -->|Sign-in, users, policies, catalog| API[Management API]
  Web -->|Packages, files, receive| X[Transfer replicas]
  API --> DB[(PostgreSQL)]
  X -->|Session, policy, digest| DB
  X -->|Stream| Blob[(Shared encrypted volume)]
  X -->|Build on demand| RPM[createrepo_c]
  RPM --> Blob
  Worker[Mirror worker] --> DB
  Blob --> Worker
  Worker --> Out[(Mirror volume)]
```

The API serves the console assets. Transfer replicas check authentication and authorization without forwarding package bytes through the API. An API outage prevents new browser logins and catalog changes. Existing CLI transfers still require a healthy gateway, database and filesystem. New claims must support hard links, advisory locking and atomic rename. Encryption is a storage prerequisite.

## From publication to install

```mermaid
sequenceDiagram
  actor Publisher
  participant T as Transfer
  participant D as PostgreSQL
  participant V as Volume
  actor Installer
  Publisher->>T: PUT /files/repo/filename
  T->>D: Authenticate and check write permission
  T->>V: Stream temporary file and calculate SHA-256
  T->>T: Check format
  T->>D: Lock repository and recheck permission
  T->>V: Link content by digest
  T->>D: Commit path, properties and package lookup
  T-->>Publisher: Digest
  Installer->>T: GET project page or repomd.xml
  T->>D: Check read scope and query catalog
  T-->>Installer: Authorized index
  Installer->>T: GET package
  T->>D: Recheck access
  T->>V: Open digest
  T-->>Installer: Stream bytes
```

RPM metadata is generated on the first index request after the set of files changes. A per-repository filesystem lock serializes generation. Checksum-named metadata is published before repomd.xml. Existing checksum files remain available for older clients. This preview scans the repository and retains old metadata. Large installations should move indexing to a bounded job queue and add retention.

## Code map and language choices

| Module | Responsibility |
|---|---|
| server.py | Database setup, routing, catalog and filesystem mirror |
| sessions.py, trust.py | Passwords, session lifecycle and signed token checks |
| policies.py | Effective access, revision checks and scoped credential lifecycle |
| transfers.py | Streaming, content addressing, immutable paths and receive handling |
| packages.py | Python project names, Simple API and RPM indexes |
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
- [Monitoring pipeline](OBSERVABILITY.md) is the proposed event flow. See [engineering direction](ENGINEERING.md) for the next refactoring steps.
- [Recovery set](BACKUPS.md) covers offline capture, independent storage and isolated restore.
