import { state } from "./state.js";
import { $, closeModal, initNumberSteppers, onModalDismiss, openModal } from "./dom.js";
import { showToast } from "./toast.js";
import { extractErrorDetail, postJson } from "./api.js";
import { formatContextShort } from "./format.js";
import { confirmCutReplies } from "./confirm.js";
import { fetchStatus } from "./status.js";
import { loadSettingsHistory } from "./changes.js";
import { setPresets } from "./params.js";

const CTX_LIMITS = {
  vram: "Limited by GPU memory",
  ram: "Limited by RAM",
  model_ceiling: "The model's own limit",
};

const NUMBER_FIELDS = [
  ["CTX_SIZE", "#set-ctx-size", "Context size"],
  ["VRAM_FIT_TARGET_MIB", "#set-vram-fit", "VRAM headroom"],
  ["CPU_THREADS", "#set-cpu-threads", "CPU threads"],
];

const fit = {
  estimate: null,
  timer: null,
  seq: 0,
};

function syncCtxActiveHighlight() {
  const input = $("#set-ctx-size");
  const curVal = parseInt(input?.value || "", 10);
  const maxFit = Number(fit.estimate?.max_fit_ctx);

  const maxBtn = $("#btn-ctx-max-fit");
  if (maxBtn) {
    maxBtn.classList.toggle("active", Number.isFinite(curVal) && Number.isFinite(maxFit) && curVal === maxFit);
  }

  document.querySelectorAll("#ctx-quick-chips .ctx-chip").forEach((chip) => {
    const chipVal = parseInt(chip.dataset.ctx || "", 10);
    const active = Number.isFinite(curVal) && Number.isFinite(chipVal) && curVal === chipVal;
    chip.classList.toggle("active", active);
    chip.setAttribute("aria-pressed", active ? "true" : "false");
  });
}

function renderMaxContextEstimate(mc) {
  if (!mc || typeof mc !== "object") return;
  fit.estimate = mc;

  const maxBtn = $("#btn-ctx-max-fit");
  const hint = $("#ctx-fit-hint");
  const chipsWrap = $("#ctx-quick-chips");
  const maxCtx = Number(mc.max_fit_ctx);

  if (maxBtn && Number.isFinite(maxCtx)) {
    maxBtn.textContent = `Max ${formatContextShort(maxCtx)}`;
    maxBtn.title = `${maxCtx.toLocaleString()} tokens`;
  }

  if (hint) {
    hint.textContent = CTX_LIMITS[mc.limiting_factor] || "";
    hint.title = mc.summary || "";
  }

  if (chipsWrap) {
    chipsWrap.innerHTML = "";
    const presets = Array.isArray(mc.presets) ? mc.presets : [];
    presets.forEach((val) => {
      const num = Number(val);
      if (!Number.isFinite(num) || num === maxCtx) return;
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "ctx-chip";
      chip.dataset.ctx = String(num);
      chip.textContent = formatContextShort(num);
      chip.title = `${num.toLocaleString()} tokens`;
      chip.onclick = () => {
        const input = $("#set-ctx-size");
        if (!input) return;
        input.value = String(num);
        input.dispatchEvent(new Event("input", { bubbles: true }));
        input.dispatchEvent(new Event("change", { bubbles: true }));
      };
      chipsWrap.appendChild(chip);
    });
  }

  syncCtxActiveHighlight();
}

async function fetchMaxContextEstimate() {
  const reqSeq = ++fit.seq;
  const params = new URLSearchParams();

  const fitRaw = $("#set-vram-fit")?.value;
  if (fitRaw !== undefined && fitRaw !== "") {
    const fitNum = parseInt(fitRaw, 10);
    if (Number.isFinite(fitNum) && fitNum >= 0) {
      params.set("vram_fit_target_mib", String(fitNum));
    }
  }

  const qs = params.toString();
  const url = qs ? `/api/settings/max-context?${qs}` : "/api/settings/max-context";
  try {
    const res = await fetch(url);
    if (!res.ok) return null;
    const mc = await res.json();
    if (reqSeq !== fit.seq) return null;
    renderMaxContextEstimate(mc);
    return mc;
  } catch {
    return null;
  }
}

function scheduleMaxContextRefresh(delayMs = 150) {
  if (fit.timer) {
    clearTimeout(fit.timer);
  }
  fit.timer = setTimeout(() => {
    fit.timer = null;
    fetchMaxContextEstimate();
  }, delayMs);
}

