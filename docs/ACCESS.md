# Access administration

Sign in as an administrator. The left sidebar separates **Users**, **Groups**, **Policies** and **Integrations**. The API enforces access even when clients bypass the console.

## Give scanners read-only access to Docker production repositories

1. Create hosted OCI repositories prod-docker-external and prod-docker-internal. Create prod-docker as a virtual OCI repository containing both. These names describe the source of the content. An external mirror must be populated by a publisher.
2. Create the scanner group in **Groups**. Add the accounts that should read production images.
3. Under **Policies → New policy** enter read-prod-docker, select **OCI · Docker / Helm**, and choose **Read only**. Select the scanner group and all three repositories. The filter and **Select matches** let you work across many repositories. Review the selection count and save.
4. Grant any required builders a separate publish policy for the hosted namespaces. A scanner can inspect and pull images. Read permission never grants pushes, metadata edits or administration. Test with an ordinary account.

```mermaid
flowchart TD
  U[Scanner account] --> G[Scanner group]
  G --> P[read-prod-docker]
  P --> V[prod-docker • virtual]
  P --> I[prod-docker-internal]
  P --> E[prod-docker-external]
  V -. search first .-> I
  V -. then .-> E
```

Named policies apply to exact targets. A subject assigned any named policy is limited to the union of those targets. A repository with named policies requires a matching grant. Within matching grants, Publish includes Read. A different matching publish policy can permit writing for a writer. Keep scanners in a reader account role for a hard ceiling. Removing the last named policy can restore inherited access. Existing independent machine credentials have their own scopes and expiry.

## Additional limits for a release team

1. Create a local writer under **Users**. In **Groups**, choose **New group**, name it release-team and add the writer using **Add member**. Save.
2. Under **Policies**, find the RPM artifact type. Choose **Edit policy**, select **Restrict to listed identities**, then **Add permission**. Choose **Group**, release-team and **Read**. Save. This affects every RPM repository, including future ones.
3. Edit the releases repository the same way and grant release-team **Publish**. If releases is an RPM repository, the team can still only read. Grant Publish on the RPM type as well to permit uploads by writers to hosted repositories.
4. Test with a non-admin account. Removing a group member removes that grant on the next authorization check. A direct grant or another membership may still grant access. Remove policy references before deleting a group. Reload after a stale edit.

## How permissions combine

```mermaid
flowchart TD
  A[Authenticated person] --> B{Administrator?}
  B -->|Yes| C[Full access]
  B -->|No| D[Account role]
  D --> N[Named policy limits]
  N --> E[Artifact type limit]
  E --> F[Repository limit]
  F --> G{Minimum level allows operation?}
  G -->|No| H[Deny and omit inaccessible repos from listings]
  G -->|Yes| I{Virtual repository?}
  I -->|Yes| J[Require member read permissions too]
  I -->|No| K[Enforce repository mode and format]
  J --> K
```

In each scope **Inherit** imposes no further limit. A restricted scope takes the strongest matching user or group grant, defaulting to no access. An empty restriction admits only administrators among human users. Scope limits combine with the account role. Machine download and replica keys are separate grants with independent revocation under repository policies. See [operations](OPERATIONS.md).

## External identities in local mode

```mermaid
flowchart LR
  L[Local account] --> V[Password verifier]
  V --> A[Account role]
  D[LDAP sign-in] --> B[Verified LDAPS bind]
  O[Browser OIDC] --> C[Code exchange and ID token validation] --> M
  T[Gateway or API] --> J[Validate signed access token]
  B --> M[Require exact Uplink group membership]
  J --> M
  M --> R[Provider role ceiling]
  R --> P[Policy checks]
  A --> P
```

Finish initial password rotation first. Enroll each external identity in at least one Uplink group. Membership enables login even when that group has no grants. Review inherited access **before** enrolling users. Configure **Integrations** with a reader or writer ceiling. Changes invalidate the provider's browser sessions.

