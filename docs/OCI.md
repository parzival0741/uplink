# Hosted OCI registry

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

Install the [0.13 chart](../README.md) with the usual database, storage and application secret. The registry is off by default. Provision a random shared HTTP secret once in the release namespace, preferably via your secret manager. The example uses the current namespace. Keep the same value across web replicas and upgrades. Use TLS on the registry host.

```bash
openssl rand -hex 32 | kubectl create secret generic uplink-registry --from-file=secret=/dev/stdin
helm upgrade uplink ./charts/uplink --reuse-values --set oci.enabled=true --wait
```

The upgrade example assumes a 0.13 release. When upgrading from an earlier chart, supply the full values file including updated image tags and the new OCI settings. The service uses the registry subdirectory on the artifact PVC. Encrypt and back up the entire volume and catalog. Only expose the gateway.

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
helm push uplink-0.13.0.tgz "oci://$HOST/containers"
helm pull "oci://$HOST/containers/uplink" --version 0.13.0
```

Open containers in **Repositories** to inspect the tags, digests and client references. Use native clients for transfers. [Helm derives the chart name and version from the package](https://helm.sh/docs/topics/registries/). See [Distribution settings](https://distribution.github.io/distribution/about/configuration/) for storage and HTTP details.

## Preview limits

Local Basic authentication is the tested client flow. No registry token broker, global catalog, physical deletion, cross-repository mounts or Uplink mirror replication yet. A standard mount proposal with a SHA-256 digest and source starts a fresh upload. The gateway discards both parameters and never shares source bytes. The GUI scans Distribution tag links on the filesystem. Large inventories need an indexed catalog. Registry capacity currently scales with web replicas. The Python process alone cannot serve registry traffic.

## Virtual reads

Choose OCI and Virtual in the creation form. Add hosted namespaces in resolution order. Authorize the virtual namespace and every member. Push images and charts to hosted repositories. Pull through the virtual name using normal registry commands.

```bash
podman login registry.example.org
podman pull registry.example.org/prod-docker/demo:1
helm registry login registry.example.org
helm pull oci://registry.example.org/prod-docker/uplink --version 0.13.0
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

Age comes from the current tag link's filesystem modification time. Ordering uses newest modification first and then ascending tag name for ties. This is independent of semantic version or pull frequency. Zero disables a condition. When both are set both must match. Protected tags count among the newest. Retired tags do not. The current implementation scans tag links, so benchmark large namespaces before enabling automation.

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

Enable OCI in Helm. In **Repositories → Create repositories** choose **OCI · Docker / Helm** and **Remote**. Enter the HTTPS host root or a namespace prefix. Omit the v2 path and trailing image name. For example, a remote called public with origin https://registry-1.docker.io/library/ maps public/alpine to library/alpine. Upstream access is anonymous. The fetcher supports anonymous Bearer challenges from the same host or the Docker Hub token service. It never forwards user credentials. Private addresses require explicit host and port entries in privateOrigins and a trusted TLS certificate. Restrict egress to approved publishers and blob CDNs.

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

Review cache decisions under **Monitoring → Logs**. Use Storage for remote cache quotas, idle retention and Trash. Removing a single layer can make an offline image incomplete. Hosted registry protections and remote cache retention are independent. The cache does not implement private upstream credentials, byte-range resumption, signature enforcement or proactive synchronization.
