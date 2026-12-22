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
  if ($("oidc").disabled) return;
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
        $("notice").textContent =
          "Too many attempts. Wait before trying again.";
      else throw Error();
      return;
    }
    const result = await r.json();
    if (result.reset) {
      $("oidc").hidden = true;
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

// Authorization codes arrive in the fragment so proxies never log them.
// Keep the verifier in this tab and consume it even on a failed callback.
async function openId(callback) {
  const button = $("oidc");
  if (button.disabled || $("submit").disabled) return;
  button.disabled = $("submit").disabled = true;
  $("notice").textContent = "";
  try {
    const request = { provider: "oidc", action: callback ? "finish" : "begin" };
    if (callback) {
      const saved = sessionStorage.getItem("oidcFlow");
      sessionStorage.removeItem("oidcFlow");
      const flow = JSON.parse(saved);
      if (
        !flow ||
        callback.has("error") ||
        callback.getAll("state").length !== 1 ||
        callback.get("state") !== flow.state ||
        callback.getAll("code").length !== 1 ||
        callback.getAll("iss").length > 1 ||
        (callback.has("iss") && callback.get("iss") !== flow.issuer)
      ) {
        $("notice").textContent =
          "Invalid sign-in response. Start again in this tab.";
        return;
      }
      Object.assign(request, {
        state: flow.state,
        verifier: flow.verifier,
        code: callback.get("code"),
      });
    }
    const response = await fetch("/session", {
      method: "POST",
      signal: AbortSignal.timeout(20000),
      redirect: "error",
      mode: "same-origin",
      cache: "no-store",
      headers: { "Content-Type": "application/json", "X-Uplink-Login": "1" },
      body: JSON.stringify(request),
    });
    if (!response.ok) {
      $("notice").textContent =
        response.status === 429
          ? "Too many attempts. Wait before trying again."
          : response.status === 401
            ? "Sign-in denied or expired. Check your group enrollment and start again."
            : "OpenID Connect unavailable. Try again later.";
      return;
    }
    const result = await response.json();
    if (callback && result.csrf) {
      sessionStorage.setItem("uplink", result.csrf);
      location.replace("/console");
    } else if (!callback && result.url) {
      const url = new URL(result.url);
      if (
        url.protocol !== "https:" ||
        url.origin !== new URL(result.issuer).origin ||
        url.searchParams.get("redirect_uri") !== location.origin + "/sign-in"
      )
        throw Error();
      sessionStorage.setItem(
        "oidcFlow",
        JSON.stringify({
          state: result.state,
          verifier: result.verifier,
          issuer: result.issuer,
        }),
      );
      location.replace(url.href);
    } else throw Error();
  } catch {
    $("notice").textContent = "OpenID Connect unavailable. Start again.";
  } finally {
    button.disabled = $("submit").disabled = false;
  }
}
$("oidc").onclick = () => openId(null);
if (location.hash) {
  const callback = new URLSearchParams(location.hash.slice(1));
  history.replaceState(null, "", "/sign-in");
  if (!$("oidc").hidden) openId(callback);
}
