const $ = (id) => document.getElementById(id),
  local = "__MODE__" === "local";
sessionStorage.removeItem("uplink");
if (!local) {
  $("local").remove();
  $("submit").textContent = "Continue with your organization";
}
window.addEventListener("pageshow", (e) => {
  if (e.persisted) location.replace("/sign-in");
});
$("login").onsubmit = async (e) => {
  e.preventDefault();
  const data = local
    ? {
        provider: $("method").value,
        username: $("user").value,
        password: $("pass").value,
      }
    : {};
  if (!$("change").hidden) {
    data.replacement = $("fresh").value;
    if (data.replacement !== $("confirm").value)
      return ($("notice").textContent = "Passwords do not match.");
  }
  if ($("submit").disabled) return;
  $("submit").disabled = true;
  $("notice").textContent = "";
  try {
    // A lost response can mask a completed password change. Never replay it.
    const r = await fetch("/session", {
      method: "POST",
      signal: AbortSignal.timeout(20000),
      redirect: "error",
      mode: "same-origin",
      cache: "no-store",
      headers: { "Content-Type": "application/json", "X-Uplink-Login": "1" },
      body: JSON.stringify(data),
    });
    if (!r.ok) {
      if (r.status === 400)
        $("notice").textContent =
          "Choose a different password with at least 12 characters.";
      else if (r.status === 401 || r.status === 403)
        $("notice").textContent = "Sign-in failed. Check your credentials.";
      else if (r.status === 429)
        $("notice").textContent = "Too many attempts. Wait before trying again.";
      else throw Error();
      return;
    }
    const result = await r.json();
    if (result.reset) {
      $("title").textContent = "Change your password";
      $("hint").textContent =
        "Before you continue, choose a new password with at least 12 characters.";
      $("local").hidden = true;
      $("change").hidden = false;
      $("fresh").required = $("confirm").required = true;
      $("submit").textContent = "Update password";
      $("fresh").focus();
    } else if (result.changed) {
      $("login").reset();
      $("local").hidden = false;
      $("change").hidden = true;
      $("fresh").required = $("confirm").required = false;
      $("hint").textContent =
        "Password updated. Sign in with your new password.";
      $("title").textContent = $("submit").textContent = "Sign in";
      $("user").focus();
    } else if (result.csrf) {
      sessionStorage.setItem("uplink", result.csrf);
      location.replace("/console");
    } else throw Error();
  } catch {
    $("notice").textContent = data.replacement
      ? "Update unconfirmed. Reload and try signing in with your new password."
      : "Sign-in service unavailable. Please try again shortly.";
  } finally {
    $("submit").disabled = false;
  }
};
if (local)
  $("method").onchange = () => {
    const external = $("method").value === "oauth";
    for (const field of ["user", "pass"]) {
      $(field).disabled = external;
      $(field).parentElement.hidden = external;
      $(field).value = "";
    }
  };
