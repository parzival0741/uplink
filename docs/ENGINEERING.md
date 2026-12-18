# Engineering direction

## Decision for 0.8

Keep Python for the control plane, HTML for semantic structure and CSS for presentation. Introduce TypeScript incrementally in the console. Keep Distribution for the OCI protocol. The current system is suitable for private evaluation. Production readiness depends on bounded resources, recovery, observability and tested policy enforcement.

| Evidence in Uplink | Next change | Acceptance test |
|---|---|---|
| server.py combines routing, schema initialization, catalog writes and worker scheduling | Extract services behind typed interfaces and versioned migrations | Upgrade a populated database, roll back application code and compare catalog contents |
| Bounded development HTTP server and repeated direct PostgreSQL connections | Use a production ASGI server with concurrency limits, streaming backpressure, timeouts and a bounded pool per replica | Slow clients cannot exhaust threads, memory or database connections |
| index.js and admin.js coordinate shared state, modal forms and request lifecycles | Add typed API models, then migrate policy, identity and repository screens one at a time | Browser tests cover stale requests, session changes, validation and keyboard navigation |
| Shared filesystem and synchronous index work can dominate latency | Instrument, profile and isolate index generation before replacing transfer code | Compare throughput, memory, CPU and p95/p99 latency during 5+ GB transfers and concurrent small requests across 1,000 repositories |
| Distribution runs beside Nginx | Evaluate a dedicated registry deployment behind an authenticated internal channel | Scale registry independently without introducing an unauthenticated path |

Python's [HTTP server documentation](https://docs.python.org/3/library/http.server.html) advises against production use. Preserve the split transfer tier. Compare a Go streaming implementation only if profiling identifies a Python bottleneck after pooling and backpressure. Hold storage, gateway, encryption and workload constant. Recheck checksum integrity, permission revocation and interrupted uploads.

## Product research and backlog implications

- [Nexus content selectors](https://help.sonatype.com/en/content-selectors.html) and [Artifactory subfolder permissions](https://jfrog.com/help/r/artifactory-how-to-give-permissions-to-subfolders) show why path scoping matters. Add namespace and path filters, an effective-access preview and explicit tests for conflicting grants before implementing finer rules.
- [Nexus LDAP](https://help.sonatype.com/en/ldap.html) informs a future group-mapping preview with explicit removals and a safe test bind. Uplink currently enrolls members manually.
- [Artifactory OCI repositories](https://docs.jfrog.com/artifactory/docs/oci-repositories) support a shared registry model. [Nexus Docker proxying](https://help.sonatype.com/en/proxy-repository-for-docker.html) suggests the next milestone of authenticated pulls, digest verification, offline cache tests and upstream rate-limit reporting.
- [Access logging](https://docs.jfrog.com/administration/docs/access-log) informs the [visibility plan](OBSERVABILITY.md). Every policy and transfer change should be traceable to an actor.

## Source layout

The [Python Packaging User Guide](https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/) describes why source code belongs in a separate import root. Uplink uses backend/src with an explicit PYTHONPATH in Make and Docker. Tests run against the same package name. Frontend assets remain outside the import tree. The Docker image retains the same relative directory structure as a checkout.
