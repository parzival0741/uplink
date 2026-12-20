let windowHours = 1;
function graph(title, points, color, unit, first, step) {
  const card = el("section", "", "admincard chart");
  const peak = Math.max(0, ...points);
  card.append(
    el("small", title),
    el(
      "h2",
      peak.toLocaleString(undefined, { maximumFractionDigits: 2 }) +
        " " +
        unit +
        " peak",
    ),
  );
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 510 135");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", title);
  const node = (tag, attrs, text) => {
    const n = document.createElementNS(svg.namespaceURI, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    if (text) n.textContent = text;
    svg.append(n);
    return n;
  };
  for (const y of [10, 60, 110])
    node("line", { x1: 2, x2: 508, y1: y, y2: y, stroke: "#dce5ed" });
  points.forEach((v, i) => {
    const w = 506 / points.length,
      h = (100 * v) / Math.max(0.001, peak);
    const col = node("rect", {
      x: 2 + i * w,
      y: 110 - h,
      width: w * 0.83,
      height: h,
      fill: color,
      rx: 1.5,
    });
    const tip = document.createElementNS(svg.namespaceURI, "title");
    tip.textContent =
      stamp((first + i) * step) + " UTC · " + v.toFixed(2) + " " + unit;
    col.append(tip);
  });
  for (const idx of [0, Math.floor(points.length / 2), points.length - 1])
    node(
      "text",
      {
        x: idx === 0 ? 2 : idx === points.length - 1 ? 508 : 255,
        y: 131,
        "text-anchor":
          idx === 0 ? "start" : idx === points.length - 1 ? "end" : "middle",
        fill: "#52677e",
        "font-size": 13,
      },
      stamp((first + idx) * step).slice(-5),
    );
  card.append(svg);
  return card;
}
async function monitoring(pane, rev) {
  const tabs = el("div", "", "metricbar");
  for (const label of ["Overview", "Logs"]) {
    const b = action(
      label,
      () => {
        monitorTab = label;
        load();
      },
      label === monitorTab ? "primary" : "",
    );
    b.setAttribute("aria-pressed", String(label === monitorTab));
    tabs.append(b);
  }
  pane.append(tabs);
  if (monitorTab === "Logs") return logPanel(pane, rev);
  const d = await api("/metrics?hours=" + windowHours);
  if (rev !== version) return;
  const step = d.step,
    first = Math.floor(d.since / step),
    buckets = Array.from({ length: 61 }, (_, i) => i + first);
  const samples = new Map(d.series.map((r) => [r[0], r]));
  const bar = el("div", "", "metricbar");
  for (const h of [1, 3, 6, 24])
    bar.append(
      action(
        h + "h",
        () => {
          windowHours = h;
          load();
        },
        windowHours === h ? "primary" : "",
      ),
    );
  bar.append(
    el("span", "UTC · " + step / 60 + " min buckets"),
    action("Refresh", load),
  );
  const stat = el("div", "", "stats"),
    cards = el("div", "", "charts");
  const sum = (i) => d.series.reduce((total, r) => total + Number(r[i]), 0);
  const pods = new Map(),
    memory = new Map();
  for (const [bucket, pod, role, used, cap, cpu, lost] of d.resources) {
    const prev = pods.get(pod);
    const cores =
      prev && cpu >= prev.cpu
        ? (cpu - prev.cpu) / 1e6 / ((bucket - prev.bucket) * step)
        : 0;
    pods.set(pod, {
      bucket,
      role,
      used,
      cap,
      cpu,
      lost,
      cores: Math.max(cores, prev?.cores || 0),
      peak: Math.max(used, prev?.peak || 0),
    });
    if (cap)
      memory.set(bucket, Math.max(memory.get(bucket) || 0, (100 * used) / cap));
  }
  for (const [name, value] of [
    ["Requests", sum(1).toLocaleString()],
    [
      "4xx / 5xx",
      (sum(2) - sum(6)).toLocaleString() + " / " + sum(6).toLocaleString(),
    ],
    ["File traffic", size(sum(3))],
    ["Mean latency", Math.round(sum(4) / Math.max(sum(1), 1)) + " ms"],
  ]) {
    const a = el("section", "", "admincard");
    a.append(el("small", name), el("h2", value));
    stat.append(a);
  }
  function series(fn) {
    return buckets.map((i) => fn(samples.get(i) || [i, 0, 0, 0, 0, 0, 0]));
  }
  cards.append(
    graph(
      "Request rate",
      series((r) => r[1] / step),
      "#087c76",
      "req/s",
      first,
      step,
    ),
    graph(
      "Mean latency",
      series((r) => r[4] / Math.max(1, r[1])),
      "#4566c4",
      "ms",
      first,
      step,
    ),
    graph(
      "Server errors · 5xx",
      series((r) => r[6]),
      "#ad5417",
      "responses",
      first,
      step,
    ),
    graph(
      "Highest working set / memory limit",
      buckets.map((i) => memory.get(i) || 0),
      "#7650b7",
      "%",
      first,
      step,
    ),
  );
  pane.append(bar, stat, cards, el("h2", "Application containers"));
  pane.append(
    grid(
      [
        "Pod",
        "Role",
        "Peak memory",
        "Limit",
        "Peak CPU · cores",
        "Telemetry drops",
      ],
      [...pods.entries()].map(([name, p]) => [
        name,
        p.role,
        size(p.peak),
        p.cap ? size(p.cap) : "Unset",
        p.cores.toFixed(2),
        p.lost,
      ]),
    ),
  );
  const heat = el("section", "", "admincard");
  heat.append(
    el("h2", "File downloads by identity"),
    el(
      "p",
      "Last 24 hours · UTC. Darker cells indicate more downloads. Hover for counts.",
    ),
  );
  const hits = new Map(d.heat.map(([a, t, n]) => [a + "|" + t, n])),
    max = Math.max(1, ...d.heat.map((row) => row[2]));
  const times = Array.from(
    { length: 24 },
    (_, i) => Math.floor((d.since + windowHours * 3600) / 3600) - 23 + i,
  );
  const map = el("div", "", "heat");
  map.append(
    el("strong", "Identity"),
    ...times.map((t) => el("span", String(t % 24).padStart(2, "0"))),
  );
  for (const person of new Set(d.heat.map((r) => r[0]))) {
    map.append(el("strong", person));
    for (const t of times) {
      const n = hits.get(person + "|" + t) || 0,
        b = el("span", "", "tile");
      b.title = person + " · " + stamp(t * 3600) + " · " + n + " downloads";
      b.setAttribute("aria-label", b.title);
      b.style.background = n
        ? "rgba(0,117,112," + (0.2 + 0.8 * Math.sqrt(n / max)) + ")"
        : "#e9eef5";
      map.append(b);
    }
  }
  heat.append(map);
  pane.append(heat, el("h2", "Most requested packages and files"));
  pane.append(
    grid(
      ["Identity", "Client", "Path", "Operation", "Count", "Bytes sent"],
      d.downloads.map(([actor, client, path, method, count, bytes]) => [
        actor,
        client,
        el("code", path),
        method === "OCI GET" ? "Registry approvals" : "Downloads",
        count,
        method === "OCI GET" ? "—" : size(bytes),
      ]),
    ),
  );
  pane.append(
    el(
      "p",
      "Application metrics exclude readiness probes and gateway-only responses. Registry approvals count authorization decisions. Registry payload bytes are not included. Refresh to update.",
    ),
  );
}

