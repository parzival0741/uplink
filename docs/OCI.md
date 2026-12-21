# OCI registry and remote caching

The optional registry serves Docker-compatible images and Helm charts under one host. Each Uplink OCI repository is a top-level namespace. Tags below it share that namespace's access policy.

```mermaid
sequenceDiagram
  participant Client as Docker, containerd or Helm
  participant Web as Nginx
  participant Policy as Transfer service
  participant DB as Catalog
  participant Registry as Distribution
  Client->>Web: Registry v2 request
  Web->>Policy: Credentials, original method and target
  Policy->>DB: Account, group, type and repository rights
  alt Denied or unauthenticated
    Policy-->>Web: 403 or 401
    Web-->>Client: Reject
  else Allowed
    Policy-->>Web: Success
    Web->>Registry: Stream without credentials via loopback
    Registry->>Registry: Read or write shared registry storage
    Registry-->>Client: Response via Nginx
  end
```

## Enable on Kubernetes

Install the [0.15 chart](../README.md) with the usual database, storage and application secret. The registry is off by default. Provision a random shared HTTP secret once in the release namespace, preferably via your secret manager. The example uses the current namespace. Keep the same value across web replicas and upgrades. Use TLS on the registry host.

```bash
openssl rand -hex 32 | kubectl create secret generic uplink-registry --from-file=secret=/dev/stdin
helm upgrade uplink ./charts/uplink --reuse-values --set oci.enabled=true --wait
```

The upgrade example assumes a 0.15 release. When upgrading from an earlier chart, supply the full values file including updated image tags and the new OCI settings. The service uses the registry subdirectory on the artifact PVC. Encrypt and back up the entire volume and catalog. Only expose the gateway.

## Publish and consume

Create a hosted **OCI · Docker / Helm** repository named containers. Configure **Policies** for its OCI type and namespace. Use local mode with a writer account for the following example. Set HOST to the public host with optional port and no URL scheme. Use a credential helper and a trusted certificate.

```bash
HOST=registry.example.org
docker login "$HOST"
docker tag myapp:1.0 "$HOST/containers/myapp:1.0"
docker push "$HOST/containers/myapp:1.0"
docker pull "$HOST/containers/myapp:1.0"

helm registry login "$HOST"
helm package charts/uplink
helm push uplink-0.16.0-alpha.3.tgz "oci://$HOST/containers"
helm pull "oci://$HOST/containers/uplink" --version 0.16.0-alpha.3
```

