import { state } from "./state.js";
import { $, escapeHtml, syncRanges } from "./dom.js";
import { showToast, showUndoToast } from "./toast.js";
import { extractErrorDetail, postJson } from "./api.js";
import { updateSecurityIndicators } from "./security.js";
import { loadSettingsHistory, runSettingsAction } from "./changes.js";
import { scheduleContextUsageRefresh } from "./context.js";

function renderPresetPills() {
  const wrap = $("#preset-pills");
  wrap.innerHTML = "";
  Object.values(state.presets).forEach((p) => {
    const btn = document.createElement("button");
    btn.type = "button";
    const active = p.id === state.activePreset;
    btn.className = `preset-pill${active ? " active" : ""}${p.custom ? " custom" : ""}`;
    btn.setAttribute("role", "radio");
    btn.setAttribute("aria-checked", active ? "true" : "false");
    btn.textContent = p.name;
    btn.onclick = () => {
      applyPreset(p.id, true);
      scheduleParamsSave();
    };
    wrap.appendChild(btn);
  });
}

const THINKING_LEVEL_LABELS = { minimal: "Minimal", low: "Low", medium: "Medium", high: "High", xhigh: "Extra high" };

function nearestThinkingLevel() {
  const order = Object.keys(THINKING_LEVEL_LABELS);
  const wanted = order.indexOf(state.thinkingLevel);
  const away = (l) => Math.abs(order.indexOf(l) - wanted);
  return [...state.thinkingLevels].reverse().reduce((best, l) => (best && away(best) <= away(l) ? best : l), null);
}

export function renderThinkingLevels() {
  const wrap = $("#thinking-levels");
  const levels = state.thinkingLevels;
  $("#thinking-level-field").classList.toggle("hidden", levels.length < 2);
  if (levels.length !== wrap.children.length || levels.some((l, i) => wrap.children[i].dataset.level !== l)) {
    wrap.innerHTML = levels
      .map((l) => `<button type="button" class="preset-pill" role="radio" data-level="${l}">${THINKING_LEVEL_LABELS[l]}</button>`)
      .join("");
    wrap.style.gridTemplateColumns = `repeat(${levels.length}, minmax(0, 1fr))`;
  }
  const current = nearestThinkingLevel();
  [...wrap.children].forEach((b) => {
    const active = b.dataset.level === current;
    b.classList.toggle("active", active);
    b.setAttribute("aria-checked", String(active));
    b.disabled = !$("#chk-thinking").checked;
  });
}

export function setPresets(list) {
  state.presets = {};
  (list || []).forEach((p) => (state.presets[p.id] = p));
  if (!state.presets[state.activePreset]) state.activePreset = "thinking";
  renderPresetPills();
}

export function applyChatParams(p) {
  state.activePreset = p.preset && state.presets[p.preset] ? p.preset : "thinking";
  $("#chk-thinking").checked = Boolean(p.enable_thinking);
  state.thinkingLevel = p.reasoning_effort || "high";
  renderThinkingLevels();
  $("#rng-temp").value = p.temperature;
  $("#val-temp").textContent = Number(p.temperature).toFixed(2);
  $("#num-top-p").value = p.top_p;
  $("#num-top-k").value = p.top_k;
  $("#num-min-p").value = p.min_p;
  $("#num-presence").value = p.presence_penalty;
  $("#num-max-tokens").value = p.max_tokens > 0 ? p.max_tokens : "";
  $("#num-tool-steps").value = p.max_tool_steps;
  if (typeof p.system_prompt === "string") $("#system-prompt-input").value = p.system_prompt;
  state.enabledTools = new Set(p.enabled_tools || []);
  syncRanges();
  renderPresetPills();
  renderToolToggles();
  updateToolsSummary();
  updateSecurityIndicators();
  updatePresetState();
  if (state.activeConvId) scheduleContextUsageRefresh(80);
}

export async function refreshChatParams(convId) {
  if (convId !== state.activeConvId) return;
  cancelParamsSave();
  const res = await fetch(`/api/conversations/${convId}`);
  if (!res.ok) return;
  const conv = await res.json();
  if (convId !== state.activeConvId) return;
  applyChatParams({ ...(conv.params || {}), preset: conv.preset, system_prompt: conv.system_prompt });
}

export function cancelParamsSave() {
  if (state.paramsSave) clearTimeout(state.paramsSave.timer);
  state.paramsSave = null;
}

export function scheduleParamsSave() {
  if (!state.activeConvId || state.shownConvId !== state.activeConvId) return;
  if (state.paramsSave) clearTimeout(state.paramsSave.timer);
  const convId = state.activeConvId;
  const body = generationParams();
  state.paramsSave = { convId, body, timer: setTimeout(flushParamsSave, 400) };
}

