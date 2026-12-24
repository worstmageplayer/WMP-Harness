const state = {
  view: "chat",
  sidebarCollapsed: false,
  convSearch: "",
  drawerVisible: true,
  conversations: [],
  activeConvId: null,
  presets: {},
  toolGroups: [],
  activePreset: "thinking",
  harnessSettings: { default_preset: "thinking", auto_titles: true },
  paramsSave: null,
  presetsSig: "",
  settingChanges: {},
  shownConvId: null,
  creatingChat: false,
  enabledTools: new Set(["get_datetime", "web_search", "fetch_url", "run_python", "workspace_files", "harness_help", "harness_settings"]),
  attachments: [],
  turn: null,
  turnEndedAt: 0,
  runningChats: new Set(),
  streaming: false,
  thinkingLevel: "high",
  thinkingLevels: [],
  vision: false,
  comparing: false,
  compare: { data: null, entries: [], repeats: 1, open: new Set(), timer: null, busy: false, error: "" },
  dockerRunning: false,
  dockerAvailable: true,
  dockerActionBusy: false,
  shuttingDown: false,
  modelsCatalog: null,
  downloadProgress: null,
  activeRepo: "",
  activeAlias: "",
  activeQuant: "",
  library: [],
  libSelected: null,
  llamaState: "offline",
  libStatus: "",
  libBusy: false,
  libPending: null,
  libPollTimer: null,
  libConfirm: null,
  libConfirmTimer: null,
  addModel: { result: null, selected: null, busy: false },
  switchingModel: null,
  switchingKey: null,
  logsEventSource: null,
  tmGrouped: true,
  tmIncludeSystem: false,
  tmAutoRefresh: true,
  tmTimer: null,
  tmSearch: "",
  tmSortKey: "ram_mib",
  tmSortDir: "desc",
  tmProcesses: [],
  tmConfirm: null,
  tmConfirmTimer: null,
  sandboxSummary: null,
  sandboxStatus: null,
  sandboxAvailable: true,
  sandboxPendingRisk: null,
  sandboxClearAllArmed: false,
  handoffModal: {
    repoName: null,
    diffData: null,
    conflictOutput: null,
    busy: false,
  },
  maxContextEstimate: null,
  maxContextDebounceTimer: null,
  maxContextReqSeq: 0,
  activeCompaction: null,
  contextUsage: null,
  contextDebounceTimer: null,
  contextReqSeq: 0,
  compactModal: {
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
  },
};

function getActiveModelLabel() {
  return (
    state.activeAlias ||
    (state.modelsCatalog && state.modelsCatalog.model_alias) ||
    "Assistant"
  );
}

const SVG_PATHS = {
  "chevron-down": '<path d="m6 9 6 6 6-6"/>',
  "chevron-up": '<path d="m18 15-6-6-6 6"/>',
  "play": '<polygon points="6 3 20 12 6 21 6 3"/>',
  "square": '<rect width="12" height="12" x="6" y="6" rx="2"/>',
  "loader": '<path d="M21 12a9 9 0 1 1-6.219-8.56"/>',
  "trash-2": '<path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/><line x1="10" x2="10" y1="11" y2="17"/><line x1="14" x2="14" y1="11" y2="17"/>',
  "x": '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
  "paperclip": '<path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48"/>',
  "brain": '<path d="M12 5a3 3 0 1 0-5.997.125 4 4 0 0 0-2.526 5.77 4 4 0 0 0 .556 6.588A4 4 0 1 0 12 18Z"/><path d="M12 5a3 3 0 1 1 5.997.125 4 4 0 0 1 2.526 5.77 4 4 0 0 1-.556 6.588A4 4 0 1 1 12 18Z"/><path d="M15 13a4.5 4.5 0 0 1-3-4 4.5 4.5 0 0 1-3 4"/><path d="M12 18v4"/>',
  "wrench": '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>',
  "copy": '<rect width="14" height="14" x="8" y="8" rx="2" ry="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>',
  "check": '<polyline points="20 6 9 17 4 12"/>',
  "zap": '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>',
  "shield": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>',
  "shield-check": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="m9 12 2 2 4-4"/>',
  "shield-alert": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="M12 8v4"/><path d="M12 16h.01"/>',
  "lock": '<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
  "git-branch": '<line x1="6" x2="6" y1="3" y2="15"/><circle cx="18" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M18 9a9 9 0 0 1-9 9"/>',
  "git-merge": '<circle cx="18" cy="18" r="3"/><circle cx="6" cy="6" r="3"/><path d="M6 21V9a9 9 0 0 0 9 9"/>',
  "terminal": '<polyline points="4 17 10 11 4 5"/><line x1="12" x2="20" y1="19" y2="19"/>',
  "search": '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
  "folder": '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>',
  "alert-triangle": '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
  "arrow-right": '<path d="M5 12h14"/><path d="m12 5 7 7-7 7"/>',
  "file-diff": '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M9 13h6"/><path d="M12 10v6"/><path d="M9 18h6"/>',
  "layers": '<polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/>',
  "pause": '<rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/>',
  "circle-alert": '<circle cx="12" cy="12" r="9"/><path d="M12 8v4"/><path d="M12 16h.01"/>',
  "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  "rotate-ccw": '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/>',
};

function iconSvg(name, extraClass = "") {
  const inner = SVG_PATHS[name] || "";
  const cls = extraClass ? `icon ${extraClass}` : "icon";
  return `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${inner}</svg>`;
}

const $ = (sel) => document.querySelector(sel);

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function stripAnsi(str) {
  return String(str).replace(/\x1b\[[0-9;]*[a-zA-Z]/g, "");
}

function extractErrorDetail(data, fallbackMsg) {
  if (!data) return fallbackMsg;
  if (typeof data.detail === "string") return data.detail;
  if (data.detail && typeof data.detail === "object") {
    if (Array.isArray(data.detail.reasons) && data.detail.reasons.length) {
      return data.detail.reasons.join("; ");
    }
    if (data.detail.message) return data.detail.message;
    return JSON.stringify(data.detail);
  }
  if (data.message) return data.message;
  return fallbackMsg;
}

function extractPayloadObj(data) {
  if (data && typeof data.detail === "object" && data.detail !== null && !Array.isArray(data.detail)) {
    return data.detail;
  }
  return data || {};
}

function showToast(message, kind = "info", durationMs = 4200) {
  const stack = $("#toast-stack");
  if (!stack) return;
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = message;
  stack.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, durationMs);
}

const UNDO_TOAST_MS = 8000;

function showUndoToast(message, undo) {
  const el = document.createElement("div");
  el.className = "toast undo";
  el.innerHTML = `<span class="toast-text">${escapeHtml(message)}</span><button type="button">Undo</button>`;
  const btn = el.querySelector("button");
  let timer = null;
  const hold = () => clearTimeout(timer);
  const release = () => {
    hold();
    if (!btn.disabled) timer = setTimeout(() => el.remove(), UNDO_TOAST_MS);
  };
  el.onpointerenter = hold;
  el.onpointerleave = release;
  btn.onfocus = hold;
  btn.onblur = release;
  btn.onclick = async () => {
    btn.disabled = true;
    hold();
    try {
      await undo();
    } catch (err) {
      showToast(err.message, "err", 6000);
    }
    el.remove();
  };
  $("#toast-stack").appendChild(el);
  release();
}

async function undoDelete(token) {
  const res = await postJson(`/api/undo/${token}`, {});
  if (!res.ok) throw new Error(extractErrorDetail(await res.json().catch(() => null), `HTTP ${res.status}`));
}

function barSeverityClass(pct) {
  if (pct >= 88) return "high";
  if (pct >= 72) return "warn";
  return "";
}

function formatMib(mib) {
  const val = Number(mib || 0);
  if (val <= 0) return "—";
  if (val >= 1024) return `${(val / 1024).toFixed(2)} GB`;
  return `${val.toFixed(0)} MB`;
}

function formatRamMib(mib) {
  const val = Number(mib || 0);
  if (val >= 1024) return `${(val / 1024).toFixed(2)} GB`;
  return `${val.toFixed(0)} MB`;
}

function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function detectCodeLanguage(codeEl) {
  if (!codeEl || !codeEl.className) return "code";
  const match = codeEl.className.match(/language-([a-zA-Z0-9_+-]+)/);
  return match && match[1] !== "undefined" ? match[1] : "code";
}

let markedConfigured = false;
function configureMarked() {
  if (markedConfigured) return;
  window.marked.use({
    breaks: true,
    gfm: true,
    renderer: {
      html(token) {
        const text = escapeHtml(token.text);
        return token.block ? `<p>${text.trim().replaceAll("\n", "<br>")}</p>\n` : text;
      },
    },
  });
  markedConfigured = true;
}

function isSafeLink(link) {
  try {
    return ["http:", "https:", "mailto:"].includes(new URL(link, location.href).protocol);
  } catch {
    return false;
  }
}

function buildCodeBlock(pre) {
  const code = pre.querySelector("code");
  const lang = detectCodeLanguage(code);
  if (window.hljs && window.hljs.getLanguage(lang)) {
    try {
      window.hljs.highlightElement(code);
    } catch {}
  }
  const box = document.createElement("div");
  box.className = "code-block-wrap";

  const header = document.createElement("div");
  header.className = "code-block-header";
  header.innerHTML = `<span class="code-lang-pill">${escapeHtml(lang)}</span>`;

  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "copy-code-btn";
  btn.innerHTML = `${iconSvg("copy")}<span>Copy</span>`;
  btn.onclick = () => {
    navigator.clipboard.writeText(code ? code.textContent : pre.textContent);
    btn.innerHTML = `${iconSvg("check")}<span>Copied</span>`;
    setTimeout(() => {
      btn.innerHTML = `${iconSvg("copy")}<span>Copy</span>`;
    }, 1400);
  };
  header.appendChild(btn);

  pre.replaceWith(box);
  box.append(header, pre);
}

function buildMarkdownNodes(token) {
  const holder = document.createElement("div");
  holder.innerHTML = window.marked.parser([token]);
  holder.querySelectorAll("a[href], img[src]").forEach((el) => {
    const attr = el.tagName === "A" ? "href" : "src";
    if (!isSafeLink(el.getAttribute(attr))) el.removeAttribute(attr);
  });
  holder.querySelectorAll("pre").forEach(buildCodeBlock);
  return [...holder.childNodes];
}

function updateMarkdown(wrap, md) {
  if (!window.marked) {
    wrap.style.whiteSpace = "pre-wrap";
    wrap.textContent = md;
    return;
  }
  configureMarked();
  const tokens = window.marked.lexer(md);
  const links = JSON.stringify(tokens.links);
  const old = wrap.markdownLinks === links ? wrap.markdownBlocks : [];
  let kept = 0;
  while (kept < old.length && kept < tokens.length && old[kept].type === tokens[kept].type && old[kept].raw === tokens[kept].raw) kept++;
  const blocks = old.slice(0, kept);
  if (kept) old.slice(kept).forEach((block) => block.nodes.forEach((node) => node.remove()));
  else wrap.replaceChildren();
  tokens.slice(kept).forEach((token) => {
    const nodes = buildMarkdownNodes(token);
    wrap.append(...nodes);
    blocks.push({ type: token.type, raw: token.raw, nodes });
  });
  wrap.markdownLinks = links;
  wrap.markdownBlocks = blocks;
}

function renderMarkdown(md) {
  if (!md) return document.createDocumentFragment();
  const wrap = document.createElement("div");
  updateMarkdown(wrap, md);
  return wrap;
}

function toggleSidebar() {
  setSidebarCollapsed(!state.sidebarCollapsed);
}

const DRAWER_TAB_SELECTORS = {
  model: { btn: "#tab-btn-model", panel: "#tab-panel-model" },
  controls: { btn: "#tab-btn-controls", panel: "#tab-panel-controls" },
  workbench: { btn: "#tab-btn-workbench", panel: "#tab-panel-workbench" },
  workspace: { btn: "#tab-btn-workspace", panel: "#tab-panel-workspace" },
};

function setDrawerTab(tabName) {
  Object.entries(DRAWER_TAB_SELECTORS).forEach(([t, sel]) => {
    const btn = $(sel.btn);
    const panel = $(sel.panel);
    const active = t === tabName;
    if (btn) {
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    }
    if (panel) {
      panel.classList.toggle("hidden", !active);
    }
  });
  if (tabName === "workbench") {
    fetchSandboxStatus({ silent: true });
  } else if (tabName === "workspace") {
    loadWorkspaceFiles();
  }
}

function setView(viewName) {
  state.view = viewName;
  const isChat = viewName === "chat";
  const isSandbox = viewName === "sandbox";
  const isTm = viewName === "task-manager";
  const isCompare = viewName === "compare";

  $("#nav-chat").classList.toggle("active", isChat);
  $("#nav-sandbox").classList.toggle("active", isSandbox);
  $("#nav-tm").classList.toggle("active", isTm);
  $("#nav-compare").classList.toggle("active", isCompare);

  $("#chat-view").classList.toggle("hidden", !isChat);
  $("#sandbox-view").classList.toggle("hidden", !isSandbox);
  $("#task-manager-view").classList.toggle("hidden", !isTm);
  $("#compare-view").classList.toggle("hidden", !isCompare);

  const drawer = $("#harness-drawer");
  if (isChat) {
    drawer.classList.toggle("collapsed", !state.drawerVisible);
    stopTaskManagerPolling();
  } else {
    drawer.classList.add("collapsed");
    if (isTm) {
      refreshTaskManager();
      startTaskManagerPolling();
    } else {
      stopTaskManagerPolling();
      if (isCompare) refreshCompare();
      else fetchSandboxStatus({ silent: true });
    }
  }
}

function getSecuritySnapshot() {
  const sb = state.sandboxStatus;
  const sum = state.sandboxSummary;

  let bwrapAvailable = null;
  if (sb && sb.bwrap) {
    bwrapAvailable = Boolean(sb.bwrap.available) && sb.bwrap.userns_ok !== false;
  } else if (sum && typeof sum.bwrap_available === "boolean") {
    bwrapAvailable = sum.bwrap_available;
  } else if (!state.sandboxAvailable) {
    bwrapAvailable = null;
  }

  let allowedCount = 0;
  if (sb && Array.isArray(sb.allowed_dirs)) {
    allowedCount = sb.allowed_dirs.length;
  } else if (sum && typeof sum.allowed_dir_count === "number") {
    allowedCount = sum.allowed_dir_count;
  }

  const webActive = state.enabledTools.has("web_search") || state.enabledTools.has("fetch_url");
  return { bwrapAvailable, allowedCount, webActive };
}

function updateSecurityIndicators() {
  const pill = $("#sandbox-trust-pill");
  const banner = $("#security-exfil-banner");
  const { bwrapAvailable, allowedCount, webActive } = getSecuritySnapshot();

  if (pill) {
    const folders = `${allowedCount} folder${allowedCount === 1 ? "" : "s"} readable`;
    let label = "No folders readable";
    if (bwrapAvailable === false) label = "Sandbox unavailable";
    else if (bwrapAvailable === null && !state.sandboxAvailable) label = "Sandbox offline";
    else if (allowedCount > 0 && webActive) label = `${folders}, web on`;
    else if (allowedCount > 0) label = folders;
    pill.className = "btn-link meta-item";
    pill.innerHTML = `<span class="trust-pill-text">${escapeHtml(label)}</span>`;
  }

  if (banner) {
    const showExfil = allowedCount > 0 && webActive;
    banner.classList.toggle("hidden", !showExfil);
    if (showExfil) {
      const activeWeb = [];
      if (state.enabledTools.has("web_search")) activeWeb.push("web_search");
      if (state.enabledTools.has("fetch_url")) activeWeb.push("fetch_url");
      $("#security-exfil-text").textContent = `Web tools are on and ${allowedCount} folder${allowedCount === 1 ? " is" : "s are"} readable.`;
      $("#security-exfil-text").title = `Active: ${activeWeb.join(", ")}`;
    }
  }
}

function formatGb(bytes) {
  return `${(Number(bytes || 0) / 1073741824).toFixed(1)} GB`;
}

function formatSpeed(bps) {
  const mb = Math.max(0, Number(bps) || 0) / 1048576;
  return mb > 0 && mb < 1 ? `${Math.max(1, Math.round(mb * 1024))} KB/s` : `${mb.toFixed(1)} MB/s`;
}

function formatEta(seconds) {
  const s = Number(seconds);
  if (!Number.isFinite(s) || s < 0) return "";
  if (s < 60) return `${Math.round(s)}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${String(Math.round(s % 60)).padStart(2, "0")}s`;
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
}

function libKey(row) {
  return `${String(row.repo || "").toLowerCase()}|${row.quant}`;
}

function selectedLibRow() {
  return state.library.find((r) => libKey(r) === state.libSelected) || null;
}

const MODEL_ACTION_ICONS = {
  Start: '<svg class="icon" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M8 5.5v13a1 1 0 0 0 1.5.86l10.5-6.5a1 1 0 0 0 0-1.72L9.5 4.64A1 1 0 0 0 8 5.5z"/></svg>',
  Stop: '<svg class="icon" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>',
  Pause: '<svg class="icon" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/></svg>',
  Resume: '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 4v11"/><path d="m7 11 5 5 5-5"/><path d="M5 20h14"/></svg>',
};

function libRowAction(r) {
  if (r.active && state.dockerRunning && !state.switchingKey) return "Stop";
  if (r.state === "downloading" || r.state === "queued") return "Pause";
  if (r.state === "partial" && !(r.active && r.percent == null)) return "Resume";
  return "Start";
}

function libRowRunHtml(r) {
  let live = null;
  if (state.switchingKey) live = libKey(r) === state.switchingKey ? "loading" : null;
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
  if (r.state === "missing") sub.push("Not downloaded");
  return `<svg class="icon chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg><span class="mname">${escapeHtml(r.alias)}</span><span class="msub">${escapeHtml(sub.join(" · "))}${libRowRunHtml(r)}</span>${libRowDownloadHtml(r)}`;
}

