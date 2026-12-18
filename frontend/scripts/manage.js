// Dynamic values always use textContent. Only static templates enter edit().
function ask(text) {
  return new Promise((resolve) => {
    const box = el("dialog"),
      yes = el("button", "Continue", "primary", () => box.close("yes")),
      no = el("button", "Cancel", "", () => box.close());
    yes.id = "approveChange";
    no.autofocus = true;
    box.append(
      el("small", "Review change"),
      el("h2", "Confirm this action"),
      el("p", text),
      no,
      " ",
      yes,
    );
    box.onclose = () => {
      box.remove();
      resolve(box.returnValue === "yes");
    };
    document.body.append(box);
    box.showModal();
  });
}
function grid(head, rows) {
  const wrap = el("div", "", "gridwrap"),
    table = el("table"),
    top = table.createTHead().insertRow();
  head.forEach((h) => top.append(el("th", h)));
  const body = table.createTBody();
  for (const items of rows) {
    const tr = body.insertRow();
    for (const value of items) tr.insertCell().append(value);
  }
  wrap.append(table);
  return wrap;
}
function badge(text, tone = "") {
  return el("span", text, "badge " + tone);
}
function action(text, fn, cls = "") {
  const b = el("button", text, cls, fn);
  b.type = "button";
  return b;
}
const size = (v) =>
  v > 1073741824
    ? (v / 1073741824).toFixed(2) + " GiB"
    : v > 1048576
      ? (v / 1048576).toFixed(1) + " MiB"
      : Math.round(v / 1024) + " KiB";
const stamp = (t) =>
  new Date(t * 1000).toISOString().slice(0, 16).replace("T", " ");
