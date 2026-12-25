import { state } from "./state.js";
import { $, CONFIRM_MS, escapeHtml, onEscape } from "./dom.js";
import { showToast } from "./toast.js";
import { extractErrorDetail, postJson } from "./api.js";
import { formatEta, formatGb, formatSpeed } from "./format.js";
import { fetchStatus } from "./status.js";
import { confirmCutReplies } from "./confirm.js";
import { runDockerAction, updateDockerPowerButtons } from "./server.js";
import { renderCompare } from "./compare.js";

const lib = {
  selected: null,
  status: "",
  busy: false,
  pending: null,
  pollTimer: null,
  confirm: null,
  confirmTimer: null,
  switchingKey: null,
};

export function libKey(row) {
  return `${String(row.repo || "").toLowerCase()}|${row.quant}`;
}

function selectedLibRow() {
  return state.library.find((r) => libKey(r) === lib.selected) || null;
}

const MODEL_ACTION_ICONS = {
  Start: '<svg class="icon" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M8 5.5v13a1 1 0 0 0 1.5.86l10.5-6.5a1 1 0 0 0 0-1.72L9.5 4.64A1 1 0 0 0 8 5.5z"/></svg>',
  Stop: '<svg class="icon" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>',
  Pause: '<svg class="icon" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/></svg>',
  Resume: '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 4v11"/><path d="m7 11 5 5 5-5"/><path d="M5 20h14"/></svg>',
};

function libRowAction(r) {
  if (r.active && state.dockerRunning && !lib.switchingKey) return "Stop";
  if (r.state === "downloading" || r.state === "queued") return "Pause";
  if (r.state === "partial" && !(r.active && r.percent == null)) return "Resume";
  return "Start";
}

function libRowRunHtml(r) {
  let live = null;
  if (lib.switchingKey) live = libKey(r) === lib.switchingKey ? "loading" : null;
  else if (r.active && state.dockerRunning) live = state.llamaState;
  if (live !== "ready" && live !== "loading") return "";
  return `<span class="mrun"><span class="status-dot ${live}" aria-hidden="true"></span>${live === "ready" ? "Running" : "Loading"}</span>`;
}

function libRowDownloadHtml(r) {
  if (!["downloading", "queued", "partial"].includes(r.state)) return "";
  const pct = r.percent == null ? null : Math.min(100, Math.max(0, Number(r.percent)));
  const word = { downloading: formatSpeed(r.speed_bps), queued: "Queued" }[r.state] || (r.error ? "Failed" : pct == null ? "Partial" : "Paused");
  const eta = r.state === "downloading" && r.eta_seconds != null ? formatEta(r.eta_seconds) : "";
  const meter = pct == null ? "" : `<span class="meter"><span class="meter-fill bar-download" style="width:${pct}%"></span></span>`;
  return `${meter}<span class="mdl"><span>${pct == null ? "" : `${Math.floor(pct)}%`}</span><span>${word}</span><span>${eta}</span></span>`;
}

function libRowHtml(r) {
  const sub = [r.quant];
  if (Number(r.size_bytes) > 0) sub.push(formatGb(r.size_bytes));
  if (r.state === "missing" && !(r.active && state.dockerRunning && state.llamaState === "ready")) sub.push("Not downloaded");
  return `<svg class="icon chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg><span class="mname">${escapeHtml(r.alias)}</span><span class="msub">${escapeHtml(sub.join(" · "))}${libRowRunHtml(r)}</span>${libRowDownloadHtml(r)}`;
}

function renderModelRows() {
  const list = $("#model-list");
  const fold = $("#model-fold");
  const rows = state.library;
  const busy = state.dockerActionBusy || state.comparing;
  const items = new Map([...list.querySelectorAll(".mitem")].map((el) => [el.dataset.key, el]));
  const keys = new Set(rows.map(libKey));

  if (!keys.has(lib.selected)) {
    lib.selected = null;
    lib.status = "";
    fold.classList.add("hidden");
    list.after(fold);
  }
  for (const [key, el] of items) if (!keys.has(key)) el.remove();
  const empty = list.querySelector(".mlist-empty");
  if (rows.length && empty) empty.remove();
  if (!rows.length && !empty) list.innerHTML = `<p class="mlist-empty">No models</p>`;

  rows.forEach((r, i) => {
    const key = libKey(r);
    let el = items.get(key);
    if (!el) {
      el = document.createElement("div");
      el.className = "mitem";
      el.dataset.key = key;
      el.innerHTML = `<div class="mline"><button type="button" class="mpick" aria-expanded="false"></button><button type="button" class="btn btn-sq mgo"></button></div>`;
    }
    if (list.children[i] !== el) list.insertBefore(el, list.children[i] || null);

    const open = key === lib.selected;
    const pick = el.querySelector(".mpick");
    const html = libRowHtml(r);
    if (el.rowHtml !== html) {
      el.rowHtml = html;
      pick.innerHTML = html;
    }
    pick.title = r.error || r.repo;
    pick.setAttribute("aria-expanded", String(open));
    el.classList.toggle("open", open);
    if (open && fold.parentElement !== el) el.append(fold);

    const go = el.querySelector(".mgo");
    const action = libRowAction(r);
    if (go.dataset.action !== action) {
      go.dataset.action = action;
      go.title = action;
      go.innerHTML = MODEL_ACTION_ICONS[action];
    }
    go.setAttribute("aria-label", `${action} ${r.alias} ${r.quant}`);
    go.disabled = busy || (!state.dockerAvailable && (action === "Start" || action === "Stop"));
  });
  fold.classList.toggle("hidden", !lib.selected);
}