function renderModelRows() {
  const list = $("#model-list");
  const fold = $("#model-fold");
  const rows = state.library;
  const busy = state.dockerActionBusy || state.comparing;
  const items = new Map([...list.querySelectorAll(".mitem")].map((el) => [el.dataset.key, el]));
  const keys = new Set(rows.map(libKey));

  if (!keys.has(state.libSelected)) {
    state.libSelected = null;
    state.libStatus = "";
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

    const open = key === state.libSelected;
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
  fold.classList.toggle("hidden", !state.libSelected);
}

function postJson(url, body, options = {}) {
  return fetch(url, {
    method: "POST",
    ...options,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

function renderModelLibrary(models) {
  if (!models || !Array.isArray(models.library)) return;
  state.modelsCatalog = models;
  state.library = models.library;
  if (models.model_repo) state.activeRepo = models.model_repo;
  if (models.active_quant) state.activeQuant = models.active_quant;
  if (models.model_alias) state.activeAlias = models.model_alias;

  const rows = state.library;
  updateModelControls();
  renderCompare();

  clearTimeout(state.libPollTimer);
  state.libPollTimer = rows.some((r) => r.state === "downloading" || (r.vision && r.vision.state === "downloading")) ? setTimeout(refreshModelLibrary, 1500) : null;
}

async function refreshModelLibrary() {
  try {
    const res = await fetch("/api/models");
    if (res.ok) renderModelLibrary(await res.json());
  } catch {
    clearTimeout(state.libPollTimer);
    state.libPollTimer = setTimeout(refreshModelLibrary, 5000);
  }
}

function updateModelControls() {
  renderModelRows();
  const r = selectedLibRow();
  const busy = state.dockerActionBusy || state.libBusy;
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
  const text = state.libStatus || (r && r.error) || vision.error || (r && r.active && !state.dockerRunning ? "Current model" : "");
  status.textContent = text;
  status.title = text;
}

function renderModelDeleteConfirm() {
  const group = $("#model-delete-group");
  const existing = group.querySelector(".btn-confirm");
  const armed = state.libConfirm && state.libConfirm.key === state.libSelected;
  group.classList.toggle("confirming", Boolean(armed));
  if (!armed) {
    if (existing) existing.remove();
    return;
  }
  if (existing) return;
  const elapsed = Math.max(0, Date.now() - (state.libConfirm.expiresAt - TM_CONFIRM_MS));
  group.insertAdjacentHTML(
    "beforeend",
    `<button type="button" class="btn-confirm" data-motion="countdown" style="--countdown-ms:${TM_CONFIRM_MS}ms;--countdown-elapsed:-${elapsed}ms"><span>Confirm delete</span></button>`
  );
  const confirmBtn = group.querySelector(".btn-confirm");
  confirmBtn.onclick = deleteSelectedModel;
  confirmBtn.focus();
}

function cancelModelDeleteConfirm() {
  clearTimeout(state.libConfirmTimer);
  state.libConfirmTimer = null;
  if (!state.libConfirm) return;
  state.libConfirm = null;
  renderModelDeleteConfirm();
}

function armModelDelete() {
  const r = selectedLibRow();
  if (!r) return;
  clearTimeout(state.libConfirmTimer);
  state.libConfirm = { key: libKey(r), expiresAt: Date.now() + TM_CONFIRM_MS };
  state.libConfirmTimer = setTimeout(cancelModelDeleteConfirm, TM_CONFIRM_MS);
  renderModelDeleteConfirm();
}

function libraryAction(url, body, doneText = "") {
  state.libPending = runLibraryAction(url, body, doneText);
  return state.libPending;
}

async function runLibraryAction(url, body, doneText) {
  let failed = true;
  state.libBusy = true;
  state.libStatus = "";
  updateModelControls();
  try {
    const res = await postJson(url, body);
    const data = await res.json();
    if (!res.ok) {
      state.libStatus = extractErrorDetail(data, `HTTP ${res.status}`);
      return null;
    }
    if (data.models) renderModelLibrary(data.models);
    state.libStatus = doneText;
    failed = false;
    return data;
  } catch (err) {
    state.libStatus = err.message;
    return null;
  } finally {
    state.libBusy = false;
    if (state.libStatus && libKey(body) !== state.libSelected && body.quant) {
      showToast(state.libStatus, failed ? "err" : "ok", 5000);
      state.libStatus = "";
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
  await state.libPending;
  const action = libRowAction(r);
  if (action === "Pause") {
    await libraryAction("/api/models/pause", { repo: r.repo, quant: r.quant });
  } else if (action === "Resume") {
    await libraryAction("/api/models/download", { repo: r.repo, quant: r.quant });
  } else if (action === "Stop") {
    await runDockerAction("/api/docker/stop", "Stopping llama-server");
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
    state.libStatus = data.active ? "Saved. Restart to apply" : "Saved";
    updateModelControls();
  }
}

async function saveModelVision() {
  const r = selectedLibRow();
  if (!r) return;
  const data = await libraryAction("/api/models/vision", { repo: r.repo, enabled: $("#chk-model-vision").checked });
  if (data && data.active && selectedLibRow()?.repo === r.repo) {
    state.libStatus = "Restart to apply";
    updateModelControls();
  }
}

async function switchModel(r) {
  if (r.active || r.state !== "ready" || state.dockerActionBusy) return;

  const label = `${r.alias} (${r.quant})`;
  state.dockerActionBusy = true;
  state.switchingModel = label;
  state.switchingKey = libKey(r);
  state.libStatus = "";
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
    state.switchingKey = null;
    await fetchStatus();
  }
}

function openAddModelModal() {
  state.addModel = { result: null, selected: null, busy: false };
  $("#add-model-ref").value = "";
  $("#add-model-flags").value = "";
  $("#add-model-status").textContent = "";
  $("#add-model-result").classList.add("hidden");
  updateAddModelControls();
  $("#add-model-modal").classList.remove("hidden");
  $("#add-model-ref").focus();
}

function closeAddModelModal() {
  $("#add-model-modal").classList.add("hidden");
}

function renderAddModelQuants() {
  const res = state.addModel.result;
  const wrap = $("#add-model-quants");
  if (!res) {
    wrap.innerHTML = "";
    return;
  }
  const head = `<div class="qrow qhead"><span>Quant</span><span>Size</span><span>Context</span></div>`;
  wrap.innerHTML =
    head +
    res.quants
      .map((q) => {
        const ctx = q.state === "ready" ? "Ready" : q.max_ctx ? formatContextShort(q.max_ctx) : "Too big";
        const off = !q.max_ctx || q.state === "ready" ? " off" : "";
        return `<button type="button" class="qrow${off}" role="radio" aria-checked="${q.id === state.addModel.selected}" data-quant="${escapeHtml(q.id)}"><span>${escapeHtml(q.id)}</span><span>${escapeHtml(formatGb(q.size_bytes))}</span><span>${escapeHtml(ctx)}</span></button>`;
      })
      .join("");
}

function updateAddModelControls() {
  const am = state.addModel;
  const q = am.result && am.result.quants.find((x) => x.id === am.selected);
  $("#btn-model-lookup").disabled = am.busy;
  const dl = $("#btn-model-download");
  dl.disabled = am.busy || !q || q.state === "ready";
  dl.textContent = q && q.state === "partial" ? "Resume" : "Download";
}

async function lookupModel() {
  const ref = $("#add-model-ref").value.trim();
  if (!ref || state.addModel.busy) return;
  const status = $("#add-model-status");
  state.addModel = { result: null, selected: null, busy: true };
  $("#add-model-result").classList.add("hidden");
  status.textContent = "Looking up";
  updateAddModelControls();
  try {
    const res = await fetch(`/api/models/lookup?ref=${encodeURIComponent(ref)}`);
    const data = await res.json();
    if (!res.ok) {
      status.textContent = extractErrorDetail(data, `HTTP ${res.status}`);
      return;
    }
    state.addModel.result = data;
    $("#add-model-repo").textContent = data.repo;
    $("#add-model-arch").textContent = data.arch || "—";
    $("#add-model-disk").textContent = `${formatGb(data.disk_free_bytes)} free`;
    $("#add-model-flags").value = data.extra_args || "";
    $("#add-model-result").classList.remove("hidden");
    renderAddModelQuants();
    status.textContent = "";
  } catch (err) {
    status.textContent = err.message;
  } finally {
    state.addModel.busy = false;
    updateAddModelControls();
  }
}

async function downloadAddedModel() {
  const am = state.addModel;
  if (!am.result || !am.selected || am.busy) return;
  const status = $("#add-model-status");
  am.busy = true;
  status.textContent = "";
  updateAddModelControls();
  try {
    const body = { repo: am.result.repo, quant: am.selected, extra_args: $("#add-model-flags").value.trim() };
    const res = await postJson("/api/models/download", body);
    const data = await res.json();
    if (!res.ok) {
      status.textContent = extractErrorDetail(data, `HTTP ${res.status}`);
      return;
    }
    if (data.models) renderModelLibrary(data.models);
    closeAddModelModal();
  } catch (err) {
    status.textContent = err.message;
  } finally {
    am.busy = false;
    updateAddModelControls();
  }
}

function updateDockerPowerButtons(docker, llama) {
  const running = Boolean((docker && docker.running) || (llama && llama.state === "ready"));
  state.dockerRunning = running;

  const restartBtn = $("#btn-docker-restart");
  const dockerAvail = docker ? docker.available !== false : true;
  state.dockerAvailable = dockerAvail;

  restartBtn.disabled = state.dockerActionBusy || !dockerAvail || !running;
  updateModelControls();
}

async function syncRunningChats(ids, askedAt) {
  const before = state.runningChats;
  state.runningChats = new Set(ids || []);
  const ended = [...before].filter((id) => !state.runningChats.has(id));
  if (ended.length) {
    await refreshConversationList();
    state.conversations
      .filter((c) => ended.includes(c.id) && c.title_state === "pending")
      .forEach((c) => requestAutoTitle(c.id));
  } else if (state.runningChats.size !== before.size) {
    renderConversationList();
  }
  const active = state.activeConvId;
  if (active && state.runningChats.has(active) && !state.turn && askedAt > state.turnEndedAt && state.view === "chat") {
    await selectConversation(active);
  }
}

async function fetchStatus() {
  if (state.shuttingDown) return;
  const askedAt = Date.now();
  try {
    const res = await fetch("/api/status");
    const data = await res.json();

    if (data.presets) {
      const firstLoad = Object.keys(state.presets).length === 0;
      const sig = JSON.stringify(data.presets);
      if (firstLoad || sig !== state.presetsSig) {
        state.presetsSig = sig;
        setPresets(data.presets);
        if (!firstLoad) updatePresetState();
      }
      if (data.harness_settings) state.harnessSettings = data.harness_settings;
      if (firstLoad) {
        state.toolGroups = data.tool_groups || [];
        if (!state.activeConvId && state.presets[state.harnessSettings.default_preset]) {
          state.activePreset = state.harnessSettings.default_preset;
        }
        renderToolToggles();
        applyPreset(state.activePreset, false, !$("#system-prompt-input").value.trim());
      }
    }

    const llama = data.llama || {};
    const docker = data.docker || {};
    const download = data.download && data.download.active ? data.download : null;
    const gpu = data.gpu || {};
    const cfg = data.config || {};
    const sys = data.system || {};
    state.downloadProgress = download;

    if (data.sandbox !== undefined) {
      const prevSum = state.sandboxSummary;
      state.sandboxSummary = data.sandbox;
      state.sandboxAvailable = true;
      if (
        prevSum &&
        (prevSum.allowed_dir_count !== data.sandbox.allowed_dir_count ||
          prevSum.workbench_count !== data.sandbox.workbench_count ||
          prevSum.bwrap_available !== data.sandbox.bwrap_available)
      ) {
        fetchSandboxStatus({ silent: true });
      }
    }

    const dot = $("#status-dot");
    dot.className = `status-dot ${llama.state || "offline"}`;

    state.activeRepo = cfg.model_repo || state.activeRepo;
    state.activeAlias = llama.model || cfg.model_alias || state.activeAlias;
    state.activeQuant = cfg.model_quant || state.activeQuant;

    state.llamaState = llama.state || "offline";
    state.comparing = Boolean(data.comparing);
    if (llama.state === "ready") {
      state.vision = Boolean(llama.vision);
      state.thinkingLevels = llama.thinking_levels || [];
      renderThinkingLevels();
    }
    syncRunningChats(data.running_chats, askedAt).catch(() => {});
    const labelMap = { ready: "Ready", loading: "Loading", offline: "Stopped" };
    $("#status-model").textContent = llama.model || cfg.model_alias || "Model";
    $("#status-label").textContent = labelMap[llama.state] || "Unknown";
    $("#status-detail").textContent = llama.detail || docker.status_text || "";
    const promptInp = $("#prompt-input");
    if (promptInp) {
      promptInp.placeholder = `Message ${getActiveModelLabel()}`;
    }
    const emptyHeading = document.querySelector(".empty-state h1");
    if (emptyHeading) {
      emptyHeading.textContent = `Talk to ${getActiveModelLabel()} locally`;
    }
    $("#status-ctx").textContent = llama.n_ctx
      ? `${llama.n_ctx.toLocaleString()} tokens`
      : cfg.ctx_size
      ? `${Number(cfg.ctx_size).toLocaleString()} tokens`
      : "CTX: —";

    const liveNCtx = llama.state === "ready" && llama.n_ctx ? Number(llama.n_ctx) : Number(cfg.ctx_size || 0);
    if (
      state.activeConvId &&
      liveNCtx > 0 &&
      state.contextUsage &&
      Number(state.contextUsage.n_ctx) !== liveNCtx
    ) {
      refreshContextUsage();
    }

    const idleMins = Number(data.idle_stop_minutes || 0);
    $("#status-idle").textContent = idleMins > 0 ? `After ${idleMins} min` : "Off";

    if (cfg.llama_port) {
      $("#openai-api-hint").textContent = `127.0.0.1:${cfg.llama_port}/v1`;
    }

    const ramPct = Number(sys.ram_percent || 0);
    $("#status-ram-text").textContent = `${sys.ram_used_gb}/${sys.ram_total_gb}G (${Math.round(ramPct)}%)`;
    const ramBar = $("#status-ram-bar");
    ramBar.style.width = `${Math.min(100, Math.max(0, ramPct))}%`;
    ramBar.className = `bar-fill bar-ram ${barSeverityClass(ramPct)}`;

    const vramBar = $("#status-vram-bar");
    if (gpu.available && gpu.vram_total_mib) {
      const usedG = (gpu.vram_used_mib / 1024).toFixed(1);
      const totG = (gpu.vram_total_mib / 1024).toFixed(1);
      const tempStr = gpu.temp_c != null ? ` · ${Math.round(gpu.temp_c)}°C` : "";
      const vPct = Number(gpu.vram_pct || 0);
      $("#status-vram-text").textContent = `${usedG}/${totG}G${tempStr}`;
      vramBar.style.width = `${Math.min(100, Math.max(0, vPct))}%`;
    } else {
      $("#status-vram-text").textContent = "GPU N/A";
      vramBar.style.width = "0%";
    }

    updateDockerPowerButtons(docker, llama);
    if (data.models) {
      renderModelLibrary({ ...data.models, library: data.library });
    }

    const wbBadge = $("#drawer-workbench-badge");
    if (wbBadge && state.sandboxSummary) {
      const wbCount = Number(state.sandboxSummary.workbench_count || 0);
      wbBadge.textContent = String(wbCount);
      wbBadge.classList.toggle("hidden", wbCount === 0);
    }

    updateSecurityIndicators();

    renderDownloadProgress(download);

    const banner = $("#server-banner");
    const bannerMeter = $("#banner-download-meter");
    const bannerBar = $("#banner-download-bar");
    if (download) {
      banner.classList.remove("hidden");
      $("#server-banner-text").textContent = download.summary || "Downloading model weights...";
      if (bannerMeter && bannerBar) {
        bannerMeter.classList.remove("hidden");
        const pct = Math.min(100, Math.max(0, Number(download.percent || 0)));
        bannerBar.style.width = `${pct}%`;
      }
    } else if (state.comparing) {
      banner.classList.remove("hidden");
      if (bannerMeter) bannerMeter.classList.add("hidden");
      $("#server-banner-text").textContent = "Compare is running";
    } else if (state.switchingModel) {
      banner.classList.remove("hidden");
      if (bannerMeter) bannerMeter.classList.add("hidden");
      $("#server-banner-text").textContent = `Loading ${state.switchingModel}`;
    } else if (llama.state !== "ready") {
      banner.classList.remove("hidden");
      if (bannerMeter) bannerMeter.classList.add("hidden");
      $("#server-banner-text").textContent =
        llama.state === "offline"
          ? String(llama.detail || "").startsWith("llama-server failed")
            ? llama.detail
            : `${llama.detail} Start it from the Model panel.`
          : `${llama.detail} Click View Logs to watch download & GPU offload progress.`;
    } else {
      banner.classList.add("hidden");
      if (bannerMeter) bannerMeter.classList.add("hidden");
    }
  } catch {
    if (!state.shuttingDown) {
      $("#status-dot").className = "status-dot offline";
      $("#status-model").textContent = "";
      $("#status-label").textContent = "Harness unreachable";
    }
  }
}

async function runDockerAction(endpoint, label) {
  if (state.dockerActionBusy) return;
  state.dockerActionBusy = true;
  updateDockerPowerButtons({ running: state.dockerRunning, available: true }, null);
  showToast(`${label}...`, "info", 2500);
  try {
    const res = await fetch(endpoint, { method: "POST" });
    const data = await res.json();
    if (!res.ok || data.ok === false) {
      showToast(`${label} failed: ${data.stderr || data.detail || "unknown error"}`, "err", 6000);
    } else {
      showToast(data.downloading_image ? "Downloading the Docker image first" : `${label} complete.`, "ok", 3500);
    }
  } catch (err) {
    showToast(`${label} error: ${err.message}`, "err", 5000);
  } finally {
    state.dockerActionBusy = false;
    await fetchStatus();
  }
}

async function fetchSandboxStatus({ silent = false } = {}) {
  try {
    const res = await fetch("/api/sandbox/status");
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    state.sandboxAvailable = true;
    state.sandboxStatus = data;
    renderSandboxView();
    renderDrawerWorkbench();
    updateSecurityIndicators();
    return data;
  } catch (err) {
    state.sandboxAvailable = false;
    if (!silent) {
      showToast(`Sandbox status unavailable: ${err.message}`, "warn");
    }
    renderSandboxView();
    renderDrawerWorkbench();
    updateSecurityIndicators();
    return null;
  }
}

function normalizeAllowedDir(entry) {
  if (typeof entry === "string") {
    return { path: entry, risk: "safe", reasons: [], exists: true };
  }
  return {
    path: entry.path || "",
    risk: entry.risk || "safe",
    reasons: Array.isArray(entry.reasons) ? entry.reasons : [],
    exists: entry.exists !== false,
  };
}

function formatBwrapLabel(bwrap) {
  if (!bwrap) return "Unavailable · Fail-Closed";
  const ver = String(bwrap.version || "").trim();
  if (!ver) return "Kernel Enforced · bubblewrap";
  return ver.toLowerCase().includes("bubblewrap")
    ? `Kernel Enforced · ${ver}`
    : `Kernel Enforced · bubblewrap ${ver}`;
}

function renderSandboxView() {
  const unavailBanner = $("#sandbox-unavailable-banner");
  const bwrapBadge = $("#sb-bwrap-badge");
  const bwrapDetail = $("#sb-bwrap-detail");
  const patternsEl = $("#sb-secret-patterns");
  const whitelistEl = $("#sb-whitelist-list");
  const reposEl = $("#sb-repos-list");
  const wbListEl = $("#sb-workbenches-list");
  const wbUsageEl = $("#sb-wb-usage");
  const wbBarEl = $("#sb-wb-bar");
  const prunePolicyEl = $("#sb-wb-prune-policy");

  if (!state.sandboxAvailable || !state.sandboxStatus) {
    unavailBanner.classList.remove("hidden");
    bwrapBadge.className = "kernel-badge danger";
    bwrapBadge.innerHTML = `${iconSvg("shield-alert")}<span>Unavailable · Fail-Closed</span>`;
    bwrapDetail.textContent = "Sandbox backend endpoints (/api/sandbox/*) are offline or not mounted.";
    patternsEl.innerHTML = `<span class="pattern-pill">.env</span><span class="pattern-pill">*.pem</span><span class="pattern-pill">*.key</span><span class="pattern-pill">id_rsa*</span>`;
    whitelistEl.innerHTML = `<div class="empty-muted">Sandbox backend offline.</div>`;
    reposEl.innerHTML = `<div class="empty-muted">Sandbox backend offline.</div>`;
    wbListEl.innerHTML = `<div class="empty-muted">Sandbox backend offline.</div>`;
    return;
  }

  unavailBanner.classList.add("hidden");
  const st = state.sandboxStatus;
  const bwrap = st.bwrap || {};
  const bwrapOk = Boolean(bwrap.available) && bwrap.userns_ok !== false;

  if (bwrapOk) {
    bwrapBadge.className = "kernel-badge safe";
    bwrapBadge.innerHTML = `${iconSvg("shield-check")}<span>${escapeHtml(formatBwrapLabel(bwrap))}</span>`;
    bwrapDetail.textContent = bwrap.path ? `Binary: ${bwrap.path}` : "User namespaces verified";
  } else {
    bwrapBadge.className = "kernel-badge danger";
    bwrapBadge.innerHTML = `${iconSvg("shield-alert")}<span>Unavailable · Fail-Closed</span>`;
    bwrapDetail.textContent = bwrap.error || "bubblewrap unavailable; sandboxed execution blocked.";
  }

  const patterns = Array.isArray(st.secret_mask_patterns) ? st.secret_mask_patterns : [];
  patternsEl.innerHTML = patterns.length
    ? patterns.map((p) => `<span class="pattern-pill">${escapeHtml(p)}</span>`).join("")
    : `<span class="empty-muted">Default secret patterns active</span>`;

  const dirs = (Array.isArray(st.allowed_dirs) ? st.allowed_dirs : []).map(normalizeAllowedDir);
  if (!dirs.length) {
    whitelistEl.innerHTML = `<div class="empty-muted">No directories whitelisted yet. Add a project folder above to grant read-only access.</div>`;
  } else {
    whitelistEl.innerHTML = "";
    dirs.forEach((d) => {
      const row = document.createElement("div");
      row.className = "sb-dir-item";
      const isWarn = d.risk === "warn";
      const badgeCls = isWarn ? "risk-badge warn" : "risk-badge safe";
      const badgeText = isWarn ? "High-Risk" : "Safe";
      const reasonTitle = d.reasons.length ? d.reasons.join(" · ") : "Safe project directory";
      const missingNote = d.exists ? "" : `<span class="risk-badge warn">Missing on disk</span>`;

      row.innerHTML = `
        <div class="sb-dir-info">
          <code class="sb-dir-path mono" title="${escapeHtml(d.path)}">${escapeHtml(d.path)}</code>
          <div class="sb-repo-top">
            <span class="${badgeCls}" title="${escapeHtml(reasonTitle)}">${badgeText}</span>
            ${missingNote}
          </div>
        </div>
        <button type="button" class="btn-danger-ghost btn-sm" title="Remove directory from whitelist">Remove</button>
      `;
      row.querySelector("button").onclick = () => removeWhitelistDir(d.path);
      whitelistEl.appendChild(row);
    });
  }

  const repos = Array.isArray(st.repos) ? st.repos : [];
  if (!repos.length) {
    reposEl.innerHTML = `<div class="empty-muted">No Git repositories discovered inside whitelisted folders yet.</div>`;
  } else {
    reposEl.innerHTML = "";
    repos.forEach((repo) => {
      const card = document.createElement("div");
      card.className = "sb-repo-card";
      const dirtyHtml = repo.dirty ? `<span class="risk-badge dirty">Dirty</span>` : "";
      const emptyHtml = repo.has_commits === false ? `<span class="risk-badge warn">No Commits</span>` : "";

      card.innerHTML = `
        <div class="sb-repo-info">
          <div class="sb-repo-top">
            <span class="sb-repo-name">${escapeHtml(repo.name || "Repository")}</span>
            <span class="risk-badge branch mono">${iconSvg("git-branch")}<span>${escapeHtml(repo.branch || "HEAD")}</span></span>
            ${dirtyHtml}
            ${emptyHtml}
          </div>
          <code class="sb-repo-path mono" title="${escapeHtml(repo.path || "")}">${escapeHtml(repo.path || "")}</code>
        </div>
        <button type="button" class="btn">Start chat</button>
      `;
      card.querySelector("button").onclick = () => startSandboxChat(repo);
      reposEl.appendChild(card);
    });
  }

  const usedMb = Number(st.workbench_size_mb || 0);
  const maxMb = Math.max(1, Number(st.max_workbench_mb || 2048));
  const pct = Math.min(100, Math.max(0, (usedMb / maxMb) * 100));
  wbUsageEl.textContent = `${usedMb.toFixed(1)} / ${maxMb} MB`;
  wbBarEl.style.width = `${pct}%`;
  wbBarEl.className = `bar-fill bar-ram ${barSeverityClass(pct)}`;
  prunePolicyEl.textContent = `Prune > ${st.prune_days ?? 3} days`;

  const clearBtn = $("#btn-sb-clear-all");
  if (clearBtn) {
    clearBtn.textContent = state.sandboxClearAllArmed ? "Confirm Clear All?" : "Clear All";
  }

  const workbenches = Array.isArray(st.workbenches) ? st.workbenches : [];
  const wbBadge = $("#drawer-workbench-badge");
  if (wbBadge) {
    wbBadge.textContent = String(workbenches.length);
    wbBadge.classList.toggle("hidden", workbenches.length === 0);
  }

  if (!workbenches.length) {
    wbListEl.innerHTML = `<div class="empty-muted">No active workbench clones in ./data/workbench/.</div>`;
  } else {
    wbListEl.innerHTML = "";
    workbenches.forEach((wb) => {
      const card = document.createElement("div");
      card.className = "sb-wb-card";
      const wbName = wb.name || wb.repo_name || "workbench";
      const agentBranch = wb.agent_branch || wb.branch || "wmp/task";
      const targetBranch = wb.target_branch || "main";
      const aheadCount = Number(wb.commits_ahead || 0);
      const dirtyBadge = wb.dirty ? `<span class="risk-badge dirty">Dirty</span>` : "";
      const sizeText = wb.size_mb != null ? `${Number(wb.size_mb).toFixed(1)} MB` : "—";

      card.innerHTML = `
        <div class="sb-wb-card-top">
          <span class="sb-wb-name">${escapeHtml(wbName)}</span>
          <span class="mono ws-size">${escapeHtml(sizeText)}</span>
        </div>
        <code class="sb-repo-path mono" title="${escapeHtml(wb.source_repo || "")}">${escapeHtml(wb.source_repo || "")}</code>
        <div class="sb-wb-meta">
          <span class="risk-badge branch mono">${escapeHtml(agentBranch)} -&gt; ${escapeHtml(targetBranch)}</span>
          <span class="pattern-pill">${aheadCount} commit${aheadCount === 1 ? "" : "s"} ahead</span>
          ${dirtyBadge}
        </div>
        <div class="sb-wb-actions">
          <button type="button" class="btn-ghost btn-sm" data-act="diff">Review Diff</button>
          <button type="button" class="btn-danger-ghost btn-sm" data-act="delete">Delete Clone</button>
        </div>
      `;
      card.querySelector('[data-act="diff"]').onclick = () => openHandoffModal(wbName, false);
      card.querySelector('[data-act="delete"]').onclick = () => pruneWorkbenches({ all: false, repoName: wbName });
      wbListEl.appendChild(card);
    });
  }
}

function renderDrawerWorkbench() {
  const listEl = $("#drawer-workbench-list");
  if (!listEl) return;

  if (!state.sandboxAvailable) {
    listEl.innerHTML = `<div class="empty-muted">Sandbox API offline. Open Sandbox view once backend is running.</div>`;
    return;
  }

  const workbenches = (state.sandboxStatus && Array.isArray(state.sandboxStatus.workbenches))
    ? state.sandboxStatus.workbenches
    : [];

  if (!workbenches.length) {
    listEl.innerHTML = `<div class="empty-muted">No active workbench clones. Start a Repo chat to isolate edits here.</div>`;
    return;
  }

  listEl.innerHTML = "";
  workbenches.forEach((wb) => {
    const wbName = wb.name || wb.repo_name || "workbench";
    const agentBranch = wb.agent_branch || wb.branch || "wmp/task";
    const targetBranch = wb.target_branch || "main";
    const sizeText = wb.size_mb != null ? `${Number(wb.size_mb).toFixed(1)} MB` : "—";
    const dirtyBadge = wb.dirty ? `<span class="risk-badge dirty">Dirty</span>` : "";

    const item = document.createElement("div");
    item.className = "wb-mini-card";
    item.innerHTML = `
      <div class="wb-mini-top">
        <span class="wb-mini-name">${escapeHtml(wbName)}</span>
        <span class="ws-size">${escapeHtml(sizeText)}</span>
      </div>
      <div class="wb-mini-meta">
        <span class="mono">${escapeHtml(agentBranch)} -&gt; ${escapeHtml(targetBranch)}</span>
        ${dirtyBadge}
      </div>
      <div class="wb-mini-actions">
        <button type="button" class="btn-tiny" data-act="diff">Review Diff</button>
        <button type="button" class="btn-tiny" data-act="remove">Remove</button>
      </div>
    `;
    item.querySelector('[data-act="diff"]').onclick = () => openHandoffModal(wbName, false);
    item.querySelector('[data-act="remove"]').onclick = () => pruneWorkbenches({ all: false, repoName: wbName });
    listEl.appendChild(item);
  });
}

function hideWhitelistAlerts() {
  $("#sb-whitelist-error").classList.add("hidden");
  $("#sb-whitelist-error").innerHTML = "";
  $("#sb-risk-confirm-box").classList.add("hidden");
  state.sandboxPendingRisk = null;
}

function showWhitelistBlocked(reasons) {
  const errBox = $("#sb-whitelist-error");
  const list = Array.isArray(reasons) && reasons.length ? reasons : ["Directory is blocked by security policy."];
  errBox.innerHTML = `
    <strong>Directory Blocked</strong>
    <ul>${list.map((r) => `<li>${escapeHtml(r)}</li>`).join("")}</ul>
  `;
  errBox.classList.remove("hidden");
}

function showRiskConfirmationBox(path, reasons) {
  state.sandboxPendingRisk = { path, reasons };
  $("#sb-risk-path").textContent = path;
  $("#sb-risk-reasons").innerHTML = (reasons && reasons.length ? reasons : ["This directory may expose sensitive user files."])
    .map((r) => `<li>${escapeHtml(r)}</li>`)
    .join("");
  const chk = $("#chk-sb-confirm-risky");
  chk.checked = false;
  $("#btn-sb-confirm-risky").disabled = true;
  $("#sb-risk-confirm-box").classList.remove("hidden");
}

async function handleWhitelistAdd() {
  const input = $("#sb-whitelist-input");
  const rawPath = input.value.trim();
  if (!rawPath) {
    showToast("Enter a directory path to check and whitelist.", "warn");
    return;
  }

  hideWhitelistAlerts();
  const btn = $("#btn-sb-whitelist-add");
  btn.disabled = true;

  try {
    const checkRes = await postJson("/api/sandbox/whitelist/check", { path: rawPath });

    const checkData = await checkRes.json().catch(() => ({}));
    if (!checkRes.ok) {
      showWhitelistBlocked([extractErrorDetail(checkData, `Check failed (HTTP ${checkRes.status})`)]);
      return;
    }

    if (checkData.risk === "blocked" || checkData.allowed === false) {
      showWhitelistBlocked(checkData.reasons || ["Directory blocked by policy."]);
      return;
    }

    const resolvedPath = checkData.path || rawPath;
    const addRes = await postJson("/api/sandbox/whitelist", { path: resolvedPath, confirm_risky: false });
    const addData = await addRes.json().catch(() => ({}));

    if (addRes.status === 403) {
      const obj = extractPayloadObj(addData);
      showWhitelistBlocked(obj.reasons || [extractErrorDetail(addData, "Blocked by policy")]);
      return;
    }

    if (addRes.status === 409) {
      const obj = extractPayloadObj(addData);
      const reasons = obj.reasons || checkData.reasons || [extractErrorDetail(addData, "High-risk directory requires confirmation.")];
      showRiskConfirmationBox(obj.path || resolvedPath, reasons);
      return;
    }

    if (!addRes.ok) {
      showWhitelistBlocked([extractErrorDetail(addData, `Add failed (HTTP ${addRes.status})`)]);
      return;
    }

    input.value = "";
    state.sandboxStatus = addData.bwrap ? addData : (addData.status || addData);
    renderSandboxView();
    renderDrawerWorkbench();
    await fetchStatus();
    showToast(`Whitelisted ${resolvedPath} (read-only).`, "ok");
  } catch (err) {
    showWhitelistBlocked([`Request failed: ${err.message}`]);
  } finally {
    btn.disabled = false;
  }
}

async function confirmRiskyWhitelist() {
  if (!state.sandboxPendingRisk || !$("#chk-sb-confirm-risky").checked) return;
  const { path } = state.sandboxPendingRisk;
  const btn = $("#btn-sb-confirm-risky");
  btn.disabled = true;

  try {
    const res = await postJson("/api/sandbox/whitelist", { path, confirm_risky: true });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const obj = extractPayloadObj(data);
      showWhitelistBlocked(obj.reasons || [extractErrorDetail(data, `HTTP ${res.status}`)]);
      return;
    }
    hideWhitelistAlerts();
    $("#sb-whitelist-input").value = "";
    state.sandboxStatus = data.bwrap ? data : (data.status || data);
    renderSandboxView();
    renderDrawerWorkbench();
    await fetchStatus();
    showToast(`Granted read-only access to ${path}.`, "warn", 4800);
  } catch (err) {
    showToast(`Failed to confirm directory: ${err.message}`, "err");
  } finally {
    btn.disabled = false;
  }
}

async function removeWhitelistDir(dirPath) {
  try {
    const res = await fetch(`/api/sandbox/whitelist?path=${encodeURIComponent(dirPath)}`, {
      method: "DELETE",
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      showToast(`Remove failed: ${extractErrorDetail(data, `HTTP ${res.status}`)}`, "err");
      return;
    }
    state.sandboxStatus = data.bwrap ? data : (data.status || data);
    renderSandboxView();
    renderDrawerWorkbench();
    await fetchStatus();
    showToast(`Removed ${dirPath} from whitelist.`, "info");
  } catch (err) {
    showToast(`Remove error: ${err.message}`, "err");
  }
}

async function pruneWorkbenches({ all = false, repoName = null }) {
  try {
    const res = await postJson("/api/sandbox/workbench/prune", { all, repo_name: repoName });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      showToast(`Prune failed: ${extractErrorDetail(data, `HTTP ${res.status}`)}`, "err");
      return;
    }
    state.sandboxClearAllArmed = false;
    if (data.status) {
      state.sandboxStatus = data.status;
    } else {
      await fetchSandboxStatus({ silent: true });
    }
    renderSandboxView();
    renderDrawerWorkbench();
    await fetchStatus();
    const removedCount = Array.isArray(data.removed) ? data.removed.length : 0;
    showToast(
      removedCount > 0 ? `Removed ${removedCount} workbench clone${removedCount === 1 ? "" : "s"}.` : "No stale workbenches to prune.",
      "ok"
    );
  } catch (err) {
    showToast(`Workbench prune error: ${err.message}`, "err");
  }
}

async function startSandboxChat(repo) {
  const presetId = state.presets.sandbox ? "sandbox" : "coding";
  state.activePreset = presetId;
  try {
    await createNewConversation(presetId);
  } catch (err) {
    showToast(`Could not start the chat: ${err.message}`, "err", 6000);
    return;
  }
  const input = $("#prompt-input");
  const repoPath = repo.path || repo.name || "";
  input.value = `Work on the Git repository at ${repoPath} inside a sandbox workbench. First inspect its status and structure before proposing changes.\n\nTask: `;
  input.style.height = "auto";
  input.style.height = `${Math.min(input.scrollHeight, 180)}px`;
  input.focus();
  input.setSelectionRange(input.value.length, input.value.length);
  showToast(`Started Repo chat for ${repo.name || repoPath}`, "ok", 3000);
}

function parseSettingsPayload(ev) {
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

function putSettingsCard(wrap, change, fetchFirst = false) {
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

async function runSettingsAction(id, action) {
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

function formatChangeTime(iso) {
  const d = new Date(iso);
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

async function loadSettingsHistory() {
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

function parseHandoffPayload(ev) {
  if (!ev || ev.name !== "sandbox_handoff" || !ev.result) return null;
  try {
    const parsed = typeof ev.result === "string" ? JSON.parse(ev.result) : ev.result;
    if (parsed && parsed.handoff_card === true) {
      return parsed;
    }
  } catch {}
  return null;
}

function createHandoffCard(handoff) {
  const card = document.createElement("div");
  card.className = "handoff-card";

  const repoName = handoff.repo_name || "repository";
  const agentBranch = handoff.agent_branch || "wmp/proposal";
  const targetBranch = handoff.target_branch || "main";
  const testsRan = handoff.tests_ran === true;
  const testBadgeClass = testsRan ? "test-badge verified" : "test-badge unverified";
  const testBadgeIcon = testsRan ? "check" : "alert-triangle";
  const testBadgeLabel = testsRan ? "Tests Verified" : "No Tests / Unverified";

  const warnings = Array.isArray(handoff.warnings) ? [...handoff.warnings] : [];
  if (handoff.source_dirty && !warnings.some((w) => w.toLowerCase().includes("dirty") || w.toLowerCase().includes("uncommitted"))) {
    warnings.push("Source repository currently has uncommitted changes.");
  }
  if (handoff.branch_matches === false && !warnings.some((w) => w.toLowerCase().includes("branch"))) {
    warnings.push(`Source repository is on '${handoff.current_source_branch || "unknown"}' instead of '${targetBranch}'.`);
  }

  const commits = Array.isArray(handoff.commits) ? handoff.commits : [];
  const commitsHtml = commits.length
    ? `<ul class="handoff-commits">${commits
        .map((c) => {
          const sha = typeof c === "object" ? (c.sha || c.hash || "") : "";
          const subject = typeof c === "object" ? (c.subject || c.message || "") : String(c);
          return `<li class="handoff-commit-item"><span class="commit-sha">${escapeHtml(String(sha).slice(0, 8) || "commit")}</span><span>${escapeHtml(subject)}</span></li>`;
        })
        .join("")}</ul>`
    : "";

  const warningsHtml = warnings.length
    ? `<div class="handoff-warnings">${warnings.map((w) => `<div>${escapeHtml(w)}</div>`).join("")}</div>`
    : "";

  const commandsText = handoff.commands || "";
  const commandsHtml = commandsText
    ? `
      <div class="handoff-cmd-wrap">
        <div class="handoff-cmd-head">
          <span>Git Review &amp; Merge Commands</span>
          <button type="button" class="btn-tiny" data-act="copy-cmds">${iconSvg("copy")}<span>Copy Commands</span></button>
        </div>
        <pre class="tool-pre">${escapeHtml(commandsText)}</pre>
      </div>
    `
    : "";

  card.innerHTML = `
    <div class="handoff-header">
      <div class="handoff-title-group">
        ${iconSvg("git-merge")}
        <span class="handoff-repo-name">${escapeHtml(repoName)}</span>
        <span class="handoff-branch-pill mono">${escapeHtml(agentBranch)} -&gt; ${escapeHtml(targetBranch)}</span>
      </div>
      <span class="${testBadgeClass}">${iconSvg(testBadgeIcon)}<span>${testBadgeLabel}</span></span>
    </div>
    ${handoff.summary ? `<div class="handoff-summary">${escapeHtml(handoff.summary)}</div>` : ""}
    ${handoff.test_notes ? `<div class="handoff-test-notes"><strong>Test Notes:</strong> ${escapeHtml(handoff.test_notes)}</div>` : ""}
    ${warningsHtml}
    ${commitsHtml}
    ${commandsHtml}
    <div class="handoff-actions">
      <button type="button" class="btn-ghost" data-act="review-diff">${iconSvg("file-diff")}<span>Review Diff</span></button>
      <button type="button" class="btn-emerald" data-act="apply-merge">Apply Merge</button>
    </div>
  `;

  const copyBtn = card.querySelector('[data-act="copy-cmds"]');
  if (copyBtn) {
    copyBtn.onclick = () => {
      navigator.clipboard.writeText(commandsText);
      copyBtn.innerHTML = `${iconSvg("check")}<span>Copied</span>`;
      setTimeout(() => {
        copyBtn.innerHTML = `${iconSvg("copy")}<span>Copy Commands</span>`;
      }, 1500);
    };
  }

  card.querySelector('[data-act="review-diff"]').onclick = () => openHandoffModal(repoName, false);
  card.querySelector('[data-act="apply-merge"]').onclick = () => openHandoffModal(repoName, true);
  return card;
}

function renderColoredDiff(diffText) {
  const container = $("#hm-diff-view");
  if (!diffText || !diffText.trim()) {
    container.innerHTML = `<div class="diff-line diff-meta">No diff lines returned.</div>`;
    return;
  }
  const lines = String(diffText).split("\n");
  container.innerHTML = lines
    .map((line) => {
      let cls = "diff-ctx";
      if (line.startsWith("+++") || line.startsWith("---") || line.startsWith("diff ") || line.startsWith("index ")) {
        cls = "diff-meta";
      } else if (line.startsWith("@@")) {
        cls = "diff-hunk";
      } else if (line.startsWith("+")) {
        cls = "diff-add";
      } else if (line.startsWith("-")) {
        cls = "diff-del";
      }
      return `<div class="diff-line ${cls}">${escapeHtml(line || " ")}</div>`;
    })
    .join("");
}

function resetHandoffModalState() {
  $("#hm-error").classList.add("hidden");
  $("#hm-branch-mismatch").classList.add("hidden");
  $("#hm-source-dirty-box").classList.add("hidden");
  $("#hm-warnings").classList.add("hidden");
  $("#hm-merge-success-box").classList.add("hidden");
  $("#hm-conflict-box").classList.add("hidden");
  $("#chk-hm-allow-dirty").checked = false;
  state.handoffModal.conflictOutput = null;
}

async function openHandoffModal(repoName, focusMerge = false) {
  state.handoffModal.repoName = repoName;
  state.handoffModal.diffData = null;
  resetHandoffModalState();

  $("#handoff-modal-title").textContent = `Diff & Merge · ${repoName}`;
  $("#hm-branch-pill").textContent = "Loading...";
  $("#hm-loading").classList.remove("hidden");
  $("#hm-content").classList.add("hidden");
  $("#btn-hm-apply-merge").disabled = true;
  $("#handoff-modal").classList.remove("hidden");

  await loadHandoffDiff(repoName, focusMerge);
}

async function loadHandoffDiff(repoName, focusMerge = false) {
  const load = {};
  state.handoffModal.load = load;
  resetHandoffModalState();
  $("#btn-hm-apply-merge").disabled = true;
  $("#hm-loading").classList.remove("hidden");
  $("#hm-content").classList.add("hidden");

  try {
    const res = await fetch(`/api/sandbox/handoff/${encodeURIComponent(repoName)}/diff`);
    const data = await res.json().catch(() => ({}));
    if (state.handoffModal.load !== load) return;
    $("#hm-loading").classList.add("hidden");

    if (!res.ok) {
      $("#hm-error").textContent = extractErrorDetail(data, `Failed to load diff (HTTP ${res.status})`);
      $("#hm-error").classList.remove("hidden");
      return;
    }

    state.handoffModal.diffData = data;
    $("#hm-content").classList.remove("hidden");

    const agentBranch = data.agent_branch || "wmp/proposal";
    const targetBranch = data.target_branch || "main";
    const currentBranch = data.current_source_branch || targetBranch;
    const branchMatches = data.branch_matches !== undefined ? Boolean(data.branch_matches) : currentBranch === targetBranch;

    $("#hm-branch-pill").textContent = `${agentBranch} -> ${targetBranch}`;
    $("#hm-source-repo").textContent = data.source_repo || "—";
    $("#hm-branch-status").textContent = `target: ${targetBranch} · current: ${currentBranch}`;

    if (!branchMatches) {
      const mm = $("#hm-branch-mismatch");
      mm.innerHTML = `<strong>Branch Mismatch:</strong> Source repository is currently on <code>${escapeHtml(currentBranch)}</code>, expected <code>${escapeHtml(targetBranch)}</code>. Switch back to <code>${escapeHtml(targetBranch)}</code> and click Refresh before merging.`;
      mm.classList.remove("hidden");
    }

    if (data.source_dirty) {
      $("#hm-source-dirty-box").classList.remove("hidden");
    }

    const extraWarnings = Array.isArray(data.warnings) ? data.warnings : [];
    if (extraWarnings.length) {
      const warnBox = $("#hm-warnings");
      warnBox.innerHTML = extraWarnings.map((w) => `<div>${escapeHtml(w)}</div>`).join("");
      warnBox.classList.remove("hidden");
    }

    const commits = Array.isArray(data.commits) ? data.commits : [];
    const commitsEl = $("#hm-commits");
    commitsEl.innerHTML = commits.length
      ? commits
          .map((c) => {
            const sha = typeof c === "object" ? (c.sha || c.hash || "") : "";
            const subject = typeof c === "object" ? (c.subject || c.message || "") : String(c);
            return `<li class="handoff-commit-item"><span class="commit-sha">${escapeHtml(String(sha).slice(0, 8) || "commit")}</span><span>${escapeHtml(subject)}</span></li>`;
          })
          .join("")
      : `<li class="empty-muted">No commits listed.</li>`;

    $("#hm-diff-stat").textContent = data.diff_stat || "";
    renderColoredDiff(data.diff || data.patch || data.diff_text || "");
    $("#hm-commands-block").textContent = data.commands || "";

    const applyBtn = $("#btn-hm-apply-merge");
    applyBtn.textContent = `Confirm & Apply Merge into ${targetBranch}`;
    applyBtn.disabled = !branchMatches;

    if (focusMerge && branchMatches) {
      applyBtn.focus();
    }
  } catch (err) {
    if (state.handoffModal.load !== load) return;
    $("#hm-loading").classList.add("hidden");
    $("#hm-error").textContent = `Failed to load handoff diff: ${err.message}`;
    $("#hm-error").classList.remove("hidden");
  }
}

function closeHandoffModal() {
  state.handoffModal.load = null;
  $("#handoff-modal").classList.add("hidden");
}

async function applyHandoffMerge() {
  const repoName = state.handoffModal.repoName;
  if (!repoName || state.handoffModal.busy) return;

  const load = state.handoffModal.load;
  const stillOpen = () => state.handoffModal.load === load;
  const allowDirty = Boolean($("#chk-hm-allow-dirty").checked);
  const applyBtn = $("#btn-hm-apply-merge");
  state.handoffModal.busy = true;
  applyBtn.disabled = true;
  applyBtn.textContent = "Applying Merge...";
  $("#hm-error").classList.add("hidden");
  $("#hm-conflict-box").classList.add("hidden");

  try {
    const res = await postJson(`/api/sandbox/handoff/${encodeURIComponent(repoName)}/merge`, {
      confirm: true,
      allow_dirty: allowDirty,
    });
    const data = await res.json().catch(() => ({}));
    const obj = extractPayloadObj(data);

    if (res.status === 409 && obj.conflict) {
      showToast("Merge conflicted and was safely aborted — repo untouched.", "warn", 5500);
      if (!stillOpen()) return;
      const conflictText = obj.conflict_output || obj.message || "Merge conflict detected.";
      state.handoffModal.conflictOutput = conflictText;
      $("#hm-conflict-output").textContent = conflictText;
      $("#hm-conflict-box").classList.remove("hidden");
      return;
    }

    if (!res.ok || obj.merged === false) {
      throw new Error(extractErrorDetail(data, `HTTP ${res.status}`));
    }

    if (stillOpen()) {
      const okBox = $("#hm-merge-success-box");
      const shaStr = obj.commit ? ` (${String(obj.commit).slice(0, 8)})` : "";
      okBox.innerHTML = `<strong>Merged into ${escapeHtml(obj.target_branch || "target branch")}${escapeHtml(shaStr)}.</strong> ${escapeHtml(obj.message || "")}`;
      okBox.classList.remove("hidden");
    }
    showToast(`Merged ${repoName} into ${obj.target_branch || "target branch"}.`, "ok", 5000);
    await fetchSandboxStatus({ silent: true });
    await fetchStatus();
  } catch (err) {
    if (stillOpen()) {
      $("#hm-error").textContent = `Merge failed: ${err.message}`;
      $("#hm-error").classList.remove("hidden");
    } else {
      showToast(`Merging ${repoName} failed: ${err.message}`, "err", 6000);
    }
  } finally {
    state.handoffModal.busy = false;
    if (!stillOpen()) return;
    const diffData = state.handoffModal.diffData;
    const targetBranch = (diffData && diffData.target_branch) || "target";
    applyBtn.textContent = `Confirm & Apply Merge into ${targetBranch}`;
    const mergedDone = !$("#hm-merge-success-box").classList.contains("hidden");
    const mismatch = !$("#hm-branch-mismatch").classList.contains("hidden");
    applyBtn.disabled = mergedDone || mismatch;
  }
}

function sendConflictToAssistant() {
  const repoName = state.handoffModal.repoName || "repository";
  const diffData = state.handoffModal.diffData || {};
  const targetBranch = diffData.target_branch || "main";
  const agentBranch = diffData.agent_branch || "wmp/proposal";
  const conflictOut = state.handoffModal.conflictOutput || "";

  closeHandoffModal();
  setView("chat");
  const input = $("#prompt-input");
  input.value =
    `Merging '${agentBranch}' into '${targetBranch}' for '${repoName}' conflicted and was aborted safely.\n` +
    `Please sync/merge '${targetBranch}' into '${agentBranch}' inside the workbench '${repoName}', resolve the conflicts, re-run tests, and generate a new sandbox_handoff.\n\n` +
    `Conflict output:\n\`\`\`\n${conflictOut}\n\`\`\``;
  input.style.height = "auto";
  input.style.height = `${Math.min(input.scrollHeight, 180)}px`;
  input.focus();
  showToast("Conflict details loaded into chat prompt.", "info", 3500);
}

function renderDownloadProgress(download) {
  const wrap = $("#download-progress-wrap");
  const bar = $("#download-progress-bar");
  const meta = $("#download-progress-meta");
  const logsStrip = $("#logs-download-strip");
  const logsText = $("#logs-download-text");
  const logsBar = $("#logs-download-bar");

  if (!download || !download.active) {
    if (wrap) wrap.classList.add("hidden");
    if (logsStrip) logsStrip.classList.add("hidden");
    return;
  }

  const pct = Math.min(100, Math.max(0, Number(download.percent || 0)));
  if (wrap && bar) {
    wrap.classList.remove("hidden");
    bar.style.width = `${pct}%`;
    if (meta) {
      meta.textContent = download.current_file
        ? download.current_file
        : `${pct.toFixed(1)}% downloaded`;
      meta.title = download.summary || "";
    }
  }
  if (logsStrip && logsText && logsBar) {
    logsStrip.classList.remove("hidden");
    logsText.textContent = download.summary || `Downloading (${pct.toFixed(1)}%)`;
    logsBar.style.width = `${pct}%`;
  }
}

function openLogsModal() {
  const modal = $("#logs-modal");
  modal.classList.remove("hidden");
  renderDownloadProgress(state.downloadProgress || null);
  startLogsStream();
}

function closeLogsModal() {
  stopLogsStream();
  $("#logs-modal").classList.add("hidden");
}

function stopLogsStream() {
  if (state.logsEventSource) {
    state.logsEventSource.close();
    state.logsEventSource = null;
  }
  const pill = $("#logs-stream-status");
  if (pill) {
    pill.textContent = "Disconnected";
    pill.classList.remove("connected");
  }
}

function startLogsStream() {
  stopLogsStream();
  const out = $("#logs-output");
  const pill = $("#logs-stream-status");
  out.textContent = "Connecting to llama-server log stream...\n";
  pill.textContent = "Connecting...";

  const es = new EventSource("/api/docker/logs?tail=250");
  state.logsEventSource = es;

  let firstChunk = true;
  es.addEventListener("open", () => {
    pill.textContent = "Live";
    pill.classList.add("connected");
  });

  es.addEventListener("log", (ev) => {
    try {
      const data = JSON.parse(ev.data);
      if (firstChunk) {
        out.textContent = "";
        firstChunk = false;
      }
      out.textContent += `${stripAnsi(data.line || "")}\n`;
      if (out.textContent.length > 220000) {
        out.textContent = out.textContent.slice(-180000);
      }
      if ($("#chk-logs-autoscroll").checked) {
        out.scrollTop = out.scrollHeight;
      }
    } catch {}
  });

  es.addEventListener("done", () => {
    pill.textContent = "Ended";
    pill.classList.remove("connected");
    es.close();
    state.logsEventSource = null;
  });

  es.onerror = () => {
    if (state.logsEventSource) {
      pill.textContent = "Closed";
      pill.classList.remove("connected");
      es.close();
      state.logsEventSource = null;
    }
  };
}

function formatContextShort(ctx) {
  const n = Number(ctx);
  if (!Number.isFinite(n) || n <= 0) return "—";
  if (n % 1024 === 0) return `${n / 1024}K`;
  return `${(n / 1024).toFixed(1)}K`;
}

function syncCtxActiveHighlight() {
  const input = $("#set-ctx-size");
  const curVal = parseInt(input?.value || "", 10);
  const maxFit = Number(state.maxContextEstimate?.max_fit_ctx);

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
  state.maxContextEstimate = mc;

  const maxBtn = $("#btn-ctx-max-fit");
  const hint = $("#ctx-fit-hint");
  const chipsWrap = $("#ctx-quick-chips");
  const maxCtx = Number(mc.max_fit_ctx);

  if (maxBtn && Number.isFinite(maxCtx)) {
    maxBtn.textContent = `Max (Fit · ${formatContextShort(maxCtx)})`;
    maxBtn.title = `Set Context Size to ${maxCtx.toLocaleString()} tokens (${mc.summary || "hardware fit"})`;
  }

  if (hint) {
    const gpuPrefix = mc.gpu_name ? `${mc.gpu_name} · ` : "";
    hint.textContent = `${gpuPrefix}${mc.summary || `Max fit: ${maxCtx.toLocaleString()} tokens`}`;
  }

  if (chipsWrap) {
    chipsWrap.innerHTML = "";
    const presets = Array.isArray(mc.presets) ? mc.presets : [];
    presets.forEach((val) => {
      const num = Number(val);
      if (!Number.isFinite(num)) return;
      const chip = document.createElement("button");
      chip.type = "button";
      const isMax = num === maxCtx;
      chip.className = isMax ? "ctx-chip is-max" : "ctx-chip";
      chip.dataset.ctx = String(num);
      chip.textContent = isMax ? `Max ${formatContextShort(num)}` : formatContextShort(num);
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
  const reqSeq = ++state.maxContextReqSeq;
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
    if (reqSeq !== state.maxContextReqSeq) return null;
    renderMaxContextEstimate(mc);
    return mc;
  } catch {
    return null;
  }
}

function scheduleMaxContextRefresh(delayMs = 150) {
  if (state.maxContextDebounceTimer) {
    clearTimeout(state.maxContextDebounceTimer);
  }
  state.maxContextDebounceTimer = setTimeout(() => {
    state.maxContextDebounceTimer = null;
    fetchMaxContextEstimate();
  }, delayMs);
}

async function applyMaxFitContext() {
  const btn = $("#btn-ctx-max-fit");
  if (btn) btn.disabled = true;
  try {
    if (state.maxContextDebounceTimer) {
      clearTimeout(state.maxContextDebounceTimer);
      state.maxContextDebounceTimer = null;
    }
    const mc = (await fetchMaxContextEstimate()) || state.maxContextEstimate;
    if (!mc || !Number.isFinite(Number(mc.max_fit_ctx))) {
      showToast("Unable to determine hardware max context fit.", "warn");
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

function initNumberSteppers() {
  document.querySelectorAll(".num-stepper").forEach((stepper) => {
    const input = stepper.querySelector('input[type="number"]');
    if (!input) return;
    stepper.querySelectorAll(".stepper-btn").forEach((btn) => {
      btn.onclick = () => {
        const dir = parseInt(btn.dataset.dir || "1", 10);
        const step = parseFloat(input.step || "1") || 1;
        const min = input.min !== "" ? parseFloat(input.min) : -Infinity;
        const max = input.max !== "" ? parseFloat(input.max) : Infinity;
        const cur = parseFloat(input.value);
        const base = Number.isFinite(cur) ? cur : Number.isFinite(min) ? min : 0;
        let next = base + dir * step;
        if (Number.isFinite(min)) next = Math.max(min, next);
        if (Number.isFinite(max)) next = Math.min(max, next);
        const formatted = Number.isInteger(step) ? Math.round(next) : Number(next.toFixed(4));
        input.value = String(formatted);
        input.dispatchEvent(new Event("input", { bubbles: true }));
        input.dispatchEvent(new Event("change", { bubbles: true }));
      };
    });
  });
}

async function openSettingsModal() {
  const modal = $("#settings-modal");
  modal.classList.remove("hidden");
  fillHarnessSettingsFields();
  if (state.maxContextDebounceTimer) {
    clearTimeout(state.maxContextDebounceTimer);
    state.maxContextDebounceTimer = null;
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
  if (state.maxContextDebounceTimer) {
    clearTimeout(state.maxContextDebounceTimer);
    state.maxContextDebounceTimer = null;
  }
  $("#settings-modal").classList.add("hidden");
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

async function saveSettings(applyRestart) {
  const payload = {
    CTX_SIZE: parseInt($("#set-ctx-size").value, 10),
    VRAM_FIT_TARGET_MIB: parseInt($("#set-vram-fit").value, 10),
    CPU_THREADS: parseInt($("#set-cpu-threads").value, 10),
    IDLE_STOP_MINUTES: parseInt($("#set-idle-stop").value, 10),
    apply_restart: applyRestart,
  };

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
        showToast("Settings saved & llama-server restarted.", "ok");
      }
    } else {
      showToast("Settings saved to .env.", "ok");
    }
    await fetchStatus();
  } catch (err) {
    showToast(`Save failed: ${err.message}`, "err", 5500);
  } finally {
    saveBtn.disabled = false;
    restartBtn.disabled = false;
  }
}

function openQuitModal() {
  if (state.shuttingDown) return;
  $("#quit-modal-warn").classList.toggle("hidden", !state.runningChats.size && !state.comparing);
  $("#quit-modal-status").textContent = "";
  $("#btn-quit-cancel").disabled = false;
  $("#btn-quit-confirm").disabled = false;
  $("#quit-modal").classList.remove("hidden");
  $("#btn-quit-cancel").focus();
}

function closeQuitModal() {
  if (state.shuttingDown) return;
  $("#quit-modal").classList.add("hidden");
}

async function confirmQuitHarness() {
  if (state.shuttingDown) return;
  state.shuttingDown = true;
  $("#btn-quit-cancel").disabled = true;
  $("#btn-quit-confirm").disabled = true;
  $("#quit-modal-status").textContent = "Stopping llama-server\u2026";
  stopTaskManagerPolling();
  stopLogsStream();
  try {
    await fetch("/api/harness/shutdown", { method: "POST" });
  } catch {}
  $("#quit-modal").classList.add("hidden");
  $("#shutdown-overlay").classList.remove("hidden");
}

const TM_CONFIRM_MS = 5000;

function startTaskManagerPolling() {
  stopTaskManagerPolling();
  if (!state.tmAutoRefresh || state.view !== "task-manager") return;
  state.tmTimer = setInterval(() => {
    if (state.view === "task-manager" && state.tmAutoRefresh && !state.shuttingDown) {
      refreshTaskManager();
    }
  }, 2000);
}

function stopTaskManagerPolling() {
  if (state.tmTimer) {
    clearInterval(state.tmTimer);
    state.tmTimer = null;
  }
}

async function refreshTaskManager() {
  if (state.shuttingDown) return;
  try {
    const [telRes, procRes] = await Promise.all([
      fetch("/api/system/telemetry"),
      fetch(`/api/system/processes?grouped=${state.tmGrouped}&include_system=${state.tmIncludeSystem}`),
    ]);
    if (telRes.ok) {
      renderTelemetryCards(await telRes.json());
    }
    if (procRes.ok) {
      const pData = await procRes.json();
      state.tmProcesses = pData.processes || [];
      renderProcessTable();
    }
    const now = new Date();
    $("#tm-updated-label").textContent = `Updated ${now.toLocaleTimeString()}`;
  } catch (err) {
    $("#tm-updated-label").textContent = `Telemetry error: ${err.message}`;
  }
}

function gbText(gb) {
  return `${Number(gb || 0).toFixed(1)} GB`;
}

function renderSplitStat(prefix, total, parts) {
  const used = parts.filter((p) => p.used).reduce((sum, p) => sum + p.value, 0);
  const free = Math.max(0, total - parts.reduce((sum, p) => sum + p.value, 0));
  $(`#${prefix}-num`).innerHTML = `${used.toFixed(1)} <small>/ ${total.toFixed(1)} GB</small>`;
  $(`#${prefix}-bar`).innerHTML = parts
    .filter((p) => p.value > 0 && total > 0)
    .map((p) => `<i class="seg-${p.key}" style="width:${(p.value / total) * 100}%"></i>`)
    .join("");
  $(`#${prefix}-legend`).innerHTML = [...parts.filter((p) => p.value > 0 || p.always), { key: "free", label: "Free", value: free }]
    .map((p) => `<span class="legend-item"><span class="legend-swatch seg-${p.key}"></span>${p.label} <b>${gbText(p.value)}</b></span>`)
    .join("");
}

function renderCpuCores(cpu) {
  const el = $("#tm-cpu-cores");
  const per = cpu.per_core_pct || [];
  const layout = Array.isArray(cpu.layout) && cpu.layout.length ? cpu.layout : per.map((_, i) => ({ type: "p", threads: [i] }));
  const total = layout.reduce((n, c) => n + c.threads.length, 0);
  const key = layout.map((c) => `${c.type}${c.threads.join(".")}`).join(",");
  if (el.dataset.key !== key) {
    const cols = total <= 32 ? total : 32;
    el.style.gridTemplateColumns = `repeat(${cols}, minmax(0, 1fr))`;
    el.classList.toggle("rows", total > cols);
    el.innerHTML = layout
      .map((c) => `<span class="cpu-core ${c.type === "e" ? "e" : "p"}" style="grid-column: span ${c.threads.length}">${c.threads.map((t) => `<span class="cpu-thread" data-t="${Number(t)}"><i></i></span>`).join("")}</span>`)
      .join("");
    el.dataset.key = key;
  }
  el.querySelectorAll(".cpu-thread").forEach((th) => {
    const pct = Math.max(0, Math.min(100, Number(per[Number(th.dataset.t)] || 0)));
    th.firstElementChild.style.height = `${pct}%`;
  });
}

function renderTelemetryCards(t) {
  const cpu = t.cpu || {};
  $("#tm-cpu-pct").textContent = `${Number(cpu.total_pct || 0).toFixed(0)}%`;
  renderCpuCores(cpu);

  const ram = t.ram || {};
  renderSplitStat("tm-ram", Number(ram.total_gb || 0), [
    { key: "apps", label: "Apps", value: Number(ram.used_gb || 0), used: true, always: true },
    { key: "model", label: "Model", value: Number(ram.model_gb || 0), used: true },
    { key: "cache", label: "Other cache", value: Number(ram.cache_gb || 0), always: true },
  ]);

  const sw = t.swap || {};
  $("#tm-swap").textContent = sw.total_gb > 0 ? `${Number(sw.used_gb || 0).toFixed(1)} / ${Number(sw.total_gb).toFixed(1)} GB` : "Off";

  const gpu = t.gpu || {};
  if (gpu.available) {
    const total = Number(gpu.vram_total_mib || 0) / 1024;
    const model = Number(gpu.model_vram_mib || 0) / 1024;
    const other = Math.max(0, Number(gpu.vram_used_mib || 0) / 1024 - model);
    renderSplitStat("tm-gpu", total, [
      { key: "model", label: "Model", value: model, used: true },
      { key: "other", label: "Other", value: other, used: true, always: true },
    ]);
    $("#tm-gpu-name").textContent = String(gpu.name || "GPU").replace(/^NVIDIA\s+/i, "").replace(/^GeForce\s+/i, "").replace(/\s+GPU$/i, "");
    const parts = [`Busy ${gpu.gpu_util_pct != null ? Math.round(gpu.gpu_util_pct) : "—"}%`];
    if (gpu.temp_c != null) parts.push(`${Math.round(gpu.temp_c)} °C`);
    if (gpu.power_w != null) parts.push(`${Math.round(gpu.power_w)}${gpu.power_limit_w != null ? " / " + Math.round(gpu.power_limit_w) : ""} W`);
    $("#tm-gpu-extra").textContent = parts.join(" · ");
  } else {
    $("#tm-gpu-num").textContent = "—";
    $("#tm-gpu-bar").innerHTML = "";
    $("#tm-gpu-legend").innerHTML = "";
    $("#tm-gpu-name").textContent = "No NVIDIA GPU found";
    $("#tm-gpu-extra").textContent = "";
  }
}

function getSortedFilteredProcesses() {
  const q = state.tmSearch.trim().toLowerCase();
  let list = state.tmProcesses;
  if (q) {
    list = list.filter((p) => {
      const name = String(p.name || "").toLowerCase();
      const cmd = String(p.command || "").toLowerCase();
      const pids = (p.pids || [p.pid]).join(" ");
      return name.includes(q) || cmd.includes(q) || pids.includes(q);
    });
  }

  const key = state.tmSortKey;
  const dir = state.tmSortDir === "asc" ? 1 : -1;
  return [...list].sort((a, b) => {
    let av = a[key];
    let bv = b[key];
    if (key === "ram_mib") {
      av = (a.ram_mib || 0) + (a.model_mib || 0);
      bv = (b.ram_mib || 0) + (b.model_mib || 0);
    }
    if (typeof av === "string" || typeof bv === "string") {
      return String(av || "").localeCompare(String(bv || "")) * dir;
    }
    return ((Number(av) || 0) - (Number(bv) || 0)) * dir;
  });
}

function updateSortIndicators() {
  document.querySelectorAll(".tm-table th.sortable").forEach((th) => {
    const k = th.dataset.sort;
    const isActive = k === state.tmSortKey;
    th.classList.toggle("active-sort", isActive);
    const ind = th.querySelector(".sort-ind");
    if (ind) {
      ind.textContent = isActive ? (state.tmSortDir === "asc" ? "▲" : "▼") : "";
    }
  });
}

function renderProcessTable() {
  const tbody = $("#tm-proc-tbody");
  const items = getSortedFilteredProcesses();
  const unitLabel = state.tmGrouped ? "apps" : "processes";
  $("#tm-proc-count").textContent = `${items.length} ${unitLabel}`;
  updateSortIndicators();

  if (!items.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="tm-empty">Nothing matches.</td></tr>`;
    return;
  }

  if (state.tmConfirm && Date.now() > state.tmConfirm.expiresAt) {
    state.tmConfirm = null;
  }
  const keepFocus = tbody.contains(document.activeElement);

  const frag = document.createDocumentFragment();
  items.forEach((proc) => {
    const tr = document.createElement("tr");
    if (proc.protected) tr.className = "row-protected";

    const count = proc.pid_count || 1;
    const subline = state.tmGrouped
      ? proc.model_mib > 0 ? proc.command || "" : `${count} ${count === 1 ? "process" : "processes"}`
      : `PID ${proc.pid} · ${proc.command || ""}`;
    const modelLine = proc.model_mib > 0 ? `<span class="proc-model">+ ${gbText(proc.model_mib / 1024)} model</span>` : "";

    let actionsHtml = "";
    if (proc.protected || !proc.is_own_user) {
      const badgeIcon = proc.is_own_user ? iconSvg("shield-check") : iconSvg("lock");
      const badgeLabel = proc.is_own_user ? "Protected" : "Read-only";
      actionsHtml = `<span class="shield-badge" title="${escapeHtml(proc.protected_reason || "Protected process")}">${badgeIcon}<span>${badgeLabel}</span></span>`;
    } else {
      const confirming = state.tmConfirm && state.tmConfirm.id === proc.id;
      const id = escapeHtml(proc.id);
      const hidden = confirming ? ' tabindex="-1" aria-hidden="true"' : "";
      let confirmHtml = "";
      if (confirming) {
        const label = state.tmConfirm.force ? "Confirm kill" : "Confirm end";
        const elapsed = Math.max(0, Date.now() - (state.tmConfirm.expiresAt - TM_CONFIRM_MS));
        confirmHtml = `<button type="button" class="btn-confirm" data-motion="countdown" data-action="confirm" data-id="${id}" style="--countdown-ms:${TM_CONFIRM_MS}ms;--countdown-elapsed:-${elapsed}ms"><span>${label}</span></button>`;
      }
      actionsHtml = `
        <div class="action-group${confirming ? " confirming" : ""}">
          <button type="button" class="btn-end" data-action="end" data-id="${id}" title="Gracefully terminate (SIGTERM)"${hidden}>End task</button>
          <button type="button" class="btn-kill" data-action="kill" data-id="${id}" title="Force kill (SIGKILL)"${hidden}>Kill</button>
          ${confirmHtml}
        </div>
      `;
    }

    tr.innerHTML = `
      <td class="proc-name-cell">
        <div class="proc-name">${escapeHtml(proc.name)}</div>
        <div class="proc-cmd">${escapeHtml(subline)}</div>
      </td>
      <td class="num">${escapeHtml(formatRamMib(proc.ram_mib))}${modelLine}</td>
      <td class="num">${escapeHtml(formatMib(proc.vram_mib))}</td>
      <td class="num">${Number(proc.cpu_pct || 0).toFixed(1)}%</td>
      <td class="col-actions">${actionsHtml}</td>
    `;

    frag.appendChild(tr);
  });

  tbody.innerHTML = "";
  tbody.appendChild(frag);
  if (keepFocus) {
    const confirmBtn = tbody.querySelector(".btn-confirm");
    if (confirmBtn) confirmBtn.focus({ preventScroll: true });
  }
}

function cancelTmConfirm() {
  clearTimeout(state.tmConfirmTimer);
  state.tmConfirmTimer = null;
  if (!state.tmConfirm) return;
  state.tmConfirm = null;
  renderProcessTable();
}

async function handleProcessActionClick(ev) {
  const btn = ev.target.closest("button[data-action]");
  if (!btn) return;
  const action = btn.dataset.action;
  const rowId = btn.dataset.id;

  if (action === "end" || action === "kill") {
    clearTimeout(state.tmConfirmTimer);
    state.tmConfirm = {
      id: rowId,
      force: action === "kill",
      expiresAt: Date.now() + TM_CONFIRM_MS,
    };
    state.tmConfirmTimer = setTimeout(cancelTmConfirm, TM_CONFIRM_MS);
    btn.focus({ preventScroll: true });
    renderProcessTable();
    return;
  }

  if (action === "confirm" && state.tmConfirm && state.tmConfirm.id === rowId) {
    const force = state.tmConfirm.force;
    const proc = state.tmProcesses.find((p) => p.id === rowId);
    clearTimeout(state.tmConfirmTimer);
    state.tmConfirmTimer = null;
    state.tmConfirm = null;
    if (!proc) {
      renderProcessTable();
      return;
    }

    btn.disabled = true;
    btn.textContent = force ? "Killing…" : "Ending…";
    try {
      const res = await postJson("/api/system/kill", { pids: proc.pids || [proc.pid], force });
      const data = await res.json();
      if (!res.ok) {
        const msg = extractErrorDetail(data, `Refused (HTTP ${res.status})`);
        showToast(msg, "err", 5500);
      } else {
        const freedParts = [];
        if (data.freed_ram_mib_est > 0) freedParts.push(`${formatRamMib(data.freed_ram_mib_est)} RAM`);
        if (data.freed_vram_mib_est > 0) freedParts.push(`${formatMib(data.freed_vram_mib_est)} VRAM`);
        const freedSuffix = freedParts.length ? ` · freed ~${freedParts.join(" + ")}` : "";
        showToast(
          `${force ? "Killed" : "Ended"} "${proc.name}" (${(proc.pids || [proc.pid]).length} PID${(proc.pids || []).length > 1 ? "s" : ""})${freedSuffix}`,
          "ok",
          4800
        );
      }
    } catch (err) {
      showToast(`Failed to terminate process: ${err.message}`, "err", 5000);
    } finally {
      await refreshTaskManager();
      await fetchStatus();
    }
  }
}

async function refreshConversationList() {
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

function compareModels() {
  return state.library.filter((r) => r.state === "ready");
}

function compareName(r) {
  return [r.quant, r.extra_args].filter(Boolean).join(" · ");
}

function addCompareEntry() {
  const models = compareModels();
  const used = new Set(state.compare.entries.map((e) => e.key));
  const next = models.find((r) => !used.has(libKey(r))) || models.find((r) => r.active) || models[0];
  if (next) state.compare.entries.push({ key: libKey(next), flags: next.extra_args || "" });
}

async function refreshCompare() {
  clearTimeout(state.compare.timer);
  try {
    const res = await fetch("/api/compare");
    if (res.ok) state.compare.data = await res.json();
  } catch {}
  renderCompare();
  scheduleCompareRefresh();
}

function scheduleCompareRefresh() {
  clearTimeout(state.compare.timer);
  const data = state.compare.data;
  if (state.view === "compare" && data && data.running) state.compare.timer = setTimeout(refreshCompare, 500);
}

async function compareAction(url, options) {
  const cmp = state.compare;
  cmp.busy = true;
  cmp.error = "";
  renderCompare();
  try {
    const res = await fetch(url, options);
    const data = await res.json();
    if (res.ok) cmp.data = data;
    else cmp.error = extractErrorDetail(data, `HTTP ${res.status}`);
  } catch (err) {
    cmp.error = err.message;
  } finally {
    cmp.busy = false;
    renderCompare();
    scheduleCompareRefresh();
  }
}

function toggleCompareRun() {
  const cmp = state.compare;
  if (cmp.data && cmp.data.running) {
    compareAction("/api/compare/stop", { method: "POST" });
    return;
  }
  const entries = cmp.entries.map((e) => {
    const r = state.library.find((row) => libKey(row) === e.key);
    return { repo: r.repo, quant: r.quant, extra_args: e.flags };
  });
  compareAction("/api/compare/start", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ entries, repeats: cmp.repeats }),
  });
}

function compareProgressText(p) {
  if (p.phase === "stopping") return "Stopping";
  if (p.phase === "restoring") return "Loading your model again";
  const where = p.entries > 1 ? ` · ${p.entry} of ${p.entries}` : "";
  if (p.phase === "loading") return `Loading ${p.model}${where}`;
  const run = p.repeats > 1 ? ` · run ${p.run} of ${p.repeats}` : "";
  return `${p.model}${where} · ${p.task} · ${p.task_index} of ${p.tasks}${run}`;
}

function renderCompareEntries(running) {
  const cmp = state.compare;
  const models = compareModels();
  const known = new Set(models.map(libKey));
  cmp.entries = cmp.entries.filter((e) => known.has(e.key));
  if (!cmp.entries.length) addCompareEntry();
  const sig = JSON.stringify([models.map((r) => [libKey(r), r.alias]), cmp.entries.map((e) => e.key), running]);
  const list = $("#compare-entries");
  if (list.dataset.sig === sig) return;
  list.dataset.sig = sig;
  const off = running ? "disabled" : "";
  list.innerHTML = cmp.entries.length
    ? cmp.entries
        .map((e, i) => {
          const options = models
            .map((r) => {
              const key = libKey(r);
              return `<option value="${escapeHtml(key)}" ${key === e.key ? "selected" : ""}>${escapeHtml(`${r.alias} · ${r.quant}`)}</option>`;
            })
            .join("");
          return `<div class="compare-entry" data-index="${i}">
            <select class="input" aria-label="Model ${i + 1}" ${off}>${options}</select>
            <input type="text" class="input mono" aria-label="Flags for model ${i + 1}" placeholder="No flags" value="${escapeHtml(e.flags)}" spellcheck="false" autocomplete="off" ${off} />
            <button type="button" class="btn-icon" aria-label="Remove model ${i + 1}" ${running || cmp.entries.length < 2 ? "disabled" : ""}>${iconSvg("x")}</button>
          </div>`;
        })
        .join("")
    : `<p class="muted">No downloaded models</p>`;
}

const COMPARE_OUTCOMES = {
  passed: { icon: "check", tone: "pass", word: "Passed" },
  wrong: { icon: "x", tone: "fail", word: "Wrong" },
  slow: { icon: "clock", tone: "slow", word: "Too slow" },
};

function compareScore(score, repeats, running) {
  const now = running ? `<span class="cmp-now"><span class="live-dot" aria-hidden="true"></span><span id="compare-now"></span></span>` : "";
  if (!score || !score.runs) return now || `<span class="muted">—</span>`;
  const sec = now || formatSeconds(score.sec / score.runs);
  if (!score.outcomes) {
    const passed = score.passed === score.runs;
    const word = score.runs > 1 ? `${score.passed}/${score.runs}` : "";
    const label = passed ? "Passed" : score.passed ? "Partly passed" : "Failed";
    return `<span class="cmp-score ${passed ? "pass" : "fail"}">${iconSvg(passed ? "check" : "x")}<span class="sr-only">${label}</span>${word}</span><span class="cmp-sec">${sec}</span>`;
  }
  if (repeats === 1) {
    const { icon, tone, word } = COMPARE_OUTCOMES[score.outcomes[0]];
    const label = tone === "pass" ? `<span class="sr-only">${word}</span>` : word;
    return `<span class="cmp-score ${tone}">${iconSvg(icon)}${label}</span>${tone === "slow" ? "" : `<span class="cmp-sec">${sec}</span>`}`;
  }
  const marks = score.outcomes
    .map((o) => COMPARE_OUTCOMES[o])
    .map(({ icon, tone, word }) => `<span class="cmp-score ${tone}" title="${word}">${iconSvg(icon)}<span class="sr-only">${word}</span></span>`)
    .join("");
  return `<span class="cmp-marks">${marks}</span><span class="cmp-sec">${sec}</span>`;
}

function comparePoints(score, max, running) {
  const now = running ? `<span class="cmp-now"><span class="live-dot" aria-hidden="true"></span><span id="compare-now"></span></span>` : "";
  if (!score || !score.runs) return now || `<span class="muted">—</span>`;
  const points = score.points.reduce((n, p) => n + p, 0) / score.runs;
  const shown = Math.round(points * 10) / 10;
  const slow = score.outcomes.filter((o) => o === "slow").length;
  const pips = Array.from({ length: max }, (_, i) => `<i class="${i < Math.round(points) ? "on" : ""}"></i>`).join("");
  const took = slow
    ? `<span class="cmp-took slow">${iconSvg("clock")}Too slow${score.runs > 1 ? ` ${slow}/${score.runs}` : ""}</span>`
    : `<span class="cmp-took">${formatSeconds(score.sec / score.runs)}</span>`;
  return `<span class="cmp-pips" role="img" aria-label="${shown} of ${max}">${pips}</span><span class="cmp-points" aria-hidden="true">${shown}</span>${now || took}`;
}

function compareTotals(r, groups) {
  const total = { r, got: 0, possible: 0, sec: 0, full: true, groups: {} };
  for (const group of groups) {
    const sub = (total.groups[group.id] = { got: 0, possible: 0 });
    for (const task of group.tasks) {
      const score = (r.tasks || {})[task.id] || { runs: 0 };
      if (score.runs !== r.repeats || (score.version || 1) !== task.version) total.full = false;
      if (!score.runs) continue;
      sub.got += score.points ? score.points.reduce((n, p) => n + p, 0) : score.passed;
      sub.possible += score.runs * group.points;
      total.sec += score.sec / score.runs;
    }
    total.got += sub.got;
    total.possible += sub.possible;
  }
  return total;
}

function rankCompareResults(results, groups) {
  const place = (t) => (t.r.state === "running" ? 0 : t.full ? 1 : 2);
  return [...results]
    .reverse()
    .map((r) => compareTotals(r, groups))
    .sort((a, b) => place(a) - place(b) || (a.full && b.full ? b.got / b.possible - a.got / a.possible || a.sec - b.sec : 0));
}

function compareMissed(score) {
  const counts = new Map();
  for (const label of ((score && score.missed) || []).flat()) counts.set(label, (counts.get(label) || 0) + 1);
  return [...counts]
    .map(([label, n]) => `<li>${escapeHtml(label)}${score.runs > 1 ? ` <span class="cmp-count">${n}/${score.runs}</span>` : ""}</li>`)
    .join("");
}

const COMPARE_GROUPS = { easy: "Easy", hard: "Hard", trust: "Trust" };

function compareResultState(r) {
  if (r.state === "done") return "";
  return r.state === "error" ? r.error : { running: "Running", stopped: "Stopped" }[r.state] || "";
}

function renderCompareResults() {
  const { results = [], groups = [], progress } = state.compare.data || {};
  const testing = progress && progress.phase === "testing" ? progress.task_id : "";
  const open = state.compare.open;
  const sig = JSON.stringify([results, testing, [...open]]);
  const table = $("#compare-matrix");
  if (table.dataset.sig === sig) return;
  table.dataset.sig = sig;
  const ranked = rankCompareResults(results, groups);
  const rows = ranked.map((t) => t.r);
  $("#compare-results").classList.toggle("hidden", !rows.length);
  if (!rows.length) return;
  const num = (v, unit = "") => (v == null ? "—" : `${Number(v).toLocaleString()}${unit}`);
  $("#compare-results-body").innerHTML = ranked
    .map(({ r, got, possible, sec, full }) => {
      const note = compareResultState(r);
      return `<tr>
        <td><span class="cmp-name">${escapeHtml(r.alias)}</span><span class="cmp-sub">${escapeHtml(compareName(r))}${note && r.state !== "error" ? ` · ${note}` : ""}</span>${r.state === "error" ? `<span class="cmp-sub danger">${escapeHtml(note)}</span>` : ""}</td>
        <td class="num"><strong>${full ? `${Math.round((got / possible) * 100)}%` : "—"}</strong><span class="cmp-sub">${possible ? `${got} of ${possible}` : ""}</span></td>
        <td class="num">${possible ? formatSeconds(sec) : "—"}</td>
        <td class="num">${num(r.gen_tps)}</td>
        <td class="num">${num(r.prompt_tps)}</td>
        <td class="num">${r.vram_mib == null ? "—" : `${(r.vram_mib / 1024).toFixed(1)} GB`}</td>
        <td class="num">${num(r.ram_gb, " GB")}</td>
        <td class="num">${r.load_sec == null ? "—" : formatSeconds(r.load_sec)}</td>
        <td><button type="button" class="btn-icon" data-result="${escapeHtml(r.id)}" aria-label="Delete result for ${escapeHtml(compareName(r))}" ${r.state === "running" ? "disabled" : ""}>${iconSvg("trash-2")}</button></td>
      </tr>`;
    })
    .join("");
  const compareCell = (r, id, max) => {
    const score = (r.tasks || {})[id];
    const running = r.state === "running" && id === testing;
    return max === 1 ? compareScore(score, r.repeats, running) : comparePoints(score, max, running);
  };
  const taskRow = (t, max) => {
    const cells = rows.map((r) => `<td>${compareCell(r, t.id, max)}</td>`).join("");
    const missed = rows.map((r) => compareMissed((r.tasks || {})[t.id]));
    if (!missed.some(Boolean)) return `<tr><td>${escapeHtml(t.name)}</td>${cells}</tr>`;
    const on = open.has(t.id);
    const details = `<tr class="cmp-missed"><td>Missed</td>${missed.map((m) => `<td>${m ? `<ul>${m}</ul>` : ""}</td>`).join("")}</tr>`;
    return `<tr><td><button type="button" class="cmp-open" data-task="${t.id}" aria-expanded="${on}"><span>${escapeHtml(t.name)}</span>${iconSvg(on ? "chevron-up" : "chevron-down")}</button></td>${cells}</tr>${on ? details : ""}`;
  };
  table.style.minWidth = `${180 + rows.length * 216}px`;
  table.innerHTML = `<colgroup><col class="cmp-col-task" />${rows.map(() => "<col />").join("")}</colgroup>
    <thead><tr><th>Task</th>${rows.map((r) => `<th><span class="cmp-name">${escapeHtml(r.quant)}</span><span class="cmp-sub">${escapeHtml(r.extra_args || r.alias)}</span></th>`).join("")}</tr></thead>
    <tbody>${groups
      .map(
        (g) => `<tr class="cmp-group"><td>${COMPARE_GROUPS[g.id]}</td>${ranked
          .map(({ groups: { [g.id]: sub } }) => `<td>${sub.possible ? `${sub.got} of ${sub.possible}` : ""}</td>`)
          .join("")}</tr>${g.tasks
          .map((t) => taskRow(t, g.points))
          .join("")}`,
      )
      .join("")}</tbody>`;
}

function compareFeedRow(item) {
  const row = document.createElement("p");
  if (item.kind === "tool") {
    row.className = "cmp-feed-tool";
    row.innerHTML = `<span class="tool-name"></span><span class="tool-arg"></span><span class="tool-state"></span>`;
  } else {
    row.className = item.kind === "thinking" ? "cmp-feed-think" : "cmp-feed-text";
  }
  return row;
}

function setText(el, text) {
  if (el.textContent !== text) el.textContent = text;
}

function renderCompareFeed(live) {
  const feed = $("#compare-feed");
  const atEnd = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 24;
  const fresh = feed.dataset.attempt !== live.attempt || feed.children.length > live.feed.length;
  if (fresh) {
    feed.replaceChildren();
    feed.dataset.attempt = live.attempt;
  }
  live.feed.forEach((item, i) => {
    const row = feed.children[i] || feed.appendChild(compareFeedRow(item));
    if (item.kind !== "tool") return setText(row, item.text);
    [item.name, item.arg, item.result].forEach((text, n) => setText(row.children[n], text));
  });
  if (atEnd || fresh) feed.scrollTop = feed.scrollHeight;
}

function renderCompareLive() {
  const { live, running } = state.compare.data || {};
  $("#compare-live").classList.toggle("hidden", !live);
  if (!live) return;
  const parts = [`<span class="cmp-live-phase">${running ? `<span class="live-dot" aria-hidden="true"></span>` : ""}${escapeHtml(live.phase)}</span>`];
  if (live.prompt && live.prompt.total) {
    const pct = Math.min(100, (live.prompt.processed / live.prompt.total) * 100);
    parts.push(
      `<span class="meter" aria-hidden="true"><span class="meter-fill" style="width:${pct}%"></span></span>` +
        `<span class="live-prog">${live.prompt.processed.toLocaleString()} / ${live.prompt.total.toLocaleString()}</span>`,
    );
  }
  if (live.tokens) {
    parts.push(
      `<span class="live-rate"><strong>${live.tps.toFixed(1)}</strong> tok/s</span>` +
        `<span class="live-tok">${live.tokens.toLocaleString()} tokens</span>`,
    );
  }
  if (live.attempt_sec == null) {
    parts.push(`<span class="cmp-live-time"><strong>${formatSeconds(live.took_sec ?? live.phase_sec)}</strong></span>`);
  } else {
    const step = live.step ? `<span class="cmp-live-step">step ${live.step} of ${live.steps} · </span>` : "";
    parts.push(`<span class="cmp-live-time">${step}<strong>${formatSeconds(live.attempt_sec)}</strong> of ${formatSeconds(live.limit_sec).replace(" m 0 s", " m")}</span>`);
  }
  $("#compare-live-row").innerHTML = parts.join("");
  renderCompareFeed(live);
  const now = $("#compare-now");
  if (now) now.textContent = formatSeconds(live.attempt_sec || 0);
}

function renderCompare() {
  if (state.view !== "compare") return;
  const cmp = state.compare;
  const running = Boolean(cmp.data && cmp.data.running);
  const progress = running ? cmp.data.progress || {} : null;
  renderCompareEntries(running);
  $("#btn-compare-add").disabled = running || !compareModels().length || cmp.entries.length >= 12;
  $("#compare-repeats").querySelectorAll("button").forEach((b) => {
    const active = Number(b.dataset.repeats) === cmp.repeats;
    b.classList.toggle("active", active);
    b.setAttribute("aria-checked", String(active));
    b.disabled = running;
  });
  const run = $("#btn-compare-run");
  run.textContent = running ? "Stop" : "Run";
  run.classList.toggle("btn-primary", !running);
  run.disabled = cmp.busy || !cmp.entries.length || (running && ["stopping", "restoring"].includes(progress.phase));
  const status = $("#compare-status");
  setText(status, running ? compareProgressText(progress) : cmp.error);
  status.classList.toggle("danger", !running && Boolean(cmp.error));
  const tasksDone = running ? (progress.entry - 1) * progress.tasks + Math.max(0, progress.task_index - 1) : 0;
  const done = running ? (tasksDone * progress.repeats + Math.max(0, progress.run - 1)) / (progress.entries * progress.tasks * progress.repeats) : 0;
  $("#compare-bar").style.width = `${Math.round(done * 100)}%`;
  $("#compare-meter").classList.toggle("invisible", !running);
  renderCompareResults();
  renderCompareLive();
}

function initCompare() {
  const list = $("#compare-entries");
  const entryOf = (ev) => state.compare.entries[ev.target.closest(".compare-entry").dataset.index];
  list.addEventListener("change", (ev) => {
    const entry = entryOf(ev);
    if (ev.target.tagName === "SELECT") {
      const r = state.library.find((row) => libKey(row) === ev.target.value);
      entry.key = ev.target.value;
      entry.flags = (r && r.extra_args) || "";
      list.dataset.sig = "";
      renderCompare();
    }
  });
  list.addEventListener("input", (ev) => {
    if (ev.target.tagName === "INPUT") entryOf(ev).flags = ev.target.value;
  });
  list.addEventListener("click", (ev) => {
    const btn = ev.target.closest("button");
    if (!btn) return;
    state.compare.entries.splice(Number(btn.closest(".compare-entry").dataset.index), 1);
    list.dataset.sig = "";
    renderCompare();
  });
  $("#btn-compare-add").onclick = () => {
    addCompareEntry();
    renderCompare();
  };
  $("#compare-repeats").onclick = (ev) => {
    const value = Number(ev.target.dataset.repeats);
    if (!value) return;
    state.compare.repeats = value;
    renderCompare();
  };
  $("#btn-compare-run").onclick = toggleCompareRun;
  $("#compare-matrix").onclick = (ev) => {
    const btn = ev.target.closest("[data-task]");
    if (!btn) return;
    const { task } = btn.dataset;
    if (!state.compare.open.delete(task)) state.compare.open.add(task);
    renderCompareResults();
    $(`#compare-matrix [data-task="${task}"]`).focus();
  };
  $("#compare-results-body").onclick = (ev) => {
    const btn = ev.target.closest("[data-result]");
    if (btn) compareAction(`/api/compare/results/${btn.dataset.result}`, { method: "DELETE" });
  };
}

async function loadConversations() {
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
  if (state.compactModal.open) closeCompactModal();
  state.activeConvId = null;
  state.shownConvId = null;
  state.activeCompaction = null;
  $("#chat-title-input").value = "New chat";
  renderConversationList();
  renderMessages([], null);
  const nCtx = (state.contextUsage && state.contextUsage.n_ctx) || 32768;
  state.contextUsage = null;
  renderContextMeter({ used_tokens: 0, n_ctx: nCtx, percent: 0 });
  $("#prompt-input").focus();
}

async function createNewConversation(presetOverride = null) {
  if (state.view !== "chat") setView("chat");
  const chosenKey = presetOverride && state.presets[presetOverride] ? presetOverride : state.activePreset;
  const preset = state.presets[chosenKey] || { id: chosenKey || "thinking", system_prompt: "" };
  const draftParams = presetOverride ? null : generationParams();
  const res = await postJson("/api/conversations", {
    title: ($("#chat-title-input").value || "").trim() || "New chat",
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
  state.activeConvId = conv.id;
  renderConversationList();
  await selectConversation(conv.id);
}

async function selectConversation(convId) {
  const editingTitle = state.shownConvId === convId && document.activeElement === $("#chat-title-input");
  detachTurn();
  await flushParamsSave();
  if (state.view !== "chat") setView("chat");
  if (state.compactModal.open) closeCompactModal();
  state.activeConvId = convId;
  renderConversationList();
  const res = await fetch(`/api/conversations/${convId}`);
  if (!res.ok) {
    showToast("Could not open this chat", "error");
    return;
  }
  const conv = await res.json();
  if (state.activeConvId !== convId || state.turn) return;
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

async function loadWorkspaceFiles() {
  try {
    const res = await fetch("/api/workspace/files");
    const data = await res.json();
    const list = $("#workspace-list");
    const files = data.files || [];

    const badge = $("#drawer-workspace-badge");
    if (badge) {
      badge.textContent = String(files.length);
      badge.classList.toggle("hidden", files.length === 0);
    }

    if (!files.length) {
      list.innerHTML = `<div class="empty-muted">No files yet. Ask ${escapeHtml(getActiveModelLabel())} to create a script or upload one above.</div>`;
      return;
    }
    list.innerHTML = "";
    files.forEach((f) => {
      const row = document.createElement("div");
      row.className = "ws-item";
      row.innerHTML = `
        <a href="/api/workspace/files/${encodeURIComponent(f.path)}" download>${escapeHtml(f.path)}</a>
        <span class="ws-size">${formatBytes(f.size)}</span>
        <button type="button" class="btn-tiny" title="Delete file" aria-label="Delete file">${iconSvg("x")}</button>
      `;
      row.querySelector("button").onclick = async () => {
        const res = await fetch(`/api/workspace/files/${encodeURIComponent(f.path)}`, { method: "DELETE" }).catch(() => null);
        const data = res ? await res.json().catch(() => null) : null;
        loadWorkspaceFiles();
        if (!res || !res.ok) {
          showToast(extractErrorDetail(data, "Could not delete file"), "err");
          return;
        }
        showUndoToast(`Deleted ${f.path}`, async () => {
          await undoDelete(data.undo);
          await loadWorkspaceFiles();
        });
      };
      list.appendChild(row);
    });
  } catch {}
}

function renderConversationList() {
  const list = $("#conv-list");
  list.innerHTML = "";

  const q = state.convSearch.trim().toLowerCase();
  const filtered = q
    ? state.conversations.filter((c) => String(c.title || "").toLowerCase().includes(q))
    : state.conversations;

  if (!filtered.length) {
    list.innerHTML = `<div class="empty-muted" style="padding: 12px 10px;">${q ? "No matching chats." : "No conversations yet."}</div>`;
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
        <span class="conv-item-title">${escapeHtml(c.title)}</span>
        ${state.runningChats.has(c.id) ? `<span class="conv-item-state">Replying</span>` : ""}
        <button type="button" class="conv-del-btn" title="Delete chat" aria-label="Delete chat">${iconSvg("trash-2")}</button>
      `;
      item.onclick = () => selectConversation(c.id);
      item.querySelector(".conv-del-btn").onclick = (ev) => deleteConversation(c.id, ev);
      list.appendChild(item);
    });
  };

  appendGroup("Today", todayItems);
  appendGroup("Earlier", earlierItems);
}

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

function renderThinkingLevels() {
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

function setPresets(list) {
  state.presets = {};
  (list || []).forEach((p) => (state.presets[p.id] = p));
  if (!state.presets[state.activePreset]) state.activePreset = "thinking";
  renderPresetPills();
}

function applyChatParams(p) {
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

async function refreshChatParams(convId) {
  if (convId !== state.activeConvId) return;
  cancelParamsSave();
  const res = await fetch(`/api/conversations/${convId}`);
  if (!res.ok) return;
  const conv = await res.json();
  if (convId !== state.activeConvId) return;
  applyChatParams({ ...(conv.params || {}), preset: conv.preset, system_prompt: conv.system_prompt });
}

function cancelParamsSave() {
  if (state.paramsSave) clearTimeout(state.paramsSave.timer);
  state.paramsSave = null;
}

function scheduleParamsSave() {
  if (!state.activeConvId || state.shownConvId !== state.activeConvId) return;
  if (state.paramsSave) clearTimeout(state.paramsSave.timer);
  const convId = state.activeConvId;
  const body = generationParams();
  state.paramsSave = { convId, body, timer: setTimeout(flushParamsSave, 400) };
}

function flushParamsSave() {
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
  const v = parseFloat($(sel).value);
  return Number.isFinite(v) ? v : fallback;
}

function readMaxTokens() {
  const v = parseInt($("#num-max-tokens").value, 10);
  return Number.isFinite(v) && v > 0 ? v : 0;
}

function currentPreset() {
  return state.presets[state.activePreset] || {};
}

function generationParams() {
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

function updatePresetState() {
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

function applyPreset(presetId, updatePrompt = true, forcePrompt = false) {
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

function renderToolToggles() {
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

function updateToolsSummary() {
  const names = [...state.enabledTools];
  $("#active-tools-summary").textContent = names.length
    ? `${names.length} tool${names.length === 1 ? "" : "s"} on`
    : "No tools";
  $("#active-tools-summary").title = names.join(", ");
}

function formatTokShort(n) {
  const num = Number(n || 0);
  if (num >= 1000) return `${(num / 1000).toFixed(1)}k`;
  return `${Math.round(num)}`;
}

function contextSeverityClass(pct) {
  if (pct > 85) return "danger";
  if (pct >= 65) return "warn";
  return "";
}

const COMPACT_LEVEL_LABELS = {
  preserve_intent: "Preserve intent",
  standard: "Standard",
  vague: "Vague",
  discard: "Discard",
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

function tokText(n) {
  return `${Number(n || 0).toLocaleString()} tok`;
}

function compactLevelTag(level) {
  const lvl = COMPACT_LEVEL_LABELS[level] ? level : "standard";
  return `<span class="cx-tag lv-${lvl}">${COMPACT_LEVEL_LABELS[lvl]}</span>`;
}

function compactSavedText(before, after) {
  const saved = before - after;
  if (saved < 0) return `${tokText(-saved)} larger`;
  return `${before > 0 ? Math.round((saved / before) * 100) : 0}% smaller`;
}

function formatTurnRange(indices) {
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

function compactTurnHtml(t) {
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

function renderContextMeter(usage) {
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

async function refreshContextUsage() {
  if (!state.activeConvId || state.shuttingDown) return null;
  const reqSeq = ++state.contextReqSeq;
  try {
    const res = await postJson(`/api/conversations/${state.activeConvId}/context`, {
      system_prompt: $("#system-prompt-input")?.value ?? "",
      enabled_tools: [...state.enabledTools],
      draft_text: $("#prompt-input")?.value ?? "",
      draft_attachments: state.attachments.map(({ data, ...rest }) => rest),
    });
    if (!res.ok) return null;
    const data = await res.json();
    if (reqSeq !== state.contextReqSeq) return data;
    state.contextUsage = data;
    renderContextMeter(data);
    if (state.compactModal.open) {
      renderCompactModalHeaderAndBreakdown();
    }
    return data;
  } catch {
    return null;
  }
}

function scheduleContextUsageRefresh(delayMs = 260) {
  if (state.contextDebounceTimer) {
    clearTimeout(state.contextDebounceTimer);
  }
  state.contextDebounceTimer = setTimeout(() => {
    state.contextDebounceTimer = null;
    refreshContextUsage();
  }, delayMs);
}

function renderCheckpointCard(compaction) {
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

function renderMessages(messages, activeCompaction = null) {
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

const IMAGE_DATA = /^data:image\/(png|jpeg);base64,[A-Za-z0-9+/=]+$/;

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

function appendMessageNode(msg) {
  const container = $("#messages");
  const empty = container.querySelector(".empty-state");
  if (empty) empty.remove();

  const el = buildMessageNode(msg);
  container.appendChild(el);
  return el;
}

function appendToolExtras(handoffWrap, ev) {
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

function setWorkSummary(work, m, live = false) {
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

function createThoughtRow(text, sec) {
  const row = document.createElement("details");
  row.className = "tl-think";
  row.innerHTML = `<summary></summary><div class="think-content"></div>`;
  row.querySelector("summary").textContent = sec ? `Thought for ${formatSeconds(sec)}` : "Thought";
  row.querySelector(".think-content").append(text);
  return row;
}

function createNoteRow(text) {
  const p = document.createElement("p");
  p.className = "tl-note";
  p.textContent = text;
  return p;
}

function argPreview(args) {
  if (!args || typeof args !== "object") return "";
  for (const k of ["path", "file", "filename", "url", "query", "command", "name"]) {
    if (typeof args[k] === "string" && args[k].trim()) return args[k].trim();
  }
  const text = Object.values(args).find((v) => typeof v === "string" && v.trim());
  if (text) return text.split("\n").find((l) => l.trim()).trim();
  const json = JSON.stringify(args);
  return json === "{}" ? "" : json;
}

function formatSeconds(sec) {
  const s = Math.max(0, Math.round(sec));
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} m ${s % 60} s`;
}

const STOP_TEXT = {
  length: "Stopped at the output limit",
  max_tool_steps: "Paused at the tool step limit",
  stopped: "Stopped",
  interrupted: "Interrupted",
  error: "Generation failed",
};

function buildResumeRow(el, messageId, reason, detail = "") {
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

function buildLiveRow() {
  const row = document.createElement("div");
  row.className = "msg-live";
  row.setAttribute("role", "status");
  return row;
}

function createToolCard(ev) {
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
    more: `prompt ${n(m.prompt_tps)} tok/s · ${n(m.prompt_tokens)} in · ${m.ttft_sec || 0} s first token`,
  };
}

function copyButton(textOf) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "btn-link";
  b.textContent = "Copy";
  b.onclick = async () => {
    try {
      await navigator.clipboard.writeText(textOf());
      showToast("Copied", "success", 1500);
    } catch {
      showToast("Copy failed", "error");
    }
  };
  return b;
}

function buildUserActions(el, msg) {
  const bar = document.createElement("div");
  bar.className = "msg-actions";
  bar.appendChild(copyButton(() => msg.content || ""));
  return bar;
}

function buildReplyFoot(el, msg) {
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

function syncRange(el) {
  const min = parseFloat(el.min || "0");
  const max = parseFloat(el.max || "100");
  const pct = max > min ? ((parseFloat(el.value) - min) / (max - min)) * 100 : 0;
  el.style.setProperty("--p", `${pct}%`);
}

function syncRanges() {
  document.querySelectorAll('input[type="range"]').forEach(syncRange);
}

const MQ_DRAWER_OVERLAY = window.matchMedia("(max-width: 1199px)");
const MQ_SIDEBAR_OVERLAY = window.matchMedia("(max-width: 767px)");

function setSidebarCollapsed(collapsed) {
  state.sidebarCollapsed = collapsed;
  $("#sidebar").classList.toggle("collapsed", collapsed);
}

function setDrawerVisible(visible) {
  state.drawerVisible = visible;
  if (state.view === "chat" || !state.view) $("#harness-drawer").classList.toggle("collapsed", !visible);
  $("#btn-toggle-drawer").classList.toggle("active", visible);
}

function applyResponsiveDefaults() {
  setSidebarCollapsed(MQ_SIDEBAR_OVERLAY.matches);
  setDrawerVisible(!MQ_DRAWER_OVERLAY.matches);
}

function closeOverlays() {
  if (MQ_SIDEBAR_OVERLAY.matches) setSidebarCollapsed(true);
  if (MQ_DRAWER_OVERLAY.matches) setDrawerVisible(false);
}

function initResponsive() {
  applyResponsiveDefaults();
  MQ_DRAWER_OVERLAY.addEventListener("change", applyResponsiveDefaults);
  MQ_SIDEBAR_OVERLAY.addEventListener("change", applyResponsiveDefaults);
  const scrim = $("#scrim");
  if (scrim) scrim.onclick = closeOverlays;
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") closeOverlays();
  });
  $("#conv-list").addEventListener("click", (ev) => {
    if (MQ_SIDEBAR_OVERLAY.matches && ev.target.closest(".conv-item") && !ev.target.closest(".conv-del-btn")) {
      setSidebarCollapsed(true);
    }
  });
  ["#nav-chat", "#nav-sandbox", "#nav-tm", "#nav-compare", "#btn-new-chat"].forEach((sel) => {
    const el = $(sel);
    if (el) el.addEventListener("click", () => { if (MQ_SIDEBAR_OVERLAY.matches) setSidebarCollapsed(true); });
  });
}

function isNearBottom() {
  const m = $("#messages");
  return m.scrollHeight - m.scrollTop - m.clientHeight < 60;
}

function scrollToBottom(force = false) {
  const m = $("#messages");
  if (force || state.stickToBottom !== false) {
    m.scrollTop = m.scrollHeight;
    state.stickToBottom = true;
  }
  const jump = $("#btn-jump-latest");
  if (jump) jump.classList.toggle("hidden", state.stickToBottom !== false);
}

function initScrollFollow() {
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

async function sendMessage() {
  if (state.streaming || state.creatingChat || state.attachingFiles || state.shownConvId !== state.activeConvId) return;
  state.stickToBottom = true;
  const input = $("#prompt-input");
  const text = input.value.trim();
  if (!text && !state.attachments.length) return;

  const truncatedEl = lastTruncatedAssistant();
  if (truncatedEl && CONTINUE_WORDS.test(text) && !state.attachments.length) {
    input.value = "";
    input.style.height = "auto";
    await continueMessage(truncatedEl, truncatedEl.dataset.messageId);
    return;
  }

  if (!state.activeConvId) {
    state.creatingChat = true;
    try {
      await createNewConversation();
    } catch (err) {
      showToast(`Could not start the chat: ${err.message}`, "err", 6000);
      return;
    } finally {
      state.creatingChat = false;
    }
  }
  cancelParamsSave();

  const attachments = [...state.attachments];
  state.attachments = [];
  renderAttachmentsBar();

  input.value = "";
  input.style.height = "auto";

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
    state.attachments = attachments;
    renderAttachmentsBar();
  }
  showToast(result.error, "err", 6000);
  if (state.activeConvId === convId) await selectConversation(convId);
}

const CONTINUE_WORDS = /^(continue|go on|keep going|carry on)[.!]?$/i;

function lastTruncatedAssistant() {
  const nodes = $("#messages").querySelectorAll(":scope > .msg");
  const last = nodes[nodes.length - 1];
  return last && last.classList.contains("assistant") && last.dataset.truncated === "true" ? last : null;
}

async function continueMessage(assistantEl, messageId) {
  if (state.streaming || !messageId || !state.activeConvId) return;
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
  $("#btn-stop").disabled = true;
  try {
    await fetch(`/api/conversations/${turn.convId}/stop`, { method: "POST" });
  } catch {
    $("#btn-stop").disabled = false;
  }
}

async function streamTurn(open, assistantEl, seedContent = "") {
  const turn = { convId: state.activeConvId, controller: new AbortController(), detached: false };
  state.turn = turn;
  state.runningChats.add(turn.convId);
  renderConversationList();
  const roleLabel = assistantEl.querySelector(".msg-role");
  if (roleLabel && !roleLabel.textContent) roleLabel.textContent = getActiveModelLabel();
  const work = assistantEl.querySelector(".work");
  const tl = work.querySelector(".tl");
  const peek = assistantEl.querySelector(".peek");
  const mdBody = assistantEl.querySelector(".md-body");
  const handoffWrap = assistantEl.querySelector(".handoff-cards");

  assistantEl.querySelector(".msg-resume").replaceWith(buildResumeRow(assistantEl, null, null));
  const liveRow = buildLiveRow();
  assistantEl.querySelector(".reply-foot").replaceWith(liveRow);
  setWorkSummary(work, {}, true);

  let accContent = seedContent;
  let stepStart = accContent.length;
  let truncated = false;
  let stopReason = null;
  let finished = false;
  let error = "";
  let rejected = false;
  let finalMetrics = null;
  let renderScheduled = false;
  let renderCost = 0;
  let thought = null;
  let thoughtText = "";
  let stepNoted = false;

  const live = { phase: "Reading prompt", since: Date.now(), step: 0, limit: 0, tokens: 0, stamps: [], progress: null };

  const syncPeek = () => {
    peek.classList.toggle("hidden", work.open || !!accContent.trim() || !peek.textContent);
  };
  work.addEventListener("toggle", syncPeek);

  const paintLive = () => {
    const now = Date.now();
    const sec = (now - live.since) / 1000;
    live.stamps = live.stamps.filter((t) => now - t < 2000);
    const parts = [`<span class="live-dot" aria-hidden="true"></span><span class="live-phase">${escapeHtml(live.phase)}</span>`];
    if (live.phase === "Reading prompt" && live.progress && live.progress.total) {
      const pct = Math.min(100, (live.progress.processed / live.progress.total) * 100);
      parts.push(
        `<span class="meter" aria-hidden="true"><span class="meter-fill" style="width:${pct}%"></span></span>` +
          `<span class="live-prog">${live.progress.processed.toLocaleString()} / ${live.progress.total.toLocaleString()}</span>`,
      );
    }
    if (live.phase === "Thinking" || live.phase.startsWith("Writing")) {
      const window = Math.min(2, sec);
      const rate = window >= 0.5 ? live.stamps.length / window : 0;
      parts.push(
        `<span class="live-rate"><strong>${rate.toFixed(1)}</strong> tok/s</span>` +
          `<span class="live-tok">${live.tokens.toLocaleString()} tokens</span>`,
      );
    }
    const meta = [formatSeconds(sec)];
    if (live.limit > 1) meta.push(`step ${live.step} of ${live.limit}`);
    parts.push(`<span class="live-meta">${meta.join(" · ")}</span>`);
    liveRow.innerHTML = parts.join("");
    if (thought && live.phase === "Thinking") thought.querySelector("summary").textContent = `Thinking · ${formatSeconds(sec)}`;
  };
  const endThought = () => {
    if (thought && live.phase === "Thinking") {
      thought.querySelector("summary").textContent = `Thought for ${formatSeconds((Date.now() - live.since) / 1000)}`;
    }
  };
  const setPhase = (phase) => {
    if (live.phase === phase) return;
    endThought();
    live.phase = phase;
    live.since = Date.now();
    live.tokens = 0;
    live.stamps = [];
    paintLive();
  };
  const countToken = (count) => {
    live.tokens += count || 1;
    if (!count) live.stamps.push(Date.now());
  };
  paintLive();
  const liveTimer = setInterval(paintLive, 250);

  setStreaming(true);

  const scheduleMarkdownRender = () => {
    if (renderScheduled) return;
    renderScheduled = true;
    const paint = () => {
      const started = performance.now();
      if (!mdBody.firstElementChild) mdBody.appendChild(document.createElement("div"));
      updateMarkdown(mdBody.firstElementChild, accContent);
      syncPeek();
      scrollToBottom();
      renderCost = performance.now() - started;
      renderScheduled = false;
    };
    if (renderCost > 8) setTimeout(paint, renderCost * 3);
    else requestAnimationFrame(paint);
  };

  try {
    const res = await open(turn.controller.signal);

    if (!res.ok) {
      rejected = true;
      throw new Error(extractErrorDetail(await res.json().catch(() => null), `HTTP ${res.status}`));
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const parts = buffer.split("\n\n");
      buffer = parts.pop() || "";

      for (const block of parts) {
        let evName = "message";
        let dataLine = "";
        for (const line of block.split("\n")) {
          if (line.startsWith("event:")) evName = line.slice(6).trim();
          else if (line.startsWith("data:")) dataLine += line.slice(5).trim();
        }
        if (!dataLine) continue;
        let payload;
        try {
          payload = JSON.parse(dataLine);
        } catch {
          continue;
        }

        if (evName === "status") {
          if (payload.step && payload.step !== live.step) {
            endThought();
            live.step = payload.step;
            live.limit = payload.limit || 0;
            live.progress = null;
            stepStart = accContent.length;
            thought = null;
            thoughtText = "";
            stepNoted = false;
            live.phase = "";
            setPhase("Reading prompt");
          }
        } else if (evName === "prompt_progress") {
          live.progress = payload;
        } else if (evName === "thinking_delta") {
          setPhase("Thinking");
          countToken(payload.count);
          if (!thought) {
            thought = createThoughtRow("", 0);
            tl.appendChild(thought);
            setWorkSummary(work, {}, true);
          }
          thoughtText += payload.text || "";
          thought.querySelector(".think-content").firstChild.appendData(payload.text || "");
          peek.textContent = thoughtText.slice(-600);
          syncPeek();
          peek.scrollTop = peek.scrollHeight;
          scrollToBottom();
        } else if (evName === "content_delta") {
          if ((payload.text || "").trim()) setPhase("Writing");
          countToken(payload.count);
          accContent += payload.text || "";
          scheduleMarkdownRender();
        } else if (evName === "tool_call_delta") {
          setPhase(`Writing ${payload.name || "tool call"}`);
          countToken(payload.count);
        } else if (evName === "tool_call") {
          setPhase(`Running ${payload.name || "tool"}`);
          const narration = accContent.slice(stepStart).trim();
          if (accContent.length > stepStart) {
            accContent = accContent.slice(0, stepStart);
            scheduleMarkdownRender();
          }
          const note = payload.note || narration;
          if (note && !stepNoted) tl.appendChild(createNoteRow(note));
          stepNoted = true;
          tl.appendChild(createToolCard(payload));
          setWorkSummary(work, {}, true);
          peek.textContent = `${payload.name || ""}  ${argPreview(payload.arguments)}`;
          syncPeek();
          scrollToBottom();
        } else if (evName === "tool_result") {
          const card = tl.querySelector(`[data-tool-id="${CSS.escape(payload.id || "")}"]`);
          const toolName = payload.name || (card && card.dataset.toolName) || "";
          if (card) {
            card.querySelector(".tool-state").textContent = "";
            const resPre = card.querySelector(".tool-res");
            resPre.classList.remove("hidden");
            resPre.textContent = payload.result || "";
          }
          appendToolExtras(handoffWrap, { name: toolName, result: payload.result });
          loadWorkspaceFiles();
          if (toolName.startsWith("sandbox_")) {
            fetchSandboxStatus({ silent: true });
          }
        } else if (evName === "settings_change") {
          state.settingChanges[payload.id] ||= payload;
          putSettingsCard(handoffWrap, state.settingChanges[payload.id]);
          if (payload.status === "applied" && payload.conversation_id) refreshChatParams(payload.conversation_id);
          loadSettingsHistory();
          scrollToBottom();
        } else if (evName === "metrics") {
          finalMetrics = payload;
        } else if (evName === "error") {
          error = payload.message || "Generation failed";
          stopReason = "error";
        } else if (evName === "done") {
          finished = true;
          truncated = !!payload.truncated;
          if (truncated) stopReason = payload.stop_reason || "length";
          if (payload.metrics) finalMetrics = payload.metrics;
          if (payload.message_id) assistantEl.dataset.messageId = payload.message_id;
        }
      }
    }
  } catch (err) {
    error = err.message;
    stopReason = "error";
  } finally {
    clearInterval(liveTimer);
    work.removeEventListener("toggle", syncPeek);
  }
  if (turn.detached) return { detached: true };
  state.turn = null;
  state.turnEndedAt = Date.now();
  state.runningChats.delete(turn.convId);
  setStreaming(false);
  if (rejected) return { rejected, error };
  if (!finished) {
    await new Promise((resolve) => setTimeout(resolve, 1000));
    if (state.turn || state.activeConvId !== turn.convId) return { detached: true };
    try {
      await selectConversation(turn.convId);
      return { detached: true };
    } catch {
      error = "Connection to the harness was lost";
      stopReason = "error";
    }
  }
  endThought();
  assistantEl.messageContent = accContent;
  peek.classList.add("hidden");
  setWorkSummary(work, finalMetrics || {});
  if (finalMetrics && finalMetrics.model && roleLabel) roleLabel.textContent = finalMetrics.model;
  const messageId = assistantEl.dataset.messageId;
  if (finished) {
    if (truncated) assistantEl.dataset.truncated = "true";
    else delete assistantEl.dataset.truncated;
  }
  assistantEl
    .querySelector(".msg-resume")
    .replaceWith(
      buildResumeRow(
        assistantEl,
        finished && truncated ? messageId : null,
        stopReason,
        stopReason === "error" ? error : "",
      ),
    );
  liveRow.replaceWith(
    buildReplyFoot(assistantEl, { role: "assistant", id: messageId, metrics: finalMetrics || {}, content: accContent }),
  );
  try {
    await refreshConversationList();
    const cur = state.conversations.find((c) => c.id === state.activeConvId);
    if (cur && document.activeElement !== $("#chat-title-input")) $("#chat-title-input").value = cur.title;
    if (cur && finished && cur.title_state === "pending") requestAutoTitle(cur.id);
  } catch {}
  refreshContextUsage();
  return { finished, truncated, error };
}

async function requestAutoTitle(convId) {
  if (!state.harnessSettings.auto_titles) return;
  let data;
  try {
    const res = await fetch(`/api/conversations/${convId}/auto-title`, { method: "POST" });
    if (!res.ok) return;
    data = await res.json();
  } catch {
    return;
  }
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

function setStreaming(active) {
  state.streaming = active;
  $("#btn-send").classList.toggle("hidden", active);
  $("#btn-stop").classList.toggle("hidden", !active);
  $("#btn-stop").disabled = false;
}

function formatAttachmentMeta(a) {
  const parts = [];
  if (Number.isFinite(a.pages) && a.pages > 0) {
    parts.push(`${a.pages}p`);
  }
  if (a.truncated) {
    parts.push("truncated");
  }
  return parts.join(" · ");
}

function showAttachmentNotice(message, { error = false, dismissible = true } = {}) {
  const box = $("#attachment-notice");
  const txt = $("#attachment-notice-text");
  const btn = $("#btn-dismiss-attachment-notice");
  if (!box || !txt) return;
  if (!message) {
    box.classList.add("hidden");
    box.classList.remove("error");
    txt.textContent = "";
    return;
  }
  txt.textContent = message;
  box.classList.toggle("error", error);
  box.classList.remove("hidden");
  if (btn) btn.classList.toggle("hidden", !dismissible);
}

const IMAGE_MAX_SIDE = 1568;

async function readImageAttachment(file) {
  if (state.llamaState === "ready" && !state.vision) {
    throw new Error("this model can't see images. Turn on Images in the Model tab");
  }
  let bitmap;
  try {
    bitmap = await createImageBitmap(file);
  } catch {
    throw new Error("the image couldn't be read");
  }
  const scale = Math.min(1, IMAGE_MAX_SIDE / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(bitmap.width * scale));
  canvas.height = Math.max(1, Math.round(bitmap.height * scale));
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = "#fff";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  return {
    name: file.name || "image",
    content: "",
    kind: "image",
    data: canvas.toDataURL("image/jpeg", 0.9),
    width: canvas.width,
    height: canvas.height,
    size: file.size,
  };
}

async function attachFiles(fileList) {
  const files = Array.from(fileList || []).filter(Boolean);
  if (!files.length) return;
  const label = $("#attach-file-label");
  const input = $("#attach-file-input");
  state.attachingFiles = true;
  if (label) label.classList.add("is-busy");
  if (input) input.disabled = true;

  const errors = [];
  try {
    for (const file of files) {
      showAttachmentNotice(`Reading ${file.name}…`, { error: false, dismissible: false });
      try {
        if (file.type.startsWith("image/")) {
          state.attachments.push(await readImageAttachment(file));
          continue;
        }
        const fd = new FormData();
        fd.append("file", file);
        const res = await fetch("/api/attachments/extract", { method: "POST", body: fd });
        let data = null;
        try {
          data = await res.json();
        } catch {
          data = null;
        }
        if (!res.ok) {
          errors.push((data && data.detail) || `Could not attach ${file.name}`);
          continue;
        }
        state.attachments.push({
          name: data.name || file.name,
          content: data.content || "",
          kind: data.kind || "text",
          size: data.size ?? file.size,
          pages: data.pages ?? null,
          truncated: Boolean(data.truncated),
        });
      } catch (err) {
        errors.push(`Could not attach ${file.name}: ${err.message || err}`);
      }
    }
  } finally {
    state.attachingFiles = false;
    if (label) label.classList.remove("is-busy");
    if (input) input.disabled = false;
    renderAttachmentsBar();
    scheduleContextUsageRefresh(60);
    if (errors.length) {
      showAttachmentNotice(errors.join(" · "), { error: true, dismissible: true });
    } else {
      showAttachmentNotice("");
    }
  }
}

function renderAttachmentsBar() {
  const bar = $("#attachments-bar");
  bar.innerHTML = "";
  if (!state.attachments.length) {
    bar.classList.add("hidden");
    return;
  }
  bar.classList.remove("hidden");
  state.attachments.forEach((a, idx) => {
    const chip = document.createElement("span");
    chip.className = "chip";
    const meta = formatAttachmentMeta(a);
    chip.innerHTML = `${IMAGE_DATA.test(a.data || "") ? `<img class="chip-thumb" src="${a.data}" alt="" />` : iconSvg("paperclip")}<span>${escapeHtml(a.name)}</span>${meta ? `<span class="chip-meta">${escapeHtml(meta)}</span>` : ""}<button type="button" aria-label="Remove attachment">${iconSvg("x")}</button>`;
    chip.querySelector("button").onclick = () => {
      state.attachments.splice(idx, 1);
      renderAttachmentsBar();
      scheduleContextUsageRefresh(60);
    };
    bar.appendChild(chip);
  });
}

function renderCompactModalHeaderAndBreakdown() {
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
  state.compactModal.fullConvOpen = open;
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
  state.compactModal.step = stepNum;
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
  const cm = state.compactModal;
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
  $("#compact-modal").classList.remove("hidden");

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

function closeCompactModal() {
  state.compactModal.request?.abort();
  state.compactModal.open = false;
  $("#compact-modal").classList.add("hidden");
}

function updateCompactTriageSummary() {
  const cm = state.compactModal;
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
    const ghost = levelFor ? levelFor(state.compactModal.threads[i]) : null;
    row.querySelectorAll(".cx-levels button").forEach((b) => b.classList.toggle("ghost", b.dataset.level === ghost));
  });
}

function renderCompactStep1() {
  const listEl = $("#compact-threads-list");
  const threads = state.compactModal.threads || [];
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
        ${th.superseded_note ? `<p class="cx-note">${iconSvg("alert-triangle")}<span>Superseded: ${escapeHtml(th.superseded_note)}</span></p>` : ""}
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
    details.open = state.compactModal.expandedThreadIds.has(th.id);
    details.ontoggle = () => {
      if (details.open) state.compactModal.expandedThreadIds.add(th.id);
      else state.compactModal.expandedThreadIds.delete(th.id);
    };

    listEl.appendChild(row);
  });

  const qBlock = $("#compact-questions-block");
  const qList = $("#compact-questions-list");
  const questions = state.compactModal.questions || [];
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
      inp.value = state.compactModal.answers[q.id] || "";
      inp.oninput = (ev) => {
        state.compactModal.answers[q.id] = ev.target.value;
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
  if (!state.activeConvId || state.compactModal.analyzing) return;
  const cm = state.compactModal;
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

  const threads = state.compactModal.threads || [];
  const sections = state.compactModal.editedSections || [];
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
      <textarea class="cx-edit" rows="4" aria-label="Summary of ${escapeHtml(sec.title || "Topic")}"></textarea>
    `;
    const ta = row.querySelector("textarea");
    ta.value = sec.content || "";
    ta.oninput = (ev) => {
      state.compactModal.editedSections[idx].content = ev.target.value;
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

async function runPass2Preview() {
  const cm = state.compactModal;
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
  const cm = state.compactModal;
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

window.addEventListener("DOMContentLoaded", async () => {
  $("#nav-chat").onclick = () => setView("chat");
  $("#nav-sandbox").onclick = () => setView("sandbox");
  $("#nav-tm").onclick = () => setView("task-manager");
  $("#nav-compare").onclick = () => setView("compare");
  initCompare();

  initScrollFollow();
  initResponsive();
  syncRanges();
  document.addEventListener("input", (ev) => {
    if (ev.target.matches && ev.target.matches('input[type="range"]')) syncRange(ev.target);
  }, true);
  $("#btn-toggle-sidebar").onclick = toggleSidebar;
  $("#btn-sandbox-sidebar").onclick = toggleSidebar;
  $("#btn-tm-sidebar").onclick = toggleSidebar;
  $("#btn-compare-sidebar").onclick = toggleSidebar;

  $("#sandbox-trust-pill").onclick = () => setView("sandbox");
  $("#btn-exfil-open-sandbox").onclick = () => setView("sandbox");
  $("#btn-exfil-disable-web").onclick = () => {
    state.enabledTools.delete("web_search");
    state.enabledTools.delete("fetch_url");
    renderToolToggles();
    updateToolsSummary();
    updateSecurityIndicators();
    scheduleContextUsageRefresh(80);
    showToast("Disabled web_search and fetch_url for offline security.", "ok", 3500);
  };

  $("#conv-search").oninput = (ev) => {
    state.convSearch = ev.target.value;
    renderConversationList();
  };

  $("#tab-btn-model").onclick = () => setDrawerTab("model");
  $("#tab-btn-controls").onclick = () => setDrawerTab("controls");
  $("#tab-btn-workbench").onclick = () => setDrawerTab("workbench");
  $("#tab-btn-workspace").onclick = () => setDrawerTab("workspace");
  $("#btn-drawer-manage-whitelist").onclick = () => setView("sandbox");

  $("#btn-sandbox-refresh").onclick = () => fetchSandboxStatus({ silent: false });
  $("#btn-sb-whitelist-add").onclick = handleWhitelistAdd;
  $("#sb-whitelist-input").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      handleWhitelistAdd();
    }
  });
  $("#chk-sb-confirm-risky").onchange = (ev) => {
    $("#btn-sb-confirm-risky").disabled = !ev.target.checked;
  };
  $("#btn-sb-confirm-risky").onclick = confirmRiskyWhitelist;
  $("#btn-sb-cancel-risky").onclick = hideWhitelistAlerts;
  $("#btn-sb-prune-stale").onclick = () => pruneWorkbenches({ all: false, repoName: null });
  $("#btn-sb-clear-all").onclick = () => {
    if (!state.sandboxClearAllArmed) {
      state.sandboxClearAllArmed = true;
      $("#btn-sb-clear-all").textContent = "Confirm Clear All?";
      setTimeout(() => {
        if (state.sandboxClearAllArmed) {
          state.sandboxClearAllArmed = false;
          const btn = $("#btn-sb-clear-all");
          if (btn) btn.textContent = "Clear All";
        }
      }, 4500);
      return;
    }
    pruneWorkbenches({ all: true, repoName: null });
  };

  $("#btn-handoff-close").onclick = closeHandoffModal;
  $("#btn-hm-cancel").onclick = closeHandoffModal;
  $("#handoff-modal").onclick = (ev) => {
    if (ev.target.id === "handoff-modal") closeHandoffModal();
  };
  $("#btn-hm-refresh").onclick = () => {
    if (state.handoffModal.repoName) {
      loadHandoffDiff(state.handoffModal.repoName, false);
    }
  };
  $("#btn-hm-copy-commands").onclick = () => {
    const text = $("#hm-commands-block").textContent || "";
    if (!text) return;
    navigator.clipboard.writeText(text);
    const btn = $("#btn-hm-copy-commands");
    btn.textContent = "Copied";
    setTimeout(() => (btn.textContent = "Copy Commands"), 1400);
  };
  $("#btn-hm-apply-merge").onclick = applyHandoffMerge;
  $("#btn-hm-send-conflict").onclick = sendConflictToAssistant;

  $("#btn-docker-restart").onclick = () => runDockerAction("/api/docker/restart", "Restarting llama-server");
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
    state.libSelected = key === state.libSelected ? null : key;
    state.libStatus = "";
    cancelModelDeleteConfirm();
    updateModelControls();
  });
  $("#model-flags").addEventListener("change", saveModelFlags);
  $("#chk-model-vision").onchange = saveModelVision;
  $("#model-flags").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") ev.target.blur();
  });
  $("#btn-model-delete").onclick = armModelDelete;
  $("#btn-add-model").onclick = openAddModelModal;
  $("#btn-add-model-close").onclick = closeAddModelModal;
  $("#add-model-modal").onclick = (ev) => {
    if (ev.target.id === "add-model-modal") closeAddModelModal();
  };
  $("#add-model-form").onsubmit = (ev) => {
    ev.preventDefault();
    lookupModel();
  };
  $("#add-model-quants").addEventListener("click", (ev) => {
    const row = ev.target.closest(".qrow[data-quant]");
    if (!row) return;
    state.addModel.selected = row.dataset.quant;
    renderAddModelQuants();
    updateAddModelControls();
  });
  $("#btn-model-download").onclick = downloadAddedModel;
  $("#btn-open-logs").onclick = openLogsModal;
  $("#btn-banner-logs").onclick = openLogsModal;
  $("#btn-open-settings").onclick = openSettingsModal;
  $("#btn-quit-harness").onclick = openQuitModal;

  $("#btn-logs-close").onclick = closeLogsModal;
  $("#btn-logs-clear").onclick = () => ($("#logs-output").textContent = "");
  $("#logs-modal").onclick = (ev) => {
    if (ev.target.id === "logs-modal") closeLogsModal();
  };

  initNumberSteppers();
  $("#btn-settings-close").onclick = closeSettingsModal;
  $("#btn-settings-cancel").onclick = closeSettingsModal;
  $("#settings-modal").onclick = (ev) => {
    if (ev.target.id === "settings-modal") closeSettingsModal();
  };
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

  $("#btn-quit-cancel").onclick = closeQuitModal;
  $("#quit-modal").onclick = (ev) => {
    if (ev.target.id === "quit-modal") closeQuitModal();
  };
  $("#btn-quit-confirm").onclick = confirmQuitHarness;

  window.addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape") return;
    if (!$("#compact-modal").classList.contains("hidden")) closeCompactModal();
    if (!$("#handoff-modal").classList.contains("hidden")) closeHandoffModal();
    if (!$("#logs-modal").classList.contains("hidden")) closeLogsModal();
    if (!$("#settings-modal").classList.contains("hidden")) closeSettingsModal();
    if (!$("#add-model-modal").classList.contains("hidden")) closeAddModelModal();
    if (!$("#quit-modal").classList.contains("hidden")) closeQuitModal();
    cancelTmConfirm();
    cancelModelDeleteConfirm();
  });

  $("#btn-context-meter").onclick = openCompactModal;
  $("#btn-open-compact").onclick = openCompactModal;
  $("#btn-compact-close").onclick = closeCompactModal;
  $("#compact-modal").onclick = (ev) => {
    if (ev.target.id === "compact-modal") closeCompactModal();
  };
  $("#btn-toggle-full-conv").onclick = () => setCompactMessagesOpen(!state.compactModal.fullConvOpen);
  $("#btn-compact-offline-retry").onclick = runPass1Analyze;
  $("#btn-compact-reanalyze").onclick = runPass1Analyze;
  $("#btn-compact-preview").onclick = runPass2Preview;
  $("#btn-compact-back").onclick = () => setCompactModalStep(1);
  $("#btn-compact-apply").onclick = applyCompactionFromModal;
  $("#compact-custom-instructions").addEventListener("input", (ev) => {
    state.compactModal.customInstructions = ev.target.value;
  });
  Object.entries(COMPACT_BULK_LEVELS).forEach(([id, levelFor]) => {
    const btn = $(id);
    btn.onclick = () => {
      state.compactModal.threads.forEach((th) => {
        th.level = levelFor(th);
      });
      renderCompactStep1();
    };
    btn.onmouseenter = () => showCompactGhosts(levelFor);
    btn.onmouseleave = () => showCompactGhosts(null);
    btn.onfocus = () => btn.matches(":focus-visible") && showCompactGhosts(levelFor);
    btn.onblur = () => showCompactGhosts(null);
  });

  $("#btn-tm-refresh").onclick = refreshTaskManager;
  $("#btn-tm-autorefresh").onclick = () => {
    state.tmAutoRefresh = !state.tmAutoRefresh;
    const btn = $("#btn-tm-autorefresh");
    btn.classList.toggle("active", state.tmAutoRefresh);
    btn.textContent = state.tmAutoRefresh ? "Auto-Refresh (2s)" : "Paused";
    if (state.tmAutoRefresh) {
      refreshTaskManager();
      startTaskManagerPolling();
    } else {
      stopTaskManagerPolling();
    }
  };
  $("#btn-tm-grouped").onclick = () => {
    if (state.tmGrouped) return;
    state.tmGrouped = true;
    state.tmConfirm = null;
    $("#btn-tm-grouped").classList.add("active");
    $("#btn-tm-allpids").classList.remove("active");
    refreshTaskManager();
  };
  $("#btn-tm-allpids").onclick = () => {
    if (!state.tmGrouped) return;
    state.tmGrouped = false;
    state.tmConfirm = null;
    $("#btn-tm-allpids").classList.add("active");
    $("#btn-tm-grouped").classList.remove("active");
    refreshTaskManager();
  };
  $("#chk-tm-system").onchange = (ev) => {
    state.tmIncludeSystem = Boolean(ev.target.checked);
    state.tmConfirm = null;
    refreshTaskManager();
  };
  $("#tm-search").oninput = (ev) => {
    state.tmSearch = ev.target.value;
    renderProcessTable();
  };
  document.querySelectorAll(".tm-table th.sortable").forEach((th) => {
    th.onclick = () => {
      const key = th.dataset.sort;
      if (state.tmSortKey === key) {
        state.tmSortDir = state.tmSortDir === "desc" ? "asc" : "desc";
      } else {
        state.tmSortKey = key;
        state.tmSortDir = key === "name" ? "asc" : "desc";
      }
      renderProcessTable();
    };
  });
  $("#tm-proc-tbody").onclick = handleProcessActionClick;
  document.addEventListener("click", (ev) => {
    if (state.tmConfirm && !ev.target.closest(".action-group")) cancelTmConfirm();
    if (state.libConfirm && !ev.target.closest("#model-delete-group")) cancelModelDeleteConfirm();
  });

  $("#btn-new-chat").onclick = () => startDraftChat();

  $("#btn-toggle-drawer").onclick = () => setDrawerVisible(!state.drawerVisible);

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
  $("#settings-history").addEventListener("toggle", loadSettingsHistory);
  window.addEventListener("beforeunload", flushParamsSave);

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
    promptInput.style.height = "auto";
    promptInput.style.height = `${Math.min(promptInput.scrollHeight, 180)}px`;
    scheduleContextUsageRefresh(280);
  });

  $("#system-prompt-input").addEventListener("input", () => scheduleContextUsageRefresh(280));
  $("#system-prompt-input").addEventListener("change", () => scheduleContextUsageRefresh(100));

  $("#btn-dismiss-attachment-notice").onclick = () => showAttachmentNotice("");

  $("#attach-file-input").onchange = async (ev) => {
    const files = Array.from(ev.target.files || []);
    ev.target.value = "";
    if (!files.length) return;
    await attachFiles(files);
  };

  const chatView = $("#chat-view");
  const composerEl = $("#chat-form");
  let dragDepth = 0;
  const hasFiles = (ev) =>
    ev.dataTransfer && Array.from(ev.dataTransfer.types || []).includes("Files");

  chatView.addEventListener("dragenter", (ev) => {
    if (!hasFiles(ev)) return;
    ev.preventDefault();
    dragDepth += 1;
    composerEl.classList.add("drag-over");
  });
  chatView.addEventListener("dragover", (ev) => {
    if (!hasFiles(ev)) return;
    ev.preventDefault();
    ev.dataTransfer.dropEffect = "copy";
  });
  chatView.addEventListener("dragleave", (ev) => {
    if (!hasFiles(ev)) return;
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) composerEl.classList.remove("drag-over");
  });
  chatView.addEventListener("drop", async (ev) => {
    if (!hasFiles(ev)) return;
    ev.preventDefault();
    dragDepth = 0;
    composerEl.classList.remove("drag-over");
    const files = Array.from(ev.dataTransfer.files || []);
    if (files.length) await attachFiles(files);
  });

  promptInput.addEventListener("paste", async (ev) => {
    const files = Array.from(ev.clipboardData?.files || []);
    if (!files.length) return;
    ev.preventDefault();
    await attachFiles(files);
  });

  $("#workspace-upload-input").onchange = async (ev) => {
    const file = ev.target.files[0];
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    await fetch("/api/workspace/upload", { method: "POST", body: fd });
    ev.target.value = "";
    loadWorkspaceFiles();
  };

  await fetchStatus();
  setInterval(fetchStatus, 5000);
  await Promise.all([loadConversations(), loadWorkspaceFiles(), fetchSandboxStatus({ silent: true })]);
});
