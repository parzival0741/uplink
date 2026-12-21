async function backupPanel(pane, rev) {
  const { settings: s, jobs, available } = await api("/backups");
  if (rev !== version) return;
  const card = el("section", "", "admincard");
  card.append(
    badge(
      available
        ? s.enabled
          ? "Scheduled"
          : "Manual only"
        : "Storage required",
      available ? "green" : "amber",
    ),
    el("h2", "Online backup"),
    el(
      "p",
      "Includes the catalog, stored packages, registry, cache metadata and mirror. Browser sessions and machine keys are excluded.",
    ),
  );
  if (!available)
    card.append(
      el(
        "p",
        "Enable backup storage and provide an encryption key in the Helm release before scheduling snapshots.",
      ),
    );
  const busy = jobs.some((j) => ["queued", "running"].includes(j[3]));
  const configure = action("Configure", () => {
    edit(
      "Backup schedule",
      `<label>Folder on backup volume<input id=locationName required maxlength=63 pattern="[a-z0-9][a-z0-9_\\-]*"></label>
 <label class=toggle><input id=schedule type=checkbox> Back up automatically</label>
 <div class=split><label>Frequency<select id=interval><option value=1>Hourly</option><option value=6>Every 6 hours</option><option value=12>Every 12 hours</option><option value=24>Daily</option></select></label><label>Anchor time · UTC<input type=time id=anchor required></label></div>
 <label>Successful snapshots to keep<input id=keep type=number min=1 max=365 required></label><p>Older snapshots in this folder expire after a successful backup. Changing folders leaves previous folders intact.</p>`,
      async () => {
        const [hour, minute] = $("anchor").value.split(":").map(Number);
        await api("/backups", {
          action: "save",
          revision: s.revision,
          enabled: $("schedule").checked,
          hour,
          minute,
          keep: +$("keep").value,
          interval: +$("interval").value,
          location: $("locationName").value,
        });
      },
      "Save schedule",
    );
    $("schedule").checked = s.enabled;
    $("locationName").value = s.location;
    $("interval").value = s.interval;
    $("keep").value = s.keep;
    $("anchor").value = clock(s);
  });
  const run = action(
    "Back up now",
    async () => {
      run.disabled = true;
      try {
        await api("/backups", { action: "run", revision: s.revision });
        load();
      } catch (e) {
        message(e.message, true);
        run.disabled = false;
      }
    },
    "primary",
  );
  configure.disabled = run.disabled = !available || busy;
  function clock(s) {
    return [s.hour, s.minute].map((v) => String(v).padStart(2, "0")).join(":");
  }
  card.append(
    grid(
      ["Destination", "Schedule · UTC", "Retention"],
      [
        [
          "/backups/" + s.location,
          s.enabled ? "Every " + s.interval + "h · " + clock(s) : "Disabled",
          s.keep + " snapshots",
        ],
      ],
    ),
    configure,
    run,
  );
  pane.append(
    card,
    el("h2", "Recent runs"),
    action("Refresh", load),
    action("View backup logs", () => openLogs("backups", 24)),
  );
  if (!jobs.length) pane.append(el("p", "No backups have run yet."));
  else
    pane.append(
      grid(
        ["Started · UTC", "Status", "Folder", "Size", "Archive or event"],
        jobs.map(([, t, , status, folder, bytes, note]) => [
          stamp(t),
          badge(status, status === "complete" ? "green" : "amber"),
          folder,
          size(bytes),
          el("code", backupDetail(note)),
        ]),
      ),
    );
  if (busy)
    setTimeout(() => {
      if (rev === version && view === "backups") load();
    }, 5000);
}
