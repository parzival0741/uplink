# One-way replication

Servers do not automatically trust each other. The destination explicitly authorizes a sender with a repository-specific upload key. The sender checks the server certificate against its trust store or a supplied CA file. The destination authenticates possession of the key. This is not mutual TLS or proof of the sending machine's identity.

```mermaid
sequenceDiagram
  participant A as Source mirror
  participant P as Sender job
  participant B as Destination
  participant D as Destination catalog
  P->>B: Verify HTTPS certificate and hostname
  P->>B: GET /receive/repo with receiver key
  B->>D: Verify grant and expiry
  alt Grant absent, expired or wrong
    B-->>P: 403 stop before upload
  else Accepted
    B-->>P: 200
    P->>A: Read manifest and verify source hash
    P->>B: PUT path, bytes, metadata and SHA-256
    B->>B: Validate type and recompute SHA-256
    B->>D: Recheck grant before commit
    B-->>P: Matching digest or reject conflict
  end
```

1. Create a destination repository of the corresponding type. Restrict user access as needed. Select **Policies → Edit policy → Receive replicas → Issue key**. Place the key in the sender's secret store, mounted as a file. Never paste it into a URL or commit it.
2. At the source select only the desired repositories and click **Enable replication**. The worker copies existing and new artifacts into the configured mirror volume. Check the pending count. This step alone does not contact another server.
3. Run the sender where it can read the single repository's mirror directory, ideally a read-only volume mount. The sender is also included in the service image. Require an HTTPS destination. For a public CA omit the cafile option.

```sh
PYTHONPATH=backend/src python -m uplink.replicate /mirror/wheels https://downstream.example.org/receive/wheels \
  --keyfile /run/secrets/wheels-receiver --cafile /run/certs/downstream-ca.pem
```

4. Verify the returned digest and browse the downstream with an independent read credential. Rerun for another batch. Schedule externally only after arranging key rotation. The sender scans all manifests on each run and stops on the first failure. It does not follow redirects. Identical deliveries are safe to retry. Different bytes or metadata at the same destination path return HTTP 409. Use new versioned filenames.
5. To stop transfers, revoke the downstream key, stop the sender job and remove the upstream replication rule. Existing copies remain. Removing a rule alone leaves previous mirror manifests available for manual replay.

Received files are marked copied so they do not feed the next local mirror automatically. There is no reverse grant, deletion propagation, remote scheduler, per-peer queue, automatic renewal or automatic resolution of conflicting writes. The local HTTP lab does not expose a remote TLS endpoint. Configure a TLS gateway before connecting live sites.
