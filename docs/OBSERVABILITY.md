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
