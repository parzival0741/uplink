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
  T[Gateway or API] --> J[Validate signed access token]
  B --> M[Require exact Uplink group membership]
  J --> M
  M --> R[Provider role ceiling]
  R --> P[Policy checks]
  A --> P
```

Finish initial password rotation first. Enroll each external identity in at least one Uplink group. Membership enables login even when that group has no grants. Review inherited access **before** enrolling users. Configure **Integrations** with a reader or writer ceiling. Changes invalidate the provider's browser sessions.

- **LDAP** uses a directory hostname, LDAPS port (typically 636) and a DN such as `uid={user},ou=people,dc=example,dc=org`. Trust the directory CA in Uplink's runtime. Add `ldap/alex` in Groups. Sign in with LDAP and username alex. For Basic auth use ldap/alex. No service password or automatic directory group sync is used. See [ldap3 TLS](https://ldap3.readthedocs.io/en/latest/ssltls.html).
- **OAuth** uses an HTTPS issuer, audience and RSA public PEM file. Add `oauth/<exact sub>` in Groups. A gateway supplies the access token on every browser request or API clients send Bearer tokens. The same [token validation requirements](SECURITY.md) apply. The provider ceiling also limits admin scopes. Uplink does not start a browser authorization-code redirect.
- The Helm JWT-only mode remains a separate deployment choice. It uses raw subjects and deployment-managed keys. Audit grants and remove old mappings before switching issuers or modes. Provider names alone do not isolate two different issuers over time.

Directory membership changes outside Uplink do not revoke an existing LDAP session immediately. Remove enrollment in Uplink or disable the provider to cut off subsequent checks. Use TLS and a trusted gateway. Validate against your directory and issuer before rollout.