export function flushParamsSave() {
  const pending = state.paramsSave;
  if (!pending) return Promise.resolve();
  clearTimeout(pending.timer);
  state.paramsSave = null;
  return postJson(`/api/conversations/${pending.convId}/params`, pending.body, {
    method: "PUT",
    keepalive: true,
  }).catch(() => {});
}

function readNumber(sel, fallback) {
  const input = $(sel);
  const v = parseFloat(input.value);
  if (!Number.isFinite(v)) return fallback;
  const low = input.min === "" ? -Infinity : Number(input.min);
  const high = input.max === "" ? Infinity : Number(input.max);
  return Math.min(high, Math.max(low, v));
}

function readMaxTokens() {
  const v = parseInt($("#num-max-tokens").value, 10);
  return Number.isFinite(v) && v > 0 ? v : 0;
}

function currentPreset() {
  return state.presets[state.activePreset] || {};
}

export function generationParams() {
  const p = currentPreset();
  return {
    preset: state.activePreset,
    system_prompt: $("#system-prompt-input").value,
    enabled_tools: [...state.enabledTools],
    temperature: parseFloat($("#rng-temp").value),
    top_p: readNumber("#num-top-p", p.top_p),
    top_k: Math.round(readNumber("#num-top-k", p.top_k)),
    min_p: readNumber("#num-min-p", p.min_p),
    presence_penalty: readNumber("#num-presence", p.presence_penalty),
    max_tokens: readMaxTokens(),
    max_tool_steps: Math.round(readNumber("#num-tool-steps", p.max_tool_steps)),
    enable_thinking: $("#chk-thinking").checked,
    reasoning_effort: state.thinkingLevel,
  };
}

function sameNum(a, b) {
  return Math.abs(Number(a || 0) - Number(b || 0)) < 1e-6;
}

function presetModified() {
  const p = state.presets[state.activePreset];
  if (!p) return false;
  const g = generationParams();
  const tools = new Set(p.default_tools || []);
  return (
    g.enable_thinking !== Boolean(p.enable_thinking) ||
    g.reasoning_effort !== (p.reasoning_effort || "high") ||
    !sameNum(g.temperature, p.temperature) ||
    !sameNum(g.top_p, p.top_p) ||
    !sameNum(g.top_k, p.top_k) ||
    !sameNum(g.min_p, p.min_p) ||
    !sameNum(g.presence_penalty, p.presence_penalty) ||
    !sameNum(g.max_tokens, p.max_tokens) ||
    !sameNum(g.max_tool_steps, p.max_tool_steps) ||
    g.enabled_tools.length !== tools.size ||
    g.enabled_tools.some((t) => !tools.has(t)) ||
    g.system_prompt.trim() !== String(p.system_prompt || "").trim()
  );
}

export function updatePresetState() {
  const modified = presetModified();
  $("#preset-state").classList.toggle("on", modified);
  $("#preset-custom-state").classList.toggle("on", !modified && Boolean(currentPreset().custom));
}

function openPresetSaveForm() {
  const form = $("#preset-save-form");
  form.classList.remove("hidden");
  $("#preset-save-name").value = "";
  $("#preset-save-name").focus();
}

function closePresetSaveForm() {
  $("#preset-save-form").classList.add("hidden");
}

async function savePresetFromForm(ev) {
  ev.preventDefault();
  const input = $("#preset-save-name");
  const name = input.value.trim();
  if (!name) {
    input.setAttribute("aria-invalid", "true");
    input.focus();
    return;
  }
  input.removeAttribute("aria-invalid");
  const controls = ["#preset-save-name", "#btn-preset-save-confirm", "#btn-preset-save-cancel"].map((sel) => $(sel));
  controls.forEach((el) => (el.disabled = true));
  try {
    const res = await postJson("/api/presets", { name, params: generationParams() });
    const data = await res.json();
    if (!res.ok) throw new Error(extractErrorDetail(data, `HTTP ${res.status}`));
    setPresets(data.presets);
    const savedName = data.change && data.change.items[0] ? data.change.items[0].new : name;
    const saved = Object.values(state.presets).find((p) => p.custom && p.name === savedName);
    if (saved) applyPreset(saved.id, true, true);
    scheduleParamsSave();
    closePresetSaveForm();
    loadSettingsHistory();
  } catch (err) {
    input.setAttribute("aria-invalid", "true");
    showToast(`Save failed: ${err.message}`, "err");
  } finally {
    controls.forEach((el) => (el.disabled = false));
  }
}

