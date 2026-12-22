// Administration uses the same session checks and error handling as the catalog.
async function administration(section) {
  const rev = ++version;
  view = section;
  selected.clear();
  message();
  for (const id of ["repos", "artifacts", "users", ...adminViews])
    $(id).className = id === section ? "active" : "";
  $("search").hidden =
    $("bulk").hidden =
    $("add").hidden =
    document.querySelector("footer").hidden =
      true;
  document.querySelector(".panel").hidden = true;
  const pane = $("administration");
  pane.hidden = false;
  pane.replaceChildren();
  $("crumb").textContent = "Administration";
  $("title").textContent = {
    storage: "Storage",
    replication: "Replication",
    metrics: "Monitoring",
    backups: "Backups",
    groups: "Groups",
    policies: "Policies",
    integrations: "Identity integrations",
  }[section];
  $("hint").textContent = {
    storage:
      "Manage package storage, retention and recovery. Use Registry tags for Docker images and Helm charts.",
    replication:
      "Copy hosted packages between Uplink servers over HTTPS. Local mirrors are managed in Repositories.",
    metrics: "Service activity, memory use and package downloads.",
    backups: "Encrypted snapshots while repositories stay online.",
    groups: "Assign people to groups, then grant access in Policies.",
    policies:
      "Repository and format restrictions both apply. Global roles set the maximum access.",
    integrations:
      "Manage external sign-in and API credentials. Only enrolled group members can use optional providers.",
  }[section];
  try {
    if (section === "storage") return await storagePanel(pane, rev);
    if (section === "replication") return await replicationPanel(pane, rev);
    if (section === "backups") return await backupPanel(pane, rev);
    if (section === "metrics") return await monitoring(pane, rev);
    const data = await api(
      section === "integrations" ? "/integrations" : "/access",
    );
    if (rev !== version) return;
    if (section === "integrations") {
      if (data.local) oidcPanel(pane, data.oidcSite, data.oidc);
      for (const [id, title, description] of [
        ["local", "Local accounts", "Usernames and passwords managed in Users"],
        [
          "ldap",
          "LDAP over TLS",
          "Direct bind with a verified directory certificate",
        ],
        [
          "oauth",
          "OAuth 2.0",
          "Signed JWT access tokens from your identity provider",
        ],
      ]) {
        const active =
          id === "local"
            ? data.local
            : data.local
              ? data[id].enabled
              : id === "oauth";
        const box = el("section", "", "admincard");
        box.append(
          el("small", active ? "Enabled" : "Off"),
          el("h2", title),
          el("p", description),
        );
        if (id === "local" && data.local)
          box.append(el("button", "Manage users", "", () => go("users")));
        else if (id !== "local" && data.local)
          box.append(
            el("button", "Configure", "", () => providerForm(id, data[id])),
          );
        else if (id === "oauth")
          box.append(el("div", "Deployment-managed issuer · " + data.issuer));
        pane.append(box);
      }
      return;
    }
    if (section === "groups") {
      $("add").hidden = false;
      $("add").textContent = "+ New group";
      $("add").onclick = () => groupForm(data);
      if (!data.groups.length)
        pane.append(
          el("p", "Create your first group to assign shared permissions."),
        );
      for (const group of data.groups) {
        const card = el("section", "", "admincard");
        card.append(
          el("small", group.members.length + " members"),
          el("h2", group.name),
          el("p", group.members.join(", ") || "No members"),
          el("button", "Edit members", "", () => groupForm(data, group)),
          el("button", "Delete", "danger", async () => {
            if (
              !(await ask(
                "Delete " + group.name + "? Remove its policy grants first.",
              ))
            )
              return;
            try {
              await api("/groups", { ...group, action: "delete" });
              administration("groups");
            } catch {
              message(
                "Cannot delete. Check policy references and refresh.",
                true,
              );
            }
          }),
        );
        pane.append(card);
      }
      return;
    }
    await rulePanel(pane, data, rev);
    if (rev !== version) return;
    pane.append(el("h2", "Repository and format limits"));
    const filter = el("input");
    filter.placeholder = "Find a repository or format";
    filter.type = "search";
    const table = el("table"),
      wrapper = el("div", "", "panel");
    wrapper.append(table);
    pane.append(filter, wrapper);
    function render() {
      table.replaceChildren();
      const head = table.insertRow();
      for (const label of ["Scope", "Applies to", "Access", ""])
        head.append(el("th", label));
      function entry(key, label, scope, restricted, mode, kind) {
        if (
          !(label + " " + scope)
            .toLowerCase()
            .includes(filter.value.toLowerCase())
        )
          return;
        const row = table.insertRow();
        row.insertCell().append(scope);
        row.insertCell().append(label);
        row
          .insertCell()
          .append(
            restricted
              ? el("mark", "Restricted")
              : data.targets.has(key)
                ? badge("Named policy", "group")
                : "Inherit",
          );
        row
          .insertCell()
          .append(
            el("button", "Edit policy", "", () =>
              policy(key, mode, data, kind),
            ),
          );
      }
      for (const [kind, restricted] of data.types)
        entry(
          "@" + kind,
          formats[kind],
          "Artifact type",
          restricted,
          "type",
          kind,
        );
      for (const [name, kind, mode, restricted] of data.repositories)
        entry(
          name,
          name,
          "Repository · " + formats[kind],
          restricted,
          mode,
          kind,
        );
    }
    filter.oninput = render;
    render();
  } catch (e) {
    message(e.message, true);
  }
}
function options(select, values) {
  for (const text of values) select.add(new Option(text, text));
}
function fieldRow(
  parent,
  users,
  groups,
  subject = "",
  type = "User",
  level = "reader",
) {
  const row = el("div", "", "fieldrow");
  const who = el("select"),
    value = el("input"),
    rights = el("select"),
    choices = el("datalist");
  choices.id = "choices-" + crypto.randomUUID();
  value.setAttribute("list", choices.id);
  value.required = true;
  value.maxLength = 256;
  value.setAttribute("aria-label", "Identity");
  who.setAttribute("aria-label", "Principal");
  rights.setAttribute("aria-label", "Permission");
  options(who, ["User", "Group"]);
  rights.add(new Option("Read", "reader"));
  rights.add(new Option("Publish", "writer"));
  who.value = type;
  rights.value = level;
  function refresh() {
    value.value = "";
    choices.replaceChildren();
    value.placeholder =
      who.value === "User" ? "Username or subject" : "Group name";
    for (const item of who.value === "User" ? users : groups)
      choices.append(new Option(item, item));
  }
  who.onchange = refresh;
  refresh();
  value.value = subject;
  const remove = el("button", "×", "danger", () => row.remove());
  remove.type = "button";
  remove.setAttribute("aria-label", "Remove row");
  if (groups) row.append(who);
  row.append(value, choices);
  if (groups) row.append(rights);
  row.append(remove);
  parent.append(row);
  return { row, who, value, rights };
}
function groupForm(data, group) {
  edit(
    group ? "Edit members" : "New group",
    "<label>Group name<input id=team required maxlength=64></label><small>Members</small><div id=people></div><button type=button id=person>+ Add member</button><p>Use local usernames, ldap/username or oauth/subject. External identities must match exactly.</p>",
    async () => {
      const members = [...$("people").querySelectorAll("input")].map(
        (input) => (input.dataset.prefix || "") + input.value.trim(),
      );
      if (new Set(members).size !== members.length)
        throw Error("List each member once.");
      await api("/groups", {
        action: group ? "save" : "create",
        name: $("team").value,
        revision: group?.revision,
        members,
      });
    },
    "Save group",
  );
  $("team").value = group?.name || "";
  $("team").readOnly = !!group;
  $("person").onclick = () => fieldRow($("people"), data.users, null);
  function addSubject(subject) {
    const { row, value } = fieldRow($("people"), [], null, subject);
    row.prepend(el("small", "OpenID Connect"));
    value.dataset.prefix = data.oidcPrefix;
    value.placeholder = "Exact subject (sub)";
    value.setAttribute("aria-label", "OpenID subject");
    value.maxLength = 200;
    value.pattern = "[!-~]+";
  }
  if (data.oidcPrefix) {
    const add = el("button", "+ Add OpenID subject", "", () => addSubject(""));
    add.type = "button";
    $("person").after(add);
  }
  for (const name of group?.members || []) {
    if (data.oidcPrefix && name.startsWith(data.oidcPrefix))
      addSubject(name.slice(data.oidcPrefix.length));
    else fieldRow($("people"), data.users, null, name);
  }
}
function providerForm(id, state) {
  const ldap = id === "ldap";
  const fields = ldap
    ? '<label>Directory hostname<input id=host required placeholder="ldap.example.org"></label><label>LDAPS port<input id=port type=number min=1 max=65535 required></label><label>User DN template<input id=dn placeholder="uid={user},ou=people,dc=example,dc=org" required></label>'
    : '<label>Issuer<input type=url id=issuer required></label><label>Audience<input id=audience required></label><label>RSA public key (PEM)<input id=pem type=file accept=".pem,.pub"></label><p>Use signed access tokens via an identity gateway or API. No browser redirect is configured.</p>';
  edit(
    ldap ? "Directory sign-in" : "OAuth access tokens",
    fields +
      "<label>Maximum role<select id=cap><option value=reader>Reader</option><option value=writer>Writer</option></select></label><label><span><input type=checkbox id=active> Enable provider</span></label><p>Changing this provider signs its users out. Review group mappings before switching issuers.</p>",
    async () => {
      const body = {
        name: id,
        role: $("cap").value,
        enabled: $("active").checked,
        revision: state.revision,
      };
      for (const name of ldap ? ["host", "port", "dn"] : ["issuer", "audience"])
        body[name] = $(name).value;
      if (!ldap) {
        body.key = $("pem").files.length
          ? await $("pem").files[0].text()
          : state.key;
        if (!body.key) throw Error("Choose a public key file.");
      }
      await api("/integrations", body);
    },
    "Save integration",
  );
  for (const name of ldap ? ["host", "port", "dn"] : ["issuer", "audience"])
    $(name).value = state[name] || (name === "port" ? 636 : "");
  $("active").checked = !!state.enabled;
  $("cap").value = state.role || "reader";
}
for (const section of adminViews)
  $(section).onclick = () => administration(section);

