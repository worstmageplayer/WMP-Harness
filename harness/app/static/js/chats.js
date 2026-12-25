import { state } from "./state.js";
import { $, escapeHtml, iconSvg } from "./dom.js";
import { showToast, showUndoToast } from "./toast.js";
import { extractErrorDetail, postJson, undoDelete } from "./api.js";
import { setView } from "./layout.js";
import { loadSettingsHistory } from "./changes.js";
import { applyChatParams, applyPreset, flushParamsSave, generationParams, updatePresetState } from "./params.js";
import { refreshContextUsage, renderContextMeter } from "./context.js";
import { closeCompactModal, compactModal } from "./compact.js";
import { renderMessages } from "./messages.js";
import { setStreaming, streamTurn } from "./replies.js";

let convSearch = "";

export async function refreshConversationList() {
  const res = await fetch("/api/conversations");
  const data = await res.json();
  state.conversations = data.conversations || [];
  renderConversationList();
}

function detachTurn() {
  const turn = state.turn;
  if (!turn) return;
  turn.detached = true;
  turn.controller.abort();
  state.turn = null;
  setStreaming(false);
}

export async function loadConversations() {
  await refreshConversationList();

  if (!state.activeConvId) {
    if (state.conversations.length > 0) {
      await selectConversation(state.conversations[0].id);
    } else {
      startDraftChat();
    }
  }
}

function startDraftChat() {
  detachTurn();
  flushParamsSave();
  if (state.presets[state.harnessSettings.default_preset]) {
    applyPreset(state.harnessSettings.default_preset, true, true);
  }
  if (state.view !== "chat") setView("chat");
  if (compactModal.open) closeCompactModal();
  setActiveChat(null);
  state.shownConvId = null;
  state.activeCompaction = null;
  $("#chat-title-input").value = "New chat";
  renderMessages([], null);
  const nCtx = (state.contextUsage && state.contextUsage.n_ctx) || 32768;
  state.contextUsage = null;
  renderContextMeter({ used_tokens: 0, n_ctx: nCtx, percent: 0 });
  $("#prompt-input").focus();
}

function setActiveChat(convId) {
  state.activeConvId = convId;
  ["#btn-export", "#btn-open-compact", "#btn-context-meter"].forEach((sel) => ($(sel).disabled = !convId));
  renderConversationList();
}

export async function createNewConversation(presetOverride = null) {
  if (state.view !== "chat") setView("chat");
  const chosenKey = presetOverride && state.presets[presetOverride] ? presetOverride : state.activePreset;
  const preset = state.presets[chosenKey] || { id: chosenKey || "thinking", system_prompt: "" };
  const draftParams = presetOverride ? null : generationParams();
  const typedTitle = presetOverride ? "" : $("#chat-title-input").value.trim();
  const res = await postJson("/api/conversations", {
    title: typedTitle || "New chat",
    preset: preset.id,
    system_prompt: draftParams ? draftParams.system_prompt : preset.system_prompt,
  });
  if (!res.ok) throw new Error(extractErrorDetail(await res.json().catch(() => null), `HTTP ${res.status}`));
  const conv = await res.json();
  if (draftParams) {
    state.paramsSave = { convId: conv.id, body: draftParams, timer: null };
    await flushParamsSave();
  }
  state.conversations.unshift(conv);
  setActiveChat(conv.id);
  await selectConversation(conv.id);
}

async function loadChat(convId) {
  try {
    const res = await fetch(`/api/conversations/${convId}`);
    return res.ok ? await res.json() : null;
  } catch {
    return null;
  }
}

export async function selectConversation(convId) {
  const editingTitle = state.shownConvId === convId && document.activeElement === $("#chat-title-input");
  detachTurn();
  await flushParamsSave();
  if (state.view !== "chat") setView("chat");
  if (compactModal.open) closeCompactModal();
  setActiveChat(convId);
  const conv = await loadChat(convId);
  if (state.activeConvId !== convId || state.turn) return true;
  if (!conv) {
    if (state.shownConvId === convId) return false;
    setActiveChat(state.shownConvId);
    showToast("Could not open this chat", "error");
    return false;
  }
  state.shownConvId = convId;
  state.activeCompaction = conv.active_compaction || null;
  if (!editingTitle) $("#chat-title-input").value = conv.title || "New Chat";
  applyPreset(state.presets[conv.preset] ? conv.preset : "thinking", false);
  if (conv.system_prompt !== undefined) {
    $("#system-prompt-input").value = conv.system_prompt;
  }
  if (conv.params) applyChatParams(conv.params);
  updatePresetState();
  loadSettingsHistory();
  state.settingChanges = conv.setting_changes || {};
  renderMessages(conv.messages || [], state.activeCompaction);
  refreshContextUsage();
  if (conv.running) followReply(convId);
  return true;
}

