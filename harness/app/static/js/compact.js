import { state } from "./state.js";
import { $, closeModal, escapeHtml, iconSvg, onModalDismiss, openModal } from "./dom.js";
import { extractErrorDetail, postJson } from "./api.js";
import { tokText } from "./format.js";
import {
  COMPACT_LEVEL_LABELS,
  compactLevelTag,
  compactSavedText,
  compactTurnHtml,
  contextSeverityClass,
  formatTurnRange,
  refreshContextUsage,
  renderContextMeter,
} from "./context.js";
import { renderMessages } from "./messages.js";

export const compactModal = {
  open: false,
  step: 1,
  fullConvOpen: false,
  analyzing: false,
  previewing: false,
  applying: false,
  offlineError: null,
  request: null,
  threads: [],
  questions: [],
  answers: {},
  customInstructions: "",
  expandedThreadIds: new Set(),
  preview: null,
  editedSections: [],
};

const COMPACT_BULK_LEVELS = {
  "#btn-bulk-model-picks": (th) => th.recommended_level || "standard",
  "#btn-bulk-all-preserve": () => "preserve_intent",
  "#btn-bulk-all-standard": () => "standard",
};

const COMPACT_BREAKDOWN_META = [
  { key: "system_prompt", label: "System" },
  { key: "tool_schemas", label: "Tools" },
  { key: "compacted_memory", label: "Memory" },
  { key: "messages", label: "Messages" },
  { key: "attachments", label: "Attachments" },
  { key: "draft", label: "Draft" },
];

export function renderCompactModalHeaderAndBreakdown() {
  const usage = state.contextUsage;
  if (!usage) return;

  const used = Number(usage.used_tokens || 0);
  const nCtx = Math.max(1, Number(usage.n_ctx || 32768));
  const pct = Number(usage.percent || 0);
  const sev = contextSeverityClass(pct);
  const bd = usage.breakdown || {};

  $("#compact-modal-token-badge").innerHTML = `<strong>${usage.exact ? "" : "~"}${used.toLocaleString()}</strong> / ${nCtx.toLocaleString()} tokens <span class="cx-pct ${sev}">${pct.toFixed(1)}%</span>`;

  const shown = COMPACT_BREAKDOWN_META.map((meta) => ({ ...meta, val: Number(bd[meta.key] || 0) })).filter((m) => m.val > 0);
  $("#compact-breakdown-bar").innerHTML = shown
    .map((m) => `<i class="ctx-${m.key}" style="width:${(m.val / Math.max(nCtx, used)) * 100}%"></i>`)
    .join("");
  $("#compact-breakdown-legend").innerHTML = [...shown, { key: "free", label: "Free", val: Math.max(0, nCtx - used) }]
    .map((m) => `<span><i class="ctx-${m.key}"></i>${m.label} <b>${m.val.toLocaleString()}</b></span>`)
    .join("");

  renderFullConversationDrawer();
}

function renderFullConversationDrawer() {
  const turns = (state.contextUsage && state.contextUsage.active_turns) || [];
  $("#compact-full-conv-list").innerHTML = turns.map(compactTurnHtml).join("");
}

function setCompactMessagesOpen(open) {
  compactModal.fullConvOpen = open;
  $("#compact-full-conv-drawer").classList.toggle("hidden", !open);
  const btn = $("#btn-toggle-full-conv");
  btn.textContent = open ? "Hide messages" : "Show messages";
  btn.setAttribute("aria-expanded", String(open));
}

function runCompactClock(el) {
  const secs = el.querySelector(".cx-secs");
  const startedAt = Date.now();
  const tick = () => {
    secs.textContent = `${Math.floor((Date.now() - startedAt) / 1000)} s`;
  };
  tick();
  el.classList.remove("hidden");
  const timer = setInterval(tick, 1000);
  return () => {
    clearInterval(timer);
    el.classList.add("hidden");
  };
}

function setCompactModalStep(stepNum) {
  compactModal.step = stepNum;
  $("#compact-step-1").classList.toggle("hidden", stepNum !== 1);
  $("#compact-step-2").classList.toggle("hidden", stepNum !== 2);
  $("#compact-step1-footer").classList.toggle("hidden", stepNum !== 1);
  $("#compact-step2-footer").classList.toggle("hidden", stepNum !== 2);
  $("#compact-usage").classList.toggle("hidden", stepNum !== 1);
}

