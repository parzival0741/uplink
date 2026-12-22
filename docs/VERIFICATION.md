# Uplink verification on k0s

See [0.16.0 release qualification](#0160-release-qualification) and [scale measurements](SCALE.md).

## 0.9 test environment

The test used a single k0s node in a VM with four vCPUs and about 5.8 GiB of memory. The live test and recovery deployments use separate namespaces, databases and data volumes. Both use the filesystem package provider. The original local console is a separate deployment.

## Two-hour run completed

![Measured request rate, latency, memory and node CPU](load-test.svg)

On 18 December 2026 from 05:13:34 to 07:13:34 UTC, the client completed **56,124 HTTPS requests in 7,200.09 seconds** across 120 intervals. All expected statuses, repository lists and byte comparisons matched. There were 38,164 checked file reads, 2,245 uploads, 8,980 expected access denials and 6,735 successful policy, metadata and package index requests. These totals exclude fixture seeding. The average was 7.79 requests/s. The median of the interval p95 latencies was 127.5 ms, with individual p95s from 101 to 191 ms. No application 5xx responses or telemetry queue drops were recorded.

| Requests per batch | Two replicas, requests/s | Three replicas, requests/s | Median interval p95, two replicas | Median interval p95, three replicas |
|---|---:|---:|---:|---:|
| 1 | 3.12 | 3.12 | 121.5 ms | 119.5 ms |
| 2 | 6.25 | 6.25 | 127 ms | 122.5 ms |
| 3 | 9.37 | 9.37 | 133.5 ms | 131.5 ms |
| 4 | 12.50 | 12.49 | 136.5 ms | 140 ms |

The table excludes the interval crossing the scale event and the short final interval. The third transfer pod became ready at 06:13:35 UTC. The client set the traffic ceiling. The third replica gave no clear advantage at these rates. The lab also handled backup jobs, client checks and console updates during the run. This was a live service exercise, not a controlled saturation benchmark.

**Keep the current memory limits for this workload.** The highest internal working set was 36.4 MiB for the worker, 35.4 MiB for transfers and 27.2 MiB for the API, each with a 512 MiB limit. Independent Kubernetes samples began about 11 minutes in, so the graph misses earlier peaks. Across 217 node samples, available memory stayed above 3.55 GiB. Node CPU averaged 0.97 cores and peaked at 1.54 of four. Repeat with concurrent large uploads, large indexes and a separate load generator before sizing production. A second physical node and node failure were not tested.

## Online backup and full recovery

While readers and a publisher were active, an administrator used Chromium to set the backup folder to production, schedule an hourly run and keep two copies. Two manual runs and the scheduled run produced two retained archives and one expired entry. The service stayed available during capture.

An isolated [restore Job](../examples/restore-job.yaml) populated an empty PostgreSQL 16 catalog and fresh storage from an encrypted backup. Verification covered 1,214 distinct catalog content hashes, registry digests and the native client checks below. All 1,000 original fixture files matched byte for byte over HTTPS on the recovered deployment. Sessions, machine secrets, telemetry and prior jobs are intentionally outside the recovery set. Reissue credentials, verify the repository contents and re-enable scheduling after recovery. See [backup operations](BACKUPS.md).

Testing exposed an incompatibility between the newer pg_restore client and PostgreSQL 16. The recovery path now handles the unsupported transaction_timeout preamble. A successful lab restore does not cover a failed node, lost encryption key, simultaneous registry retagging or cloud-provider outages.

## TLS

The isolated deployment trusted a self-signed lab CA and a server certificate with the DNS and IP identities used by clients and services. The gateway verified upstream certificates for the application and registry. PostgreSQL used verify-full and reported TLS 1.3 connections. The [probe](../tests/integration/tls.py) verified readiness with TLS 1.2 (ECDHE-RSA-AES256-GCM-SHA384) and TLS 1.3 (TLS_AES_256_GCM_SHA384). An unknown issuer and an incorrect hostname both failed. Strict certificate checks required the CA key-usage extension. A shared lab certificate should be replaced by separately rotated keys in production. This test covers server authentication, without mutual TLS. See [TLS setup](TLS.md).

## Package delivery

| Client | Result |
|---|---|
| pip | Downloaded packaging 25.0 on both deployments |
| DNF | Loaded metadata and resolved liburing 2.9-2.fc43 on both |
| Maven and Java 21 | Resolved the example release with dependency:get and ran the JAR, which printed Uplink Maven OK |
| Podman | Pushed a test image, pulled through the virtual repository and compared manifest digests after recovery. The read-only scanner was correctly denied a push (403). No denied tag was created |
| Helm | Published an OCI chart and compared the virtual pulls with the original archive before and after recovery |
| APT | On a disposable Ubuntu 24.04 client, disabled other sources, updated from Uplink and installed Cheese 44.1-1build4. Verified the installed version and source. Compared a restored package with the original |
| pip and DNF offline | In a separate local integration test, warmed remote caches, stopped upstreams and exercised virtual repositories and member permissions |
| S3 and Azure Blob | Separate HTTPS emulator tests with Moto and Azurite round-tripped 10 MiB and rejected corrupt content. Real cloud credentials, cluster failover and cloud restore remain untested |

The signed APT snapshot served 198 packages for this installation. It is not a complete Ubuntu update mirror. The disposable client was powered off after testing. No host update sources were changed. The OCI test used Podman. Both OCI members were hosted repositories. See [operations](OPERATIONS.md) for repository layouts.

## Docker and containerd follow-up

On 18 December 2026, a separate TLS compatibility check used the original pilot registry. Docker imported a Linux amd64 BusyBox image with an entrypoint that prints `uplink-runtime-ok`. Each client published to **prod-docker-external/runtime** with builder credentials, pulled through **prod-docker/runtime** as scanner and executed the image. Docker removed its local tag before pulling and also successfully pulled the earlier Podman image.

| Client | Published tag | Builder manifest PUT | Scanner pull and execution | Scanner manifest PUT |
|---|---|---|---|---|
| Docker Engine 29.1.3 | docker10 | 201 Created | Passed | 403 Forbidden, expected |
| Ubuntu containerd 2.2.1 | ubuntu10 | 201 Created | Passed | 403 Forbidden, expected |
| k0s containerd 2.3.8 | k0s10 | 201 Created | Passed | 403 Forbidden, expected |

The gateway logs confirmed the principal and response for all six manifest writes. Only the three authorized tags were present. All three referenced the same manifest, `sha256:6f4f0f42748eca2d2f26d3e4f0adab89c13a9f787a927172098731710040ae05`. The 403 responses represent successful enforcement of the scanner's read-only policy. No authorized push failed.

The containerd checks used `ctr images pull` and `ctr images push` with the local resolver, a trusted lab CA and temporary per-host authentication configuration, followed by `ctr run` in an isolated runtime namespace. This covers direct runtime usage. Kubernetes kubelet pulls using imagePullSecrets, multi-platform manifests and recovery of the new tags were outside this follow-up.

## Repeat the workload

Use an isolated deployment and throwaway identities only. Create a hosted generic repository called load and a populated PyPI repository called python. Configure a publisher writer and consumer reader. Configure scanner with [the three read-only OCI targets](ACCESS.md) and no other grants. Ensure the scanner cannot read hidden or load. The fixture expects the same disposable test password for all three identities, read from a protected file. Do not use production credentials.

```bash
export UPLINK_TEST_HOST=localhost UPLINK_TEST_PORT=19443
export UPLINK_TEST_CA="$KEYDIR/ca.crt"
export UPLINK_TEST_PASSWORD_FILE="$KEYDIR/test-password"
python tests/integration/soak.py --seed --seconds 0
python tests/integration/soak.py --seconds 7200 > results.jsonl
# After recovery, point the port at the restored gateway.
UPLINK_TEST_PORT=19444 python tests/integration/soak.py --verify --seconds 0
```

The [bounded client](../tests/integration/soak.py) opens a verified TLS connection for every operation. Each cycle mixes file downloads, uploads, package index requests, metadata reads and access assertions. The client checks bytes on file reads, the exact scanner repository list, anonymous rejection, denied reads, denied writes and denied registry access. Expected 401 and 403 responses count as successful checks. This is defensive regression testing, without an independent penetration assessment or certification. See [endpoint coverage](TESTING.md).

The workload schedules batches at least 320 ms apart, cycling from one to four concurrent requests in ten-minute steps. Scale the transfer deployment from two to three replicas at one hour. Compare windows with matching concurrency. This experiment measures response under a fixed pacing limit. To evaluate additional nodes, use truly shared volumes and repeat with an external client, controlled placement and failover tests.

## Remote logging and Fedora 44 on 0.9.1

On 20 December 2026 an isolated k0s release ran the administrator Logs view against PostgreSQL and a real HTTPS Fedora upstream. A second standalone test used a disposable SQLite catalog. The tests kept the original user repository unchanged.

| Case | Observed result |
|---|---|
| Cache only, empty repository | HTTP 502 with an explanation that no local index exists and upstream requests are disabled |
| Homepage used as a repository root | The standalone test reported HTTP 404 from the upstream repodata/repomd.xml request |
| Mirror timeout on k0s | Metadata succeeded. Two subsequent file requests returned 502 and recorded the upstream timeout |
| [Fedora 44 Everything x86_64](https://dl.fedoraproject.org/pub/fedora/linux/releases/44/Everything/x86_64/os/) | The browser metadata check built an index of 75,858 package entries in 21.645 seconds. The upstream XML expands to 185,300,395 bytes |
| First package request | 200 in 2,325 ms. Logs recorded a metadata hit, package miss and successful storage |
| Repeat request | 200 in 90 ms. Logs recorded a local cache hit |

Both downloads of liburing-2.13-2.fc44.x86_64.rpm contained 45,644 bytes. The catalog, stored file and both responses matched the upstream SHA-256 digest `02a61fe09711808b2a709cb744ab69f73bf34ea359e27ffde1b01d0173faebb3`. Timings are individual observations. The separate pip and DNF regression verified offline fallback, member permissions and the Logs workflow. Reader, writer, anonymous and exporter requests were denied access to the log view.

## Peer transfers and remote removal on 0.10.0

Two installations on a single k0s node used separate namespaces, PostgreSQL catalogs and volumes. The initiating worker trusted the lab CA and one private HTTPS hostname and port. Chromium created a push and a pull with 15-minute schedules. The immediate runs copied a file in each direction, including a nested path with a space and string metadata. The received bytes matched. Manually repeating each rule reported one unchanged file and zero copied. After revoking the receive and export grants, both attempts returned the expected HTTP 403. The test exercised immediate and manually retriggered runs, without waiting for the next scheduled interval.

A browser check removed a disposable remote and confirmed the settings endpoint returned 404. Unit tests covered virtual and policy references, file count changes, stale confirmations after recreation and preservation of another repository's shared records.

## Storage lifecycle on 0.11.0

Upgraded an isolated k0s namespace with PostgreSQL and the filesystem provider. A TLS 1.3 client wrote the same 28-byte payload to two paths under a 56-byte quota. The next path returned 507. A protected path rejected deletion with 409. Restoring the deleted file and later its entire repository preserved the payload. Chromium opened Storage and displayed the cleanup preview. The online backup finished with a repository in Trash (501,909,663 archive bytes). This run did not repeat the full disaster restore.

Enabled collection only in the isolated namespace. Advanced the queue timestamp for the test digest to simulate the one-hour delay. After the first collection pass the second repository still served identical bytes. After its final purge and a second accelerated pass, the file disappeared from disk. No live S3 or Azure deletion was tested.

Local regression checks passed 28 unit and HTTP tests, three chart tests, strict Helm lint and the Chromium session suite. The offline clients retrieved two RPMs and two wheels and checked their hashes. Earlier sustained load measurements above apply to the versions identified there.

## OCI tag controls on 0.12.0

An isolated k0s release with TLS 1.3, PostgreSQL and two gateway replicas hosted Uplink Helm charts 0.10.0, 0.11.0 and 0.12.0. Chromium saved a keep-two policy, previewed exactly 0.10.0, retired it and protected 0.12.0. Hosted and virtual tag listings omitted the retired name.

| Check | Observed |
|---|---|
| GET and HEAD for retired 0.10.0 by name through both repositories | 403, expected denial |
| Manifest GET by the retired version's digest through both repositories | 200 |
| Manifest GET by protected 0.12.0 through both repositories | 200 |
| Manifest PUT to retired and protected names | 403, expected denial |
| Helm pull of protected and restored charts through the virtual repository | Both archives matched the original files byte for byte |
| k0s containerd push of a Docker image to another namespace | Initial mount proposal failed with 403. After implementing the full-upload fallback, the push succeeded |
| containerd pull and run through the virtual repository | Printed uplink-runtime-ok |
| Protect, unprotect, retire and restore the container tag | The native virtual tag list hid and restored the name |

The Helm client initially tried HTTP for a loopback address. Using the certificate's DNS name inside the VM allowed verified TLS. The container runtime test used containerd. Docker Engine and Podman were not rerun for this version. No physical registry reclamation or multi-node testing was performed. Local regression checks passed 34 unit and HTTP tests, three chart tests, strict Helm lint and the Chromium session suite.

## Remote OCI cache on 0.13.0

Chromium created an OCI remote and virtual repository on an isolated TLS k0s deployment. A separate HTTPS fixture served a Helm chart and a runnable OCI image. Initial fixture metadata lacked Helm's manifest content type and Uplink rejected it with 502. The corrected fixture supplied the OCI media type. Containerd reused existing local layers on the first pull, and a direct offline check timed out for an uncached config. Explicitly requested all descriptors, then stopped the upstream pod again.

All eight requests through the virtual repository matched the source bytes offline. They covered two manifests by tag and digest, both configs and both payloads. Helm pulled the original chart byte for byte. Containerd pulled and executed the image. The upstream fixture rejected any client Authorization header. This exercise did not test live Docker Hub, private credentials or every platform of a multi-architecture image.

## Inventory and offline coverage on 0.14.0

Upgraded the isolated PostgreSQL k0s installation from 0.13 with the HTTPS fixture still stopped. In cache-only mode, all eight virtual registry responses matched the source bytes. Helm retrieved the same chart and containerd ran the image. A browser session reindexed a hosted namespace, opened Inspect and showed four tags referencing the same image layer. Check cache showed the remote tree. Moving its layer to Trash caused inspection to flag the missing layer and a cache-only GET returned 404. After restoring the file all eight byte comparisons passed again.

On the local [synthetic SQLite fixture](../tests/integration/oci_inventory.py), 5,000 tags across 50 images pointed at a single manifest. Reading the first 100 rows took a median 270.8 ms over five live scans and 1.0 ms over 20 indexed reads. Initial indexing took 277.5 ms. These are local function timings excluding HTTP, PostgreSQL, concurrent writes and diverse layer graphs. They do not predict production throughput.

The local regression run passed 42 unit and HTTP tests, three chart tests, strict Helm lint and session browser checks.

## 0.15 registry credentials, offline delivery and backups

The k0s TLS pilot pulled hello-world:latest from the public Docker Hub library namespace and runtime:stable from a password-protected Distribution 3 registry. The private upstream refused anonymous requests. Chromium created both remotes, saved credentials, tested the live manifest, confirmed that a replacement with a wrong password failed with 401, removed the identity, and restored a working credential. A Docker Hub account token was not used. Basic-to-Bearer credential exchange was tested with simulated responses.

For the offline test the private registry was stopped, the Docker Hub API and token host resolved to loopback in the isolated transfer pods, and both remotes were set to cache-only. A fresh containerd 2.3.8 daemon with an empty content store pulled and ran both Linux amd64 images. All seven SHA-256 values matched the online pass, covering the Hub index, both manifests, configs and layers. This test does not establish offline coverage for other platforms.

On the review installation a failed manual snapshot had only a broken pipe diagnostic. Its package and mirror alone required 10.5 GiB of uncompressed archive data on a shared volume with about 9.4 GiB available at investigation. Original GPG stderr was unavailable. After duplicate handling the retry produced a 5,825,062,778-byte encrypted archive. Streaming decryption verified archive integrity, a catalog dump, the SHA-256 of the 5.25 GiB artifact and a mirror reference. Separate unit tests restored independent copies. No full live cluster restoration was performed for this snapshot.

Local regression checks passed 50 unit and HTTP tests, three chart tests, strict Helm lint and browser checks.

## 0.15.1 dedicated storage drill

On single-node k0s we attached an 80 GiB encrypted virtual disk, reserved a 76 GiB local PV with a worker-only PVC and byte-compared the migrated daily archive. We ran three sequential backups in a separate folder with retention set to two. Each completed in 28 seconds at 5,825,062,778 bytes. The oldest was marked expired and removed. The daily archive remained intact. We returned the live settings to manual, daily folder, keep seven.

The live PostgreSQL ingress policy rejected the initial test Job. We kept that policy and ran two fresh Jobs with independent loopback PostgreSQL 16 instances, read-only archive mounts and separate output directories. Both retained archives restored three repositories, two accounts, zero sessions and disabled schedules. Each restored 5,637,144,576-byte artifact and mirror matched SHA-256 `2ca303b6d643b335d6b45d5b8a627844dd118a637abaeb9bd34785cb47c15931`. This exercise validates recovery of the catalog and files. It did not cut over live traffic or simulate the loss of the host.

## 0.16.0 release qualification

On December 22, 2026, the three-VM k0s lab upgraded from 0.16.0-alpha.5 to 0.16.0. The controller hosted PostgreSQL 16 and an encrypted NFS export. One transfer ran on each of two workers. We used isolated HTTP with synthetic data. The preceding [24-hour endurance run](SCALE.md#endurance-result) was on alpha.5. The release build passed 58 unit and HTTP tests, seven chart tests and Chromium session checks.

### Abrupt worker loss

1. In a disposable generic repository, write a deterministic 1 MiB file. Verify the acknowledged bytes and rejection of anonymous GET and PUT. Open an overwrite directly to the worker with a declared size of 32 MiB, send 3 MiB of different bytes and leave the request open.
2. Confirm the staging file reached 3,145,728 bytes in the transfer pod. Power off only that test VM without draining. Wait for Kubernetes to report NotReady. Keep the controller and the other worker online.
3. Test through the gateway while the VM is down. After reboot, discover the new pod IP. Compare the original bytes through each worker and the gateway. Write another file through the gateway and read it from both pods. Repeat the anonymous checks.

Both abrupt stops preserved the previously acknowledged content. A sign-in timed out during the first transition. On the second run, a new gateway session, upload and read succeeded while the failed worker was still down, about 83 seconds after power loss. Both pods served that upload after rejoin. Anonymous reads and writes returned 401. This demonstrates recovery with a routing interruption. Clients should check the digest before retrying an interrupted upload.

### Release artifacts

The lab used these local linux/amd64 containerd manifest digests. Build the images in your own registry using the [Helm guide](HELM.md). Rebuilds may differ because the base images can change.

| Artifact | SHA-256 |
|---|---|
| uplink:0.16.0 | `63037877816a4fded90df70b2c4852ed0532b98893bd21b7255436f1644ab76c` |
| uplink-web:0.16.0 | `a1d3475c8967d53f48ba656832c1ff6531dba678159b7ae0bd7a39fac181687d` |
| uplink-0.16.0.tgz | `d9cce86a3f268ab6aea88fe4ce6374528459fbdfc3d7b22a606862be0a6660c8` |

### Shared storage interruption

In the same test lab we disconnected NFS during another incomplete overwrite. The transfer readiness endpoints returned 503 and the gateway probes failed. Kubernetes removed both transfer replicas and both gateways from ready service. PostgreSQL remained online. NFS restarted after 42 seconds. Both transfer pods and both gateways were ready again about 21 seconds later without rolling deployments. The gateway and both transfers returned the original content. New writes were readable on both workers. Anonymous GET and PUT still returned 401.

The volume check limits routing to a stalled mount after detection. It cannot prevent timeouts during detection or provide redundant storage. Use independent storage for shared deployments. Inspect interrupted temporary files when all writers are stopped. Do not delete staging files during an active transfer.

### Upgrade and rollback

This release adds no catalog migration. Confirm a recent encrypted backup and independent recovery key before upgrading. Stop older workers before enabling split mode. Budget PostgreSQL connections across all replicas, including rolling replacements. Preserve the prior Helm revision and values. For an application rollback, stop the new workers, confirm catalog compatibility and restore the previous Helm revision. Use a separate empty recovery target for a data restore. See [deployment](HELM.md) and [recovery](BACKUPS.md).

## 0.16.1 sign-in failover

The 0.16.0 client timed out opening a TCP connection to the web Service before sending the session POST. This identifies the failing hop but does not identify the destination pod. With local HTTP routing alone, a repeat run also exposed DNS failures. The API could not resolve PostgreSQL, gateway probes stalled and the healthy worker lost its ready gateway. The first diagnostic script omitted the CSRF header on a follow-up read. We excluded that run from pass counts.

For the corrected run on three k0s VMs, use the [local routing profile](HELM.md#keeping-sign-in-reachable-during-worker-loss) and confirm both TCP and UDP DNS routes reach the local resolver on each worker. Use a disposable HTTP namespace with synthetic credentials, a rotated local admin password, 1,000 repositories and no outside traffic. Run [session_failover.py](../tests/integration/session_failover.py) from the surviving worker against the web Service name, passing the name as the first argument. Inject SCALE_PASSWORD securely and set UPLINK_DISPOSABLE_DB=1. Do not run against production.

After the first sample, power off the peer during an incomplete overwrite. Keep it down until Kubernetes reports NotReady and a separate gateway write and read complete. Bring it back and compare both replicas. Each sample requires a fresh login within ten seconds, a successful authenticated repository list and an anonymous 401. A timeout, skipped assertion or unexpected status fails the drill. No authentication request is replayed.

On December 22, the corrected test passed all 16 samples at seven-second intervals. Session responses took 155–186 ms. Both workers served the original content and the file uploaded while the peer was offline. This measures one internal Service path on a single physical host. Public ingress, identity provider outages and loss of the database host need separate tests.
