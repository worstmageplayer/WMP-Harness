import { getActiveModelLabel, state } from "./state.js";
import { $, copyButton, escapeHtml, iconSvg } from "./dom.js";
import { formatSeconds } from "./format.js";
import { renderMarkdown } from "./markdown.js";
import { setDrawerTab } from "./layout.js";
import { parseSettingsPayload, putSettingsCard } from "./changes.js";
import { createHandoffCard, parseHandoffPayload } from "./merge.js";
import { renderCheckpointCard } from "./context.js";
import { continueMessage } from "./replies.js";
import { formatAttachmentMeta } from "./attachments.js";

export function renderMessages(messages, activeCompaction = null) {
  const container = $("#messages");
  container.innerHTML = "";
  state.activeCompaction = activeCompaction || null;

  if (!messages.length && !activeCompaction) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.innerHTML = `<p>${escapeHtml(getActiveModelLabel())}</p>`;
    container.appendChild(empty);
    return;
  }

  const coveredIds = new Set(activeCompaction?.covered_message_ids || []);
  const coveredMsgs = activeCompaction ? messages.filter((m) => coveredIds.has(m.id)) : [];
  const activeMsgs = activeCompaction ? messages.filter((m) => !coveredIds.has(m.id)) : messages;

  if (coveredMsgs.length > 0) {
    const group = document.createElement("details");
    group.className = "cx-history";
    group.innerHTML = `
      <summary>${coveredMsgs.length} compacted message${coveredMsgs.length === 1 ? "" : "s"}</summary>
      <div class="compacted-history-body"></div>
    `;
    const body = group.querySelector(".compacted-history-body");
    coveredMsgs.forEach((m) => body.appendChild(buildMessageNode(m)));
    container.appendChild(group);
  }

  if (activeCompaction) {
    container.appendChild(renderCheckpointCard(activeCompaction));
  }

  activeMsgs.forEach((m) => appendMessageNode(m));
  scrollToBottom();
}

function buildMessageNode(msg) {
  const el = document.createElement("div");
  el.className = `msg ${msg.role}`;
  if (msg.id) el.dataset.messageId = msg.id;
  if (msg.truncated) el.dataset.truncated = "true";
  el.messageContent = msg.content || "";

  if (msg.role !== "user") {
    const roleLabel = document.createElement("div");
    roleLabel.className = "msg-role";
    roleLabel.textContent = (msg.metrics && msg.metrics.model) || "";
    el.appendChild(roleLabel);
  }

  const bubble = document.createElement("div");
  bubble.className = "msg-bubble";

  if (msg.role === "user") {
    if (msg.attachments && msg.attachments.length) {
      const chips = document.createElement("div");
      chips.className = "msg-att-chips";
      msg.attachments.forEach((a) => {
        if (IMAGE_DATA.test(a.data || "")) {
          chips.appendChild(createImagePreview(a));
          return;
        }
        const c = document.createElement("span");
        c.className = "chip";
        const meta = formatAttachmentMeta(a);
        c.innerHTML = `${iconSvg("paperclip")}<span>${escapeHtml(a.name)}</span>${meta ? `<span class="chip-meta">${escapeHtml(meta)}</span>` : ""}`;
        chips.appendChild(c);
      });
      bubble.appendChild(chips);
    }
    if (msg.content) {
      const txt = document.createElement("div");
      txt.textContent = msg.content;
      bubble.appendChild(txt);
    }
  } else {
    bubble.appendChild(buildWork(msg));

    const peek = document.createElement("div");
    peek.className = "peek hidden";
    peek.setAttribute("aria-hidden", "true");
    bubble.appendChild(peek);

    const mdBody = document.createElement("div");
    mdBody.className = "md-body";
    if (msg.content) {
      mdBody.appendChild(renderMarkdown(msg.content));
    }
    bubble.appendChild(mdBody);

    const handoffWrap = document.createElement("div");
    handoffWrap.className = "handoff-cards";
    (msg.tool_events || []).forEach((ev) => appendToolExtras(handoffWrap, ev));
    bubble.appendChild(handoffWrap);
    bubble.appendChild(
      buildResumeRow(
        el,
        msg.truncated ? msg.id : null,
        msg.truncated ? msg.stop_reason : null,
        (msg.metrics && msg.metrics.error) || "",
      ),
    );
  }

  el.appendChild(bubble);
  el.appendChild(msg.role === "user" ? buildUserActions(el, msg) : buildReplyFoot(el, msg));
  return el;
}

export const IMAGE_DATA = /^data:image\/(png|jpeg);base64,[A-Za-z0-9+/=]+$/;

