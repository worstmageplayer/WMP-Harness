import { state } from "./state.js";
import { $, escapeHtml } from "./dom.js";
import { showToast } from "./toast.js";
import { extractErrorDetail } from "./api.js";
import { formatChangeTime } from "./format.js";
import { fetchSandboxStatus } from "./sandbox.js";
import { applyChatParams, cancelParamsSave, setPresets, updatePresetState } from "./params.js";

export function parseSettingsPayload(ev) {
  if (!ev || !["change_settings", "save_preset"].includes(ev.name) || !ev.result) return null;
  try {
    const parsed = JSON.parse(ev.result);
    return parsed && parsed.settings_card && parsed.change_id ? parsed : null;
  } catch {
    return null;
  }
}

const SETTINGS_STATUS_TEXT = {
  pending: "Waiting for you",
  applying: "Applying…",
  undoing: "Undoing…",
  applied: "Applied",
  dismissed: "Dismissed",
  undone: "Undone",
};

function createSettingsCard(change, fetchFirst = false) {
  const card = document.createElement("div");
  card.className = "settings-card";
  card.setAttribute("role", "group");
  card.setAttribute("aria-label", "Settings change");
  card.dataset.changeId = change.id;
  card.innerHTML = `
    <ul class="sc-items"></ul>
    <p class="sc-note hidden"><span aria-hidden="true">!</span><span class="sc-note-text"></span></p>
    <div class="sc-foot">
      <span class="sc-status" aria-live="polite"></span>
      <button type="button" class="btn-quiet sc-dismiss hidden">Dismiss</button>
      <button type="button" class="btn sc-apply hidden">Apply</button>
      <button type="button" class="btn sc-undo hidden">Undo</button>
    </div>
  `;
  card.querySelector(".sc-apply").onclick = () => settingsAction(card, "apply");
  card.querySelector(".sc-dismiss").onclick = () => settingsAction(card, "dismiss");
  card.querySelector(".sc-undo").onclick = () => settingsAction(card, "undo");
  if (change.items) renderSettingsCard(card, change);
  else card.querySelector(".sc-status").textContent = "Loading…";
  if (fetchFirst) {
    fetch(`/api/settings/changes/${change.id}`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((data) => renderSettingsCard(card, data.change))
      .catch(() => {
        const st = card.querySelector(".sc-status");
        st.classList.add("error");
        st.textContent = "! Couldn't load this change";
      });
  }
  return card;
}

export function putSettingsCard(wrap, change, fetchFirst = false) {
  if (!wrap.querySelector(`.settings-card[data-change-id="${CSS.escape(change.id)}"]`)) {
    wrap.appendChild(createSettingsCard(change, fetchFirst));
  }
}

function renderSettingsCard(card, change) {
  const list = card.querySelector(".sc-items");
  list.innerHTML = "";
  (change.items || []).forEach((it) => {
    const li = document.createElement("li");
    li.className = "sc-item";
    const oldPart = it.old ? `<span class="sc-old">${escapeHtml(it.old)}</span><span class="sc-arrow" aria-label="to">→</span>` : "";
    li.innerHTML = `<span class="sc-label">${escapeHtml(it.label)}</span><span class="sc-diff">${oldPart}<span class="sc-new">${escapeHtml(it.new)}</span></span>`;
    if (it.text && it.text !== it.new) {
      const full = document.createElement("div");
      full.className = "sc-text";
      full.tabIndex = 0;
      full.setAttribute("role", "region");
      full.setAttribute("aria-label", `New ${it.label.toLowerCase()}`);
      full.textContent = it.text;
      li.appendChild(full);
    }
    list.appendChild(li);
  });
  const notes = (change.items || []).map((it) => it.note).filter(Boolean);
  card.querySelector(".sc-note").classList.toggle("hidden", !notes.length);
  card.querySelector(".sc-note-text").textContent = notes.join(" ");
  const status = card.querySelector(".sc-status");
  status.classList.remove("error");
  status.textContent = SETTINGS_STATUS_TEXT[change.status] || change.status;
  card.querySelector(".sc-apply").classList.toggle("hidden", change.status !== "pending");
  card.querySelector(".sc-dismiss").classList.toggle("hidden", change.status !== "pending");
  card.querySelector(".sc-undo").classList.toggle("hidden", change.status !== "applied");
  card.querySelectorAll("button").forEach((b) => (b.disabled = false));
}

async function settingsAction(card, action) {
  const id = card.dataset.changeId;
  const status = card.querySelector(".sc-status");
  card.querySelectorAll("button").forEach((b) => (b.disabled = true));
  status.classList.remove("error");
  status.textContent = { apply: "Applying…", dismiss: "Dismissing…", undo: "Undoing…" }[action];
  try {
    const data = await runSettingsAction(id, action);
    document.querySelectorAll(`.settings-card[data-change-id="${CSS.escape(id)}"]`).forEach((c) => renderSettingsCard(c, data.change));
  } catch (err) {
    status.classList.add("error");
    status.textContent = `! ${err.message}`;
    showToast(err.message, "err");
    card.querySelectorAll("button").forEach((b) => (b.disabled = false));
  }
}

export async function runSettingsAction(id, action) {
  const res = await fetch(`/api/settings/changes/${id}/${action}`, { method: "POST" });
  const data = await res.json();
  if (!res.ok) throw new Error(extractErrorDetail(data, `HTTP ${res.status}`));
  state.settingChanges[id] = data.change;
  if (data.presets) setPresets(data.presets);
  if (data.harness_settings) state.harnessSettings = data.harness_settings;
  if (data.chat && data.change.conversation_id === state.activeConvId) {
    cancelParamsSave();
    applyChatParams(data.chat);
  } else {
    updatePresetState();
  }
  if (data.harness_settings && data.change.items.some((it) => it.name.startsWith("sandbox_"))) {
    fetchSandboxStatus({ silent: true });
  }
  loadSettingsHistory();
  return data;
}

export async function loadSettingsHistory() {
  const box = $("#settings-history");
  if (!box || !box.open) return;
  const list = $("#settings-history-list");
  const qs = state.activeConvId ? `?conversation_id=${encodeURIComponent(state.activeConvId)}` : "";
  let changes = [];
  try {
    const res = await fetch(`/api/settings/changes${qs}`);
    if (res.ok) changes = (await res.json()).changes || [];
  } catch {
    list.innerHTML = `<p class="muted">Couldn't load changes.</p>`;
    return;
  }
  list.innerHTML = "";
  const shown = changes.filter((c) => c.status === "applied" || c.status === "undone");
  if (!shown.length) {
    list.innerHTML = `<p class="muted">No changes.</p>`;
    return;
  }
  shown.forEach((c) => {
    const row = document.createElement("div");
    row.className = "sh-row";
    const text = c.items.map((it) => (it.old ? `${it.label} ${it.old} → ${it.new}` : `${it.label} ${it.new}`)).join(", ");
    const who = c.source === "model" ? "Model" : "You";
    const meta = c.status === "undone" ? "Undone" : `${who} · ${formatChangeTime(c.created_at)}`;
    row.innerHTML = `<div class="sh-text"><span></span> <span class="sh-meta"></span></div>`;
    row.querySelector(".sh-text span").textContent = text;
    row.querySelector(".sh-meta").textContent = meta;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn-link";
    btn.textContent = "Undo";
    btn.style.visibility = c.status === "applied" ? "visible" : "hidden";
    btn.onclick = async () => {
      btn.disabled = true;
      try {
        const data = await runSettingsAction(c.id, "undo");
        document.querySelectorAll(`.settings-card[data-change-id="${CSS.escape(c.id)}"]`).forEach((el) => renderSettingsCard(el, data.change));
      } catch (err) {
        showToast(err.message, "err");
        btn.disabled = false;
      }
    };
    row.appendChild(btn);
    list.appendChild(row);
  });
}

export function initChanges() {
  $("#settings-history").addEventListener("toggle", loadSettingsHistory);
}
