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