function setCompactFootStatus(id, text, isError = false) {
  const el = $(id);
  el.className = isError ? "cx-foot-status error" : "cx-foot-status";
  el.textContent = text;
  if (isError) el.insertAdjacentHTML("afterbegin", iconSvg("circle-alert"));
}

async function postCompact(step, body, request) {
  const res = await postJson(`/api/conversations/${state.activeConvId}/compact/${step}`, body, { signal: request.signal });
  const data = await res.json().catch(() => {
    throw new Error("The harness stopped answering");
  });
  if (res.ok && !data.failed) return data;
  const err = new Error(extractErrorDetail(data, `HTTP ${res.status}`));
  err.status = data.failed || res.status;
  throw err;
}

async function openCompactModal() {
  if (!state.activeConvId) return;
  const cm = compactModal;
  const request = new AbortController();
  cm.request?.abort();
  cm.request = request;
  cm.open = true;
  cm.step = 1;
  cm.fullConvOpen = false;
  cm.analyzing = false;
  cm.previewing = false;
  cm.applying = false;
  cm.offlineError = null;
  cm.threads = [];
  cm.questions = [];
  cm.answers = {};
  cm.customInstructions = "";
  cm.expandedThreadIds = new Set();
  cm.preview = null;
  cm.editedSections = [];

  $("#compact-custom-instructions").value = "";
  setCompactMessagesOpen(false);
  setCompactModalStep(1);
  $("#compact-step1-content").classList.add("hidden");
  updateCompactTriageSummary();

  $("#compact-offline-notice").classList.add("hidden");
  $("#compact-empty-notice").classList.add("hidden");
  openModal("#compact-modal");

  const usage = await refreshContextUsage();
  if (request.signal.aborted) return;
  if (usage) state.contextUsage = usage;
  renderCompactModalHeaderAndBreakdown();

  const turns = (state.contextUsage && state.contextUsage.active_turns) || [];
  $("#btn-toggle-full-conv").classList.toggle("invisible", !turns.length);
  if (!turns.length) {
    $("#compact-empty-notice").classList.remove("hidden");
    $("#compact-step-1").classList.add("hidden");
    $("#compact-step-2").classList.add("hidden");
    $("#compact-step1-footer").classList.add("hidden");
    $("#compact-step2-footer").classList.add("hidden");
    return;
  }

  setCompactModalStep(1);
  await runPass1Analyze();
}

export function closeCompactModal() {
  compactModal.request?.abort();
  compactModal.open = false;
  closeModal("#compact-modal");
}

function updateCompactTriageSummary() {
  const cm = compactModal;
  const threads = cm.threads || [];
  const sum = (list) => list.reduce((acc, th) => acc + Number(th.source_tokens || 0), 0);
  const kept = threads.filter((th) => th.level !== "discard");
  const dropped = threads.filter((th) => th.level === "discard");

  setCompactFootStatus("#compact-triage-summary", "");
  if (threads.length && !cm.analyzing) {
    $("#compact-triage-summary").innerHTML = `
      <span>${kept.length} summarised <b>${tokText(sum(kept))}</b></span>
      <span>${dropped.length} discarded <b>${tokText(sum(dropped))}</b></span>
    `;
  }
  $("#btn-compact-reanalyze").classList.toggle("invisible", !threads.length);
  $("#btn-compact-preview").disabled = cm.analyzing || threads.length === 0;
}

function showCompactGhosts(levelFor) {
  document.querySelectorAll("#compact-threads-list .cx-topic").forEach((row, i) => {
    const ghost = levelFor ? levelFor(compactModal.threads[i]) : null;
    row.querySelectorAll(".cx-levels button").forEach((b) => b.classList.toggle("ghost", b.dataset.level === ghost));
  });
}

