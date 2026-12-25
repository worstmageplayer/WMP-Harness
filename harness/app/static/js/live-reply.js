import { state } from "./state.js";
import { escapeHtml } from "./dom.js";
import { formatSeconds } from "./format.js";
import { updateMarkdown } from "./markdown.js";
import { loadSettingsHistory, putSettingsCard } from "./changes.js";
import { loadWorkspaceFiles } from "./files.js";
import {
  appendToolExtras,
  argPreview,
  buildLiveRow,
  buildReplyFoot,
  buildResumeRow,
  createNoteRow,
  createThoughtRow,
  createToolCard,
  scrollToBottom,
  setWorkSummary,
} from "./messages.js";
import { refreshChatParams } from "./params.js";
import { fetchSandboxStatus } from "./sandbox.js";
import { putWebRequest, settleWebRequests } from "./web-request.js";

const EVENTS = {
  status(reply, data) {
    if (data.step && data.step !== reply.step) reply.startStep(data.step, data.limit || 0);
  },
  prompt_progress(reply, data) {
    reply.progress = data;
  },
  thinking_delta(reply, data) {
    reply.addThinking(data.text || "", data.count);
  },
  content_delta(reply, data) {
    const text = data.text || "";
    if (text.trim()) reply.setPhase("Writing");
    reply.countTokens(data.count);
    reply.content += text;
    reply.scheduleMarkdown();
  },
  tool_call_delta(reply, data) {
    reply.setPhase(`Writing ${data.name || "tool call"}`);
    reply.countTokens(data.count);
  },
  tool_call(reply, data) {
    reply.addToolCall(data);
  },
  tool_result(reply, data) {
    reply.addToolResult(data);
  },
  web_request(reply, data) {
    reply.setPhase("Waiting for you");
    putWebRequest(reply.cards, reply.convId, data);
    scrollToBottom();
  },
  web_answer(reply, data) {
    settleWebRequests(reply.cards, data.id, data.answer);
    reply.setPhase("Running web request");
  },
  settings_change(reply, data) {
    state.settingChanges[data.id] ||= data;
    putSettingsCard(reply.cards, state.settingChanges[data.id]);
    if (data.status === "applied" && data.conversation_id) refreshChatParams(data.conversation_id);
    loadSettingsHistory();
    scrollToBottom();
  },
  metrics(reply, data) {
    reply.metrics = data;
  },
  error(reply, data) {
    reply.fail(data.message || "Generation failed");
  },
  done(reply, data) {
    reply.finished = true;
    reply.truncated = !!data.truncated;
    if (reply.truncated) reply.stopReason = data.stop_reason || "length";
    if (data.metrics) reply.metrics = data.metrics;
    if (data.message_id) reply.el.dataset.messageId = data.message_id;
  },
};

export class LiveReply {
  constructor(el, convId, seedContent) {
    this.el = el;
    this.convId = convId;
    this.work = el.querySelector(".work");
    this.timeline = this.work.querySelector(".tl");
    this.peek = el.querySelector(".peek");
    this.body = el.querySelector(".md-body");
    this.cards = el.querySelector(".handoff-cards");
    this.row = buildLiveRow();

    this.content = seedContent;
    this.stepStart = seedContent.length;
    this.stepNoted = false;
    this.thought = null;
    this.thoughtText = "";

    this.phase = "Reading prompt";
    this.phaseStart = Date.now();
    this.step = 0;
    this.stepLimit = 0;
    this.tokens = 0;
    this.tokenTimes = [];
    this.progress = null;

    this.finished = false;
    this.truncated = false;
    this.stopReason = null;
    this.error = "";
    this.metrics = null;

    this.paintQueued = false;
    this.paintCost = 0;

    el.querySelector(".msg-resume").replaceWith(buildResumeRow(el, null, null));
    el.querySelector(".reply-foot").replaceWith(this.row);
    setWorkSummary(this.work, {}, true);
    this.syncPeek = () => {
      this.peek.classList.toggle("hidden", this.work.open || !!this.content.trim() || !this.peek.textContent);
    };
    this.work.addEventListener("toggle", this.syncPeek);
    this.paintRow();
    this.timer = setInterval(() => this.paintRow(), 250);
  }

  handle(name, data) {
    EVENTS[name]?.(this, data);
  }

  fail(message) {
    this.error = message;
    this.stopReason = "error";
  }

  setPhase(phase) {
    if (this.phase === phase) return;
    this.endThought();
    this.phase = phase;
    this.phaseStart = Date.now();
    this.tokens = 0;
    this.tokenTimes = [];
    this.paintRow();
  }

  countTokens(count) {
    this.tokens += count || 1;
    if (!count) this.tokenTimes.push(Date.now());
  }

  startStep(step, limit) {
    this.endThought();
    this.step = step;
    this.stepLimit = limit;
    this.progress = null;
    this.stepStart = this.content.length;
    this.stepNoted = false;
    this.thought = null;
    this.thoughtText = "";
    this.phase = "";
    this.setPhase("Reading prompt");
  }

