# Uplink security and deployment boundaries

This preview requires a trusted operator and a private network. The default local authentication mode is for development. Never expose HTTP Basic credentials to untrusted networks. Use TLS at the edge and authenticated, encrypted service connections inside the cluster. The chart does not supply certificates or a mesh.

## Enroll an identity provider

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

Mount encrypted filesystems for both PVCs, PostgreSQL, temporary storage and backups. Require an encrypted storage class backed by your KMS or LUKS and verify the actual mounts. The chart uses existing claims and cannot prove encryption. Files are plaintext to authorized processes on an unlocked filesystem. Protect keys separately from volumes, enable Kubernetes Secret encryption at rest and limit who can exec into workloads. Avoid storing secrets in metadata.

The single-node evaluation uses a LUKS2 volume for the artifact store, mirror and database. It is not a production key management design. The example NetworkPolicy assumes the release name and namespace uplink and a PostgreSQL pod labeled app=postgres. Adapt the selectors before applying. It restricts inbound connections to internal services. Also restrict gateway access and egress according to site policy.

Before production, address global roles, connection limits, login throttling, audit logging, quotas, database least privilege, backups and denial-of-service controls. The current Python HTTP server is a development server.

## Console sessions

Local mode requires a first-use password change for the bootstrap administrator, including on upgrades from 0.3 without an administrator account row. Choose a unique initial secret. A known test password permits anyone with network access to claim the first login. Keep the test service isolated. Do not roll back to versions that accept an old bootstrap secret directly.

The console uses fixed /sign-in and /console paths. No return URL is honored. The server requires a session cookie and a matching tab token for mutations. Login rotates the current browser session. Switching identities, signing out or changing an account revokes its previous session as applicable. Authorization is checked again when publishing uploads. An invalid or expired session returns HTTP 401 and the client discards its form without replaying it. Server sessions expire after 15 minutes without authenticated API activity or eight hours total.

Use HTTPS and leave auth.secureCookie enabled outside loopback development. The development exception is UPLINK_SECURE_COOKIE=false. With JWT mode the gateway must forward the current access token on every request. CLI clients may still authenticate directly using HTTP Basic or Bearer credentials. Test browser isolation with python tests/browser_sessions.py after installing Playwright Chromium.

## Verification boundary

The 0.8 HTTP listener defaults to 32 concurrent sockets per replica and a 120-second idle socket timeout. It rejects duplicate sensitive headers and ambiguous body framing. Security-sensitive endpoint expectations live in the [test inventory](TESTING.md). The ingress must still enforce appropriate upload limits, TLS, request budgets and authenticated network boundaries. Readiness alone cannot demonstrate those properties. Follow the [recovery guide](BACKUPS.md) before upgrades.