export function renderModelLibrary(models) {
  if (!models || !Array.isArray(models.library)) return;
  state.modelsCatalog = models;
  state.library = models.library;
  if (models.model_alias) state.activeAlias = models.model_alias;

  const rows = state.library;
  updateModelControls();
  renderCompare();

  clearTimeout(lib.pollTimer);
  lib.pollTimer = rows.some((r) => r.state === "downloading" || (r.vision && r.vision.state === "downloading")) ? setTimeout(refreshModelLibrary, 1500) : null;
}

async function refreshModelLibrary() {
  try {
    const res = await fetch("/api/models");
    if (res.ok) renderModelLibrary(await res.json());
  } catch {
    clearTimeout(lib.pollTimer);
    lib.pollTimer = setTimeout(refreshModelLibrary, 5000);
  }
}

export function updateModelControls() {
  renderModelRows();
  const r = selectedLibRow();
  const busy = state.dockerActionBusy || lib.busy;
  const flags = $("#model-flags");
  if (flags && document.activeElement !== flags) flags.value = r ? r.extra_args : "";
  if (flags) flags.disabled = !r || busy;

  const vision = (r && r.vision) || {};
  const builtIn = Boolean(r && r.active && state.vision && vision.auto && !vision.enabled);
  const visionSwitch = $("#chk-model-vision");
  visionSwitch.checked = Boolean(vision.enabled || builtIn);
  visionSwitch.disabled = !r || busy || builtIn;
  const visionPct = `${Math.floor(Number(vision.percent || 0))}%`;
  $("#model-vision-state").textContent =
    { queued: "Queued", downloading: `${visionPct} · ${formatSpeed(vision.speed_bps)}`, partial: vision.error ? "Failed" : `Paused ${visionPct}` }[vision.state] || "";

  const delBtn = $("#btn-model-delete");
  delBtn.disabled = !r || r.active || r.state === "missing" || busy;
  delBtn.title = r && r.active ? "Start another model to delete this one" : "";
  renderModelDeleteConfirm();

  const status = $("#model-fold-status");
  const text = lib.status || (r && r.error) || vision.error || (r && r.active && !state.dockerRunning ? "Current model" : "");
  status.textContent = text;
  status.title = text;
}

function renderModelDeleteConfirm() {
  const group = $("#model-delete-group");
  const existing = group.querySelector(".btn-confirm");
  const armed = lib.confirm && lib.confirm.key === lib.selected;
  group.classList.toggle("confirming", Boolean(armed));
  if (!armed) {
    if (existing) existing.remove();
    return;
  }
  if (existing) return;
  const elapsed = Math.max(0, Date.now() - (lib.confirm.expiresAt - CONFIRM_MS));
  group.insertAdjacentHTML(
    "beforeend",
    `<button type="button" class="btn-confirm" data-motion="countdown" style="--countdown-ms:${CONFIRM_MS}ms;--countdown-elapsed:-${elapsed}ms"><span>Confirm delete</span></button>`
  );
  const confirmBtn = group.querySelector(".btn-confirm");
  confirmBtn.onclick = deleteSelectedModel;
  confirmBtn.focus();
}

function cancelModelDeleteConfirm() {
  clearTimeout(lib.confirmTimer);
  lib.confirmTimer = null;
  if (!lib.confirm) return;
  lib.confirm = null;
  renderModelDeleteConfirm();
}

function armModelDelete() {
  const r = selectedLibRow();
  if (!r) return;
  clearTimeout(lib.confirmTimer);
  lib.confirm = { key: libKey(r), expiresAt: Date.now() + CONFIRM_MS };
  lib.confirmTimer = setTimeout(cancelModelDeleteConfirm, CONFIRM_MS);
  renderModelDeleteConfirm();
}

function libraryAction(url, body, doneText = "") {
  lib.pending = runLibraryAction(url, body, doneText);
  return lib.pending;
}

