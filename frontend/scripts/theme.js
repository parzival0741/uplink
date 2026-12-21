// Run before stylesheets so that sign-in and the console use the same palette.
(() => {
  const key = "uplink.appearance",
    root = document.documentElement;
  const labels = { system: "System", light: "Light", dark: "Dark" };
  function apply(value) {
    const mode = Object.hasOwn(labels, value) ? value : "system";
    root.dataset.theme = mode;
    const select = document.getElementById("theme");
    if (select) select.value = mode;
  }
  function read() {
    try {
      return localStorage.getItem(key);
    } catch {
      return "system";
    }
  }
  apply(read());
  addEventListener("DOMContentLoaded", () => {
    const select = document.getElementById("theme");
    for (const [value, label] of Object.entries(labels))
      select.add(new Option(label, value));
    select.value = root.dataset.theme;
    select.onchange = () => {
      apply(select.value);
      try {
        localStorage.setItem(key, select.value);
      } catch {}
    };
  });
  addEventListener("storage", (e) => {
    if (e.key === key || e.key === null) apply(read());
  });
})();