- **LDAP** uses a directory hostname, LDAPS port (typically 636) and a DN such as `uid={user},ou=people,dc=example,dc=org`. Trust the directory CA in Uplink's runtime. Add `ldap/alex` in Groups. Sign in with LDAP and username alex. For Basic auth use ldap/alex. No service password or automatic directory group sync is used. See [ldap3 TLS](https://ldap3.readthedocs.io/en/latest/ssltls.html).
- **OAuth** uses an HTTPS issuer, audience and RSA public PEM file. Add `oauth/<exact sub>` in Groups. A gateway supplies the access token on every browser request or API clients send Bearer tokens. The same [token validation requirements](SECURITY.md) apply. The provider ceiling also limits admin scopes. This gateway option is separate from browser OpenID Connect.
- The Helm JWT-only mode remains a separate deployment choice. It uses raw subjects and deployment-managed keys. Audit grants and remove old mappings before switching issuers or modes. Provider names alone do not isolate two different issuers over time.

Directory membership changes outside Uplink do not revoke an existing LDAP session immediately. Remove enrollment in Uplink or disable the provider to cut off subsequent checks. Use TLS and a trusted gateway. Validate against your directory and issuer before rollout.

## Browser OpenID Connect preview

This optional 0.17 feature lets enrolled readers sign in with an organization account. Local admin access stays available. A reader can see repositories that inherit unrestricted read access. Review policies before enrolling anyone.

1. Register a public client using authorization code, S256 PKCE, the openid scope and fragment response mode. Register only the exact callback `https://repo.example.org/sign-in`. Do not add a wildcard or client secret.
2. Set the trusted issuer and canonical browser origin in the deployment. Use the same settings on the API and transfer replicas.

```yaml
auth:
  mode: local
  secureCookie: true
  oidcIssuer: https://id.example.org/realms/team
  consoleOrigin: https://repo.example.org
```

3. Complete local administrator password rotation. Go to **Integrations → OpenID Connect → Configure**, confirm the issuer and callback, enter the public client ID, enable sign-in and save.
4. Under **Groups**, select **Add OpenID subject** and enter the exact subject claim for this client. Uplink includes an issuer-specific prefix automatically. Check the group's policies. Use the subject, even if the user's email changes.
5. Open a private browser window and choose **Continue with OpenID Connect**. Verify the expected repository list and confirm that publishing is denied.

The issuer must provide discovery, authorization, token and JWKS endpoints on the same HTTPS origin with no query parameters or redirects on server requests. The chart targets publicly resolvable issuers. ID tokens must use RS256, a unique key ID, a single audience matching the client ID and a fresh issue time. Subjects must be 1–200 printable non-space ASCII characters. The gateway JWT option retains its existing pinned key.

```mermaid
sequenceDiagram
    participant B as Browser tab
    participant A as Uplink API
    participant I as Identity provider
    B->>A: Start sign-in
    A->>I: Verify discovery metadata
    A-->>B: Authorization URL and tab verifier
    B->>I: Sign in with PKCE challenge
    I-->>B: Code and state in sign-in fragment
    B->>A: Submit code and verifier once
    A->>I: Exchange code and fetch current signing keys
    A->>A: Validate token and group enrollment
    A-->>B: Secure session cookie and tab token
```

The callback expires after five minutes. Uplink consumes it before the token exchange. On an outage, restart sign-in. Uplink checks keys during each new login. Existing sessions end at token expiry or 15 minutes, whichever comes first. Removing the last group or disabling the integration revokes access. Uplink does not request a refresh token or sign the browser out of the identity provider.

For rollback, disable the integration first and confirm the local administrator can sign in. Restore the previous Helm revision. The additive provider row and transient oidc_flows table may remain. Backups omit pending flows. See [OpenID Connect Core](https://openid.net/specs/openid-connect-core-1_0.html) and [OAuth security guidance](https://www.rfc-editor.org/rfc/rfc9700.html).
