import { getActiveModelLabel, state } from "./state.js";
import { $ } from "./dom.js";
import { clearPrompt, fitPrompt } from "./composer.js";
import { showToast } from "./toast.js";
import { extractErrorDetail, postJson, readEvents } from "./api.js";
import {
  createNewConversation,
  refreshConversationList,
  renderConversationList,
  requestAutoTitle,
  retryWaitingTitles,
  selectConversation,
} from "./chats.js";
import { cancelParamsSave, generationParams } from "./params.js";
import { refreshContextUsage, scheduleContextUsageRefresh } from "./context.js";
import { appendMessageNode, scrollToBottom } from "./messages.js";
import { LiveReply } from "./live-reply.js";
import { renderAttachmentsBar } from "./attachments.js";

const CONTINUE_WORDS = /^(continue|go on|keep going|carry on)[.!]?$/i;

let streaming = false;
let creatingChat = false;

async function sendMessage() {
  if (streaming || creatingChat || state.attachingFiles || state.shownConvId !== state.activeConvId) return;
  state.stickToBottom = true;
  const input = $("#prompt-input");
  const text = input.value.trim();
  if (!text && !state.attachments.length) return;

  const truncatedEl = lastTruncatedAssistant();
  if (truncatedEl && CONTINUE_WORDS.test(text) && !state.attachments.length) {
    clearPrompt();
    await continueMessage(truncatedEl, truncatedEl.dataset.messageId);
    return;
  }

  if (!state.activeConvId) {
    creatingChat = true;
    try {
      await createNewConversation();
    } catch (err) {
      showToast(`Could not start the chat: ${err.message}`, "err", 6000);
      return;
    } finally {
      creatingChat = false;
    }
  }
  cancelParamsSave();

  const attachments = [...state.attachments];
  state.attachments = [];
  renderAttachmentsBar();

  clearPrompt();

  appendMessageNode({ role: "user", content: text, attachments });
  const assistantEl = appendMessageNode({ role: "assistant", content: "", thinking: "", tool_events: [] });
  scrollToBottom();

  const convId = state.activeConvId;
  const body = { ...generationParams(), message: text, attachments };
  const result = await streamTurn(
    (signal) => postJson(`/api/conversations/${convId}/chat`, body, { signal }),
    assistantEl,
  );
  if (!result.rejected) return;
  if (!input.value && !state.attachments.length) {
    input.value = text;
    fitPrompt();
    state.attachments = attachments;
    renderAttachmentsBar();
  }
  showToast(result.error, "err", 6000);
  if (state.activeConvId === convId) await selectConversation(convId);
}

function lastTruncatedAssistant() {
  const nodes = $("#messages").querySelectorAll(":scope > .msg");
  const last = nodes[nodes.length - 1];
  return last && last.classList.contains("assistant") && last.dataset.truncated === "true" ? last : null;
}

export async function continueMessage(assistantEl, messageId) {
  if (streaming || !messageId || !state.activeConvId) return;
  state.stickToBottom = true;
  delete assistantEl.dataset.truncated;
  const convId = state.activeConvId;
  const body = generationParams();
  const result = await streamTurn(
    (signal) => postJson(`/api/conversations/${convId}/messages/${encodeURIComponent(messageId)}/continue`, body, { signal }),
    assistantEl,
    assistantEl.messageContent || "",
  );
  if (!result.rejected) return;
  showToast(result.error, "err", 6000);
  if (state.activeConvId === convId) await selectConversation(convId);
}

async function stopReply() {
  const turn = state.turn;
  if (!turn) return;
  turn.stopWanted = true;
  $("#btn-stop").disabled = true;
  if (turn.started) await sendStop(turn);
}

async function sendStop(turn) {
  const res = await fetch(`/api/conversations/${turn.convId}/stop`, { method: "POST" }).catch(() => null);
  if (state.turn === turn && !(res && res.ok)) $("#btn-stop").disabled = false;
}

export async function streamTurn(open, assistantEl, seedContent = "") {
  const turn = { convId: state.activeConvId, controller: new AbortController(), detached: false, started: false, stopWanted: false };
  state.turn = turn;
  state.runningChats.add(turn.convId);
  renderConversationList();
  const role = assistantEl.querySelector(".msg-role");
  if (role && !role.textContent) role.textContent = getActiveModelLabel();
  const reply = new LiveReply(assistantEl, turn.convId, seedContent);
  setStreaming(true);

  let rejected = false;
  try {
    const res = await open(turn.controller.signal);
    if (!res.ok) {
      rejected = true;
      throw new Error(extractErrorDetail(await res.json().catch(() => null), `HTTP ${res.status}`));
    }
    turn.started = true;
    if (turn.stopWanted) sendStop(turn);
    for await (const { name, data } of readEvents(res)) reply.handle(name, data);
  } catch (err) {
    reply.fail(err.message);
  } finally {
    reply.stopClock();
  }
  if (turn.detached) return { detached: true };
  state.turn = null;
  state.turnEndedAt = Date.now();
  state.runningChats.delete(turn.convId);
  setStreaming(false);
  if (rejected) return { rejected, error: reply.error };
  if (!reply.finished) {
    await new Promise((resolve) => setTimeout(resolve, 1000));
    if (state.turn || state.activeConvId !== turn.convId) return { detached: true };
    if (await selectConversation(turn.convId)) return { detached: true };
    reply.fail("Connection to the harness was lost");
  }
  reply.settle();
  await refreshAfterReply(reply.finished);
  return { finished: reply.finished, truncated: reply.truncated, error: reply.error };
}

async function refreshAfterReply(finished) {
  try {
    await refreshConversationList();
    const cur = state.conversations.find((c) => c.id === state.activeConvId);
    const title = $("#chat-title-input");
    if (cur && document.activeElement !== title) title.value = cur.title;
    retryWaitingTitles();
    if (cur && finished && cur.title_state === "pending") requestAutoTitle(cur.id);
  } catch {}
  refreshContextUsage();
}

export function setStreaming(active) {
  streaming = active;
  $("#btn-send").classList.toggle("hidden", active);
  $("#btn-stop").classList.toggle("hidden", !active);
  $("#btn-stop").disabled = false;
}

export function initReplies() {
  $("#chat-form").onsubmit = (ev) => {
    ev.preventDefault();
    sendMessage();
  };
  $("#btn-stop").onclick = stopReply;
  const promptInput = $("#prompt-input");
  promptInput.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && !ev.shiftKey) {
      ev.preventDefault();
      sendMessage();
    }
  });
  promptInput.addEventListener("input", () => {
    fitPrompt();
    scheduleContextUsageRefresh(280);
  });
}
