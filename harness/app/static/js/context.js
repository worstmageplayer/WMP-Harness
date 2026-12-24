import { getActiveModelLabel, state } from "./state.js";
import { $, escapeHtml, iconSvg } from "./dom.js";
import { showToast } from "./toast.js";
import { extractErrorDetail, postJson } from "./api.js";
import { formatTokShort, tokText } from "./format.js";
import { compactModal, renderCompactModalHeaderAndBreakdown } from "./compact.js";
import { renderMessages } from "./messages.js";

let usageSeq = 0;
let usageTimer = null;

export function contextSeverityClass(pct) {
  if (pct > 85) return "danger";
  if (pct >= 65) return "warn";
  return "";
}

export const COMPACT_LEVEL_LABELS = {
  preserve_intent: "Preserve intent",
  standard: "Standard",
  vague: "Vague",
  discard: "Discard",
};

export function compactLevelTag(level) {
  const lvl = COMPACT_LEVEL_LABELS[level] ? level : "standard";
  return `<span class="cx-tag lv-${lvl}">${COMPACT_LEVEL_LABELS[lvl]}</span>`;
}

export function compactSavedText(before, after) {
  const saved = before - after;
  if (saved < 0) return `${tokText(-saved)} larger`;
  return `${before > 0 ? Math.round((saved / before) * 100) : 0}% smaller`;
}

export function formatTurnRange(indices) {
  const sorted = [...new Set(indices || [])].sort((a, b) => a - b);
  const parts = [];
  sorted.filter((i) => i > 0).forEach((i) => {
    const last = parts[parts.length - 1];
    if (last && last[1] === i - 1) last[1] = i;
    else parts.push([i, i]);
  });
  const single = parts.length === 1 && parts[0][0] === parts[0][1];
  const range = parts.map(([a, b]) => (a === b ? `${a}` : `${a}–${b}`)).join(", ");
  return [sorted[0] === 0 ? "Memory" : "", range ? `${single ? "Message" : "Messages"} ${range}` : ""].filter(Boolean).join(" · ");
}

export function compactTurnHtml(t) {
  const role = t.role === "memory" ? "memory" : t.role === "assistant" ? "assistant" : "user";
  const name = role === "memory" ? "Memory" : role === "assistant" ? getActiveModelLabel() : "You";
  const atts = (Array.isArray(t.attachments) ? t.attachments : [])
    .map((a) => `<span class="chip">${iconSvg("paperclip")}${escapeHtml(a.name)} <span class="chip-meta">${tokText(a.tokens)}</span></span>`)
    .join("");
  return `
    <div class="cx-turn">
      <div class="cx-turn-head">
        <span class="cx-turn-num">${t.turn_index || ""}</span>
        <span class="cx-turn-role ${role}">${escapeHtml(name)}</span>
        <span class="cx-tok">${tokText(t.tokens)}</span>
      </div>
      ${atts ? `<div class="cx-turn-atts">${atts}</div>` : ""}
      <div class="cx-turn-text">${escapeHtml(t.content || "(empty)")}</div>
    </div>
  `;
}

export function renderContextMeter(usage) {
  const pill = $("#btn-context-meter");
  const bar = $("#context-meter-bar");
  const text = $("#context-meter-text");
  if (!pill || !bar || !text || !usage) return;

  const used = Number(usage.used_tokens || 0);
  const nCtx = Math.max(1, Number(usage.n_ctx || 32768));
  const pct = Number(usage.percent || 0);
  const sev = contextSeverityClass(pct);

  pill.className = sev ? `btn-link ctx-btn ${sev}` : "btn-link ctx-btn";
  bar.style.width = `${Math.min(100, Math.max(0, pct))}%`;
  text.textContent = `${formatTokShort(used)} / ${formatTokShort(nCtx)} context`;
  pill.title = `${used.toLocaleString()} / ${nCtx.toLocaleString()} tokens (${pct.toFixed(1)}% · ${
    usage.exact ? "exact llama.cpp tokenizer" : "estimated"
  }). Click to inspect & compact.`;
}

