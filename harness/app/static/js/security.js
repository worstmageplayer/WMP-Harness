import { state } from "./state.js";
import { $, escapeHtml } from "./dom.js";
import { showToast } from "./toast.js";
import { renderToolToggles, scheduleParamsSave, updatePresetState, updateToolsSummary } from "./params.js";
import { scheduleContextUsageRefresh } from "./context.js";

function getSecuritySnapshot() {
  const sb = state.sandboxStatus;
  const sum = state.sandboxSummary;

  let bwrapAvailable = null;
  if (sb && sb.bwrap) {
    bwrapAvailable = Boolean(sb.bwrap.available) && sb.bwrap.userns_ok !== false;
  } else if (sum && typeof sum.bwrap_available === "boolean") {
    bwrapAvailable = sum.bwrap_available;
  } else if (!state.sandboxAvailable) {
    bwrapAvailable = null;
  }

  let allowedCount = 0;
  if (sb && Array.isArray(sb.allowed_dirs)) {
    allowedCount = sb.allowed_dirs.length;
  } else if (sum && typeof sum.allowed_dir_count === "number") {
    allowedCount = sum.allowed_dir_count;
  }

  const webActive = state.enabledTools.has("web_search") || state.enabledTools.has("fetch_url");
  return { bwrapAvailable, allowedCount, webActive };
}

export function updateSecurityIndicators() {
  const pill = $("#sandbox-trust-pill");
  const banner = $("#security-exfil-banner");
  const { bwrapAvailable, allowedCount, webActive } = getSecuritySnapshot();

  if (pill) {
    const folders = `${allowedCount} folder${allowedCount === 1 ? "" : "s"} readable`;
    let label = "No folders readable";
    if (bwrapAvailable === false) label = "Sandbox unavailable";
    else if (bwrapAvailable === null && !state.sandboxAvailable) label = "Sandbox offline";
    else if (allowedCount > 0 && webActive) label = `${folders}, web on`;
    else if (allowedCount > 0) label = folders;
    pill.className = "btn-link meta-item";
    pill.innerHTML = `<span class="trust-pill-text">${escapeHtml(label)}</span>`;
  }

  if (banner) {
    const showExfil = allowedCount > 0 && webActive;
    banner.classList.toggle("hidden", !showExfil);
    if (showExfil) {
      const activeWeb = [];
      if (state.enabledTools.has("web_search")) activeWeb.push("web_search");
      if (state.enabledTools.has("fetch_url")) activeWeb.push("fetch_url");
      $("#security-exfil-text").textContent = `Web tools are on and ${allowedCount} folder${allowedCount === 1 ? " is" : "s are"} readable.`;
      $("#security-exfil-text").title = `Active: ${activeWeb.join(", ")}`;
    }
  }
}

export function initSecurity() {
  $("#btn-exfil-disable-web").onclick = () => {
    state.enabledTools.delete("web_search");
    state.enabledTools.delete("fetch_url");
    renderToolToggles();
    updateToolsSummary();
    updateSecurityIndicators();
    updatePresetState();
    scheduleParamsSave();
    scheduleContextUsageRefresh(80);
    showToast("Disabled web_search and fetch_url for offline security.", "ok", 3500);
  };
}
