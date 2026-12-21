# Choosing storage and scaling out

Storage provisioning and the package byte backend are separate settings. The chart supports either approach to claims from the [Kubernetes storage model](https://kubernetes.io/docs/concepts/storage/persistent-volumes/).

| Choice | How to configure | Required behavior |
|---|---|---|
| Existing volumes | Leave storage.*.create false. Set storageClaim, mirrorClaim and backup.claim to existing PVC names | Same namespace. For a static PV bind it to a PVC first |
| Dynamic volumes | Merge [storage class settings](../examples/storage-class.yaml) with your values | Set create, className, size and accessMode for each tier. An empty className uses the cluster default |
| S3 | Add [S3 values](../examples/s3-values.yaml) | Private bucket and restricted identity with multipart upload, read and abort permissions |
| Azure Blob | Add [Azure values](../examples/azure-values.yaml) | Private container and HTTPS account endpoint, plus data-plane credentials |

Use separate encrypted volumes. Data needs POSIX hard links, atomic rename, locking and read/write access across nodes. The mirror and backup volumes have one writer each. Provision sufficient space for backups plus one in progress. The chart annotates dynamically created claims for retention on uninstall. Check the underlying PV reclaim policy separately.

## Object-backed packages

```mermaid
flowchart TD
  U[Uploader] --> T[Transfer service]
  T --> S[Stage and validate SHA-256]
  S --> D{Blob provider}
  D -->|filesystem| P[(Shared data PVC)]
  D -->|s3 or azure| B[(Private object storage)]
  P --> M[Publish catalog row]
  B --> M
  R[Registry sidecar] --> P
  I[Package indexes and remote snapshots] --> P
```

Set blobs.provider to filesystem, s3 or azure. The object key is uplink/v1/sha256 followed by the first two digest characters and the full digest. No client-provided filename enters the object key. The transfer and worker tiers receive provider settings. API and web do not receive object credentials. Use a Secret reference, never credential literals in Helm values.

- For [S3](https://boto3.amazonaws.com/v1/documentation/api/1.35.6/reference/services/s3/client/upload_fileobj.html), use AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, optional AWS_SESSION_TOKEN and AWS_DEFAULT_REGION, or leave credentialsSecret empty for an SDK credential chain configured by your platform. An optional endpoint must use HTTPS.
- For [Azure](https://learn.microsoft.com/azure/storage/blobs/storage-quickstart-blobs-python), use AZURE_CLIENT_ID, AZURE_TENANT_ID and AZURE_CLIENT_SECRET with an authorized service principal, or configure DefaultAzureCredential externally. The Azure storage key fallback uses AZURE_STORAGE_KEY. Use managed identity when available.
- Enforce encryption at rest, private access, versioning and lifecycle rules at the provider. Scope access to one deployment prefix or container. Clean up unfinished multipart uploads and unreferenced objects separately.

The current adapter stages each download and checks SHA-256 before sending the first byte. Plan encrypted scratch capacity for the largest concurrent transfers. Full RPM indexing may materialize a whole repository. OCI registry storage, remote metadata and indexes stay on the data PVC. Object mode does not remove this dependency. The [Distribution project](https://distribution.github.io/distribution/about/) has its own storage drivers. Enabling them directly would break Uplink's current tag inventory and backup flow.

Changing provider settings alone does not migrate old files. Take a verified online backup and restore to a new empty environment. Apply the same blob environment variables to the restore Job as the target transfer tier. Test with a dedicated bucket or container before routing traffic. Keep the old deployment until validation completes.

## Adding a node

A new node provides scheduling capacity. Kubernetes will not move existing replicas simply because the node joined. Place new replicas across nodes, verify the shared PVC really mounts from both nodes and check PostgreSQL connection headroom. A lab hostPath labeled RWX still points to a disk on one machine. Migrate it before scheduling on another node.

The HTTP tiers are independently scalable. Registry capacity follows web replicas. The worker is deliberately a single writer. Database connections, hashing credentials, metadata indexing, storage bandwidth and file locks can limit throughput first. Match replica counts to measured latency and connection budgets. The [lab measurements](VERIFICATION.md) compare replica counts on a single node.

## Managing storage in 0.11

Sign in as an administrator and open **Storage**. The overview shows the worker's last filesystem sample, the total logical size of live files, Trash and the collection queue. For cloud backends the volume gauge measures local staging space. It cannot report bucket capacity. Two paths with the same digest count twice toward quotas even if they occupy a single blob. Virtual repositories use their members' storage. Hosted OCI images and Helm charts have [separate tag controls](OCI.md#tag-lifecycle) and are excluded from package quotas and collection. Remote OCI caches share the package store. [Check cache](OCI.md#inspecting-registry-storage) after cleanup to find missing dependencies.

1. Open **Edit safeguards** to set the volume warning percentage, free-space reserve and Trash grace period. Warnings appear in the console. The reserve is a per-transfer check. Concurrent staging can still exhaust a disk. Leave room for indexes, temporary downloads and backups.
2. Filter by repository and choose **Manage**. Under **Edit storage policy**, set a logical quota and optionally protect releases with immutability. Zero disables a limit. New paths are allowed under immutability. Existing paths cannot be changed or removed while it is on. An administrator can turn it off. Use **Protect** for an individual file. Package formats may impose additional write restrictions.
3. Choose a minimum age and how many newest files to retain. Hosted age counts from creation and remote age counts from last use. Both conditions apply when both are set. Newest means files ordered by creation time, then path, not semantic versions. Review related files together, especially Maven sidecars and signed APT trees. Prefer protecting complete releases or disabling automated cleanup there.
4. Run **Preview cleanup** before enabling automation. The preview covers at most 500 paths. If the selection changes, request a fresh preview. Automatic cleanup runs in the worker, skips remotes explicitly configured offline and moves matches to Trash. An upstream outage alone does not set offline mode. An evicted remote file may need an upstream fetch on the next request.
5. To remove a whole repository choose **Delete repository**, resolve the displayed dependencies, and type its name. **Trash** restores an entire batch or repository. Restores reject conflicting paths, changed repository identities and quota overruns. Restored repositories start restricted with automatic cleanup disabled. Reissue credentials and review grants. Restored files start a new age window.
6. Check **History** for the latest 50 actions. The default grace period is 30 days. Changing it affects future entries. Expiry only triggers permanent removal when automatic purge is enabled. Manual purge requires typing PURGE and is irreversible in Uplink.

```mermaid
flowchart TD
  Live[Live file] -->|Delete or apply retention| Trash[Recoverable batch]
  Trash -->|Restore after checks| Live
  Trash -->|Manual purge or enabled expiry| Queue[Queued digest]
  Live -->|Replace generic content| Queue
  Queue -->|Collector enabled and at least one hour old| Check{Any live or Trash reference?}
  Check -->|Yes| Keep[Keep shared bytes]
  Check -->|No| Remove[Delete package blob]
```

### Deployment and recovery

Quotas, automatic cleanup, automatic purge and physical collection start disabled. The worker measures pre-upgrade files in batches of 500. Their age starts at inventory. Investigate missing objects in worker logs if counts remain incomplete. Quota changes and repository deletion require complete measurements. A rejected write can return HTTP 507. Check both free space and repository limits.

To enable physical collection set the chart value `collectBlobs: true` after verifying backups and exclusive ownership of the data volume or bucket prefix. Never share that prefix with another catalog. The worker needs write access and the provider's object deletion permission. Cloud versioning and retention can keep billed copies. Only explicitly queued digests are considered. Old orphan files, registry storage, metadata snapshots, mirror copies and unfinished multipart transfers need separate maintenance. Deletions do not propagate to peers. The queue size is not an estimate of reclaimable bytes.

Administrator clients read GET /storage with optional repo, q, after and offset parameters. POST /storage accepts global, settings, preview, apply, pin, unpin, trash, archive, restore and purge actions. Supply the current revision for settings, the preview token for apply, and the observed digest for file operations. See [lifecycle tests](../tests/unit/test_lifecycle.py) for request fields.