async function deleteActivePreset() {
  const p = currentPreset();
  if (!p.custom) return;
  const btn = $("#btn-preset-delete");
  btn.disabled = true;
  let res;
  try {
    res = await fetch(`/api/presets/${encodeURIComponent(p.id)}`, { method: "DELETE" });
  } catch {
    res = null;
  } finally {
    btn.disabled = false;
  }
  if (!res || !res.ok) {
    showToast("Delete failed", "err");
    return;
  }
  const data = await res.json();
  const convId = state.activeConvId;
  setPresets(data.presets);
  if (state.harnessSettings.default_preset === p.id) state.harnessSettings.default_preset = "thinking";
  updatePresetState();
  scheduleParamsSave();
  loadSettingsHistory();
  const left = JSON.stringify(generationParams());
  showUndoToast(`Deleted ${p.name}`, async () => {
    await runSettingsAction(data.change_id, "undo");
    if (state.activeConvId !== convId || JSON.stringify(generationParams()) !== left) return;
    state.activePreset = p.id;
    renderPresetPills();
    updatePresetState();
    scheduleParamsSave();
  });
}

export function applyPreset(presetId, updatePrompt = true, forcePrompt = false) {
  const p = state.presets[presetId];
  if (!p) return;
  const prev = state.presets[state.activePreset];
  const promptEl = $("#system-prompt-input");
  const promptEdited = prev && promptEl.value.trim() !== String(prev.system_prompt || "").trim();
  state.activePreset = presetId;
  $("#chk-thinking").checked = Boolean(p.enable_thinking);
  state.thinkingLevel = p.reasoning_effort || "high";
  renderThinkingLevels();
  $("#rng-temp").value = p.temperature;
  $("#val-temp").textContent = Number(p.temperature).toFixed(2);
  $("#num-top-p").value = p.top_p;
  $("#num-top-k").value = p.top_k;
  $("#num-min-p").value = p.min_p;
  $("#num-presence").value = p.presence_penalty;
  $("#num-max-tokens").value = p.max_tokens > 0 ? p.max_tokens : "";
  $("#num-tool-steps").value = p.max_tool_steps;
  if (forcePrompt || (updatePrompt && !promptEdited)) {
    promptEl.value = p.system_prompt;
  }
  state.enabledTools = new Set(p.default_tools || []);
  syncRanges();
  renderPresetPills();
  renderToolToggles();
  updateToolsSummary();
  updateSecurityIndicators();
  updatePresetState();
  if (state.activeConvId) {
    scheduleContextUsageRefresh(80);
  }
}

export function renderToolToggles() {
  const wrap = $("#tool-toggles");
  wrap.innerHTML = "";
  state.toolGroups.forEach((t) => {
    const row = document.createElement("label");
    row.className = "tool-toggle tool-item";
    const checked = state.enabledTools.has(t.id) ? "checked" : "";
    row.innerHTML = `
      <div>
        <div class="tool-toggle-name">${escapeHtml(t.name)}</div>
        <div class="tool-toggle-desc">${escapeHtml(t.description)}</div>
      </div>
      <input type="checkbox" ${checked} />
    `;
    row.querySelector("input").onchange = (ev) => {
      if (ev.target.checked) state.enabledTools.add(t.id);
      else state.enabledTools.delete(t.id);
      updateToolsSummary();
      updateSecurityIndicators();
      scheduleContextUsageRefresh(80);
    };
    wrap.appendChild(row);
  });
}

export function updateToolsSummary() {
  const names = [...state.enabledTools];
  $("#active-tools-summary").textContent = names.length
    ? `${names.length} tool${names.length === 1 ? "" : "s"} on`
    : "No tools";
  $("#active-tools-summary").title = names.join(", ");
}

export function initParams() {
  $("#chk-thinking").addEventListener("change", renderThinkingLevels);
  $("#thinking-levels").onclick = (ev) => {
    const level = ev.target.closest("[data-level]")?.dataset.level;
    if (!level) return;
    state.thinkingLevel = level;
    renderThinkingLevels();
    updatePresetState();
    scheduleParamsSave();
  };
  $("#rng-temp").oninput = (ev) => ($("#val-temp").textContent = Number(ev.target.value).toFixed(2));
  $("#tab-panel-controls").addEventListener("input", (ev) => {
    updatePresetState();
    if (!ev.target.closest("#preset-save-form")) scheduleParamsSave();
  });
  $("#tab-panel-controls").addEventListener("change", (ev) => {
    updatePresetState();
    if (!ev.target.closest("#preset-save-form")) scheduleParamsSave();
  });
  $("#btn-preset-reset").onclick = () => {
    applyPreset(state.activePreset, true, true);
    scheduleParamsSave();
  };
  $("#btn-preset-save").onclick = openPresetSaveForm;
  $("#btn-preset-save-cancel").onclick = closePresetSaveForm;
  $("#preset-save-form").onsubmit = savePresetFromForm;
  $("#preset-save-form").addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") {
      ev.preventDefault();
      closePresetSaveForm();
      $("#btn-preset-save").focus();
    }
  });
  $("#btn-preset-delete").onclick = deleteActivePreset;
  window.addEventListener("beforeunload", flushParamsSave);
  $("#system-prompt-input").addEventListener("input", () => scheduleContextUsageRefresh(280));
  $("#system-prompt-input").addEventListener("change", () => scheduleContextUsageRefresh(100));
}