function createImagePreview(a) {
  const width = Number(a.width) || 320;
  const height = Number(a.height) || 240;
  const scale = Math.min(1, 320 / width, 240 / height);
  const img = document.createElement("img");
  img.className = "msg-image";
  img.width = Math.max(1, Math.round(width * scale));
  img.height = Math.max(1, Math.round(height * scale));
  img.alt = a.name;
  img.src = a.data;
  return img;
}

export function appendMessageNode(msg) {
  const container = $("#messages");
  const empty = container.querySelector(".empty-state");
  if (empty) empty.remove();

  const el = buildMessageNode(msg);
  container.appendChild(el);
  return el;
}

export function appendToolExtras(handoffWrap, ev) {
  const handoff = parseHandoffPayload(ev);
  if (handoff) handoffWrap.appendChild(createHandoffCard(handoff));
  const settingsRef = parseSettingsPayload(ev);
  if (settingsRef) {
    const known = state.settingChanges[settingsRef.change_id];
    putSettingsCard(handoffWrap, known || { id: settingsRef.change_id, status: settingsRef.status }, !known);
  }
}

function buildWork(msg) {
  const work = document.createElement("details");
  work.className = "work";
  work.innerHTML = `<summary><span class="work-label"></span><span class="work-meta"></span></summary><div class="tl"></div>`;
  const tl = work.querySelector(".tl");
  const events = msg.tool_events || [];
  const steps = msg.metrics && Array.isArray(msg.metrics.steps) ? msg.metrics.steps : null;
  if (steps) {
    const byId = new Map(events.map((ev) => [ev.id, ev]));
    steps.forEach((st) => {
      if (st.thinking) tl.appendChild(createThoughtRow(st.thinking, st.thinking_sec));
      if (st.note) tl.appendChild(createNoteRow(st.note));
      (st.tools || []).forEach((id) => {
        const ev = byId.get(id);
        if (ev) tl.appendChild(createToolCard(ev));
      });
    });
  } else {
    if (msg.thinking) tl.appendChild(createThoughtRow(msg.thinking, msg.metrics && msg.metrics.thinking_sec));
    events.forEach((ev) => {
      if (ev.note) tl.appendChild(createNoteRow(ev.note));
      tl.appendChild(createToolCard(ev));
    });
  }
  setWorkSummary(work, msg.metrics || {});
  return work;
}

export function setWorkSummary(work, m, live = false) {
  const tools = work.querySelectorAll(".tl > .tool-card").length;
  const thoughts = work.querySelectorAll(".tl > .tl-think").length;
  const label = work.querySelector(".work-label");
  const meta = work.querySelector(".work-meta");
  work.classList.toggle("hidden", !live && !tools && !thoughts);
  const toolText = tools ? `${tools} tool call${tools === 1 ? "" : "s"}` : "";
  if (live) {
    label.textContent = "Working";
    meta.textContent = toolText;
    return;
  }
  const wall = m.run && m.run.wall_sec;
  if (tools) {
    label.textContent = wall ? `Worked for ${formatSeconds(wall)}` : "Worked";
    meta.textContent = [toolText, m.thinking_sec ? `thought ${formatSeconds(m.thinking_sec)}` : ""].filter(Boolean).join(" · ");
  } else {
    label.textContent = m.thinking_sec ? `Thought for ${formatSeconds(m.thinking_sec)}` : "Thought";
    meta.textContent = "";
  }
}

export function createThoughtRow(text, sec) {
  const row = document.createElement("details");
  row.className = "tl-think";
  row.innerHTML = `<summary></summary><div class="think-content"></div>`;
  row.querySelector("summary").textContent = sec ? `Thought for ${formatSeconds(sec)}` : "Thought";
  row.querySelector(".think-content").append(text);
  return row;
}

export function createNoteRow(text) {
  const p = document.createElement("p");
  p.className = "tl-note";
  p.textContent = text;
  return p;
}

export function argPreview(args) {
  if (!args || typeof args !== "object") return "";
  for (const k of ["path", "file", "filename", "url", "query", "command", "name"]) {
    if (typeof args[k] === "string" && args[k].trim()) return args[k].trim();
  }
  const text = Object.values(args).find((v) => typeof v === "string" && v.trim());
  if (text) return text.split("\n").find((l) => l.trim()).trim();
  const json = JSON.stringify(args);
  return json === "{}" ? "" : json;
}

const STOP_TEXT = {
  length: "Stopped at the output limit",
  max_tool_steps: "Paused at the tool step limit",
  stopped: "Stopped",
  interrupted: "Interrupted",
  error: "Generation failed",
};