  addThinking(text, count) {
    this.setPhase("Thinking");
    this.countTokens(count);
    if (!this.thought) {
      this.thought = createThoughtRow("", 0);
      this.timeline.appendChild(this.thought);
      setWorkSummary(this.work, {}, true);
    }
    this.thoughtText += text;
    this.thought.querySelector(".think-content").firstChild.appendData(text);
    this.showPeek(this.thoughtText.slice(-600));
    this.peek.scrollTop = this.peek.scrollHeight;
    scrollToBottom();
  }

  endThought() {
    if (!this.thought || this.phase !== "Thinking") return;
    this.thought.querySelector("summary").textContent = `Thought for ${formatSeconds(this.phaseSeconds())}`;
  }

  addToolCall(call) {
    this.setPhase(`Running ${call.name || "tool"}`);
    const note = call.note || this.content.slice(this.stepStart).trim();
    if (this.content.length > this.stepStart) {
      this.content = this.content.slice(0, this.stepStart);
      this.scheduleMarkdown();
    }
    if (note && !this.stepNoted) this.timeline.appendChild(createNoteRow(note));
    this.stepNoted = true;
    this.timeline.appendChild(createToolCard(call));
    setWorkSummary(this.work, {}, true);
    this.showPeek(`${call.name || ""}  ${argPreview(call.arguments)}`);
    scrollToBottom();
  }

  addToolResult({ id, name, result }) {
    const card = this.timeline.querySelector(`[data-tool-id="${CSS.escape(id || "")}"]`);
    const toolName = name || (card && card.dataset.toolName) || "";
    if (card) {
      card.querySelector(".tool-state").textContent = "";
      const output = card.querySelector(".tool-res");
      output.classList.remove("hidden");
      output.textContent = result || "";
    }
    appendToolExtras(this.cards, { name: toolName, result });
    loadWorkspaceFiles();
    if (toolName.startsWith("sandbox_")) fetchSandboxStatus({ silent: true });
  }

  showPeek(text) {
    this.peek.textContent = text;
    this.syncPeek();
  }

  phaseSeconds() {
    return (Date.now() - this.phaseStart) / 1000;
  }

  paintRow() {
    const now = Date.now();
    const sec = this.phaseSeconds();
    this.tokenTimes = this.tokenTimes.filter((t) => now - t < 2000);
    const parts = [`<span class="live-dot" aria-hidden="true"></span><span class="live-phase">${escapeHtml(this.phase)}</span>`];
    if (this.phase === "Reading prompt" && this.progress && this.progress.total) {
      const { processed, total } = this.progress;
      parts.push(
        `<span class="meter" aria-hidden="true"><span class="meter-fill" style="width:${Math.min(100, (processed / total) * 100)}%"></span></span>` +
          `<span class="live-prog">${processed.toLocaleString()} / ${total.toLocaleString()}</span>`,
      );
    }
    if (this.phase === "Thinking" || this.phase.startsWith("Writing")) {
      const span = Math.min(2, sec);
      const rate = span >= 0.5 ? this.tokenTimes.length / span : 0;
      parts.push(
        `<span class="live-rate"><strong>${rate.toFixed(1)}</strong> tok/s</span>` +
          `<span class="live-tok">${this.tokens.toLocaleString()} tokens</span>`,
      );
    }
    const meta = [formatSeconds(sec)];
    if (this.stepLimit > 1) meta.push(`step ${this.step} of ${this.stepLimit}`);
    parts.push(`<span class="live-meta">${meta.join(" · ")}</span>`);
    this.row.innerHTML = parts.join("");
    if (this.thought && this.phase === "Thinking") {
      this.thought.querySelector("summary").textContent = `Thinking · ${formatSeconds(sec)}`;
    }
  }

  scheduleMarkdown() {
    if (this.paintQueued) return;
    this.paintQueued = true;
    const paint = () => {
      const started = performance.now();
      if (!this.body.firstElementChild) this.body.appendChild(document.createElement("div"));
      updateMarkdown(this.body.firstElementChild, this.content);
      this.syncPeek();
      scrollToBottom();
      this.paintCost = performance.now() - started;
      this.paintQueued = false;
    };
    if (this.paintCost > 8) setTimeout(paint, this.paintCost * 3);
    else requestAnimationFrame(paint);
  }

  stopClock() {
    clearInterval(this.timer);
    this.work.removeEventListener("toggle", this.syncPeek);
  }

  settle() {
    const metrics = this.metrics || {};
    const id = this.el.dataset.messageId;
    this.endThought();
    settleWebRequests(this.cards);
    this.el.messageContent = this.content;
    this.peek.classList.add("hidden");
    setWorkSummary(this.work, metrics);
    const role = this.el.querySelector(".msg-role");
    if (metrics.model && role) role.textContent = metrics.model;
    if (this.finished) {
      if (this.truncated) this.el.dataset.truncated = "true";
      else delete this.el.dataset.truncated;
    }
    const canContinue = this.finished && this.truncated;
    const detail = this.stopReason === "error" ? this.error : "";
    this.el.querySelector(".msg-resume").replaceWith(buildResumeRow(this.el, canContinue ? id : null, this.stopReason, detail));
    this.row.replaceWith(buildReplyFoot(this.el, { role: "assistant", id, metrics, content: this.content }));
  }
}
