const adminViews = [
  "policies",
  "groups",
  "integrations",
  "backups",
  "metrics",
  "replication",
  "storage",
];
document.getElementById("modal").onclose = () => {
  if (!document.getElementById("modal").open)
    document.getElementById("editor").replaceChildren();
};
const $ = (id) => document.getElementById(id),
  selected = new Set();
let format = "generic",
  writable = false;
const formats = {
  generic: "Generic",
  maven: "Maven · Java",
  deb: "Debian · APT",
  oci: "OCI · Docker / Helm",
  pypi: "Python · pip",
  rpm: "RPM · DNF",
};
let view = "repos",
  repo = "",
  role,
  admin,
  historyKeys = [""],
  version = 0,
  filter = "";
function message(text = "", error = false) {
  $("status").textContent = text;
  $("status").className = error ? "error" : "";
}
const csrf = sessionStorage.getItem("uplink");
let leaving = false,
  idle;
function lock() {
  leaving = true;
  document.documentElement.classList.remove("verified");
  sessionStorage.removeItem("uplink");
  location.replace("/sign-in");
}
function resetIdle() {
  clearTimeout(idle);
  idle = setTimeout(lock, 900000);
}
if (!csrf) lock();
addEventListener("pageshow", (e) => {
  if (e.persisted) lock();
});
addEventListener("pagehide", () =>
  document.documentElement.classList.remove("verified"),
);
$("logout").onclick = async () => {
  try {
    await api("/logout", {});
  } finally {
    lock();
  }
};
async function api(url, body) {
  if (leaving || !csrf) throw Error("Sign in again.");
  const headers = { "X-Uplink-Session": csrf };
  if (body) headers["Content-Type"] = "application/json";
  const r = await fetch(url, {
    method: body ? "POST" : "GET",
    headers,
    body: body ? JSON.stringify(body) : undefined,
    redirect: "error",
    cache: "no-store",
    mode: "same-origin",
  });
  if (r.status === 401) {
    lock();
    throw Error("Session ended.");
  }
  if (r.ok) resetIdle();
  if (r.status === 204) return;
  if (r.status === 507)
    throw Error(
      "Insufficient capacity. Check the repository quota, volume reserve and inventory status.",
    );
  if (r.status === 409)
    throw Error(
      "Conflict. Refresh before editing. Package filenames are immutable.",
    );
  if (!r.ok)
    throw Error(
      "Request failed (" + r.status + "). Check permissions and input.",
    );
  return r.json();
}
function el(tag, text, cls, action) {
  const n = document.createElement(tag);
  n.textContent = text;
  n.className = cls || "";
  if (action) n.onclick = action;
  return n;
}
function go(v, r = repo) {
  if (v === "artifacts" && !r) {
    message("Open a repository to browse its artifacts.");
    return;
  }
  $("administration").hidden = true;
  document.querySelector(".panel").hidden = false;
  for (const key of adminViews) $(key).className = "";
  repo = r;
  view = v;
  filter = $("query").value = "";
  historyKeys = [""];
  selected.clear();
  message();
  const files = v === "artifacts",
    users = v === "users";
  for (const id of ["repos", "artifacts", "users"])
    $(id).className = id === v ? "active" : "";
  $("title").textContent = files ? repo : users ? "Users" : "Repositories";
  $("crumb").textContent = files
    ? "Repositories   /   Artifacts"
    : users
      ? "Administration"
      : "Workspace";
  $("hint").textContent =
    files && format === "oci"
      ? "Docker / Helm · " + location.host + "/" + repo + "/<image-or-chart>"
      : files
        ? formats[format] +
          "   ·   " +
          location.origin +
          (format === "pypi"
            ? "/pypi/" + repo + "/simple/"
            : format === "rpm"
              ? "/rpm/" + repo + "/"
              : "/" +
                (["deb", "maven"].includes(format) ? format : "files") +
                "/" +
                repo +
                "/")
        : users
          ? "Manage local accounts. The bootstrap administrator is managed externally."
          : "Open a repository to browse files or select hosted repositories for local mirroring. Use Replication for server-to-server transfers.";
  $("add").hidden = files ? !writable : !admin;
  $("add").textContent = files
    ? "↑ Upload artifact"
    : users
      ? "+ New user"
      : "+ Create repositories";
  $("add").onclick = () => (files ? upload() : users ? userForm() : create());
  $("bulk").hidden = !admin || v !== "repos";
  $("search").hidden = users;
  document.querySelector("footer").hidden = users;
  load();
}
function update() {
  $("count").textContent = selected.size + " selected across pages";
  const boxes = [...document.querySelectorAll("tbody input:not(:disabled)")];
  if ($("all"))
    $("all").checked = boxes.length > 0 && boxes.every((b) => b.checked);
}
async function load() {
  if (adminViews.includes(view)) return administration(view);
  const rev = ++version,
    files = view === "artifacts",
    users = view === "users",
    bulk = admin && view === "repos";
  $("rows").replaceChildren();
  $("head").replaceChildren();
  $("empty").hidden = true;
  $("prev").disabled = historyKeys.length === 1;
  $("next").disabled = true;
  $("page").textContent = "Page " + historyKeys.length;
  try {
    const list = await api(
      "/" +
        (files && format === "oci" ? "inventory" : view) +
        "?" +
        new URLSearchParams({ repo, q: filter, after: historyKeys.at(-1) }),
    );
    if (rev !== version) return;
    const h = $("head").insertRow();
    if (bulk) {
      const all = el("input");
      all.type = "checkbox";
      all.id = "all";
      all.setAttribute("aria-label", "Select page");
      all.onchange = () => {
        const checked = all.checked;
        document.querySelectorAll("tbody input:not(:disabled)").forEach((b) => {
          b.checked = checked;
          b.onchange();
        });
      };
      const th = el("th");
      th.append(all);
      h.append(th);
    }
    for (const label of files
      ? ["Path", "SHA-256", "Properties", ""]
      : users
        ? ["Account", "Role", "Actions"]
        : ["Repository", "Format", "Local mirror", "Pending copies", ""])
      h.append(el("th", label));
    for (const [name, a, b, kind, restricted, write, mode] of list.slice(
      0,
      users ? list.length : 100,
    )) {
      const row = $("rows").insertRow(),
        cell = (...items) => row.insertCell().append(...items);
      if (files) {
        const link = el("a", "Download");
        link.href = fileURL(name);
        link.download = name.split("/").pop();
        const digest = el("details");
        digest.append(el("summary", a.slice(0, 12) + "…"), el("code", a));
        cell(name);
        cell(digest);
        cell(...Object.entries(b).map(([k, v]) => el("div", k + " = " + v)));
        cell(
          format === "oci"
            ? el("code", location.host + "/" + repo + "/" + name)
            : link,
        );
      } else if (users) {
        cell(name);
        cell(el("mark", a));
        cell(
          el("button", "Edit", "", () => userForm(name, a)),
          " ",
          el("button", "Disable", "danger", () => disable(name)),
        );
      } else {
        if (bulk) {
          const box = el("input");
          box.type = "checkbox";
          box.disabled = mode !== "hosted" || kind === "oci";
          box.checked = selected.has(name);
          box.setAttribute("aria-label", name);
          box.onchange = () => {
            box.checked ? selected.add(name) : selected.delete(name);
            update();
          };
          cell(box);
        }
        const open = () => {
          format = kind;
          writable = !!write && mode === "hosted" && kind !== "oci";
          go("artifacts", name);
        };
        cell(el("button", name, "link", open));
        cell(el("div", formats[kind]), el("small", mode));
        cell(
          mode !== "hosted" || kind === "oci"
            ? "—"
            : a
              ? el("mark", "Enabled")
              : "Off",
        );
        cell(a ? String(b) : "—");
        cell(
          el("button", "Browse →", "link", open),
          ...(admin
            ? [
                ...(kind !== "oci" || mode === "remote"
                  ? [action("Storage", () => openStorage(name))]
                  : mode === "hosted"
                    ? [action("Tags", () => openTags(name))]
                    : []),
                ...(mode === "remote" && kind === "oci"
                  ? [action("Cache", () => openTags(name))]
                  : []),
                ...(mode === "remote"
                  ? [
                      action(
                        "Delete remote",
                        () => deleteRemote(name),
                        "danger",
                      ),
                    ]
                  : []),
                ...(mode === "hosted" && kind !== "oci"
                  ? [
                      action("Replicate", () => {
                        replicationRepo = name;
                        administration("replication");
                      }),
                    ]
                  : []),
                ...(mode !== "hosted"
                  ? [el("button", "Settings", "", () => settings(name, kind))]
                  : []),
              ]
            : []),
        );
      }
    }
    $("empty").hidden = !!list.length;
    $("empty").textContent = filter
      ? "No matches."
      : files
        ? "No artifacts yet."
        : users
          ? "No local accounts yet."
          : "No repositories yet.";
    $("next").disabled = list.length <= 100;
    $("next").onclick = () => {
      historyKeys.push(list[99][0]);
      load();
    };
    update();
  } catch (e) {
    message(e.message, true);
  }
}
$("prev").onclick = () => {
  historyKeys.pop();
  load();
};
$("search").onsubmit = (e) => {
  e.preventDefault();
  message();
  filter = $("query").value;
  selected.clear();
  historyKeys = [""];
  load();
};
function edit(title, fields, submit, label = "Save") {
  $("heading").textContent = title;
  $("error").textContent = "";
  const form = $("editor");
  form.innerHTML = fields;
  const save = el("button", label, "primary"),
    cancel = el("button", "Cancel", "", () => $("modal").close());
  cancel.type = "button";
  form.append(save, cancel);
  form.onsubmit = async (e) => {
    e.preventDefault();
    save.disabled = true;
    try {
      await submit();
      $("modal").close();
      message("Saved successfully.");
      load();
    } catch (e) {
      $("error").textContent = e.message;
    } finally {
      save.disabled = false;
    }
  };
  $("modal").showModal();
}
async function policy(name, mode, data, kind) {
  try {
    const state = await api("/policies?repo=" + encodeURIComponent(name));
    const update = (fields) =>
      api("/policies", { repo: name, revision: state.revision, ...fields });
    edit(
      "Access · " + (mode === "type" ? formats[kind] : name),
      `<label>Access<select id=scope><option value=global>Inherit permissions</option><option value=restricted>Restrict to listed identities</option></select></label>
       <div id=rules><p>Users and groups must also pass all other restrictions. Admins retain access.</p><div id=grants></div><button type=button id=newGrant>+ Add permission</button></div>
       <div id=keys hidden><small>Independent credentials · 24 hours</small></div>`,
      async () => {
        const grants = Object.create(null),
          groups = Object.create(null);
        for (const entry of entries) {
          if (!entry.row.isConnected) continue;
          const map = entry.who.value === "Group" ? groups : grants,
            key = entry.value.value.trim();
          if (!key || map[key]) throw Error("Specify each principal once.");
          if (map === groups && !teamNames.includes(key))
            throw Error("Choose an existing group.");
          map[key] = entry.rights.value;
        }
        await update({
          action: "policy",
          restricted: $("scope").value === "restricted",
          grants,
          groups,
        });
      },
      "Save policy",
    );
    $("scope").value = state.restricted ? "restricted" : "global";
    $("scope").onchange = () => {
      $("rules").hidden = $("scope").value === "global";
    };
    $("scope").onchange();
    const entries = [],
      teamNames = data.groups.map((x) => x.name);
    function grant(subject, type, level) {
      entries.push(
        fieldRow($("grants"), data.users, teamNames, subject, type, level),
      );
    }
    for (const [key, level] of Object.entries(state.grants))
      grant(key, "User", level);
    for (const [key, level] of Object.entries(state.groups))
      grant(key, "Group", level);
    $("newGrant").onclick = () => grant();
    if (mode === "type" || kind === "oci") return;
    $("keys").hidden = false;
    for (const [purpose, label, expires] of [
      ["download", "Package downloads", state.clientExpires],
      ["receive", "Receive replicas", state.expires],
    ]) {
      if (mode !== "hosted" && purpose === "receive") continue;
      const active = expires > Date.now() / 1000;
      $("keys").append(
        el(
          "div",
          label +
            (active
              ? " · expires " + new Date(expires * 1000).toLocaleString()
              : " · off"),
        ),
      );
      for (const action of active ? ["rotate", "revoke"] : ["rotate"]) {
        const button = el(
          "button",
          action === "revoke" ? "Revoke" : active ? "Rotate" : "Issue key",
          "",
          async () => {
            if (
              !(await ask(
                label +
                  " for " +
                  name +
                  "? This only changes the key. Unsaved policy edits will close.",
              ))
            )
              return;
            button.disabled = true;
            try {
              const result = await update({ action, purpose });
              $("modal").close();
              if (result.key) {
                const info =
                  purpose === "download"
                    ? "Use __token__ as username and this key as password in local auth mode."
                    : "Receiver URL " +
                      location.origin +
                      "/receive/" +
                      name +
                      " · HTTPS required.";
                $("heading").textContent = label;
                const close = el("button", "Done", "primary", () =>
                  $("modal").close(),
                );
                close.type = "button";
                $("editor").replaceChildren(
                  el("p", info + " Copy once into your secret store."),
                  el("code", result.key),
                  close,
                );
                $("editor").onsubmit = (e) => e.preventDefault();
                $("modal").showModal();
              } else message("Key revoked.");
            } catch (e) {
              $("error").textContent = e.message;
            }
          },
        );
        button.type = "button";
        $("keys").append(button, " ");
      }
    }
  } catch (e) {
    message(e.message, true);
  }
}

