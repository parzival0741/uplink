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
  const readout = el(
    "div",
    "Hover or use arrow keys to inspect a time interval.",
    "chartReadout",
  );
  let current = -1;
  const bars = [];
  function highlight(i) {
    if (current >= 0) bars[current].classList.remove("highlight");
    current = i;
    if (i < 0) {
      readout.textContent =
        "Hover or use arrow keys to inspect a time interval.";
      return;
    }
    bars[i].classList.add("highlight");
    readout.textContent =
      stamp((first + i) * step) + " UTC · " + points[i].toFixed(2) + " " + unit;
  }
  svg.setAttribute("tabindex", "0");
  svg.onkeydown = (e) => {
    if (!["ArrowLeft", "ArrowRight"].includes(e.key)) return;
    e.preventDefault();
    highlight(
      Math.max(
        0,
        Math.min(
          points.length - 1,
          current + (e.key === "ArrowRight" ? 1 : -1),
        ),
      ),
    );
  };
  svg.onpointerleave = svg.onblur = () => highlight(-1);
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
    bars.push(col);
    const hit = node("rect", {
      class: "chartHit",
      x: 2 + i * w,
      y: 6,
      width: w,
      height: 106,
      fill: "transparent",
    });
    hit.onpointerenter = () => highlight(i);
    hit.onclick = () => highlight(i);
    const tip = document.createElementNS(svg.namespaceURI, "title");
    tip.textContent =
      stamp((first + i) * step) + " UTC · " + v.toFixed(2) + " " + unit;
    hit.append(tip);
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
  card.append(svg, readout);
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
  const stat = el("div", "", "stats monitorStats"),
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
  for (const [name, value, filter, description] of [
    ["Requests", sum(1).toLocaleString()],
    [
      "Client errors · 4xx",
      (sum(2) - sum(6)).toLocaleString(),
      "4xx",
      "Invalid, denied or missing requests",
    ],
    [
      "Server errors · 5xx",
      sum(6).toLocaleString(),
      "5xx",
      "Service or upstream failures",
    ],
    ["File traffic", size(sum(3))],
    ["Mean latency", Math.round(sum(4) / Math.max(sum(1), 1)) + " ms"],
  ]) {
    const card = el("section", "", "admincard");
    card.append(el("small", name), el("h2", value));
    if (filter)
      card.append(
        el("div", description, "errorHint"),
        action(
          "View " + filter + " logs",
          () => openLogs(filter, windowHours),
          "link",
        ),
      );
    stat.append(card);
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
      "Last 24 hours · UTC. Stronger colors indicate more downloads. Hover for counts.",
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
        ? "rgba(var(--heat,0,117,112)," + (0.2 + 0.8 * Math.sqrt(n / max)) + ")"
        : "light-dark(#e9eef5,#26394f)";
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

function openLogs(filter, hours) {
  monitorTab = "Logs";
  Object.assign(logQuery, { filter, hours: String(hours), repo: "", q: "" });
  administration("metrics");
}
function backupDetail(note) {
  return note.startsWith("BrokenPipeError")
    ? "Encryption pipe closed early. Check destination capacity and key access. This older run did not retain the GPG exit reason."
    : note;
}
let monitorTab = "Overview";
const logQuery = { hours: "24", repo: "", filter: "", q: "" };

async function logPanel(pane, rev) {
  $("hint").textContent =
    "Expand an event for details. New events may take a few seconds to appear.";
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
      if (key === "filter" && input.value === "backups") logQuery.repo = "";
      if (key === "repo" && logQuery.filter === "backups") logQuery.filter = "";
      form.requestSubmit();
    };
    field.append(input);
    form.append(field);
  }
  choose("repo", "Repository", [
    ["", "All repositories"],
    ...data.repos.map((name) => [
      name,
      name +
        (data.remotes.some((r) => r.name === name && r.offline)
          ? " · Cache only"
          : ""),
    ]),
  ]);
  choose("filter", "Activity", [
    ["", "All activity"],
    ["backups", "Backup jobs"],
    ["4xx", "Client errors · 4xx"],
    ["5xx", "Server errors · 5xx"],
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
  search.placeholder = "Path, user, job or decision";
  search.setAttribute("aria-label", "Search logs");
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

  if (remote) {
    const card = el("details", "", "admincard loginfo");
    const summary = el("summary");
    card.append(summary);
    summary.append(
      badge(
        remote.offline ? "Cache only" : "On demand",
        remote.offline ? "amber" : "green",
      ),
      badge(remote.kind.toUpperCase()),
      el(
        "strong",
        remote.name + " · " + remote.count.toLocaleString() + " cached files",
      ),
      el("span", " · " + remote.host),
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
  }
  const events = [
    ...data.jobs.map(backupEvent),
    ...data.rows.map(requestEvent),
  ].sort((a, b) => b.time - a.time);
  const bar = el("div", "", "logbar");
  const count = Math.min(events.length, 200);
  bar.append(
    el(
      "strong",
      (data.more || events.length > 200 ? "Latest " : "") +
        count +
        (count === 1 ? " event" : " events"),
    ),
    el("span", "Newest first · UTC"),
  );
  if (logQuery.q || logQuery.filter || logQuery.repo || logQuery.hours !== "24")
    bar.append(action("Reset filters", () => openLogs("", 24)));
  pane.append(bar);
  if (!events.length) {
    pane.append(
      el(
        "section",
        logQuery.filter === "backups"
          ? "No matching backup jobs. Open Backups for earlier runs."
          : "No matching events. Try a wider time range or clear the filters.",
        "admincard",
      ),
    );
    return;
  }
  const list = el("section", "", "loglist");
  const head = el("div", "", "loghead");
  for (const label of ["", "Time", "Result", "Activity", "User", "Duration"])
    head.append(el("span", label));
  list.append(head);
  for (const entry of events.slice(0, 200)) list.append(logEntry(entry));
  pane.append(list);
}

function backupEvent([id, time, end, status, location, bytes, note, actor]) {
  return {
    time,
    actor,
    status,
    kind: "Backup",
    title: location,
    tone:
      status === "failed"
        ? "red"
        : status === "complete"
          ? "green"
          : status === "expired"
            ? ""
            : "amber",
    duration: end ? end - time + " s" : "—",
    fields: [
      ["Job", id],
      ["Archive size", bytes ? size(bytes) : "—"],
      ["Details", backupDetail(note) || status],
    ],
  };
}

function requestEvent([
  time,
  actor,
  client,
  method,
  path,
  status,
  ms,
  bytes,
  decisions,
]) {
  return {
    time,
    actor,
    status: String(status),
    kind: method,
    title: path,
    tone: status >= 500 ? "red" : status >= 400 ? "amber" : "green",
    duration: ms + " ms",
    decisions,
    fields: [
      ["Request", method + " " + path],
      ["Client", client],
      ["Transferred", bytes.toLocaleString() + " bytes"],
    ],
  };
}

function logEntry({
  time,
  actor,
  status,
  kind,
  title,
  tone,
  duration,
  fields,
  decisions,
}) {
  const row = el("details", "", decisions ? "logrow" : "logrow backupEvent");
  const line = el("summary");
  const message = el("span", "", "logmessage");
  message.append(el("b", kind), el("code", title));
  if (decisions?.length) {
    const outcome =
      decisions.find(([, event]) => ["fallback", "error"].includes(event)) ||
      decisions.at(-1);
    message.append(badge(outcome[1], "group"));
  }
  const date = new Date(time * 1000).toISOString();
  line.append(
    el("span", "›", "chevron"),
    el("time", date.slice(5, 19).replace("T", " ")),
    badge(status, tone),
    message,
    el("span", actor, "logactor"),
    el("span", duration, "duration"),
  );
  const body = el("div", "", "logbody");
  const info = el("dl");
  for (const [name, value] of [
    ["Time", date],
    ["User", actor],
    ["Duration", duration],
    ...fields,
  ])
    info.append(el("dt", name), el("dd", value));
  body.append(info);
  for (const [member, event, reason] of decisions || []) {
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
    body.append(line);
  }
  row.append(line, body);
  return row;
}
