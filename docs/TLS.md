# TLS from client to storage

The secure profile uses a single TLS-only gateway port. It does not redirect an HTTP credential submission. Clients must start with HTTPS.

```mermaid
flowchart TD
  C[Browser or package client] -->|Verify public name| G[Nginx on 8080]
  G -->|Verify uplink-api| A[Management]
  G -->|Verify uplink-transfer| T[Transfers and registry authorization]
  G -->|Verify localhost| R[Distribution sidecar]
  A --> P[(PostgreSQL)]
  T --> P
  W[Backup and mirror worker] --> P
```

Every gateway arrow uses TLS in the secure profile. Database validation is configured separately with sslmode=verify-full in DATABASE_URL. The chart cannot enforce TLS on an external PostgreSQL server. Configure PostgreSQL to require encrypted network logins and verify pg_stat_ssl. Kubernetes HTTPS probes check readiness but do not establish peer trust.

## Lab certificate

Generate a private self-signed root and a short-lived leaf. Substitute your release name, gateway DNS name and PostgreSQL hostname. Use a protected directory outside Git. The current chart expects one Secret shared by the gateway and application tiers. For production separate workload identities and key material using a service mesh or independent certificates before broad exposure.

```bash
umask 077
cd "$KEYDIR"
openssl req -x509 -newkey rsa:3072 -nodes -days 14 -subj /CN=Uplink-lab-CA \
  -addext 'basicConstraints=critical,CA:TRUE' \
  -addext 'keyUsage=critical,keyCertSign,cRLSign' -keyout ca.key -out ca.crt
openssl req -newkey rsa:2048 -nodes -subj /CN=localhost -keyout tls.key -out leaf.csr
cat >leaf.ext <<'END'
subjectAltName=DNS:localhost,IP:127.0.0.1,DNS:uplink.test,DNS:uplink-api,DNS:uplink-transfer,DNS:postgres
basicConstraints=critical,CA:FALSE
extendedKeyUsage=serverAuth
keyUsage=critical,digitalSignature,keyEncipherment
END
openssl x509 -req -in leaf.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 10 \
  -out tls.crt -extfile leaf.ext
openssl verify -CAfile ca.crt tls.crt
```

Keep ca.key offline. The Secret needs only tls.crt, tls.key and ca.crt. The lab used the same CA to issue the PostgreSQL certificate. Use a database URI ending in ?sslmode=verify-full&sslrootcert=/tls/ca.crt with a matching server name. If your database uses a different CA, include its chain in the trust bundle. Restart the application and registry pods after replacing certificates. Configure certificate renewal and expiry alerts.

Use [the secure values overlay](../examples/secure-values.yaml) and [bootstrap steps](QUICKSTART.md). Install only the CA certificate on client machines using approved trust management. Never disable client verification. Test with the private fixture using python tests/integration/tls.py "$KEYDIR/ca.crt" --port 8443. The script checks TLS 1.2 and 1.3 plus rejection of an unknown issuer and a mismatched hostname. See [NGINX upstream verification](https://nginx.org/en/docs/http/ngx_http_proxy_module.html) and the [lab report](VERIFICATION.md).