async function settings(name, kind) {
  try {
    create(await api("/sources?repo=" + encodeURIComponent(name)), name, kind);
  } catch (e) {
    message(e.message, true);
  }
}
function create(config = null, name = "", kind = "generic") {
  const editing = !!config;
  edit(
    editing ? "Settings · " + name : "Create repositories",
    `
 <label>Names, separated by commas<input id=names required placeholder="releases, snapshots"></label>
 <label>Artifact type<select id=kind><option value=generic>Generic files</option><option value=pypi>Python · pip</option><option value=rpm>RPM · DNF</option><option value=maven>Maven · Java</option><option value=deb>Debian · APT</option><option value=oci>OCI · Docker / Helm</option></select></label>
 <label>Repository mode<select id=mode><option value=hosted>Hosted · internal uploads</option><option value=remote>Remote · cache on demand</option><option value=virtual>Virtual · combine repositories</option></select></label>
 <div id=remote hidden><label>Upstream HTTPS URL<input type=url id=origin></label>
 <p id=example></p>
 <section id="registryAuth" hidden>
 <label>Upstream authentication<select id="credentialAction"><option value="keep">Anonymous</option><option value="replace">Username and password or token</option><option value="remove">Remove saved credentials</option></select></label>
 <div id="credentialFields" hidden>
 <label>Registry username<input id="registryUser" maxlength="256" autocomplete="off"></label>
 <label>Password or access token<input id="registrySecret" type="password" maxlength="4096" autocomplete="new-password"></label>
 <p>Use a pull-only account. Saving credentials restricts local access to administrators and explicit grants. Review Policies before sharing.</p>
 </div><p id="credentialNote"></p>
 </section><label><span><input type=checkbox id=offline> Cache only · skip upstream requests</span></label></div>
 <div id=virtual hidden><label>Find matching repositories<input id=matchRepo placeholder="Filter by name" autocomplete=off></label><div id=candidates></div><label>Member repository names<input id=members placeholder="internal, upstream"></label><p>Use comma-separated hosted or remote names of the same format. Internal projects take priority.</p></div>
 <small id=note>Lowercase letters, numbers, dots, underscores and hyphens</small>`,
    async () => {
      const mode = $("mode").value;
      const parse = (id) =>
        $(id)
          .value.split(",")
          .map((v) => v.trim());
      const credentialAction = $("registryAuth").hidden
        ? "keep"
        : $("credentialAction").value;
      if (credentialAction !== "keep" && parse("names").length !== 1)
        throw Error(
          "Configure private credentials for one repository at a time.",
        );
      if (
        credentialAction === "remove" &&
        !(await ask(
          "Remove upstream credentials? Cached data and local access restrictions will remain.",
        ))
      )
        throw Error("Credentials unchanged.");
      await api("/repos", {
        credentialAction,
        generation: config?.generation,
        ...(credentialAction === "replace"
          ? {
              registryUser: $("registryUser").value,
              registrySecret: $("registrySecret").value,
            }
          : {}),
        action: editing ? "settings" : "create",
        kind: $("kind").value,
        mode,
        names: parse("names"),
        origin: $("origin").value,
        members: parse("members"),
        offline: $("offline").checked,
        revision: config?.revision,
      });
      go("repos");
    },
    editing ? "Save settings" : "Create",
  );
  $("kind").value = kind;
  $("names").value = name;
  $("mode").value = config?.mode || "hosted";
  $("origin").value = config?.origin || "";
  $("members").value = config?.members.join(", ") || "";
  $("offline").checked = !!config?.offline;
  for (const id of ["kind", "names", "mode", "origin"])
    $(id).disabled = editing;
  const auth = $("credentialAction"),
    saved = !!config?.credentialSet;
  const available =
    (config?.keyAvailable ?? "__REGISTRY_KEY__" === "on") &&
    window.isSecureContext;
  auth.options[0].textContent = saved ? "Keep saved credentials" : "Anonymous";
  auth.options[1].disabled = !available;
  if (saved) auth.options[1].textContent = "Replace saved credentials";
  else auth.options[2].remove();
  $("credentialNote").textContent = !available
    ? window.isSecureContext
      ? "Private access needs registryCredentialSecret in Helm."
      : "Switch to HTTPS to enter credentials."
    : saved
      ? "Credentials saved. Use Cache → Test upstream to verify access."
      : "Docker Hub accepts a username and a read-only access token.";
  let searchRevision = 0;
  async function candidates() {
    const revision = ++searchRevision;
    const box = $("candidates");
    box.replaceChildren();
    const kind = $("kind").value;
    if ($("mode").value !== "virtual") return;
    const selected = () =>
      new Set(
        $("members")
          .value.split(",")
          .map((x) => x.trim())
          .filter(Boolean),
      );
    let after = "",
      count = 0;
    try {
      do {
        const rows = await api(
          "/repos?" + new URLSearchParams({ q: $("matchRepo").value, after }),
        );
        if (revision !== searchRevision || box !== $("candidates")) return;
        for (const [member, , , type, , , mode] of rows.slice(0, 100)) {
          if (kind !== type || mode === "virtual" || selected().has(member))
            continue;
          const add = el("button", "+ " + member + " · " + mode, "", () => {
            $("members").value = [...selected(), member].join(", ");
            add.remove();
          });
          add.type = "button";
          box.append(add, " ");
          if (++count === 6) return;
        }
        after = rows.length > 100 ? rows[99][0] : "";
      } while (after);
      if (!count) box.textContent = "No additional matching repositories.";
    } catch (e) {
      box.textContent = e.message;
    }
  }
  $("matchRepo").oninput = candidates;
  function sync() {
    const generic = ["generic", "maven", "deb"].includes($("kind").value);
    const docker = $("kind").value === "oci";

    if (generic) $("mode").value = "hosted";
    $("mode").disabled = generic || editing;
    const mode = $("mode").value;
    for (const id of ["remote", "virtual"]) $(id).hidden = id !== mode;
    $("registryAuth").hidden = !(docker && mode === "remote");
    if ($("registryAuth").hidden) auth.value = "keep";
    const replace = auth.value === "replace";
    $("credentialFields").hidden = !replace;
    $("registryUser").required = $("registrySecret").required = replace;
    if (!replace) {
      $("registryUser").value = "";
      $("registrySecret").value = "";
    }
    candidates();
    $("origin").required = mode === "remote";
    $("members").required = mode === "virtual";
    $("example").textContent = docker
      ? "HTTPS registry root or namespace, e.g. https://registry-1.docker.io/library/. Cached tags refresh after five minutes."
      : $("kind").value === "pypi"
        ? "Use the Simple index root, e.g. https://pypi.org/simple/"
        : "Use a repository root containing repodata/repomd.xml.";
    $("note").textContent = editing
      ? "To change upstream identity, create a new remote."
      : "Names must begin with a lowercase letter or number.";
  }
  auth.onchange = $("kind").onchange = $("mode").onchange = sync;
  sync();
}
async function change(action) {
  const names = [...selected];
  if (!names.length) return message("Select repositories first.", true);
  if (
    !(await ask(
      (action === "enable" ? "Enable" : "Disable") +
        " local mirroring for " +
        names.length +
        " repositories?\n" +
        names.join(", "),
    ))
  )
    return;
  try {
    await api("/repos", { action, names });
    selected.clear();
    message("Local mirror updated.");
    load();
  } catch (e) {
    message(e.message, true);
  }
}
function fileURL(path) {
  return (
    "/files/" +
    encodeURIComponent(repo) +
    "/" +
    path.split("/").map(encodeURIComponent).join("/")
  );
}
function upload() {
  edit(
    "Upload artifact",
    "<label>File<input type=file required id=file></label><label>Repository path<input id=path required></label><small>Properties</small><div id=meta></div><button type=button id=property>+ Add property</button><progress hidden id=progress></progress>",
    async () => {
      const path = $("path").value,
        meta = Object.create(null);
      if (path.split("/").some((s) => !s || s === "." || s === ".."))
        throw Error("Enter a valid path.");
      for (const row of $("meta").children) {
        const [key, value] = row.querySelectorAll("input");
        const label = key.value.trim();
        if (!label || label in meta)
          throw Error("Enter a unique key for each property.");
        meta[label] = value.value;
      }
      const url = fileURL(path);
      const existing = await api(
        "/artifacts?" + new URLSearchParams({ repo, q: path }),
      );
      if (format !== "generic" && existing.some((row) => row[0] === path))
        throw Error(
          "Use a new package filename. Published packages are immutable.",
        );
      if (
        existing.some((r) => r[0] === path) &&
        !(await ask("Replace " + path + " and its properties?"))
      )
        throw Error("Upload cancelled.");
      const result = await fetch(url, {
        method: "PUT",
        mode: "same-origin",
        redirect: "error",
        headers: {
          "X-Uplink-Session": csrf,
          "X-Metadata": JSON.stringify(meta).replace(
            /[^\x20-\x7e]/g,
            (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"),
          ),
        },
        body: $("file").files[0],
      });
      if (result.status === 401) return lock();
      if (!result.ok) throw Error("Upload failed (" + result.status + ")");
      resetIdle();
      historyKeys = [""];
      filter = $("query").value = "";
    },
    "Upload",
  );
  $("property").onclick = () => {
    const row = el("div", "", "fieldrow"),
      key = el("input"),
      value = el("input"),
      remove = el("button", "×", "danger", () => row.remove());
    key.placeholder = "Key";
    value.placeholder = "Value";
    key.required = true;
    remove.type = "button";
    row.append(key, value, remove);
    $("meta").append(row);
  };
  $("file").onchange = () => {
    $("path").value = $("file").files[0]?.name || "";
  };
}
function userForm(name = "", r = "reader") {
  edit(
    name ? "Change role and reset password" : "New user",
    '<label>Username<input required id=username pattern="[a-z0-9][a-z0-9._-]{0,63}"></label><label>Role<select id=role><option>reader</option><option>writer</option><option>admin</option></select></label><label>New password (12+ characters)<input id=password type=password required minlength=12 autocomplete=new-password></label>',
    async () => {
      if (
        !name &&
        (await api("/users")).some((row) => row[0] === $("username").value)
      )
        throw Error("Account already exists.");
      await api("/users", {
        action: "save",
        name: $("username").value,
        role: $("role").value,
        password: $("password").value,
      });
    },
  );
  $("username").value = name;
  $("username").readOnly = !!name;
  $("role").value = r;
}
async function disable(name) {
  if (await ask("Remove credentials for " + name + "?"))
    try {
      await api("/users", { action: "disable", name });
      load();
    } catch (e) {
      message(e.message, true);
    }
}
api("/me")
  .then(([name, r]) => {
    document.documentElement.classList.add("verified");
    role = r;
    admin = r === "admin";
    $("identity").textContent = name + " · " + r;
    $("adminnav").hidden = !admin;
    go("repos");
  })
  .catch(lock);

for (const id of ["repos", "artifacts", "users"]) $(id).onclick = () => go(id);
$("refresh").onclick = () => load();
$("enable").onclick = () => change("enable");
$("remove").onclick = () => change("remove");
