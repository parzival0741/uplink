# Replication between Uplink servers

Open **Replication** in the sidebar, or select **Replicate** on a hosted repository row. Choose the local repository first. Use two hosted repositories of the same format on Uplink 0.10 or later. Create the destination before you start. Choose one direction for each flow.

| Desired behavior | Grant access first | Configure the transfer rule |
|---|---|---|
| Source sends files to downstream | On the **destination**, choose **Receive pushes → Issue receive key** | On the **source**, choose **Push to downstream** |
| Downstream fetches files from upstream | On the **source**, choose **Allow pulls → Issue export key** | On the **destination**, choose **Pull from upstream** |

For example, to copy releases from HQ to a branch that only permits outbound connections, issue an export key for releases at HQ. At the branch choose the hosted destination and **Pull from upstream**. Enter the HQ origin such as `https://hq.example.org`, the source repository name `releases`, the export key and a schedule. Do not include a repository path in the server field. **Save and run** starts the first pass. Use **Refresh** to see its result.

```mermaid
sequenceDiagram
    participant S as Source
    participant D as Downstream
    alt Push rule runs on source
        S->>D: Verify HTTPS and present receive key
        D-->>S: Confirm destination type and write grant
        S->>D: Stream missing packages, metadata and SHA-256
        D-->>S: Verify content and acknowledge digest
    else Pull rule runs on downstream
        D->>S: Verify HTTPS and present export key
        S-->>D: Confirm source type and read grant
        D->>S: Request manifest pages and missing files
        S-->>D: Return bytes, metadata and SHA-256
        D->>D: Verify content before publishing
    end
```

## Deployment and trust

A server initiating transfers needs an encryption key. Generate a different random 32-byte hex value per installation and store it as `key` in a Kubernetes Secret. Reference the Secret by name with `replicationSecret` in Helm. Keep key material out of values and Git. Example for an existing release with the 0.10 chart and updated images, assuming the namespace is uplink and no peer Secret exists yet.

```sh
openssl rand -hex 32 | tr -d '\n' | kubectl -n uplink create secret generic uplink-peer-key --from-file=key=/dev/stdin
helm upgrade uplink charts/uplink -n uplink --reuse-values --set replicationSecret=uplink-peer-key --wait
```

Only API and worker pods receive the encryption key. With this option the worker also needs writable data storage to publish pulls. Standalone deployments can supply the same hexadecimal value as UPLINK_REPLICATION_KEY. Use a secure HTTPS console when configuring real credentials. Never use the loopback HTTP lab for production secrets.

- The initiating worker verifies the peer's TLS hostname and certificate. It accepts public trust roots and, when chart TLS is enabled, the chart CA bundle. Include the peer CA there if needed. Standalone workers can use UPLINK_PEER_CA. Redirects are rejected.
- Private addresses require a worker-only allowlist in `privatePeers`, for example `branch.example.org:443,hq.example.org:8443`. Use exact host and port entries, even for default port 443. Restrict worker egress and the peer's /receive/ gateway route separately.
- A receive grant authorizes deposits and comparison checks. It does not authorize downloads. An export grant allows listing and reading one hosted repository. It does not permit writes. Neither grant confers reverse access or machine identity verification via mutual TLS.
- Each repository can have one key per direction. Keys expire in 24 hours by default. Seven and thirty days are available for scheduled rules. The issuing server stores only a hash. The initiating server stores the credential encrypted with AES-GCM and bound to that rule. **Rotate** replaces the old key immediately. Use **Edit schedule or key** on the initiating side to update it. An empty key field during editing retains the previous credential. Renewal is manual.
- Backups omit transfer rules and grant secrets. Reissue keys and recreate rules after recovery. Replacing the installation encryption key also requires reentering the peer keys.

## Operation and troubleshooting

The worker runs one rule at a time. Choose once, every 5 or 15 minutes, hourly, every 6 hours or daily. Intervals run from completion. Scheduled failures retry next interval. Use **Run now** or **Run again** for immediate retries. Pause or remove a rule between runs. Removing a rule preserves all files. Revoke the peer key separately to prevent future access. Revocation cannot recall bytes already transferred.

Each pass scans the source in pages of 100, skipping matching content and metadata. A conflicting path stops that run. Earlier successful files remain. Publish changes under versioned paths. Deletions never propagate. The first release lacks a consistent point-in-time snapshot across concurrent source changes, automatic reconciliation and loop prevention. Avoid cyclic rules. Pulls are limited to 16 GiB per file. Monitor storage and latency on both sides.

| Result | Check |
|---|---|
| Peer HTTP 403 | Verify repository, direction, key expiry and revocation |
| Peer HTTP 409 or conflict | Check artifact types, file hashes and metadata on both servers |
| Origin not public | Verify privatePeers and the DNS name and port |
| TLS verification failed | Check hostname, chain and worker CA bundle |
| InvalidTag | Check the installation encryption key or reenter the peer credential |

Use **Monitoring → Logs** on the server accepting the requests to review /receive/ activity. The transfer rule shows its latest result, counts and next run on the initiating server.

## Other repository modes

- **Repositories → Enable local mirror** copies selected hosted artifacts into the mirror volume. It makes no peer requests. **Disable local mirror** leaves existing copies intact. The legacy `python -m uplink.replicate` sender can still replay a local mirror using a receive key. Peer rules read directly from the package store and do not require local mirroring.
- **Remote** repositories cache requested RPM or Python packages from upstreams. **Virtual** repositories combine other repositories. Neither is a hosted peer target. See [remote management](REMOTE.md).
- OCI, Docker and Helm registry content is outside this transfer engine. Use the [registry documentation](OCI.md) for supported operations.