function oidcPanel(pane, site, config) {
  const card = el("section", "", "admincard");
  const active =
    config.enabled &&
    config.issuer === site.issuer &&
    config.redirect === site.redirect;
  card.append(
    el("small", active ? "Enabled" : "Off"),
    el("h2", "OpenID Connect"),
  );
  pane.append(card);
  if (!site.issuer) {
    card.append(
      el(
        "p",
        "Set auth.oidcIssuer and auth.consoleOrigin in Helm to allow browser sign-in.",
      ),
    );
    return;
  }
  card.append(
    el("p", site.issuer),
    el("p", "Callback URL"),
    el("code", site.redirect),
    el(
      "p",
      "Use Add OpenID subject in Groups. Uplink adds this issuer prefix automatically.",
    ),
    el("code", site.prefix),
    el("button", "Configure", "", () => {
      edit(
        "OpenID Connect",
        "<label>Public client ID<input id=clientId maxlength=255 autocomplete=off></label>" +
          "<label><span><input type=checkbox id=oidcEnabled> Enable browser sign-in</span></label>" +
          "<p>Use authorization code with PKCE and fragment responses. Only enrolled readers can sign in. Saving ends all OpenID Connect sessions.</p>",
        async () => {
          await api("/integrations", {
            name: "oidc",
            client: $("clientId").value.trim(),
            enabled: $("oidcEnabled").checked,
            revision: config.revision,
          });
        },
        "Save integration",
      );
      $("clientId").value = config.client || "";
      $("oidcEnabled").checked = !!active;
      $("oidcEnabled").onchange = () => {
        $("clientId").required = $("oidcEnabled").checked;
      };
      $("oidcEnabled").onchange();
    }),
  );
}