async function applyMaxFitContext() {
  const btn = $("#btn-ctx-max-fit");
  if (btn) btn.disabled = true;
  try {
    if (fit.timer) {
      clearTimeout(fit.timer);
      fit.timer = null;
    }
    const mc = (await fetchMaxContextEstimate()) || fit.estimate;
    if (!mc || !Number.isFinite(Number(mc.max_fit_ctx))) {
      showToast("Couldn't work out the largest context", "warn");
      return;
    }
    const input = $("#set-ctx-size");
    if (input) {
      input.value = String(mc.max_fit_ctx);
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.dispatchEvent(new Event("change", { bubbles: true }));
    }
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function openSettingsModal() {
  openModal("#settings-modal");
  fillHarnessSettingsFields();
  if (fit.timer) {
    clearTimeout(fit.timer);
    fit.timer = null;
  }
  try {
    const settingsRes = await fetch("/api/settings");
    const data = await settingsRes.json();
    const s = data.settings || {};
    if (data.presets) setPresets(data.presets);
    if (data.harness_settings) state.harnessSettings = data.harness_settings;
    fillHarnessSettingsFields();

    $("#set-ctx-size").value = s.CTX_SIZE ?? 32768;
    $("#set-vram-fit").value = s.VRAM_FIT_TARGET_MIB ?? 1024;
    $("#set-cpu-threads").value = s.CPU_THREADS ?? 12;

    const idleSel = $("#set-idle-stop");
    const idleVal = String(s.IDLE_STOP_MINUTES ?? 0);
    if (![...idleSel.options].some((o) => o.value === idleVal)) {
      const opt = document.createElement("option");
      opt.value = idleVal;
      opt.textContent = `${idleVal} minutes`;
      idleSel.appendChild(opt);
    }
    idleSel.value = idleVal;

    $("#set-hf-status").textContent = s.has_hf_token ? "Configured" : "Not set";

    if (data.max_context) {
      renderMaxContextEstimate(data.max_context);
    } else {
      await fetchMaxContextEstimate();
    }
  } catch (err) {
    showToast(`Failed to load settings: ${err.message}`, "err");
  }
}

function closeSettingsModal() {
  if (fit.timer) {
    clearTimeout(fit.timer);
    fit.timer = null;
  }
  closeModal("#settings-modal");
}

function fillHarnessSettingsFields() {
  const sel = $("#set-default-preset");
  sel.innerHTML = "";
  Object.values(state.presets).forEach((p) => {
    const opt = document.createElement("option");
    opt.value = p.id;
    opt.textContent = p.name;
    sel.appendChild(opt);
  });
  sel.value = state.harnessSettings.default_preset;
  $("#set-auto-titles").checked = Boolean(state.harnessSettings.auto_titles);
}

async function saveHarnessSettingsFields() {
  const changes = {};
  const preset = $("#set-default-preset").value;
  const autoTitles = $("#set-auto-titles").checked;
  if (preset && preset !== state.harnessSettings.default_preset) changes.default_preset = preset;
  if (autoTitles !== Boolean(state.harnessSettings.auto_titles)) changes.auto_titles = autoTitles;
  if (!Object.keys(changes).length) return;
  const res = await postJson("/api/settings/harness", { changes });
  const data = await res.json();
  if (!res.ok) throw new Error(extractErrorDetail(data, `HTTP ${res.status}`));
  if (data.harness_settings) state.harnessSettings = data.harness_settings;
  loadSettingsHistory();
}

function readNumberFields() {
  const values = {};
  for (const [key, sel, label] of NUMBER_FIELDS) {
    const input = $(sel);
    const value = Number(input.value);
    if (!input.value.trim() || !Number.isInteger(value) || value < Number(input.min) || value > Number(input.max)) {
      const details = input.closest("details");
      if (details) details.open = true;
      input.focus();
      showToast(`${label} must be a whole number from ${Number(input.min).toLocaleString()} to ${Number(input.max).toLocaleString()}`, "err", 5500);
      return null;
    }
    values[key] = value;
  }
  return values;
}

async function saveSettings(applyRestart) {
  const numbers = readNumberFields();
  if (!numbers) return;
  const payload = { ...numbers, IDLE_STOP_MINUTES: parseInt($("#set-idle-stop").value, 10), apply_restart: applyRestart };

  if (applyRestart && !(await confirmCutReplies("Restart the model?", "Save and restart"))) return;
  const saveBtn = $("#btn-settings-save");
  const restartBtn = $("#btn-settings-save-restart");
  saveBtn.disabled = true;
  restartBtn.disabled = true;

  try {
    await saveHarnessSettingsFields();
    const res = await postJson("/api/settings", payload);
    const data = await res.json();
    if (!res.ok) {
      throw new Error(extractErrorDetail(data, `HTTP ${res.status}`));
    }
    closeSettingsModal();
    if (applyRestart) {
      if (data.restart && data.restart.ok === false) {
        showToast(`Settings saved, but restart failed: ${data.restart.stderr || "Docker error"}`, "warn", 6000);
      } else {
        showToast("Saved and restarted", "ok");
      }
    } else {
      showToast("Saved", "ok");
    }
    await fetchStatus();
  } catch (err) {
    showToast(`Save failed: ${err.message}`, "err", 5500);
  } finally {
    saveBtn.disabled = false;
    restartBtn.disabled = false;
  }
}

export function initSettings() {
  initNumberSteppers();
  $("#btn-open-settings").onclick = openSettingsModal;
  $("#btn-settings-close").onclick = closeSettingsModal;
  $("#btn-settings-cancel").onclick = closeSettingsModal;
  onModalDismiss("#settings-modal", closeSettingsModal);
  $("#set-vram-fit").addEventListener("input", () => scheduleMaxContextRefresh(150));
  $("#set-vram-fit").addEventListener("change", () => scheduleMaxContextRefresh(150));
  $("#set-ctx-size").addEventListener("input", syncCtxActiveHighlight);
  $("#set-ctx-size").addEventListener("change", syncCtxActiveHighlight);
  $("#btn-ctx-max-fit").onclick = applyMaxFitContext;
  $("#btn-settings-save").onclick = () => saveSettings(false);
  $("#settings-form").onsubmit = (ev) => {
    ev.preventDefault();
    saveSettings(true);
  };
}