let monitorTab = "Overview";
const logQuery = { hours: "24", repo: "", filter: "", q: "" };

async function logPanel(pane, rev) {
  $("hint").textContent =
    "Request history and remote cache activity · Last 24 hours available";
  const data = await api("/metrics?view=logs&" + new URLSearchParams(logQuery));
  if (rev !== version) return;
  const form = el("form", "", "logfilters");
  function choose(key, title, options) {
    const field = el("label", title),
      input = el("select");
    input.setAttribute("aria-label", title);
    for (const [value, label] of options) input.add(new Option(label, value));
    input.value = logQuery[key];
    input.onchange = () => {
      logQuery[key] = input.value;
      form.requestSubmit();
    };
    field.append(input);
    form.append(field);
  }
  choose("repo", "Repository", [
    ["", "All repositories"],
    ...data.repos.map((name) => [name, name]),
  ]);
  choose("filter", "Activity", [
    ["", "All requests"],
    ["cache", "Cache decisions"],
    ["errors", "Errors and fallbacks"],
  ]);
  choose(
    "hours",
    "Time range",
    ["1", "3", "6", "24"].map((x) => [x, "Last " + x + "h"]),
  );
  const search = el("input");
  search.type = "search";
  search.placeholder = "Path, user or decision";
  search.value = logQuery.q;
  search.maxLength = 100;
  const field = el("label", "Search");
  field.append(search);
  form.append(field, el("button", "Refresh", "primary"));
  form.onsubmit = (e) => {
    e.preventDefault();
    logQuery.q = search.value;
    load();
  };
  pane.append(form);
  const remote = data.remotes.find((r) => r.name === logQuery.repo);
  const paused = data.remotes.filter((r) => r.offline);
  if (remote) {
    const card = el("section", "", "admincard loginfo");
    card.append(
      badge(
        remote.offline ? "Cache only" : "On demand",
        remote.offline ? "amber" : "green",
      ),
      badge(remote.kind.toUpperCase()),
      el(
        "h2",
        remote.name + " · " + remote.count.toLocaleString() + " cached files",
      ),
      el("div", remote.host),
    );
    card.append(
      el(
        "p",
        remote.offline
          ? "Upstream requests are disabled. Only previously cached packages can be served. Clear Cache only in repository settings to allow downloads."
          : "Index requests fetch metadata. Package files enter storage only when a client requests them.",
      ),
    );
    if (remote.kind === "rpm") {
      card.append(
        el(
          "p",
          "The upstream directory must contain repodata/repomd.xml. This check follows the current cache settings and may reuse fresh metadata.",
        ),
      );
      const feedback = el("span");
      feedback.setAttribute("role", "status");
      const check = action("Check RPM metadata", async () => {
        check.disabled = true;
        feedback.textContent = "Checking index…";
        try {
          if (leaving || !csrf) throw Error();
          const r = await fetch(
            "/rpm/" + encodeURIComponent(remote.name) + "/repodata/repomd.xml",
            {
              headers: { "X-Uplink-Session": csrf },
              redirect: "error",
              cache: "no-store",
              mode: "same-origin",
            },
          );
          if (r.status === 401) return lock();
          await r.text();
          feedback.textContent = "HTTP " + r.status + " · Updating logs…";
          await new Promise((resolve) => setTimeout(resolve, 3700));
          if (rev === version) {
            Object.assign(logQuery, { q: "", filter: "cache" });
            load();
          }
        } catch {
          feedback.textContent =
            "Check failed. Refresh to see any recorded requests.";
          check.disabled = false;
        }
      });
      card.append(check, feedback);
    }
    pane.append(card);
  } else if (!logQuery.repo && paused.length) {
    const card = el("div", "", "admincard loginfo");
    card.append(
      el("strong", "Cache only · Upstream requests disabled"),
      el("p", "Select a remote to inspect its local cache and settings."),
    );
    for (const r of paused.slice(0, 8))
      card.append(
        action(r.name, () => {
          logQuery.repo = r.name;
          load();
        }),
      );
    pane.append(card);
  }
  pane.append(
    el(
      "small",
      data.more
        ? "Latest 200 matches · Narrow the filters for older requests"
        : data.rows.length +
            " requests · UTC · Allow a few seconds for new entries",
    ),
  );
  if (!data.rows.length) {
    pane.append(
      el(
        "section",
        "No matching requests. Refresh after a client requests a package, or check the selected filters.",
        "admincard",
      ),
    );
    return;
  }
  const list = el("section", "", "loglist");
  for (const [
    ts,
    actor,
    client,
    method,
    path,
    status,
    ms,
    bytes,
    events,
  ] of data.rows) {
    const row = el("article", "", "logrow");
    const meta = el("div", "", "logmeta");
    meta.append(
      badge(
        "HTTP " + status,
        status >= 500 ? "red" : status >= 400 ? "amber" : "green",
      ),
      el(
        "time",
        new Date(ts * 1000).toISOString().slice(5, 19).replace("T", " "),
      ),
      el("span", actor + " · " + client),
      el("span", ms + " ms" + (bytes ? " · " + size(bytes) : "")),
    );
    row.append(meta, el("code", method + " " + path));
    for (const [member, event, reason] of events) {
      const line = el("div", "", "decision");
      line.append(
        badge(
          event,
          event === "error"
            ? "red"
            : event === "fallback" || event === "miss"
              ? "amber"
              : "group",
        ),
        el("strong", member),
        " " + reason,
      );
      row.append(line);
    }
    list.append(row);
  }
  pane.append(list);
}