export function buildResumeRow(el, messageId, reason, detail = "") {
  const row = document.createElement("div");
  row.className = "msg-resume";
  if (!reason) {
    row.classList.add("hidden");
    return row;
  }
  if (reason === "error") row.classList.add("error");
  if (messageId) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "btn";
    b.innerHTML = `${iconSvg("play")}<span>Continue</span>`;
    b.onclick = () => continueMessage(el, messageId);
    row.appendChild(b);
  }
  const why = document.createElement("span");
  why.className = "msg-resume-why";
  why.innerHTML = iconSvg(reason === "max_tool_steps" ? "pause" : "circle-alert");
  why.append(detail || STOP_TEXT[reason] || STOP_TEXT.length);
  row.appendChild(why);
  return row;
}

export function buildLiveRow() {
  const row = document.createElement("div");
  row.className = "msg-live";
  row.setAttribute("role", "status");
  return row;
}

export function createToolCard(ev) {
  const details = document.createElement("details");
  details.className = "tool-card";
  details.dataset.toolId = ev.id || "";
  details.dataset.toolName = ev.name || "";
  const done = ev.result !== undefined;
  details.innerHTML = `
    <summary><span class="tool-name"></span><span class="tool-arg"></span><span class="tool-state">${done ? "" : "Running"}</span></summary>
    <div class="tool-card-body">
      <pre class="tool-pre tool-args"></pre>
      <pre class="tool-pre tool-res ${done ? "" : "hidden"}"></pre>
    </div>
  `;
  details.querySelector(".tool-name").textContent = ev.name || "";
  details.querySelector(".tool-arg").textContent = argPreview(ev.arguments);
  details.querySelector(".tool-args").textContent = JSON.stringify(ev.arguments || {}, null, 2);
  if (done) details.querySelector(".tool-res").textContent = ev.result;
  return details;
}

function replyStats(m) {
  const n = (v) => Number(v || 0).toLocaleString();
  const run = m.run;
  const tokens = run ? run.tokens : m.completion_tokens;
  const tps = run && run.gen_sec ? Math.round((run.tokens / run.gen_sec) * 10) / 10 : m.gen_tps;
  const secs = run ? run.wall_sec : m.elapsed_sec;
  return {
    main: `<strong>${tps || 0}</strong> tok/s · ${n(tokens)} tokens · ${formatSeconds(secs || 0)}`,
    more: `prompt ${n(m.prompt_tps)} tok/s · ${n(Number(m.prompt_tokens || 0) + Number(m.cached_tokens || 0))} in · ${m.ttft_sec || 0} s first token`,
  };
}

function buildUserActions(el, msg) {
  const bar = document.createElement("div");
  bar.className = "msg-actions";
  bar.appendChild(copyButton(() => msg.content || ""));
  return bar;
}

export function buildReplyFoot(el, msg) {
  const wrap = document.createElement("div");
  wrap.className = "reply-foot";
  const bar = document.createElement("div");
  bar.className = "foot";
  bar.appendChild(
    copyButton(() => el.messageContent || ""),
  );
  const more = document.createElement("div");
  more.className = "stats-more";
  const m = msg.metrics || {};
  if (m.completion_tokens || (m.run && m.run.tokens)) {
    const stats = replyStats(m);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn-link stats";
    btn.setAttribute("aria-expanded", "false");
    btn.innerHTML = stats.main;
    more.textContent = stats.more;
    btn.onclick = () => {
      const open = more.classList.toggle("open");
      btn.setAttribute("aria-expanded", String(open));
    };
    bar.appendChild(btn);
  }
  wrap.append(bar, more);
  return wrap;
}

function isNearBottom() {
  const m = $("#messages");
  return m.scrollHeight - m.scrollTop - m.clientHeight < 60;
}

export function scrollToBottom(force = false) {
  const m = $("#messages");
  if (force || state.stickToBottom !== false) {
    m.scrollTop = m.scrollHeight;
    state.stickToBottom = true;
  }
  const jump = $("#btn-jump-latest");
  if (jump) jump.classList.toggle("hidden", state.stickToBottom !== false);
}

export function initScrollFollow() {
  const m = $("#messages");
  const jump = $("#btn-jump-latest");
  m.addEventListener("scroll", () => {
    state.stickToBottom = isNearBottom();
    if (jump) jump.classList.toggle("hidden", state.stickToBottom);
  });
  if (jump) jump.onclick = () => scrollToBottom(true);
  const status = $("#btn-model-status");
  if (status) {
    status.onclick = () => {
      const d = $("#harness-drawer");
      d.classList.remove("collapsed");
      state.drawerVisible = true;
      $("#btn-toggle-drawer").classList.add("active");
      setDrawerTab("model");
    };
  }
}
