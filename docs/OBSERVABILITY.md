# Monitoring and service health

Open **Monitoring** as an administrator. Select 1, 3, 6 or 24 hours and refresh. Times are UTC. The dashboard combines batched HTTP events and per-container cgroup samples.

| Signal | Meaning |
|---|---|
| Request rate and mean latency | Python request handling time, including authorization. Excludes readiness, dashboard queries and traffic answered by Nginx alone |
| 4xx and 5xx | Separate client and server response counts. Permission checks intentionally produce 401 and 403 |
| File traffic | Bytes streamed for completed file responses at the application boundary. It cannot prove receipt by a client |
| Memory pressure | Highest sampled working set as a percentage of the container limit. Working set approximates memory.current minus inactive file pages |
| Application containers | Role, peak working set, memory limit, peak bucket-average CPU and dropped telemetry for API, transfer and worker pods |
| Download heat map | Identity by hour over the last 24 hours, up to 1,000 identity-hour groups. Darker cells indicate more file downloads |
| Most requested files | Up to 50 identity, client and path combinations. Registry approvals are authorization decisions, without registry payload bytes |

The application categorizes user agents into a short list. A reported client is not a verified workload identity. Multiple consumers sharing one key appear together. A file proxy can finish sending to the gateway even if a downstream user subsequently disconnects. Keep access to these records restricted.

```mermaid
flowchart TD
  HTTP[API and transfer events] --> Q[Bounded queue per process]
  Q -->|Every 3 seconds| DB[(PostgreSQL)]
  CPU[Container CPU and memory] -->|Every 15 seconds| DB
  DB -->|Admin session| GUI[Console charts and heat map]
  DB -->|Aggregate token| P[Prometheus scrape]
```

Events exclude query strings, cookies and credentials. The service stores identities and paths for approximately 24 hours. The worker removes older events every five minutes. Each queue holds 5,000 events. If telemetry is unavailable the application continues serving. There can be gaps during startup, rollouts, outages and overload. These records are not a tamper-proof audit log.

## Aggregate exporter

Set metricsSecret to an existing Secret with a random token in key token. Configure Prometheus with a separate read-only scrape credential, mounted as a file on the scraper. Keep Uplink administrator credentials out of the scraper. Example configuration follows.

```yaml
scrape_configs:
  - job_name: uplink
    scheme: https
    metrics_path: /metrics
    params:
      format: [prometheus]
    authorization:
      type: Bearer
      credentials_file: /etc/prometheus/uplink/token
    tls_config:
      ca_file: /etc/prometheus/uplink/ca.crt
    static_configs:
      - targets: ['registry.example.org']
```

Use one target for each installation because the gauges already aggregate replicas. Scrape every 30 to 60 seconds. Track uplink_requests_5m, uplink_responses_4xx_5m, uplink_responses_5xx_5m, uplink_download_bytes_5m, uplink_mean_latency_seconds_5m, uplink_peak_memory_bytes_5m, uplink_pending_mirror_files, uplink_last_backup_success_seconds and uplink_telemetry_samples_1m. These are gauges. No usernames or package paths are exported.

Alert on sustained 5xx responses, missing samples, rising queue depth, memory approaching its limit or backup age exceeding the configured interval plus completion time. Use Kubernetes metrics for Nginx, Distribution, PostgreSQL, node memory and volume capacity. Review CPU throttling and tail latency before adding replicas. See [lab graphs](VERIFICATION.md).

## Design references

The UI separates principals, permissions and resources following the [Google Cloud IAM console workflow](https://docs.cloud.google.com/iam/docs/granting-changing-revoking-access). The chart design pairs labels and numbers with color using [Atlassian data visualization guidance](https://atlassian.design/foundations/color/data-visualization-color/). The [JFrog access log](https://docs.jfrog.com/administration/docs/access-log) informs the distinction between accepted, denied and completed operations.

## Monitoring → Logs

The compact rows and expandable details follow [Grafana Explore](https://grafana.com/docs/grafana/latest/visualizations/explore/logs-integration/). Select a row or use Enter on its summary to read the full path, client and cache decisions or job details. Use Reset filters to return to all activity.

Administrators can browse the last 24 hours of completed requests on the **Logs** tab. Select a repository, filter by cache decisions or errors and fallbacks, and search for a path, user or explanation. Select **Refresh** after a request completes. Allow a few seconds for the queue to flush. The latest 200 matches include UTC time, user, client family, HTTP method, path, response status, duration and measured bytes. A virtual request can appear under both its requested repository and a member that participated in resolution.

For a remote, expand the repository summary to check metadata. It shows its current mode, hostname and number of files in the catalog. **Check RPM metadata** makes an ordinary request to the RPM index. It honors cache-only mode and the five-minute metadata lifetime. It can populate metadata but does not download every package. See [diagnosing an empty cache](REMOTE.md#diagnosing-an-empty-cache).

| Event | What happened |
|---|---|
| refresh / index | Metadata was refreshed, reused or merged. Check the package count |
| miss / stored | The package needed a download and passed validation before storage |
| hit | The package was already in the catalog. Check the final HTTP status for delivery |
| offline | The remote is configured to use local content only |
| fallback | The upstream refresh failed. Only cached files are available from that snapshot, even if the client received HTTP 200 |
| error | Read the reason for a missing index, HTTP refusal, connection problem, checksum failure or storage error |

The admin endpoint is GET /metrics?view=logs with optional repo, q, hours (1, 3, 6 or 24) and filter (cache, errors, 4xx, 5xx or backups). The Prometheus credential cannot read it. Cache descriptions are available only for requests processed after the upgrade. Each observation includes at most 64 decisions plus a truncation marker. As with the charts, this view shares the application's bounded queue and retention policy. It excludes raw Kubernetes and gateway logs, credentials, request bodies and query strings. Never put secrets in repository or artifact names. The worker expires observations and backups omit them.

## Reading errors and backup events

The 4xx counter counts HTTP client responses including invalid requests, authentication challenges, denials and missing paths. The 5xx counter counts HTTP server errors including upstream failures. Click either log link to filter by response range. Each counter counts responses, so one client operation may contribute multiple requests. Hover over an interval or focus a chart and use the arrow keys to read the UTC time and value.

Select **Logs → Activity → Backup jobs** for background results, including errors that had no failing HTTP request. The timeline combines up to 200 matching events ordered by start time. Filter by Backup jobs to isolate them on busy systems. Per-repository filters exclude cluster-wide backup jobs. Backup events do not inflate HTTP counts.