Open containers in **Repositories** to inspect the tags, digests and client references. Use native clients for transfers. [Helm derives the chart name and version from the package](https://helm.sh/docs/topics/registries/). See [Distribution settings](https://distribution.github.io/distribution/about/configuration/) for storage and HTTP details.

## Preview limits

Local Basic authentication is the tested client flow. No registry token broker, global catalog, physical deletion, cross-repository mounts or Uplink mirror replication yet. A standard mount proposal with a SHA-256 digest and source starts a fresh upload. The gateway discards both parameters and never shares source bytes. The worker indexes hosted registry tags for the console. Registry capacity currently scales with web replicas. The Python process alone cannot serve registry traffic.

## Virtual reads

Choose OCI and Virtual in the creation form. Add hosted namespaces in resolution order. Authorize the virtual namespace and every member. Push images and charts to hosted repositories. Pull through the virtual name using normal registry commands.

```bash
podman login registry.example.org
podman pull registry.example.org/prod-docker/demo:1
helm registry login registry.example.org
helm pull oci://registry.example.org/prod-docker/uplink --version 0.16.0-alpha.3
```

Uplink resolves a manifest tag or digest and individual blobs to the first matching member. The console merges the tag inventory by name. The native tags/list endpoint merges visible tags and paginates up to 1,000 names per response. Deletion and writes through a virtual namespace are denied. See the [scanner policy example](ACCESS.md) and [client test results](VERIFICATION.md).

## Tag lifecycle

As an administrator, open **Storage → Registry tags** or choose **Tags** beside a hosted OCI repository. The table shows each image or chart, its tag, SHA-256 manifest digest, link modification time and status. Search or filter by status to narrow the table. Protection and retirement apply to the selected hosted namespace. Virtual repositories inherit their members' controls.

| Status | Pull by tag | Push to tag | Retention |
|---|---|---|---|
| Active | Allowed by policy | Allowed unless frozen | Eligible |
| Protected | Allowed by policy | Denied | Excluded |
| Retired | Denied | Denied | Recoverable |

Use **Protect** for release tags. To prevent subsequent changes to all existing tags, choose **Edit tag policy** and freeze the namespace. A new tag can still be published. The gateway checks each request before it reaches Distribution. A manifest PUT already authorized can complete, so quiesce writers before a sensitive policy change. This is an administrative safeguard, not a guarantee against concurrent first pushes or direct writes to the registry store. Keep Distribution accessible only through the gateway.

To keep two recent releases per chart and retire older tags after 30 days, set minimum age to 30 and newest count to 2. Leave automation off, save and select **Preview retirement**. The preview covers the entire namespace regardless of table filters. Confirm at most 500 entries at a time. A changed selection invalidates the preview. Automatic retirement is opt-in and runs on the worker. The freeze setting disables it.

Age comes from the current tag link's filesystem modification time. Ordering uses newest modification first and then ascending tag name for ties. This is independent of semantic version or pull frequency. Zero disables a condition. When both are set both must match. Protected tags count among the newest. Retired tags do not. Retention still reads live links. Benchmark large namespaces before enabling automation.

Retiring a tag hides it from the console and registry tag lists. The gateway rejects tag pulls and pushes with 403. A retired match in the first member of a virtual repository masks a duplicate in later members. Clients with repository read permission can still pull by digest. No manifest, signature, image layer or chart payload is deleted. Retirement cannot revoke access to compromised content or reclaim storage. Use repository permissions to restrict reads.

To recover, filter by **Retired**, verify the digest and choose **Restore**. Restored tags are protected until an administrator explicitly unprotects them. Review actions in **Storage → History**. Backup restoration preserves marks and disables automatic retirement. Upgrading all gateway and transfer replicas is required for consistent enforcement. Rolling back to a version before 0.12 makes retired tags visible again.

```mermaid
stateDiagram-v2
    [*] --> Active: Publish
    Active --> Protected: Protect
    Protected --> Active: Unprotect
    Active --> Retired: Manual or policy retirement
    Retired --> Protected: Restore
```

For automation, GET /registry-tags accepts repo, q, mark and offset. POST /registry-tags accepts settings, preview, apply, protect, unprotect, retire and restore. Supply the policy revision on edits, preview token on apply and image, tag and observed digest on individual changes. See [test cases](../tests/unit/test_tags.py).

## Remote OCI cache

Enable OCI in Helm. In **Repositories → Create repositories** choose **OCI · Docker / Helm** and **Remote**. Enter the HTTPS host root or a namespace prefix. Omit the v2 path and trailing image name. For example, a remote called public with origin https://registry-1.docker.io/library/ maps public/alpine to library/alpine. Upstream access defaults to anonymous. For a private registry see [saved credentials](#private-registry-credentials). Client login credentials are never forwarded upstream. Private addresses require explicit host and port entries in privateOrigins and a trusted TLS certificate. Restrict egress to approved publishers and blob CDNs.

Create a virtual OCI namespace called combined and select the hosted and remote members. Grant readers access to combined and each member. Hosted content wins before remote lookups. A retired hosted tag blocks fallback. Push only to hosted namespaces. A missing upstream object can fall through on 404. Other upstream failures fail the request unless a previous tag can be served on a transport or server failure.

```mermaid
flowchart TD
  C[Authenticated pull] --> G[Check repository and member permissions]
  G --> H{Hosted match?}
  H -->|Yes| D[Distribution and tag policy]
  H -->|No| R{Fresh or cache only?}
  R -->|Cached| B[Package blob store]
  R -->|Online miss| U[HTTPS upstream]
  U --> V[Validate manifest or SHA-256 and quota]
  V --> B
  R -->|Offline miss| N[404]
```

Pull by a known tag or SHA-256 digest. Uplink caches each requested manifest, config and layer independently. A tag is rechecked after five minutes. The native tag list and console show locally cached tags only. A tag in the list does not guarantee all platforms and layers are present. Prime each required platform from a clean client and verify all referenced blobs before switching **Settings → Cache only**. A warm client can skip fetching layers.

Review cache decisions under **Monitoring → Logs**. Use Storage for remote cache quotas, idle retention and Trash. Removing a single layer can make an offline image incomplete. Hosted registry protections and remote cache retention are independent. The cache does not implement byte-range resumption, signature enforcement or proactive synchronization.

## Inspecting registry storage

Open **Storage → Registry tags** as an administrator. Select a repository or use the **Tags** or **Cache** shortcut on the repository row.

### Hosted tags

Choose **Inspect** to see the tag's indexed manifest tree. Expand the SHA-256 column to see a full digest. **Tag refs** counts indexed hosted tags reaching each object, including retired tags and other namespaces. The shared total counts a digest once even when several child manifests use the same layer. Untagged roots, reverse references such as signatures and external stores are outside this view. A single reference does not establish that deleting the object is safe.

The worker scans current links roughly once a minute. It updates changed tag records, traverses new manifests and retries incomplete results. The console can lag pushes until the next scan. Choose **Reindex** to force the selected namespace to be scanned again, including previously complete roots. Scheduling and manual scans serialize per namespace. Gateway authorization, retirement previews and native pulls continue to use live controls. Online backups exclude the derived index. The worker rebuilds it after recovery.

### Remote tags

Choose **Check cache**. The inspection follows cached manifest indexes, child manifests, configs and layers without contacting the upstream registry. Missing means the required cache entry or local object could not be found. Unavailable includes cloud layers that this preview does not inspect. Invalid indicates a malformed descriptor, manifest digest mismatch or size discrepancy. For missing data, restore the matching file from Trash or enable upstream requests and pull that platform again from a clean client.

The check hashes manifests and checks layer and config sizes on the filesystem. It does not hash all layer payloads, validate signatures or guarantee a working client installation. Confirm offline readiness with a real pull. Graph traversal is limited to 2,048 distinct objects, 8 MiB per manifest and 32 MiB of manifest data per root. Hitting the traversal limit marks the result incomplete.

```mermaid
flowchart TD
    A[Hosted tags] --> W[Worker scans current links]
    W --> I[(Tag and object index)]
    I --> H[Inspect shared references]
    B[Remote cache entries] --> R[Check cache on demand]
    R --> D[Report missing or unavailable objects]
    H --> U[Administrator review]
    D --> U
```

POST /registry-tags accepts reindex with a hosted repo, or inspect with repo, image, tag and the displayed digest. Inspection is read-only. The API rejects mismatched selections. Reindex updates derived data only.

## Private registry credentials

[Provision the credential key](HELM.md#registry-credential-key) first. Use HTTPS. Open **Repositories → Create repositories** or **Settings** on a remote OCI repository. Enter the HTTPS registry root and optional namespace. Do not include credentials in the URL. Choose **Upstream authentication → Username and password or token** and enter a dedicated read-only account. Configure one private repository at a time.

For Docker Hub use https://registry-1.docker.io/library/ for official images, or replace library with your account or organization name. Use a [Docker access token](https://docs.docker.com/security/access-tokens/) with read permissions. For internal hosts, set privateOrigins to the exact host and port and trust the registry CA.

Saving credentials restricts the local repository. Existing explicit grants remain in effect. Check Policies for the remote, its virtual repository and the other members. Removing a credential leaves cached content, grants and restrictions in place. To revoke local reads, change the local policy. Archiving a repository drops the saved credential and restoring the repository requires re-entry.

Open **Cache → Test upstream**, supply the image name relative to the configured namespace and enter a tag or digest. For the library example, enter hello-world and latest. The test reads a live manifest without updating the cache. Cache-only mode blocks the test. A successful probe verifies access to the manifest. Pull the image with a clean client to verify all layers.

The transfer service responds to a Basic challenge on the configured HTTPS registry or supplies the saved Basic credential to a [Bearer token service](https://docs.docker.com/reference/api/registry/auth/) on the same origin. Docker Hub's auth.docker.io/token is an explicit exception for registry-1.docker.io. Requested tokens have repository pull scope. Credentials are stripped from redirected blob requests. External token issuers for other registries are unsupported.

GET /sources returns credentialSet and keyAvailable. For POST /repos the credentialAction field accepts keep, replace or remove. Supply registryUser and registrySecret only for replace. Settings changes require the current revision and generation. POST /registry-tags accepts probe with repo, image and ref. Restrict these calls to administrators.
