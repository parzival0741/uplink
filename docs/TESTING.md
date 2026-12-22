# Endpoint and hardening checks

## Integration tests

Use `make test` with cryptography and PyJWT installed for TLS and token tests. Run `PYTHONPATH="$PWD/backend/src" python tests/integration/browser_sessions.py` with Playwright Chromium installed. To exercise pip and DNF, run `PYTHONPATH="$PWD/backend/src" python tests/integration/packages_live.py /path/to/package.rpm /path/to/packaging-25.0-py3-none-any.whl` with a trusted test RPM, pip, packaging, rpm, createrepo_c and DNF installed. Leave DATABASE_URL unset for these local tests.

Use a fresh disposable PostgreSQL database only. The test writes example users, repositories and file records. Install psycopg[binary] and playwright into a virtual environment, then run `playwright install chromium`. With DATABASE_URL pointing at that empty database, run `PYTHONPATH="$PWD/backend/src" python tests/integration/integration.py` on an isolated test host. Ports 18080–18082 and 18084 must be free. The test stops the management API during transfers and exercises the console in all-in-one mode. It does not deploy Kubernetes.

### Browser sign-in preview

Run `make test-browser` to exercise both local and OpenID Connect sign-in. [The OIDC test](../tests/integration/browser_oidc.py) starts two TLS listeners on dynamic loopback ports and pins its disposable certificate in Chromium. It covers GUI configuration, provider downtime, state mismatch, missing enrollment, signing key rotation, removal and re-enrollment, and provider shutdown. [Protocol tests](../tests/unit/test_oidc.py) check PKCE, callback expiry and replay, session replacement, key selection, token claims and discovery boundaries. These fixtures do not certify commercial provider or proxy compatibility.

## Request coverage

[The HTTP allowlist](../backend/src/uplink/http_policy.py) has 36 exact routes and six path prefixes. [The endpoint suite](../tests/unit/test_http.py) starts a real loopback listener with a temporary database. Its inventory check fails when a route is added without a matching test case. Every listed route gets an unsupported-method check. Expectations vary with the operation.

| Surface | Automated checks |
|---|---|
| GET /, /sign-in, /console, /ready, static assets | Exact status, fixed redirects and response headers |
| POST /session, /logout | Malformed or anonymous requests, password rotation, tab replacement, expiry and logout through Chromium |
| GET /me, /repos, /artifacts, /inventory | Anonymous denial and reader success |
| GET /registry-tags, /storage, /replication, /metrics, /backups, /rules, /users, /access, /sources, /policies, /groups, /integrations | Admin success, anonymous denial and both reader and writer denial |
| POST /registry-tags, /storage, /replication, /rules, /backups, /repos, /users, /policies, /groups, /integrations | Anonymous and non-admin denial. Browser workflows exercise selected authorized changes |
| /files/ | GET, HEAD and PUT. Check rejected replacement preserves original bytes and writer upload works |
| /maven/, /deb/, /rpm/, /pypi/ | Anonymous GET and HEAD, plus separate real package client and offline workflows |
| /receive/ | GET and PUT must use receiver credentials. Replica tests cover TLS, integrity and revocation |
| GET /registry-check | Missing credentials, insufficient privileges and namespace policy tests. The public gateway blocks direct access |

Additional checks cover duplicate sensitive headers, ambiguous lengths, invalid JSON shape, body size limits, cross-site writes, response headers and an occupied connection slot. The harness checks expected behavior on disposable systems. It does not certify every parameter, role permutation, browser, network policy or upstream dependency. Registry v2 traffic terminates in Distribution. Re-run [native client checks](OCI.md) after registry changes.

## Build checks

Install tests/requirements.txt in a virtual environment, then install Chromium with python -m playwright install chromium. With Helm and Make installed, run make check. The [GitHub Actions workflow](../.github/workflows/checks.yml) also provisions disposable PostgreSQL and runs split-service and recovery tests. Run the package fixture tests separately. Never point integration tests at a deployed catalog.

The 0.8 local verification included 13 unit and HTTP tests, two chart tests covering four combinations and six invalid settings, browser sessions, PostgreSQL split services, hosted and offline pip and DNF, and a synthetic restore drill. k0s readiness and HTTP checks covered the deployed gateway. A live enterprise directory, a complete production recovery, full transport and network isolation, sustained overload and an independent security review remain open.

References include the [OWASP authorization guidance](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html), [Kubernetes security checklist](https://kubernetes.io/docs/concepts/security/security-checklist/) and [GitHub Python test guidance](https://docs.github.com/en/actions/tutorials/build-and-test-code/python).

See [0.9 verification](VERIFICATION.md) for the current build and deployment results.

The lifecycle suite races two writers against one quota, checks stale previews and restore conflicts, exercises protected and immutable files, restores an automatically removed batch and checks collection against live and trashed references. The PostgreSQL browser test also opens the Storage overview.

The registry suite covers protected, retired and restored names, frozen repositories, automatic per-image selection, stale previews, virtual shadowing, paginated tag lists and fallback to full blob uploads. The browser integration opens Registry tags. The HTTP suite checks anonymous, reader, writer and administrator access to /registry-tags.

For OCI cache and inventory coverage run the unit suite with test_oci_cache.py and test_oci_index.py. The optional synthetic timing fixture runs with `PYTHONPATH=backend/src python tests/integration/oci_inventory.py`. It creates temporary directories, uses SQLite, and reports median milliseconds for the first 100 rows before and after indexing.

The 0.15 tests exercise registry credential rotation, key and origin binding, redirect isolation, token pull scope, cache-only probes and local authorization. Browser checks cover theme persistence, highlighted columns, HTTP error filters, backup logs and credential masking. The backup suite tests capacity errors, sanitization, mirror checksum failures and independent restored mirror files.

## GitHub Actions startup and readiness

Push, pull request, manual and Monday scheduled runs share the same job. The repository restricts reusable Actions to the owner. The workflow uses shell steps to fetch the exact event SHA from this public repository, verify HEAD and select the hosted runner's Python 3.13. No checkout credentials are persisted. Private forks need an authenticated read-only fetch. If a run has zero jobs, inspect the run summary for policy errors before looking for a test traceback.

The integration fixtures start subprocesses and poll each HTTP service's database-backed GET /ready endpoint before authentication. The worker has no HTTP listener. The test waits for both mirror manifests while checking the worker process. A process exit or 30-second timeout fails the test. Access and content assertions are never retried.