function renderCompactStep1() {
  const listEl = $("#compact-threads-list");
  const threads = compactModal.threads || [];
  const activeTurns = (state.contextUsage && state.contextUsage.active_turns) || [];
  const turnMap = new Map(activeTurns.map((t) => [t.turn_index, t]));

  listEl.innerHTML = "";
  threads.forEach((th) => {
    const row = document.createElement("div");
    const setLevel = (lvl) => {
      th.level = lvl;
      row.className = lvl === "discard" ? "cx-topic off" : "cx-topic";
      row.querySelectorAll(".cx-levels button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.level === lvl)));
    };
    const shared = (th.shared_turn_indices || []).length;
    const turns = (th.turn_indices || []).map((idx) => turnMap.get(idx)).filter(Boolean);

    row.innerHTML = `
      <div class="cx-topic-info">
        <div class="cx-topic-head"><span class="cx-title">${escapeHtml(th.title)}</span><span class="cx-tok">${tokText(th.source_tokens)}</span></div>
        <p class="cx-gist">${escapeHtml(th.gist || "")}</p>
        ${th.superseded_note ? compactNote(`Superseded: ${th.superseded_note}`) : ""}
        ${th.unread ? compactNote("The model's topic list couldn't be read. Re-analyse to try again.") : ""}
      </div>
      <div class="cx-topic-pick">
        <div class="cx-levels" role="group" aria-label="Level for ${escapeHtml(th.title)}">${Object.entries(COMPACT_LEVEL_LABELS)
          .map(([lvl, label]) => `<button type="button" class="lv-${lvl}" data-level="${lvl}">${label}</button>`)
          .join("")}</div>
        <p class="cx-reason">Suggested ${compactLevelTag(th.recommended_level)}${th.reason ? ` · ${escapeHtml(th.reason)}` : ""}</p>
      </div>
      <details class="cx-topic-turns">
        <summary>${formatTurnRange(th.turn_indices)}${shared ? ` · ${shared} shared with another topic` : ""}</summary>
        <div class="cx-turns">${turns.map(compactTurnHtml).join("")}</div>
      </details>
    `;
    setLevel(th.level || "standard");

    row.querySelectorAll(".cx-levels button").forEach((btn) => {
      btn.onclick = () => {
        setLevel(btn.dataset.level);
        updateCompactTriageSummary();
      };
    });
    const details = row.querySelector("details");
    details.open = compactModal.expandedThreadIds.has(th.id);
    details.ontoggle = () => {
      if (details.open) compactModal.expandedThreadIds.add(th.id);
      else compactModal.expandedThreadIds.delete(th.id);
    };

    listEl.appendChild(row);
  });

  const qBlock = $("#compact-questions-block");
  const qList = $("#compact-questions-list");
  const questions = compactModal.questions || [];
  if (questions.length > 0) {
    qBlock.classList.remove("hidden");
    qList.innerHTML = "";
    questions.forEach((q) => {
      const row = document.createElement("div");
      row.className = "field";
      const inputId = `compact-q-input-${q.id}`;
      row.innerHTML = `
        <label class="label" for="${escapeHtml(inputId)}">${escapeHtml(q.question)}</label>
        <input type="text" id="${escapeHtml(inputId)}" class="input" placeholder="Optional" />
      `;
      const inp = row.querySelector("input");
      inp.value = compactModal.answers[q.id] || "";
      inp.oninput = (ev) => {
        compactModal.answers[q.id] = ev.target.value;
      };
      qList.appendChild(row);
    });
  } else {
    qBlock.classList.add("hidden");
    qList.innerHTML = "";
  }

  updateCompactTriageSummary();
}

async function runPass1Analyze() {
  if (!state.activeConvId || compactModal.analyzing) return;
  const cm = compactModal;
  const request = cm.request;
  cm.analyzing = true;
  cm.offlineError = null;
  setCompactModalStep(1);

  $("#compact-offline-notice").classList.add("hidden");
  const stopClock = runCompactClock($("#compact-step1-loading"));
  $("#compact-step1-content").classList.add("hidden");
  $("#btn-compact-reanalyze").disabled = true;
  updateCompactTriageSummary();

  try {
    const data = await postCompact("analyze", {
      system_prompt: $("#system-prompt-input")?.value ?? "",
      enabled_tools: [...state.enabledTools],
      draft_text: $("#prompt-input")?.value ?? "",
      draft_attachments: state.attachments || [],
      custom_instructions: $("#compact-custom-instructions")?.value ?? cm.customInstructions ?? "",
    }, request);

    if (data.context) {
      state.contextUsage = data.context;
      renderContextMeter(data.context);
      renderCompactModalHeaderAndBreakdown();
    }

    cm.threads = (data.threads || []).map((t) => ({
      ...t,
      level: t.recommended_level || "standard",
    }));
    cm.questions = data.questions || [];
    cm.expandedThreadIds = new Set();

    $("#compact-step1-content").classList.remove("hidden");
    renderCompactStep1();
  } catch (err) {
    if (request.signal.aborted) return;
    cm.offlineError = err.status === 503 ? err.message : null;
    cm.threads = [];
    $("#compact-offline-detail").textContent = cm.offlineError || `Couldn't analyse this chat. ${err.message}`;
    $("#compact-offline-notice").classList.remove("hidden");
  } finally {
    stopClock();
    if (cm.request === request) {
      cm.analyzing = false;
      $("#btn-compact-reanalyze").disabled = false;
      updateCompactTriageSummary();
    }
  }
}

function renderCompactStep2(preview) {
  const statsEl = $("#compact-preview-stats");
  const sectionsEl = $("#compact-preview-sections");
  const discardedEl = $("#compact-preview-discarded");

  const before = Number(preview.tokens_before || 0);
  const after = Number(preview.tokens_after || 0);

  const threads = compactModal.threads || [];
  const sections = compactModal.editedSections || [];
  const discarded = Array.isArray(preview.discarded) ? preview.discarded : [];
  const sourceTokens = new Map(threads.map((th) => [th.id, Number(th.source_tokens || 0)]));
  const scale = Math.max(1, before, after);
  const bar = (label, total, parts) => {
    const partsTotal = Math.max(1, parts.reduce((acc, p) => acc + p.tokens, 0));
    return `
      <span>${label}</span>
      <div class="cx-bar">${parts
        .filter((p) => p.tokens > 0)
        .map((p) => `<i class="lv-${p.level}" style="width:${((p.tokens / partsTotal) * total * 100) / scale}%"></i>`)
        .join("")}</div>
      <b>${tokText(total)}</b>
    `;
  };

  statsEl.className = "cx-delta";
  statsEl.innerHTML = `
    <strong class="cx-saved${after > before ? " more" : ""}">${compactSavedText(before, after)}</strong>
    <div class="cx-delta-bars">
      ${bar("Before", before, threads.map((th) => ({ level: th.level, tokens: Number(th.source_tokens || 0) })))}
      ${bar("After", after, sections.map((sec) => ({ level: sec.level || "standard", tokens: Number(sec.tokens || 0) })))}
    </div>
  `;

  sectionsEl.innerHTML = sections.length ? "" : `<p class="cx-center">Every topic is discarded. The model will start fresh.</p>`;
  sections.forEach((sec, idx) => {
    const source = sourceTokens.get(sec.id);
    const row = document.createElement("div");
    row.className = "cx-sec";
    row.innerHTML = `
      <div class="cx-sec-head">
        <span class="cx-title">${escapeHtml(sec.title || "Topic")}</span>
        ${compactLevelTag(sec.level)}
        <span class="cx-tok">${source ? `${source.toLocaleString()} → ` : ""}${tokText(sec.tokens)}</span>
      </div>
      ${sec.left_out ? compactNote("The model left this topic out. Only its description is kept.") : ""}
      <textarea class="cx-edit" rows="4" aria-label="Summary of ${escapeHtml(sec.title || "Topic")}"></textarea>
    `;
    const ta = row.querySelector("textarea");
    ta.value = sec.content || "";
    ta.oninput = (ev) => {
      compactModal.editedSections[idx].content = ev.target.value;
    };
    sectionsEl.appendChild(row);
  });

  discardedEl.classList.toggle("hidden", !discarded.length);
  discardedEl.innerHTML = discarded
    .map(
      (d) => `
        <div class="cx-sec off">
          <div class="cx-sec-head"><span class="cx-title">${escapeHtml(d.title || "Topic")}</span>${compactLevelTag("discard")}<span class="cx-tok">${tokText(d.source_tokens)}</span></div>
        </div>`
    )
    .join("");
}

function compactNote(text) {
  return `<p class="cx-note">${iconSvg("alert-triangle")}<span>${escapeHtml(text)}</span></p>`;
}

async function runPass2Preview() {
  const cm = compactModal;
  if (!state.activeConvId || cm.previewing || !cm.threads.length) return;
  const request = cm.request;

  cm.previewing = true;
  cm.customInstructions = $("#compact-custom-instructions")?.value ?? "";
  setCompactModalStep(2);

  setCompactFootStatus("#compact-apply-status", "");
  const stopClock = runCompactClock($("#compact-step2-loading"));
  $("#compact-step2-content").classList.add("hidden");
  $("#btn-compact-back").disabled = true;
  $("#btn-compact-apply").disabled = true;
  let ok = false;

  try {
    const data = await postCompact("preview", {
      threads: cm.threads.map((th) => ({
        id: th.id,
        title: th.title,
        gist: th.gist || "",
        turn_indices: th.turn_indices || [],
        level: th.level || "standard",
        source_tokens: th.source_tokens ?? null,
      })),
      answers: cm.answers || {},
      questions: cm.questions || [],
      custom_instructions: cm.customInstructions || "",
      system_prompt: $("#system-prompt-input")?.value ?? "",
      enabled_tools: [...state.enabledTools],
    }, request);

    cm.preview = data;
    cm.editedSections = (data.sections || []).map((s) => ({ ...s }));
    $("#compact-step2-content").classList.remove("hidden");
    renderCompactStep2(data);
    ok = true;
  } catch (err) {
    if (request.signal.aborted) return;
    setCompactModalStep(1);
    setCompactFootStatus("#compact-triage-summary", `Couldn't write the summary. ${err.message}`, true);
  } finally {
    stopClock();
    if (cm.request === request) {
      cm.previewing = false;
      $("#btn-compact-back").disabled = false;
      $("#btn-compact-apply").disabled = !ok;
    }
  }
}

async function applyCompactionFromModal() {
  const cm = compactModal;
  if (!state.activeConvId || cm.applying || !cm.preview) return;
  const convId = state.activeConvId;
  const request = cm.request;

  cm.applying = true;
  const applyBtn = $("#btn-compact-apply");
  const backBtn = $("#btn-compact-back");
  applyBtn.disabled = true;
  backBtn.disabled = true;
  setCompactFootStatus("#compact-apply-status", "Applying");

  try {
    const res = await postJson(`/api/conversations/${state.activeConvId}/compact/apply`, {
      sections: cm.editedSections.map((s) => ({
        id: s.id || "",
        title: s.title || "Topic",
        level: s.level || "standard",
        content: s.content || "",
      })),
      discarded: cm.preview.discarded || [],
      covered_message_ids: cm.preview.covered_message_ids,
      tokens_before: cm.preview.tokens_before,
      system_prompt: $("#system-prompt-input")?.value ?? "",
      enabled_tools: [...state.enabledTools],
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(extractErrorDetail(data, `HTTP ${res.status}`));
    }

    if (state.activeConvId !== convId) return;
    const conv = data.conversation || {};
    state.activeCompaction = conv.active_compaction || data.compaction || null;
    state.settingChanges = conv.setting_changes || {};
    renderMessages(conv.messages || [], state.activeCompaction);
    if (data.context) {
      state.contextUsage = data.context;
      renderContextMeter(data.context);
    } else {
      await refreshContextUsage();
    }

    if (cm.request === request) closeCompactModal();
  } catch (err) {
    if (cm.request === request) setCompactFootStatus("#compact-apply-status", `Couldn't apply it. ${err.message}`, true);
  } finally {
    if (cm.request === request) {
      cm.applying = false;
      applyBtn.disabled = false;
      backBtn.disabled = false;
    }
  }
}

export function initCompact() {
  $("#btn-context-meter").onclick = openCompactModal;
  $("#btn-open-compact").onclick = openCompactModal;
  $("#btn-compact-close").onclick = closeCompactModal;
  onModalDismiss("#compact-modal", closeCompactModal);
  $("#btn-toggle-full-conv").onclick = () => setCompactMessagesOpen(!compactModal.fullConvOpen);
  $("#btn-compact-offline-retry").onclick = runPass1Analyze;
  $("#btn-compact-reanalyze").onclick = runPass1Analyze;
  $("#btn-compact-preview").onclick = runPass2Preview;
  $("#btn-compact-back").onclick = () => setCompactModalStep(1);
  $("#btn-compact-apply").onclick = applyCompactionFromModal;
  $("#compact-custom-instructions").addEventListener("input", (ev) => {
    compactModal.customInstructions = ev.target.value;
  });
  Object.entries(COMPACT_BULK_LEVELS).forEach(([id, levelFor]) => {
    const btn = $(id);
    btn.onclick = () => {
      compactModal.threads.forEach((th) => {
        th.level = levelFor(th);
      });
      renderCompactStep1();
    };
    btn.onmouseenter = () => showCompactGhosts(levelFor);
    btn.onmouseleave = () => showCompactGhosts(null);
    btn.onfocus = () => btn.matches(":focus-visible") && showCompactGhosts(levelFor);
    btn.onblur = () => showCompactGhosts(null);
  });
}
