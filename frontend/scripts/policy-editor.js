async function rulePanel(pane, data, rev) {
  const rows = await api("/rules");
  data.targets = new Set(rows.flatMap((r) => r.repos));
  if (rev !== version) return;
  const add = $("add");
  add.hidden = false;
  add.textContent = "+ New policy";
  add.onclick = () => ruleForm(data);
  const card = el("section", "", "admincard");
  card.append(
    el("small", "Named policies"),
    el("h2", "Who can access which repositories?"),
    el(
      "p",
      "Assign people or groups to specific repositories. Anyone assigned a policy can access only the repositories their policies cover. Selected repositories also require a matching policy. Administrators retain recovery access.",
    ),
  );
  if (rows.length) {
    const find = el("input");
    find.placeholder = "Find a policy, group or repository";
    const result = el("div");
    const draw = () => {
      const filtered = rows.filter((r) =>
        [r.name, ...r.groups, ...r.users, ...r.repos]
          .join(" ")
          .toLowerCase()
          .includes(find.value.toLowerCase()),
      );
      result.replaceChildren(
        grid(
          ["Policy", "Assigned to", "Scope", "Permission", ""],
          filtered.map((r) => {
            const who = el("div");
            r.groups.forEach((g) => who.append(badge(g, "group")));
            r.users.forEach((u) => who.append(badge(u)));
            const scope = el("div");
            scope.append(
              el("strong", formats[r.kind]),
              el("div", r.repos.join(" · ")),
            );
            return [
              el("strong", r.name),
              who,
              scope,
              badge(
                r.permission === "read" ? "Read only" : "Publish",
                r.permission === "read" ? "green" : "amber",
              ),
              action("Edit", () => ruleForm(data, r)),
            ];
          }),
        ),
      );
    };
    find.oninput = draw;
    draw();
    card.append(find, result);
  } else card.append(action("Create a named policy", () => ruleForm(data)));
  pane.append(card);
}
function ruleForm(
  data,
  rule = {
    groups: [],
    users: [],
    repos: [],
    revision: 0,
    permission: "read",
    kind: "oci",
  },
) {
  const groups = new Set(rule.groups),
    users = new Set(rule.users),
    repos = new Set(rule.repos);
  edit(
    rule.name ? "Edit named policy" : "New named policy",
    `
 <div class="split"><label>Policy name<input id=policyName required maxlength=100 pattern="[a-z0-9][a-z0-9._\\-]*" placeholder="read-prod-docker"></label><label>Artifact type<select id=ruleKind></select></label></div>
 <fieldset class="permissions"><legend>Permission</legend>
 <label><input type=radio name=grant value=read> <span><strong>Read only</strong><br>Browse and download</span></label>
 <label><input type=radio name=grant value=publish> <span><strong>Publish</strong><br>Read and upload to hosted repos</span></label></fieldset>
 <div class=split><div><label>Groups and users<input id=principalQuery type=search placeholder="Filter by name"></label><div class=picker id=principals></div></div>
 <div><label>Repositories<input id=repoQuery type=search placeholder="Filter by name"></label><div class=picker id=targets></div><button type=button id=selectMatches>Select matches</button> <button type=button id=clearTargets>Clear</button></div></div>
 <div id=summary class=summary></div><div id=removeRule></div>`,
    async () => {
      if (!(groups.size + users.size) || !repos.size)
        throw Error("Select at least one person or group and one repository.");
      await api("/rules", {
        name: $("policyName").value,
        kind: $("ruleKind").value,
        action: "save",
        permission: grant(),
        revision: rule.revision,
        users: [...users],
        groups: [...groups],
        repos: [...repos],
      });
    },
    "Save named policy",
  );
  const grant = () => document.querySelector("[name=grant]:checked").value;
  $("policyName").value = rule.name || "";
  $("policyName").readOnly = !!rule.name;
  for (const [kind, label] of Object.entries(formats))
    $("ruleKind").add(new Option(label, kind));
  $("ruleKind").value = rule.kind;
  document.querySelector(
    "[name=grant][value=" + rule.permission + "]",
  ).checked = true;
  function matches() {
    return data.repositories.filter(
      ([repo, kind, mode]) =>
        kind === $("ruleKind").value &&
        (grant() === "read" || mode === "hosted") &&
        repo.includes($("repoQuery").value.toLowerCase()),
    );
  }
  function summary() {
    $("summary").textContent =
      groups.size +
      users.size +
      " selected · " +
      repos.size +
      " repositories · " +
      (grant() === "read" ? "Read only" : "Publish") +
      ". Global role and scope limits still apply. Virtual reads require access to every member. No administrative rights are granted.";
  }
  function option(parent, set, name, note) {
    const label = el("label"),
      box = el("input");
    box.type = "checkbox";
    box.checked = set.has(name);
    box.onchange = () => {
      box.checked ? set.add(name) : set.delete(name);
      summary();
    };
    label.append(box, el("span", name), badge(note));
    parent.append(label);
  }
  function draw() {
    const people = $("principals"),
      targets = $("targets");
    people.replaceChildren();
    targets.replaceChildren();
    const search = $("principalQuery").value.toLowerCase();
    for (const [set, items, note] of [
      [groups, data.groups.map((g) => g.name), "Group"],
      [
        users,
        [
          ...new Set([
            ...data.users,
            ...users,
            ...data.groups.flatMap((g) => g.members),
          ]),
        ],
        "User",
      ],
    ])
      for (const name of items)
        if (name !== "admin" && name.toLowerCase().includes(search))
          option(people, set, name, note);
    for (const [name, , mode] of matches()) option(targets, repos, name, mode);
    if (!people.childNodes.length)
      people.append(el("p", "No matching identities."));
    if (!targets.childNodes.length)
      targets.append(el("p", "No matching repositories."));
    summary();
  }
  $("principalQuery").oninput = $("repoQuery").oninput = draw;
  $("selectMatches").onclick = () => {
    matches().forEach(([n]) => repos.add(n));
    draw();
  };
  $("clearTargets").onclick = () => {
    repos.clear();
    draw();
  };
  $("ruleKind").onchange = () => {
    repos.clear();
    draw();
  };
  for (const radio of document.querySelectorAll("[name=grant]"))
    radio.onchange = () => {
      if (grant() === "publish")
        for (const [name, , mode] of data.repositories)
          if (mode !== "hosted") repos.delete(name);
      draw();
    };
  if (rule.name)
    $("removeRule").append(
      action(
        "Delete policy",
        async () => {
          if (
            !(await ask(
              "Delete " +
                rule.name +
                "? This can restore broader inherited permissions for users and repositories.",
            ))
          )
            return;
          try {
            await api("/rules", {
              action: "delete",
              name: rule.name,
              revision: rule.revision,
            });
            $("modal").close();
            load();
          } catch (e) {
            $("error").textContent = e.message;
          }
        },
        "danger",
      ),
    );
  draw();
}