function followReply(convId) {
  const nodes = $("#messages").querySelectorAll(":scope > .msg.assistant");
  const el = nodes[nodes.length - 1];
  if (!el) return;
  streamTurn((signal) => fetch(`/api/conversations/${convId}/stream`, { signal }), el, el.messageContent || "");
}

async function deleteConversation(convId, ev) {
  ev.stopPropagation();
  const wasActive = state.activeConvId === convId;
  const idx = state.conversations.findIndex((c) => c.id === convId);
  const { title } = state.conversations[idx] || {};
  if (wasActive) await flushParamsSave();
  state.conversations = state.conversations.filter((c) => c.id !== convId);
  renderConversationList();
  const res = await fetch(`/api/conversations/${convId}`, { method: "DELETE" }).catch(() => null);
  if (!res || !res.ok) {
    showToast("Could not delete chat", "error");
    await loadConversations();
    return;
  }
  if (wasActive) {
    const next = state.conversations[Math.min(Math.max(idx, 0), state.conversations.length - 1)];
    if (next) await selectConversation(next.id);
    else startDraftChat();
  }
  const shown = state.activeConvId;
  const { undo } = await res.json();
  showUndoToast(`Deleted ${title || "chat"}`, async () => {
    await undoDelete(undo);
    await refreshConversationList();
    if (wasActive && state.activeConvId === shown && state.view === "chat") await selectConversation(convId);
  });
}

export function renderConversationList() {
  const list = $("#conv-list");
  const focused = list.contains(document.activeElement) ? document.activeElement.closest(".conv-open")?.dataset.chat : null;
  list.innerHTML = "";

  const q = convSearch.trim().toLowerCase();
  const filtered = q
    ? state.conversations.filter((c) => String(c.title || "").toLowerCase().includes(q))
    : state.conversations;

  if (!filtered.length) {
    list.innerHTML = `<div class="empty-muted">${q ? "No matches" : "No chats"}</div>`;
    return;
  }

  const startOfToday = new Date();
  startOfToday.setHours(0, 0, 0, 0);
  const todayMs = startOfToday.getTime();

  const todayItems = [];
  const earlierItems = [];

  filtered.forEach((c) => {
    const ts = Date.parse(c.updated_at || c.created_at || "");
    if (!Number.isNaN(ts) && ts >= todayMs) {
      todayItems.push(c);
    } else {
      earlierItems.push(c);
    }
  });

  const appendGroup = (label, items) => {
    if (!items.length) return;
    const header = document.createElement("div");
    header.className = "conv-group-label";
    header.textContent = label;
    list.appendChild(header);

    items.forEach((c) => {
      const item = document.createElement("div");
      item.className = `conv-item ${c.id === state.activeConvId ? "active" : ""}`;
      item.innerHTML = `
        <button type="button" class="conv-open" data-chat="${escapeHtml(c.id)}" ${c.id === state.activeConvId ? `aria-current="true"` : ""}>
          <span class="conv-item-title">${escapeHtml(c.title)}</span>
          ${state.runningChats.has(c.id) ? `<span class="conv-item-state">Replying</span>` : ""}
        </button>
        <button type="button" class="conv-del-btn" title="Delete chat" aria-label="Delete chat">${iconSvg("trash-2")}</button>
      `;
      item.onclick = () => selectConversation(c.id);
      item.querySelector(".conv-del-btn").onclick = (ev) => deleteConversation(c.id, ev);
      list.appendChild(item);
    });
  };

  appendGroup("Today", todayItems);
  appendGroup("Earlier", earlierItems);
  if (focused) list.querySelector(`.conv-open[data-chat="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
}

const waitingTitles = new Set();

export function retryWaitingTitles() {
  const ids = [...waitingTitles];
  waitingTitles.clear();
  ids.forEach(requestAutoTitle);
}

export async function requestAutoTitle(convId) {
  if (!state.harnessSettings.auto_titles) return;
  let data;
  try {
    const res = await fetch(`/api/conversations/${convId}/auto-title`, { method: "POST" });
    if (!res.ok) return;
    data = await res.json();
  } catch {
    return;
  }
  if (data.busy) waitingTitles.add(convId);
  if (!data.generated || !data.title) return;
  const conv = state.conversations.find((c) => c.id === convId);
  if (conv) {
    conv.title = data.title;
    conv.title_state = data.title_state;
    renderConversationList();
  }
  const input = $("#chat-title-input");
  if (state.activeConvId === convId && document.activeElement !== input) input.value = data.title;
}

export function initChats() {
  $("#conv-search").oninput = (ev) => {
    convSearch = ev.target.value;
    renderConversationList();
  };
  $("#btn-new-chat").onclick = () => startDraftChat();
  $("#btn-export").onclick = () => {
    if (state.activeConvId) {
      window.location.href = `/api/conversations/${state.activeConvId}/export`;
    }
  };
  $("#chat-title-input").onchange = async (ev) => {
    if (!state.activeConvId) return;
    await postJson(`/api/conversations/${state.activeConvId}`, { title: ev.target.value }, { method: "PATCH" });
    loadConversations();
  };
}
