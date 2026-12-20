async function deleteRemote(name) {
  try {
    const state = await api("/sources?repo=" + encodeURIComponent(name));
    const blockers = state.blockers;
    if (state.virtual.length)
      blockers.push(
        "Remove this member from virtual repositories " +
          state.virtual.join(", ") +
          ".",
      );
    if (state.rules.length)
      blockers.push(
        "Remove this target from policies " + state.rules.join(", ") + ".",
      );
    if (blockers.length)
      return message("Cannot delete " + name + ". " + blockers.join(" "), true);
    edit(
      "Move repository to trash · " + name,
      '<p id="deleteSummary"></p><label>Type the repository name to confirm<input id="confirmRemote" required autocomplete="off"></label>',
      async () => {
        const confirmation = $("confirmRemote").value;
        if (confirmation !== name) throw Error("The name must match exactly.");
        await api("/storage", {
          action: "archive",
          repo: name,

          revision: state.revision,
          generation: state.generation,
          count: state.count,
          confirmation,
        });
        storeView.tab = "Trash";
        storeView.repo = "";
        historyKeys = [""];
        selected.clear();
      },
      "Move to trash",
    );
    $("deleteSummary").textContent =
      "Move this repository to trash with " +
      state.count +
      " files? Grants and keys are revoked. Restoring requires setting permissions again. Other repositories and upstreams are unchanged.";
  } catch (e) {
    message(e.message, true);
  }
}
const storeView = { tab: "Overview", repo: "", q: "", pages: [""], offset: 0 };
const mib = 1048576;
function storageSize(n) {
  if (n < 1024) return n + " B";
  return size(n);
}
function openStorage(name = "") {
  Object.assign(storeView, {
    repo: name,
    tab: name ? "Repository" : "Overview",
    q: "",
    pages: [""],
    offset: 0,
  });
  administration("storage");
}
function storageBar(used, total) {
  const box = el("div", "", "storageBar"),
    bar = el("progress");
  bar.max = total || 1;
  bar.value = Math.min(total, used);
  bar.setAttribute("aria-label", "Storage usage");
  if (total) box.append(bar);
  box.append(
    el(
      "div",
      storageSize(used) + (total ? " of " + storageSize(total) : " · No quota"),
    ),
  );
  return box;
}
async function storageAction(data, text) {
  if (text && !(await ask(text))) return;
  try {
    await api("/storage", data);
    load();
  } catch (e) {
    message(e.message, true);
  }
}
function volumeSettings(space) {
  const [, , , reserve, warning, grace, purge, revision] = space;
  edit(
    "Storage safeguards",
    `<label>Warn at volume usage (%)<input type=number min=1 max=100 id=warnAt required></label>
 <label>Keep free on the data volume (MiB)<input type=number min=0 id=reserveMB required></label>
 <label>Trash grace period for new items (days)<input type=number min=1 max=365 id=graceDays required></label>
 <label><span><input type=checkbox id=autoPurge> Automatically purge expired trash</span></label>
 <small>Enabling purge permanently removes recovery records for all expired entries, including older ones. Physical collection is a separate worker setting.</small>`,
    async () => {
      if (
        $("autoPurge").checked &&
        !purge &&
        !(await ask(
          "Permanently purge expired trash on the next maintenance cycle?",
        ))
      )
        throw Error("No settings changed.");
      await api("/storage", {
        action: "global",
        revision,
        reserve: Number($("reserveMB").value) * mib,
        warning: Number($("warnAt").value),
        grace: Number($("graceDays").value),
        purge: Number($("autoPurge").checked),
      });
    },
    "Save safeguards",
  );
  $("warnAt").value = warning;
  $("reserveMB").value = reserve / mib;
  $("graceDays").value = grace;
  $("autoPurge").checked = !!purge;
}
function storagePolicy(repo, mode, cfg) {
  edit(
    "Storage policy · " + repo,
    `
 <label>Live quota (MiB, 0 for unlimited)<input type=number min=0 id=quotaMB required></label>
 <label>${mode === "remote" ? "Days since last download" : "Days since upload"}<input type=number min=0 max=36500 id=ageDays required></label>
 <label>Keep newest files across this repository<input type=number min=0 max=10000000 id=keepFiles required></label>
 <small>Zero disables a condition. If both are set, a file must be old enough and outside the newest set. Protected files are excluded.</small>
 <label><span><input type=checkbox id=immutable> Prevent overwrites and deletion</span></label>
 <label><span><input type=checkbox id=autoRetention> Automatically move matching files to trash</span></label>
 <small>Save with automation off to preview the selection first.</small>`,
    async () => {
      const settings = {
        quota: Number($("quotaMB").value) * mib,
        days: Number($("ageDays").value),
        keep: Number($("keepFiles").value),
        automatic: Number($("autoRetention").checked),
        immutable: Number($("immutable").checked),
      };
      if (settings.automatic) {
        if (settings.immutable || !(settings.days || settings.keep))
          throw Error(
            "Automatic cleanup requires a retention condition and a mutable repository.",
          );
        if (
          !(await ask(
            "Apply retention automatically to " +
              repo +
              "? Up to 500 matching files per run will move to trash.",
          ))
        )
          throw Error("No changes saved.");
      }
      await api("/storage", {
        action: "settings",
        repo,
        revision: cfg.revision,
        ...settings,
      });
    },
    "Save policy",
  );
  $("quotaMB").value = cfg.quota / mib;
  $("ageDays").value = cfg.days;
  $("keepFiles").value = cfg.keep;
  $("immutable").checked = !!cfg.immutable;
  $("autoRetention").checked = !!cfg.automatic;
}
async function retentionPreview(repo) {
  try {
    const { rows, token } = await api("/storage", { action: "preview", repo });
    if (!rows.length)
      return message(
        "No matching files. Check the retention conditions, newest files and protection settings.",
      );
    edit(
      "Review cleanup · " + repo,
      '<p id="previewLabel"></p><div id="previewFiles"></div>',
      async () => {
        await api("/storage", { action: "apply", repo, token });
      },
      "Move selected batch to trash",
    );
    $("previewLabel").textContent =
      rows.length +
      " matching files · " +
      storageSize(rows.reduce((s, r) => s + r[2], 0)) +
      " logical size. Up to 500 per batch. Actual space recovery depends on shared references.";
    $("previewFiles").append(
      grid(
        ["Path", "Size"],
        rows.map(([path, , bytes]) => [path, storageSize(bytes)]),
      ),
    );
  } catch (e) {
    message(e.message, true);
  }
}
function trashPanel(pane, d) {
  const [, , , , , grace, purge] = d.space;
  pane.append(
    el(
      "p",
      "New entries receive " +
        grace +
        " days of grace. " +
        (purge
          ? "Expired entries are automatically purged."
          : "Automatic purge is off. Expired entries stay recoverable until purged.") +
        " Restoration never overwrites a live path.",
    ),
  );
  const rows = d.trash
    .slice(0, 100)
    .map(([id, repo, label, removed, expires, count, bytes]) => {
      const buttons = el("div", "", "storageActions");
      buttons.append(
        action("Restore", () =>
          storageAction(
            { action: "restore", id },
            "Restore " +
              label +
              " in " +
              repo +
              "? Restored repositories start restricted to administrators.",
          ),
        ),
        action(
          "Purge",
          () => {
            edit(
              "Permanently purge",
              '<p id="purgeInfo"></p><label>Type PURGE to confirm<input required id="purgeConfirm" autocomplete="off"></label>',
              async () => {
                if ($("purgeConfirm").value !== "PURGE")
                  throw Error("Enter PURGE to confirm.");
                await api("/storage", {
                  action: "purge",
                  id,
                  confirmation: "PURGE",
                });
              },
              "Purge permanently",
            );
            $("purgeInfo").textContent =
              repo +
              " · " +
              label +
              " · " +
              count +
              " files. This removes recovery records immediately. Shared bytes remain protected.";
          },
          "danger",
        ),
      );
      return [
        repo,
        label,
        count + " · " + storageSize(bytes),
        stamp(removed),
        stamp(expires),
        buttons,
      ];
    });
  if (rows.length)
    pane.append(
      grid(
        [
          "Repository",
          "Item",
          "Files / size",
          "Removed UTC",
          "Eligible UTC",
          "Actions",
        ],
        rows,
      ),
    );
  else
    pane.append(el("section", "No deleted items on this page.", "admincard"));
  if (storeView.offset || d.trash.length > 100) {
    const nav = el("div", "", "metricbar");
    if (storeView.offset)
      nav.append(
        action("Previous", () => {
          storeView.offset -= 100;
          load();
        }),
      );
    if (d.trash.length > 100)
      nav.append(
        action("Next", () => {
          storeView.offset += 100;
          load();
        }),
      );
    pane.append(nav);
  }
}
function storageOverview(pane, d) {
  const [
    total,
    free,
    sampled,
    reserve,
    warning,
    grace,
    purge,
    ,
    collector,
    provider,
  ] = d.space;
  const stats = el("div", "", "stats");
  for (const [key, value, sub] of [
    [
      "Data volume",
      sampled ? storageSize(free) : "Pending",
      sampled ? "Free of " + storageSize(total) : "Waiting for worker",
    ],
    [
      "Live packages",
      storageSize(d.repos.reduce((n, r) => n + r[4], 0)),
      "Logical size · " + (provider || "measuring"),
    ],
    ["Trash", storageSize(d.trashed[1]), d.trashed[0] + " file records"],
    [
      "Collection queue",
      String(d.pending[0]),
      collector ? "Worker enabled" : "Worker disabled",
    ],
  ]) {
    const card = el("section", "", "admincard");
    card.append(el("small", key), el("h2", value), el("div", sub));
    stats.append(card);
  }
  pane.append(stats);
  const health = el("section", "", "admincard");
  const pct = total ? (100 * (total - free)) / total : 0;
  const stale = Date.now() / 1000 - sampled > 180;
  health.append(
    badge(
      stale
        ? "Waiting for volume sample"
        : pct >= warning || free < reserve
          ? "Storage warning"
          : "Within thresholds",
      stale ? "amber" : pct >= warning || free < reserve ? "red" : "green",
    ),
    el("h2", pct.toFixed(1) + "% used · " + warning + "% warning threshold"),
    el(
      "p",
      storageSize(reserve) +
        " reserved · " +
        grace +
        " days in trash · Automatic purge " +
        (purge ? "on" : "off"),
    ),
    action("Edit safeguards", () => volumeSettings(d.space)),
  );
  if (sampled) health.append(el("small", "Sampled " + stamp(sampled) + " UTC"));
  pane.append(health, el("h2", "Repository usage"));
  const filter = el("input");
  filter.type = "search";
  filter.placeholder = "Filter repositories";
  filter.setAttribute("aria-label", "Filter repositories");
  const box = el("div", "", "storageTable");
  function render() {
    const matches = d.repos.filter((r) =>
      r[0].includes(filter.value.toLowerCase()),
    );
    box.replaceChildren(
      grid(
        ["Repository", "Mode", "Files", "Logical usage", ""],
        matches.map(([name, kind, mode, count, used, missing, quota]) => [
          action(name, () => openStorage(name), "link"),
          formats[kind] + " · " + mode,
          mode === "virtual" ? "—" : String(count),
          mode === "virtual"
            ? "Member storage"
            : missing
              ? "Measuring " + missing + " files"
              : storageBar(used, quota),
          action("Manage", () => openStorage(name)),
        ]),
      ),
    );
  }
  filter.oninput = render;
  render();
  pane.append(
    filter,
    box,
    el(
      "p",
      "Logical usage counts every live path. The same physical blob can back several paths. The volume reading includes other data on this filesystem.",
    ),
  );
}
function repositoryStorage(pane, d) {
  const repo = storeView.repo,
    cfg = d.settings;
  const [, kind, mode, count, bytes, missing] = d.repos.find(
    (row) => row[0] === repo,
  );
  const summary = el("section", "", "admincard");
  summary.append(el("small", formats[kind] + " · " + mode), el("h2", repo));
  if (mode !== "virtual") {
    summary.append(
      storageBar(bytes, cfg.quota),
      el(
        "p",
        count +
          " files · " +
          (cfg.immutable ? "Immutable" : "Mutable where format allows") +
          " · " +
          (cfg.days
            ? cfg.days + " days " + (mode === "remote" ? "idle" : "old")
            : "No age limit") +
          " · Keep newest " +
          cfg.keep +
          " · Automatic cleanup " +
          (cfg.automatic ? "on" : "off"),
      ),
    );
    if (missing)
      summary.append(
        el("p", "Inventory in progress. " + missing + " sizes remain unknown."),
      );
    summary.append(
      action("Edit storage policy", () => storagePolicy(repo, mode, cfg)),
      action("Preview cleanup", () => retentionPreview(repo)),
    );
  } else
    summary.append(
      el(
        "p",
        "Virtual repositories use their members’ storage. Removing this view leaves all member files intact.",
      ),
    );
  summary.append(
    action("Delete repository", () => deleteRemote(repo), "danger"),
  );
  pane.append(summary);
  if (mode === "virtual") return;
  const bar = el("form", "", "metricbar"),
    input = el("input");
  input.type = "search";
  input.placeholder = "Filter by path";
  input.value = storeView.q;
  bar.append(input, el("button", "Search files"));
  bar.onsubmit = (e) => {
    e.preventDefault();
    storeView.q = input.value;
    storeView.pages = [""];
    load();
  };
  pane.append(bar);
  const rows = d.files
    .slice(0, 100)
    .map(([path, digest, bytes, created, touched, pin]) => {
      const btns = el("div", "", "storageActions");
      if (created) {
        const update = (op, text) =>
          storageAction({ action: op, repo, path, digest }, text);
        btns.append(
          action(pin ? "Unprotect" : "Protect", () =>
            update(
              pin ? "unpin" : "pin",
              pin ? "Remove protection from " + path + "?" : "",
            ),
          ),
        );
        if (!pin && !cfg.immutable)
          btns.append(
            action(
              "Move to trash",
              () =>
                update(
                  "trash",
                  "Move " +
                    path +
                    " to trash? This hides the file immediately.",
                ),
              "danger",
            ),
          );
      }
      return [
        path,
        created ? storageSize(bytes) : "Pending",
        created ? stamp(mode === "remote" ? touched : created) : "—",
        pin
          ? badge("Protected", "green")
          : cfg.immutable
            ? badge("Immutable")
            : "—",
        btns,
      ];
    });
  if (rows.length)
    pane.append(
      grid(
        [
          "Path",
          "Size",
          mode === "remote" ? "Last use UTC" : "Stored UTC",
          "Protection",
          "Actions",
        ],
        rows,
      ),
    );
  else pane.append(el("p", "No matching files."));
  const nav = el("div", "", "metricbar");
  if (storeView.pages.length > 1)
    nav.append(
      action("Previous", () => {
        storeView.pages.pop();
        load();
      }),
    );
  if (d.files.length > 100)
    nav.append(
      action("Next", () => {
        storeView.pages.push(d.files[99][0]);
        load();
      }),
    );
  pane.append(nav);
}
async function storagePanel(pane, rev) {
  const { tab, repo, q, pages, offset } = storeView;
  const params = new URLSearchParams({
    repo: tab === "Repository" ? repo : "",
    q,
    after: pages.at(-1),
    offset,
  });
  const data = await api("/storage?" + params);
  if (rev !== version) return;
  const nav = el("div", "", "metricbar");
  for (const label of [
    "Overview",
    "Repository",
    "Registry tags",
    "Trash",
    "History",
  ]) {
    const btn = action(
      label,
      () => {
        if (label === "Repository")
          return openStorage(
            data.repos.some((r) => r[0] === repo) ? repo : data.repos[0][0],
          );
        storeView.tab = label;
        storeView.offset = 0;
        load();
      },
      label === tab ? "primary" : "",
    );
    btn.disabled = label === "Repository" && !data.repos.length;
    btn.setAttribute("aria-pressed", String(label === tab));
    nav.append(btn);
  }
  nav.append(el("span"), action("Refresh", load));
  pane.append(nav);
  if (tab === "Registry tags") return await tagPanel(pane, rev);
  if (tab === "Trash") return trashPanel(pane, data);
  if (tab === "History") {
    pane.append(
      el("small", "Last 50 storage actions"),
      grid(
        ["UTC", "Actor", "Repository", "Action"],
        data.events.map(([ts, actor, name, detail]) => [
          stamp(ts),
          actor,
          name || "All",
          detail,
        ]),
      ),
    );
    return;
  }
  if (tab === "Repository") {
    const select = el("select");
    select.setAttribute("aria-label", "Storage repository");
    for (const [name] of data.repos) select.add(new Option(name, name));
    select.value = repo;
    select.onchange = () => openStorage(select.value);
    pane.append(select);
    return repositoryStorage(pane, data);
  }
  storageOverview(pane, data);
}
