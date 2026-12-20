let replicationRepo = "";
async function deleteRemote(name) {
  try {
    const state = await api("/sources?repo=" + encodeURIComponent(name));
    const blockers = [];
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
      "Delete remote · " + name,
      '<p id="deleteSummary"></p><label>Type the repository name to confirm<input id="confirmRemote" required autocomplete="off"></label>',
      async () => {
        const confirmation = $("confirmRemote").value;
        if (confirmation !== name) throw Error("The name must match exactly.");
        await api("/repos", {
          action: "delete_remote",
          names: [name],
          revision: state.revision,
          generation: state.generation,
          count: state.count,
          confirmation,
        });
        historyKeys = [""];
        selected.clear();
      },
      "Delete remote",
    );
    $("deleteSummary").textContent =
      "Delete this configuration, access grants and " +
      state.count +
      " cached file records? Shared storage bytes and the upstream server are untouched.";
  } catch (e) {
    message(e.message, true);
  }
}
const schedules = [
  [0, "Once"],
  [5, "Every 5 minutes"],
  [15, "Every 15 minutes"],
  [60, "Hourly"],
  [360, "Every 6 hours"],
  [1440, "Daily"],
];
function newPeer(direction, repo, rule = null) {
  const push = direction === "push";
  edit(
    (push ? "Push from " : "Pull into ") + repo,
    `
 <p id="flow"></p>
 <label>${push ? "Downstream" : "Upstream"} server<input type="url" id="peerOrigin" required placeholder="https://uplink.example.org"></label>
 <label>${push ? "Destination" : "Source"} repository<input id="peerRemote" required maxlength="100"></label>
 <label>${push ? "Receive" : "Export"} key from that server<input id="peerKey" type="password" autocomplete="new-password" required></label>
 <label>Schedule<select id="peerInterval"></select></label>
 <small>Runs immediately. Existing paths must match. Files are never deleted on the other server. Update the key before it expires.</small>`,
    async () => {
      await api("/replication", {
        action: rule ? "edit" : "create",
        id: rule?.id,
        revision: rule?.revision,
        repo,
        direction,
        origin: $("peerOrigin").value.trim(),
        remote: $("peerRemote").value.trim(),
        key: $("peerKey").value.trim(),
        minutes: Number($("peerInterval").value),
      });
    },
    "Save and run",
  );
  $("peerRemote").value = repo;
  $("flow").textContent = push
    ? "This server sends files. Issue a receive key on the destination."
    : "This server fetches files. Issue a read-only export key on the source.";
  for (const [value, label] of schedules)
    $("peerInterval").add(new Option(label, value));
  if (rule) {
    $("peerInterval").value = rule.minutes;
    $("peerRemote").value = rule.remote;
    $("peerOrigin").value = rule.origin;
    $("peerOrigin").disabled = $("peerRemote").disabled = true;
    $("peerKey").required = false;
    $("peerKey").placeholder = "Leave blank to keep the current key";
  }
}
async function replicationPanel(pane, rev) {
  const data = await api("/replication");
  if (rev !== version) return;
  const refresh = action("Refresh", load);
  const top = el("div", "", "metricbar");
  top.append(
    el("span", "Only hosted, non-OCI repositories support peer transfers."),
    refresh,
  );
  pane.append(top);
  if (!data.repos.length) {
    pane.append(
      el(
        "section",
        "Create a hosted repository in Repositories to get started.",
        "admincard",
      ),
    );
    return;
  }
  if (!data.repos.some((r) => r[0] === replicationRepo))
    replicationRepo = data.repos[0][0];
  const [repo, kind, revision, receive, exp] = data.repos.find(
    (r) => r[0] === replicationRepo,
  );
  const select = el("select");
  select.setAttribute("aria-label", "Local repository");
  for (const [name, type] of data.repos)
    select.add(new Option(name + " · " + formats[type], name));
  select.value = repo;
  select.onchange = () => {
    replicationRepo = select.value;
    load();
  };
  const field = el("label", "Local repository");
  field.append(select);
  const controls = el("div", "", "metricbar");
  controls.append(field);
  for (const [label, direction] of [
    ["Push to downstream", "push"],
    ["Pull from upstream", "pull"],
  ]) {
    const button = action(
      label,
      () => newPeer(direction, repo),
      direction === "push" ? "primary" : "",
    );
    button.disabled = !data.configured;
    controls.append(button);
  }
  pane.append(controls);
  if (!data.configured)
    pane.append(
      el(
        "p",
        "To initiate transfers, set replicationSecret in Helm. You can still authorize another server below.",
      ),
    );
  const grants = el("div", "", "charts");
  for (const [purpose, title, text, expiry] of [
    [
      "receive",
      "Receive pushes",
      "Give this key to a source that will push into " + repo + ".",
      receive,
    ],
    [
      "export",
      "Allow pulls",
      "Give this read-only key to a downstream that will pull from " +
        repo +
        ".",
      exp,
    ],
  ]) {
    const card = el("section", "", "admincard");
    const active = expiry > Date.now() / 1000;
    card.append(
      el("h2", title),
      badge(
        active ? "Expires " + stamp(expiry) + " UTC" : "Off",
        active ? "green" : "",
      ),
      el("p", text),
    );
    const duration = el("select");
    duration.setAttribute("aria-label", purpose + " key lifetime");
    for (const n of [1, 7, 30])
      duration.add(new Option(n === 1 ? "24 hours" : n + " days", n));
    card.append(duration, " ");
    for (const op of active ? ["rotate", "revoke"] : ["rotate"]) {
      const button = action(
        op === "revoke"
          ? "Revoke"
          : active
            ? "Rotate"
            : "Issue " + purpose + " key",
        async () => {
          if (
            !(await ask(
              title +
                " for " +
                repo +
                "? Any previous " +
                purpose +
                " key will stop working.",
            ))
          )
            return;
          button.disabled = true;
          try {
            const result = await api("/policies", {
              repo,
              revision,
              purpose,
              action: op,
              days: Number(duration.value),
            });
            if (result.key) {
              $("heading").textContent = title + " · " + repo;
              $("error").textContent = "";
              $("editor").replaceChildren(
                el(
                  "p",
                  "Copy this key now. Expires " +
                    stamp(result.expires) +
                    " UTC.",
                ),
                el("code", result.key),
                action("Done", () => $("modal").close(), "primary"),
              );
              $("editor").onsubmit = (e) => e.preventDefault();
              $("modal").showModal();
            }
            load();
          } catch (e) {
            button.disabled = false;
            message(e.message, true);
          }
        },
      );
      card.append(button);
    }
    grants.append(card);
  }
  pane.append(grants, el("h2", "Transfer rules"));
  if (!data.jobs.length)
    pane.append(
      el(
        "section",
        "No transfer rules yet. Choose a repository above and select push or pull.",
        "admincard",
      ),
    );
  for (const [
    id,
    local,
    direction,
    origin,
    remote,
    minutes,
    enabled,
    due,
    state,
    detail,
    updated,
    revision,
  ] of data.jobs) {
    const push = direction === "push",
      peer = origin + "/" + remote;
    const card = el("section", "", "admincard");
    card.append(
      badge(push ? "Push" : "Pull", "group"),
      badge(
        state,
        state === "failed" ? "red" : state === "complete" ? "green" : "amber",
      ),
      el("h2", push ? local + " → " + peer : peer + " → " + local),
      el(
        "p",
        schedules.find((x) => x[0] === minutes)[1] +
          (updated ? " · Last run " + stamp(updated) + " UTC" : "") +
          (enabled && due && state !== "running"
            ? " · Next " + stamp(due) + " UTC"
            : ""),
      ),
      el("p", detail),
    );
    if (state !== "running")
      card.append(
        action("Edit schedule or key", () =>
          newPeer(direction, local, { id, revision, origin, remote, minutes }),
        ),
      );
    const actions =
      enabled && minutes
        ? [
            ["Run now", "run"],
            ["Pause", "pause"],
          ]
        : [[minutes ? "Resume" : "Run again", minutes ? "resume" : "run"]];
    if (state !== "running")
      for (const [label, op] of [...actions, ["Remove rule", "delete"]]) {
        card.append(
          action(
            label,
            async () => {
              if (
                !(await ask(
                  label +
                    " for " +
                    local +
                    " and " +
                    peer +
                    "? Existing files are kept.",
                ))
              )
                return;
              try {
                await api("/replication", { action: op, id, revision });
                load();
              } catch (e) {
                message(e.message, true);
              }
            },
            op === "delete" ? "danger" : "",
          ),
        );
      }
    pane.append(card);
  }
}
