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

Install the [0.9 chart](../README.md) with the usual database, storage and application secret. The registry is off by default. Provision a random shared HTTP secret once in the release namespace, preferably via your secret manager. The example uses the current namespace. Keep the same value across web replicas and upgrades. Use TLS on the registry host.

```bash
openssl rand -hex 32 | kubectl create secret generic uplink-registry --from-file=secret=/dev/stdin
helm upgrade uplink ./charts/uplink --reuse-values --set oci.enabled=true --wait
```

The upgrade example assumes a 0.9 release. When upgrading from an earlier chart, supply the full values file including updated image tags and the new OCI settings. The service uses the registry subdirectory on the artifact PVC. Encrypt and back up the entire volume and catalog. Only expose the gateway.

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
helm push uplink-0.11.0.tgz "oci://$HOST/containers"
helm pull "oci://$HOST/containers/uplink" --version 0.11.0
```

Open containers in **Repositories** to inspect the tags, digests and client references. Use native clients for transfers. [Helm derives the chart name and version from the package](https://helm.sh/docs/topics/registries/). See [Distribution settings](https://distribution.github.io/distribution/about/configuration/) for storage and HTTP details.

## Preview limits

Local Basic authentication is the tested client flow. No registry token broker, global catalog, delete, cross-repository mounts, remote proxying, tag immutability or Uplink mirror replication yet. Clients requiring mounts may fail. The GUI scans Distribution tag links on the filesystem. Large inventories need an indexed catalog. Registry capacity currently scales with web replicas. The Python process alone cannot serve registry traffic.

## Virtual reads

Choose OCI and Virtual in the creation form. Add hosted namespaces in resolution order. Authorize the virtual namespace and every member. Push images and charts to hosted repositories. Pull through the virtual name using normal registry commands.

```bash
podman login registry.example.org
podman pull registry.example.org/prod-docker/demo:1
helm registry login registry.example.org
helm pull oci://registry.example.org/prod-docker/uplink --version 0.11.0
```

Uplink resolves a manifest tag or digest and individual blobs to the first matching member. The console merges the tag inventory by name. The native tags/list endpoint returns the first matching repository's list. Deletion and writes through a virtual namespace are denied. See the [scanner policy example](ACCESS.md) and [client test results](VERIFICATION.md).
