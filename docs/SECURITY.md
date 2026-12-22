# Uplink security and deployment boundaries

This preview requires a trusted operator and a private network. The default local authentication mode is for development. Never expose HTTP Basic credentials to untrusted networks. Use TLS at the edge and authenticated, encrypted service connections inside the cluster. The chart does not supply certificates or a mesh.

## Browser identity preview

In local mode, [OpenID Connect](ACCESS.md#browser-openid-connect-preview) supports enrolled readers alongside local accounts. Keep a recovery administrator. The provider must support public clients and S256 PKCE. Browser ID tokens never serve as API credentials. Disable the integration to revoke all of its sessions immediately. Issuer-side account removal alone can leave a session valid for up to 15 minutes.

## Enroll an identity gateway

Use an identity-aware gateway that authenticates the browser with your provider and forwards a signed access token as Authorization Bearer on every API and file request. Strip untrusted identity headers, enforce CSRF protection for browser sessions and allow streaming large requests. Configure your issuer to assign only the necessary Uplink scopes. The chart does not perform an interactive OAuth redirect itself.

Create a Secret named uplink-issuer with a public.pem key holding the provider's RSA verification public key in PEM format. Do not supply a signing key. The existing application Secret still needs DATABASE_URL. Example settings for a configured release follow.

```sh
helm upgrade uplink ./charts/uplink --reuse-values \
  --set auth.mode=jwt \
  --set-string auth.issuer=https://issuer.example.org/ \
  --set-string auth.audience=uplink --atomic --wait
```

Use the issuer's exact identifier. Drain traffic during the transition so requests cannot reach old local-auth pods. The API and transfer pods each check the signature with the pinned key and accept only RS256 access tokens with typ at+jwt or application/at+jwt. Required claims are iss, aud, sub, exp, iat, jti, client_id and scope. Maximum lifetime is 900 seconds. Space-separated scopes uplink:read, uplink:write and uplink:admin grant reader, writer and admin respectively. Highest matching scope wins. Local passwords and static tokens are disabled in jwt mode. Manage identities at the issuer. The local account screen does not provision issuer identities.

Rotate the public key Secret in coordination with the issuer. Mounted keys are reread per request. There is no automatic JWKS discovery, simultaneous key rollover, token revocation list or sender binding. See [RFC 9068](https://www.rfc-editor.org/rfc/rfc9068.html) for the access token profile.

## Storage and isolation

Mount encrypted filesystems for both PVCs, PostgreSQL, temporary storage and backups. Require an encrypted storage class backed by your KMS or LUKS and verify the actual mounts. The chart can provision or reuse claims and cannot prove encryption. Files are plaintext to authorized processes on an unlocked filesystem. Protect keys separately from volumes, enable Kubernetes Secret encryption at rest and limit who can exec into workloads. Avoid storing secrets in metadata.

The single-node evaluation uses a LUKS2 volume for the artifact store, mirror and database. It is not a production key management design. The example NetworkPolicy assumes the release name and namespace uplink and a PostgreSQL pod labeled app=postgres. Adapt the selectors before applying. It restricts inbound connections to internal services. Also restrict gateway access and egress according to site policy.

Before production, address global roles, connection limits, login throttling, audit logging, quotas, database least privilege, backups and denial-of-service controls. The current Python HTTP server is a development server.

## Console sessions

Local mode requires a first-use password change for the bootstrap administrator, including on upgrades from 0.3 without an administrator account row. Choose a unique initial secret. A known test password permits anyone with network access to claim the first login. Keep the test service isolated. Do not roll back to versions that accept an old bootstrap secret directly.

The console uses fixed /sign-in and /console paths. No return URL is honored. The server requires a session cookie and a matching tab token for mutations. Login rotates the current browser session. Switching identities, signing out or changing an account revokes its previous session as applicable. Authorization is checked again when publishing uploads. An invalid or expired session returns HTTP 401 and the client discards its form without replaying it. Server sessions expire after 15 minutes without authenticated API activity or eight hours total.

Use HTTPS and leave auth.secureCookie enabled outside loopback development. The development exception is UPLINK_SECURE_COOKIE=false. With JWT mode the gateway must forward the current access token on every request. CLI clients may still authenticate directly using HTTP Basic or Bearer credentials. Test browser isolation with python tests/integration/browser_sessions.py after installing Playwright Chromium.

## Verification boundary

The HTTP listener defaults to 32 concurrent sockets per replica and a 120-second idle socket timeout. It rejects duplicate sensitive headers and ambiguous body framing. Security-sensitive endpoint expectations live in the [test inventory](TESTING.md). The ingress must still enforce appropriate upload limits, TLS, request budgets and authenticated network boundaries. Readiness alone cannot demonstrate those properties. Follow the [recovery guide](BACKUPS.md) before upgrades.

## Report a security concern

Use the repository Security tab to report privately when private vulnerability reporting is enabled. Otherwise request a private contact from the maintainer without posting details. Do not publish live credentials, customer data or reproduction details in public issues. Include the affected version, configuration, impact and sanitized evidence privately. Maintainers should acknowledge, assess exposure, contain and revoke affected credentials, test the fix and coordinate disclosure.

## Key inventory and operating checks

| Material | Operator checks |
|---|---|
| Local bootstrap and optional static token | Confirm the first admin rotation completed. Replace the spent bootstrap value with a unique random value and restart API and transfer pods. Omit the optional token unless needed. |
| PostgreSQL | Use a dedicated login with no superuser, role creation, database creation, replication or bypass privileges. The current startup path needs CREATE in the application schema and ownership of migrated application tables. Separate the cluster administrator. Require verified TLS and test pg_dump after permission changes. |
| Registry credentials, registry HTTP secret and peer credentials | Use independent keys. For the two AES keys use 32 random bytes each encoded as hex. Reconcile every encrypted record and older recovery point before changing a key. Preserve the original keys for recovery under separate custody. |
| Backup encryption and disk unlock | Use different values per purpose. Escrow off host, restrict access and rehearse recovery. A new archive key cannot open earlier archives. Verify retained copies before retiring a key. |
| Provider verification keys and TLS | Verify issuer, audience, validity dates, chain, SANs and expected usage. Keep private CA material outside the application. Test rotation and rejection of retired credentials. |
| Machine, cloud and monitoring credentials | Inventory grants, last use, expiry and revocation. Prefer workload identities. Remove unused secrets after checking rollback and restore dependencies. |

Record owner, purpose, consumers, rotation date, expiry, escrow location and last recovery test in a restricted inventory. Never record key values in this repository. Check Secret encryption in the control plane separately from PVC encryption. Limit Secret reads and pod exec. Recheck live pods after a rotation because environment values persist until restart. See [Kubernetes Secret guidance](https://kubernetes.io/docs/concepts/security/secrets-good-practices/) and [PostgreSQL role attributes](https://www.postgresql.org/docs/current/role-attributes.html).