export async function refreshContextUsage() {
  if (!state.activeConvId || state.shuttingDown) return null;
  const reqSeq = ++usageSeq;
  try {
    const res = await postJson(`/api/conversations/${state.activeConvId}/context`, {
      system_prompt: $("#system-prompt-input")?.value ?? "",
      enabled_tools: [...state.enabledTools],
      draft_text: $("#prompt-input")?.value ?? "",
      draft_attachments: state.attachments.map(({ data, ...rest }) => rest),
    });
    if (!res.ok) return null;
    const data = await res.json();
    if (reqSeq !== usageSeq) return data;
    state.contextUsage = data;
    renderContextMeter(data);
    if (compactModal.open) {
      renderCompactModalHeaderAndBreakdown();
    }
    return data;
  } catch {
    return null;
  }
}

export function scheduleContextUsageRefresh(delayMs = 260) {
  if (usageTimer) {
    clearTimeout(usageTimer);
  }
  usageTimer = setTimeout(() => {
    usageTimer = null;
    refreshContextUsage();
  }, delayMs);
}

export function renderCheckpointCard(compaction) {
  const card = document.createElement("div");
  card.className = "cx-card";

  const before = Number(compaction.tokens_before || 0);
  const after = Number(compaction.tokens_after || 0);
  const sections = Array.isArray(compaction.sections) ? compaction.sections : [];
  const discarded = Array.isArray(compaction.discarded) ? compaction.discarded : [];

  const rows = sections.map(
    (sec) => `
      <div class="cx-sec">
        <div class="cx-sec-head"><span class="cx-title">${escapeHtml(sec.title || "Topic")}</span>${compactLevelTag(sec.level)}</div>
        <div class="cx-sec-text">${escapeHtml(sec.content || "")}</div>
      </div>`
  );
  if (!sections.length && compaction.summary_markdown) {
    rows.push(`<div class="cx-sec"><div class="cx-sec-text">${escapeHtml(compaction.summary_markdown)}</div></div>`);
  }
  discarded.forEach((d) => {
    rows.push(`<div class="cx-sec off"><div class="cx-sec-head"><span class="cx-title">${escapeHtml(d.title || "Topic")}</span>${compactLevelTag("discard")}</div></div>`);
  });

  card.innerHTML = `
    <div class="cx-card-head">
      ${iconSvg("layers")}
      <span class="cx-title">Compacted</span>
      <span class="cx-card-stats">${before.toLocaleString()} → ${tokText(after)} <span class="cx-saved${after > before ? " more" : ""}">${compactSavedText(before, after)}</span></span>
      <button type="button" id="btn-undo-compaction" class="btn">${iconSvg("rotate-ccw")}<span>Undo</span></button>
    </div>
    ${rows.length ? `<details><summary>Summary</summary><div class="cx-secs-list">${rows.join("")}</div></details>` : ""}
  `;

  card.querySelector("#btn-undo-compaction").onclick = undoActiveCompaction;
  return card;
}

async function undoActiveCompaction() {
  if (!state.activeConvId) return;
  const btn = $("#btn-undo-compaction");
  if (btn) {
    btn.disabled = true;
  }
  try {
    const res = await postJson(`/api/conversations/${state.activeConvId}/compact/undo`, {
      system_prompt: $("#system-prompt-input")?.value ?? "",
      enabled_tools: [...state.enabledTools],
      draft_text: $("#prompt-input")?.value ?? "",
      draft_attachments: state.attachments || [],
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(extractErrorDetail(data, `HTTP ${res.status}`));
    }
    const conv = data.conversation || {};
    state.activeCompaction = conv.active_compaction || null;
    state.settingChanges = conv.setting_changes || {};
    renderMessages(conv.messages || [], state.activeCompaction);
    if (data.context) {
      state.contextUsage = data.context;
      renderContextMeter(data.context);
    } else {
      await refreshContextUsage();
    }
    showToast("Compaction undone.", "ok");
  } catch (err) {
    showToast(`Undo failed: ${err.message}`, "err", 5000);
    if (btn) btn.disabled = false;
  }
}