async function runLibraryAction(url, body, doneText) {
  let failed = true;
  lib.busy = true;
  lib.status = "";
  updateModelControls();
  try {
    const res = await postJson(url, body);
    const data = await res.json();
    if (!res.ok) {
      lib.status = extractErrorDetail(data, `HTTP ${res.status}`);
      return null;
    }
    if (data.models) renderModelLibrary(data.models);
    lib.status = doneText;
    failed = false;
    return data;
  } catch (err) {
    lib.status = err.message;
    return null;
  } finally {
    lib.busy = false;
    if (lib.status && libKey(body) !== lib.selected && body.quant) {
      showToast(lib.status, failed ? "err" : "ok", 5000);
      lib.status = "";
    }
    updateModelControls();
  }
}

async function deleteSelectedModel() {
  const r = selectedLibRow();
  cancelModelDeleteConfirm();
  if (!r) return;
  const freed = r.state === "ready" ? r.size_bytes : r.done_bytes;
  await libraryAction("/api/models/delete", { repo: r.repo, quant: r.quant }, `Deleted ${r.quant} · ${formatGb(freed)} freed`);
}

async function runModelAction(r) {
  await lib.pending;
  const action = libRowAction(r);
  if (action === "Pause") {
    await libraryAction("/api/models/pause", { repo: r.repo, quant: r.quant });
  } else if (action === "Resume") {
    await libraryAction("/api/models/download", { repo: r.repo, quant: r.quant });
  } else if (action === "Stop") {
    if (await confirmCutReplies("Stop the model?", "Stop")) await runDockerAction("/api/docker/stop", "Stopping llama-server");
  } else if (r.active) {
    await runDockerAction("/api/docker/start", "Starting llama-server");
  } else {
    await switchModel(r);
  }
}

async function saveModelFlags() {
  const r = selectedLibRow();
  const value = $("#model-flags").value.trim();
  if (!r || value === r.extra_args) return;
  const data = await libraryAction("/api/models/flags", { repo: r.repo, extra_args: value });
  if (data && selectedLibRow()?.repo === r.repo) {
    lib.status = data.active ? "Saved. Restart to apply" : "Saved";
    updateModelControls();
  }
}

async function saveModelVision() {
  const r = selectedLibRow();
  if (!r) return;
  const data = await libraryAction("/api/models/vision", { repo: r.repo, enabled: $("#chk-model-vision").checked });
  if (data && data.active && selectedLibRow()?.repo === r.repo) {
    lib.status = "Restart to apply";
    updateModelControls();
  }
}

async function switchModel(r) {
  if (r.active || r.state !== "ready" || state.dockerActionBusy) return;
  if (!(await confirmCutReplies(`Switch to ${r.alias}?`, "Switch"))) return;

  const label = `${r.alias} (${r.quant})`;
  state.dockerActionBusy = true;
  state.switchingModel = label;
  lib.switchingKey = libKey(r);
  lib.status = "";
  updateDockerPowerButtons({ running: state.dockerRunning, available: state.dockerAvailable }, null);

  const banner = $("#server-banner");
  if (banner) {
    banner.classList.remove("hidden");
    $("#server-banner-text").textContent = `Loading ${label}`;
  }

  try {
    const res = await postJson("/api/models/switch", { model_repo: r.repo, quant: r.quant });
    const data = await res.json();
    if (!res.ok) {
      showToast(`Switch failed: ${extractErrorDetail(data, `HTTP ${res.status}`)}`, "err", 6000);
    } else {
      if (data.models) renderModelLibrary(data.models);
      if (data.restart && data.restart.ok === false) {
        showToast(`Saved ${label}, but llama-server restart failed: ${data.restart.stderr || "Docker error"}`, "warn", 6500);
      }
    }
  } catch (err) {
    showToast(`Switch error: ${err.message}`, "err", 5500);
  } finally {
    state.dockerActionBusy = false;
    state.switchingModel = null;
    lib.switchingKey = null;
    await fetchStatus();
  }
}

export function initModels() {
  $("#model-list").addEventListener("click", (ev) => {
    const btn = ev.target.closest(".mpick, .mgo");
    if (!btn) return;
    const key = btn.closest(".mitem").dataset.key;
    if (btn.classList.contains("mgo")) {
      const r = state.library.find((x) => libKey(x) === key);
      if (r) runModelAction(r);
      return;
    }
    if (document.activeElement === $("#model-flags")) $("#model-flags").blur();
    lib.selected = key === lib.selected ? null : key;
    lib.status = "";
    cancelModelDeleteConfirm();
    updateModelControls();
  });
  $("#model-flags").addEventListener("change", saveModelFlags);
  $("#chk-model-vision").onchange = saveModelVision;
  $("#model-flags").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") ev.target.blur();
  });
  $("#btn-model-delete").onclick = armModelDelete;
  onEscape(cancelModelDeleteConfirm);
  document.addEventListener("click", (ev) => {
    if (!ev.target.closest("#model-delete-group")) cancelModelDeleteConfirm();
  });
}
