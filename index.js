document.getElementById("modal").onclose = () => {
  if (!document.getElementById("modal").open)
    document.getElementById("editor").replaceChildren();
};
const $ = (id) => document.getElementById(id),
  selected = new Set();
let format = "generic",
  writable = false;
const formats = { generic: "Generic", pypi: "Python · pip", rpm: "RPM · DNF" };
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
  $("hint").textContent = files
    ? formats[format] +
      "   ·   " +
      location.origin +
      (format === "pypi"
        ? "/pypi/" + repo + "/simple/"
        : format === "rpm"
          ? "/rpm/" + repo + "/"
          : "/files/" + repo + "/")
    : users
      ? "Manage local accounts. The bootstrap administrator is managed externally."
      : "Open a repository to browse files or select repositories to manage replication.";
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
  const boxes = [...document.querySelectorAll("tbody input")];
  if ($("all"))
    $("all").checked = boxes.length > 0 && boxes.every((b) => b.checked);
}
async function load() {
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
        view +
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
        document.querySelectorAll("tbody input").forEach((b) => {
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
        : ["Repository", "Format", "Replication", "Pending copies", ""])
      h.append(el("th", label));
    for (const [name, a, b, kind, restricted, write] of list.slice(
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
        cell(link);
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
          writable = !!write;
          go("artifacts", name);
        };
        cell(el("button", name, "link", open));
        cell(formats[kind]);
        cell(a ? el("mark", "Enabled") : "Off");
        cell(a ? String(b) : "—");
        cell(
          el("button", "Browse →", "link", open),
          ...(admin
            ? [
                "　",
                el("button", restricted ? "Restricted" : "Policy", "", () =>
                  policy(name),
                ),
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
async function policy(name) {
  try {
    const state = await api("/policies?repo=" + encodeURIComponent(name));
    const update = (fields) =>
      api("/policies", { repo: name, revision: state.revision, ...fields });
    edit(
      "Access · " + name,
      `
   <label>Repository access<select id=scope><option value=global>Use global roles</option><option value=restricted>Restrict to listed identities</option></select></label>
   <div id=rules><p>One username or subject per line. Global roles cap access. Admins retain access.</p>
   <label>Read only<textarea id=readers rows=2></textarea></label>
   <label>Read and publish<textarea id=writers rows=2></textarea></label></div>
   <div id=keys><small>Independent credentials · 24 hours</small></div>`,
      async () => {
        const grants = Object.create(null);
        for (const [field, level] of [
          ["readers", "reader"],
          ["writers", "writer"],
        ]) {
          for (const subject of $(field)
            .value.split("\n")
            .map((x) => x.trim())
            .filter(Boolean)) {
            if (grants[subject]) throw Error("List each identity only once.");
            grants[subject] = level;
          }
        }
        await update({
          action: "policy",
          restricted: $("scope").value === "restricted",
          grants,
        });
      },
      "Save policy",
    );
    $("scope").value = state.restricted ? "restricted" : "global";
    $("scope").onchange = () => {
      $("rules").hidden = $("scope").value === "global";
    };
    $("scope").onchange();
    for (const [subject, level] of Object.entries(state.grants))
      $(level + "s").value += subject + "\n";
    for (const [purpose, label, expires] of [
      ["download", "Package downloads", state.clientExpires],
      ["receive", "Receive replicas", state.expires],
    ]) {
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
              !confirm(
                label +
                  " for " +
                  name +
                  "? This only changes the key. Unsaved policy edits will close.",
              )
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

function create() {
  edit(
    "Create repositories",
    '<label>Names, separated by commas<input id=names required placeholder="releases, snapshots"></label><label>Artifact type<select id=kind><option value=generic>Generic files</option><option value=pypi>Python · pip</option><option value=rpm>RPM · DNF</option></select></label><small>Lowercase letters, numbers, dots, underscores and hyphens</small>',
    async () => {
      await api("/repos", {
        action: "create",
        kind: $("kind").value,
        names: $("names")
          .value.split(",")
          .map((x) => x.trim()),
      });
      go("repos");
    },
    "Create",
  );
}
async function change(action) {
  const names = [...selected];
  if (!names.length) return message("Select repositories first.", true);
  if (
    !confirm(
      action +
        " replication for " +
        names.length +
        " repositories?\n" +
        names.join(", "),
    )
  )
    return;
  try {
    await api("/repos", { action, names });
    selected.clear();
    message("Replication updated.");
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
    "<label>File<input type=file required id=file></label><label>Repository path<input id=path required></label><label>Properties (JSON string values)<textarea id=meta rows=4>{}</textarea></label><progress hidden id=progress></progress>",
    async () => {
      const path = $("path").value,
        meta = JSON.parse($("meta").value);
      if (path.split("/").some((s) => !s || s === "." || s === ".."))
        throw Error("Enter a valid path.");
      if (
        !meta ||
        Array.isArray(meta) ||
        typeof meta !== "object" ||
        Object.values(meta).some((v) => typeof v !== "string")
      )
        throw Error("Use a JSON object with string values.");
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
        !confirm("Replace " + path + " and its properties?")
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
  if (confirm("Remove credentials for " + name + "?"))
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
    $("profile").textContent = name + " · " + r;
    $("users").hidden = !admin;
    go("repos");
  })
  .catch(lock);

for (const id of ["repos", "artifacts", "users"]) $(id).onclick = () => go(id);
$("refresh").onclick = () => load();
$("enable").onclick = () => change("enable");
$("remove").onclick = () => change("remove");
