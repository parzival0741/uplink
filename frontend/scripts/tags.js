// Registry state belongs to hosted namespaces, including Helm OCI charts.
const tagView = { repo: "", mark: "all", offset: 0, q: "" };
function openTags(repo) {
  Object.assign(tagView, { repo, mark: "all", offset: 0, q: "" });
  storeView.tab = "Registry tags";
  administration("storage");
}
function tagPolicy(repo, rule) {
  edit(
    "Tag policy · " + repo,
    `
 <label>Minimum age in days<input type="number" id="tagAge" min="0" max="36500" required></label>
 <label>Keep newest tags per image or chart<input type="number" id="tagKeep" min="0" max="1000000" required></label>
 <p>Zero disables a condition. Both conditions must match when set. Protected tags count toward the newest set.</p>
 <label><input type="checkbox" id="tagFrozen"> Freeze existing tags against pushes and retirement</label>
 <label><input type="checkbox" id="tagAuto"> Automatically retire matching tags</label>
 <small>Preview before enabling automation. Retired tags stop working immediately. Digest pulls remain available.</small>`,
    async () =>
      api("/registry-tags", {
        repo,
        action: "settings",
        revision: rule.revision,
        days: $("tagAge").valueAsNumber,
        keep: $("tagKeep").valueAsNumber,
        frozen: +$("tagFrozen").checked,
        automatic: +$("tagAuto").checked,
      }),
  );
  $("tagAge").value = rule.days;
  $("tagKeep").value = rule.keep;
  $("tagFrozen").checked = !!rule.frozen;
  $("tagAuto").checked = !!rule.automatic;
  function disable() {
    if ($("tagFrozen").checked) $("tagAuto").checked = false;
    $("tagAuto").disabled = $("tagFrozen").checked;
  }
  $("tagFrozen").onchange = disable;
  disable();
}
async function tagPreview(repo) {
  try {
    const { rows, token } = await api("/registry-tags", {
      repo,
      action: "preview",
    });
    if (!rows.length)
      return message(
        "No eligible tags. Check the saved age, count and protection settings.",
      );
    edit(
      "Review retirement · " + repo,
      '<p id="matchTags"></p><div id="reviewTags"></div>',
      async () => api("/registry-tags", { action: "apply", repo, token }),
      "Retire matching tags",
    );
    $("matchTags").textContent =
      rows.length +
      " matching tags across this repository (up to 500). Search filters do not apply. Clients using these tags will lose access.";
    $("reviewTags").append(
      grid(
        ["Image or chart", "Tag", "Updated UTC"],
        rows.map((r) => [r.image, r.tag, stamp(r.updated)]),
      ),
    );
  } catch (e) {
    message(e.message, true);
  }
}
async function tagChange(repo, r, op) {
  const info = {
    protect: "Reject future pushes to this tag and exclude it from retirement.",
    unprotect:
      "Allow this tag to be updated or retired under the repository policy.",
    retire:
      "Pulls and pushes by tag will stop. Clients using a digest can still pull.",
    restore:
      "Restore this tag as protected. Verify the digest before continuing.",
  };
  if (
    !(await ask(
      repo + "/" + r.image + ":" + r.tag + " · " + r.digest + " — " + info[op],
    ))
  )
    return;
  try {
    await api("/registry-tags", {
      repo,
      action: op,
      image: r.image,
      tag: r.tag,
      digest: r.digest,
    });
    load();
  } catch (e) {
    message(e.message, true);
  }
}
async function tagPanel(pane, rev) {
  const params = new URLSearchParams(tagView);
  if (!tagView.repo) params.delete("repo");
  const d = await api("/registry-tags?" + params);
  if (rev !== version) return;
  if (!d.names.length) {
    pane.append(
      el(
        "p",
        "Create a hosted OCI repository to manage Docker image and Helm chart tags.",
        "admincard",
      ),
    );
    return;
  }
  const { repo, rule, counts } = d;
  tagView.repo = repo;
  const bar = el("div", "", "metricbar"),
    select = el("select");
  select.setAttribute("aria-label", "Hosted registry");
  for (const name of d.names)
    select.add(new Option(name, name, false, name === repo));
  select.onchange = () => openTags(select.value);
  bar.append(
    select,
    el("span"),
    action("Edit tag policy", () => tagPolicy(repo, rule)),
    action("Preview retirement", () => tagPreview(repo), "primary"),
  );
  const card = el("section", "", "admincard");
  card.append(
    bar,
    el(
      "h2",
      rule.frozen
        ? "Existing tags frozen"
        : rule.automatic
          ? "Automatic retirement on"
          : "Manual retirement",
    ),
    el(
      "p",
      (rule.days ? rule.days + " days old" : "No age limit") +
        " · " +
        (rule.keep
          ? "Keep newest " + rule.keep + " per image"
          : "No minimum count"),
    ),
    el(
      "small",
      "Retirement hides a tag and blocks pulls by name. Digest pulls still work. No registry bytes are deleted.",
    ),
  );
  pane.append(card);
  const filters = el("div", "", "metricbar");
  for (const [key, label] of [
    ["all", "All"],
    ["active", "Active"],
    ["protected", "Protected"],
    ["retired", "Retired"],
  ]) {
    const button = action(
      label + (key === "all" ? "" : " · " + counts[key]),
      () => {
        tagView.mark = key;
        tagView.offset = 0;
        load();
      },
      tagView.mark === key ? "primary" : "",
    );
    button.setAttribute("aria-pressed", key === tagView.mark);
    filters.append(button);
  }
  const input = el("input");
  input.type = "search";
  input.placeholder = "Image, chart or tag";
  input.value = tagView.q;
  function search() {
    tagView.q = input.value.trim();
    tagView.offset = 0;
    load();
  }
  input.onkeydown = (e) => {
    if (e.key === "Enter") search();
  };
  filters.append(el("span"), input, action("Search", search));
  pane.append(filters);
  const rows = d.rows.map((r) => {
    const ops = el("div", "", "tagOps"),
      ref = el("div"),
      dig = el("details");
    dig.append(
      el("summary", r.digest.slice(7, 19) + "…"),
      el("code", r.digest),
    );
    ref.append(el("strong", r.image), el("div", r.tag));
    if (r.changed) ref.append(badge("Digest changed", "amber"));
    function add(label, op) {
      ops.append(
        action(
          label,
          () => tagChange(repo, r, op),
          op === "retire" ? "danger" : "",
        ),
      );
    }
    if (r.mark === "retired") add("Restore", "restore");
    else if (r.mark === "protected") add("Unprotect", "unprotect");
    else {
      add("Protect", "protect");
      if (!rule.frozen) add("Retire", "retire");
    }
    return [
      ref,
      dig,
      stamp(r.updated),
      badge(
        r.mark,
        r.mark === "retired" ? "amber" : r.mark === "protected" ? "green" : "",
      ),
      ops,
    ];
  });
  if (rows.length)
    pane.append(
      grid(
        ["Image or chart / tag", "SHA-256", "Updated UTC", "Status", "Actions"],
        rows,
      ),
    );
  else pane.append(el("p", "No tags match this view.", "admincard"));
  const nav = el("div", "", "metricbar");
  nav.append(el("span", d.total + " matching tags"));
  if (tagView.offset)
    nav.append(
      action("Previous", () => {
        tagView.offset -= 100;
        load();
      }),
    );
  if (tagView.offset + 100 < d.total)
    nav.append(
      action("Next", () => {
        tagView.offset += 100;
        load();
      }),
    );
  pane.append(nav);
}
