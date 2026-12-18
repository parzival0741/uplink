# Visibility and monitoring plan

**Roadmap design.** Uplink currently exposes readiness and service logs. The events, analytics screens and exporters below are proposed work.

## What operators should see

| View | Question | Drill-down |
|---|---|---|
| Download heat map | Which people or build clients consume which packages? | Rows by identity, group at request time or client. Columns by repository, artifact or version. Color by completed downloads, unique clients, denied attempts or bytes. |
| Activity calendar | When does traffic spike? | Hour and weekday in a selected time zone. Compare periods and filter by package format, repository, operation, outcome and cache result. |
| Artifact history | Who pulled this digest and how? | Timestamp, user or service key ID, client, version, digest, bytes sent, response, latency and request ID. |
| Service health | What is slowing down? | Gateway and transfer saturation, database pool waits, disk usage, replication backlog and age, index duration, upstream errors and cache hit ratio. |

## Proposed event flow

```mermaid
flowchart LR
  A[Authorization decisions] --> C[Correlate by trusted request ID]
  B[Gateway transfer completion] --> C
  R[Registry manifest and blob events] --> C
  C --> D[Redacted append-only audit stream]
  D --> E[Restricted event store and SIEM]
  D --> F[Hourly and daily aggregates]
  F --> G[Console heat maps]
  G --> E
  H[Service metrics] --> I[Prometheus and Grafana]
  J[OpenTelemetry spans] --> K[Collector and trace backend]
```

Assign a request ID at the trusted gateway. Record both requested virtual repo and resolved member. Never log credentials, query strings, cookies, raw tokens or signed URLs. Distinguish verified user or workload identity from a self-reported user agent. Label shared keys as shared. Keep identity and digest out of metric labels.

Count completed package responses separately from index reads, HEAD probes, partial responses, retries and cancellations. Distinguish image manifest pulls from individual layer requests and cache fills. Report transferred bytes separately from estimated logical downloads. Document deduplication and uncertainty.

Restrict drill-down by an explicit audit permission. Define retention, pseudonymization and export controls before enabling collection. Use a bounded durable queue with lag, dropped-event and delivery alerts. Test a collector outage while streaming a large file. Reconcile fixture totals against gateway bytes and audit decisions. Alert on sustained failures, disk exhaustion and stalled replication.

[JFrog's access log](https://docs.jfrog.com/administration/docs/access-log) illustrates recording accepted and rejected artifact actions. Uplink also needs completion events so an authorization decision alone never counts as a successful download.
