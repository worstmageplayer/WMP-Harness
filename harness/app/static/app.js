const state = {
  view: "chat",
  sidebarCollapsed: false,
  convSearch: "",
  drawerVisible: true,
  drawerTab: "controls",
  conversations: [],
  activeConvId: null,
  presets: {},
  toolGroups: [],
  activePreset: "thinking",
  harnessSettings: { default_preset: "thinking", auto_titles: true },
  paramsSave: null,
  settingChanges: {},
  enabledTools: new Set(["get_datetime", "web_search", "fetch_url", "run_python", "workspace_files", "harness_help", "harness_settings"]),
  attachments: [],
  abortController: null,
  streaming: false,
  dockerRunning: false,
  dockerAvailable: true,
  dockerActionBusy: false,
  shuttingDown: false,
  // Model & quantization switcher state
  modelsCatalog: null,
  activeRepo: "",
  activeAlias: "",
  activeQuant: "",
  repoSignature: "",
  quantSignature: "",
  sidebarRepoDirty: false,
  sidebarQuantDirty: false,
  switchingModel: null,
  settingsAliasManuallyEdited: false,
  // Live logs stream
  logsEventSource: null,
  // Task Manager state
  tmGrouped: true,
  tmIncludeSystem: false,
  tmAutoRefresh: true,
  tmTimer: null,
  tmSearch: "",
  tmSortKey: "ram_mib",
  tmSortDir: "desc",
  tmProcesses: [],
  tmConfirm: null,
  // Sandbox & Handoff state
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
  // Settings Max-Context Estimator state
  maxContextEstimate: null,
  maxContextDebounceTimer: null,
  maxContextReqSeq: 0,
  // Context Window Meter & Two-Pass Thread Compactor state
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

function deriveModelAliasFromRepo(repo) {
  const tail = String(repo || "").trim().split("/").pop() || "";
  if (!tail) return "";
  return tail.replace(/[-_]gguf$/i, "").replace(/^[-_]+|[-_]+$/g, "") || tail;
}

const PRESET_SHORT_NAMES = {
  thinking: "General",
  fast: "Fast",
  coding: "Coding",
  sandbox: "Repo",
};

const STARTERS = [
  {
    icon: "git-branch",
    preset: "sandbox",
    title: "Inspect & edit a repo in Sandbox",
    desc: "Explore a whitelisted repo in an air-gapped NVMe workbench clone.",
    prompt: "List my whitelisted git repositories using sandbox_list_repos and summarize what repositories are ready for a sandboxed task.",
  },
  {
    icon: "terminal",
    preset: "coding",
    title: "Run a Python benchmark",
    desc: "Use the kernel-isolated Python sandbox to compute and verify a result.",
    prompt: "Use your Python sandbox tool to write a quick script that finds the first 25 prime numbers and computes their sum, then show me the output.",
  },
  {
    icon: "search",
    preset: "thinking",
    title: "Search the live web",
    desc: "Test DuckDuckGo search + reasoning synthesis.",
    prompt: "Search the web for the latest news on llama.cpp and open-weight LLMs, and give me a concise 4-bullet summary with sources.",
  },
  {
    icon: "folder",
    preset: "coding",
    title: "Create a file in my workspace",
    desc: "Save a useful script directly into ./data/workspace.",
    prompt: "Write a clean Python utility script called sys_check.py into my workspace that prints CPU count, memory stats, and disk usage, then test it with run_python.",
  },
];

// ---------------------------------------------------------------------------
// Inline Lucide-Style SVG Icons (16px uniform stroke icons)
// ---------------------------------------------------------------------------
const SVG_PATHS = {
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
  "rotate-ccw": '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/>',
};

function iconSvg(name, extraClass = "") {
  const inner = SVG_PATHS[name] || "";
  const cls = extraClass ? `icon ${extraClass}` : "icon";
  return `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${inner}</svg>`;
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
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
  return `${val.toFixed(1)} MB`;
}

function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function detectCodeLanguage(codeEl) {
  if (!codeEl || !codeEl.className) return "code";
  const match = codeEl.className.match(/language-([a-zA-Z0-9_+-]+)/);
  return match ? match[1] : "code";
}

function renderMarkdown(md) {
  if (!md) return document.createDocumentFragment();
  if (window.marked) {
    window.marked.setOptions({ breaks: true, gfm: true });
    const rawHtml = window.marked.parse(md);
    const wrap = document.createElement("div");
    wrap.innerHTML = rawHtml;
    wrap.querySelectorAll("pre").forEach((pre) => {
      const code = pre.querySelector("code");
      if (code && window.hljs) {
        try {
          window.hljs.highlightElement(code);
        } catch {}
      }
      const lang = detectCodeLanguage(code);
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

      pre.parentNode.insertBefore(box, pre);
      box.appendChild(header);
      box.appendChild(pre);
    });
    return wrap;
  }
  const p = document.createElement("div");
  p.style.whiteSpace = "pre-wrap";
  p.textContent = md;
  return p;
}

// ---------------------------------------------------------------------------
// View Navigation, Collapsible Rails & Tabbed Right Inspector
// ---------------------------------------------------------------------------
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
  state.drawerTab = tabName;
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

  $("#nav-chat").classList.toggle("active", isChat);
  $("#nav-sandbox").classList.toggle("active", isSandbox);
  $("#nav-tm").classList.toggle("active", isTm);

  $("#chat-view").classList.toggle("hidden", !isChat);
  $("#sandbox-view").classList.toggle("hidden", !isSandbox);
  $("#task-manager-view").classList.toggle("hidden", !isTm);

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
      fetchSandboxStatus({ silent: true });
    }
  }
}

// ---------------------------------------------------------------------------
// Security Trust Pill & Exfiltration Warning Banner
// ---------------------------------------------------------------------------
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

// ---------------------------------------------------------------------------
// Status, Model Quant Switcher & Compact Engine Dock
// ---------------------------------------------------------------------------
function formatQuantSizeGb(sizeGb) {
  const num = Number(sizeGb || 0);
  if (num >= 0.1) return `${num.toFixed(1)} GB`;
  if (num > 0) return `${num.toFixed(2)} GB`;
  return "0.0 GB";
}

function formatQuantOptionLabel(q, includeNote = false) {
  let status;
  if (q.downloaded && q.complete) {
    status = `Cached (${formatQuantSizeGb(q.size_gb)})`;
  } else if (q.downloaded) {
    status = `Partial (${formatQuantSizeGb(q.size_gb)})`;
  } else {
    const est = q.est_gb ? `~${Math.round(Number(q.est_gb))} GB` : "on demand";
    status = `Download (${est})`;
  }
  return includeNote && q.note ? `${q.label} · ${status} · ${q.note}` : `${q.label} · ${status}`;
}

function getRepoEntry(repoId) {
  const repos = (state.modelsCatalog && state.modelsCatalog.repos) || [];
  const needle = String(repoId || "").trim().toLowerCase();
  return repos.find((r) => String(r.repo || "").toLowerCase() === needle) || null;
}

function getQuantsForSelectedSidebarRepo() {
  const repoSel = $("#sidebar-repo-select");
  const selectedRepo = repoSel ? repoSel.value : state.activeRepo;
  const entry = getRepoEntry(selectedRepo);
  if (entry && Array.isArray(entry.quants)) {
    return entry.quants;
  }
  return (state.modelsCatalog && state.modelsCatalog.quants) || [];
}

function updateQuantControlsState() {
  const repoSel = $("#sidebar-repo-select");
  const sel = $("#sidebar-quant-select");
  const btn = $("#btn-quant-switch");
  if (!sel || !btn) return;

  const selectedRepo = (repoSel && repoSel.value) || state.activeRepo;
  const quants = getQuantsForSelectedSidebarRepo();
  const selectedId = sel.value || state.activeQuant;

  if (repoSel) {
    repoSel.disabled = state.dockerActionBusy;
  }
  sel.disabled = state.dockerActionBusy || quants.length === 0;
  const switchStatus = $("#quant-switch-status");
  if (switchStatus) switchStatus.textContent = state.switchingModel ? `Switching to ${state.switchingModel}…` : "";
  const repoChanged = selectedRepo && selectedRepo.toLowerCase() !== String(state.activeRepo || "").toLowerCase();
  const quantChanged = selectedId && selectedId !== state.activeQuant;
  btn.disabled = state.dockerActionBusy || !selectedId || (!repoChanged && !quantChanged);
}

function populateSidebarQuantsForRepo(repoId, preferredQuant = "") {
  const sel = $("#sidebar-quant-select");
  if (!sel) return;
  const entry = getRepoEntry(repoId);
  const quants = (entry && Array.isArray(entry.quants) ? entry.quants : null) ||
    (state.modelsCatalog && state.modelsCatalog.quants) ||
    [];

  sel.innerHTML = "";
  quants.forEach((q) => {
    const opt = document.createElement("option");
    opt.value = q.id;
    opt.textContent = formatQuantOptionLabel(q, false);
    sel.appendChild(opt);
  });

  if (preferredQuant && quants.some((q) => q.id === preferredQuant)) {
    sel.value = preferredQuant;
  } else if (
    String(repoId || "").toLowerCase() === String(state.activeRepo || "").toLowerCase() &&
    state.activeQuant &&
    quants.some((q) => q.id === state.activeQuant)
  ) {
    sel.value = state.activeQuant;
  } else {
    const best = quants.find((q) => q.downloaded && q.complete) || quants.find((q) => q.downloaded) || quants[0];
    if (best) sel.value = best.id;
  }
}

function renderQuantSwitcher(modelsData) {
  if (!modelsData || !Array.isArray(modelsData.quants)) return;
  const repoSel = $("#sidebar-repo-select");
  const sel = $("#sidebar-quant-select");
  if (!sel) return;

  state.modelsCatalog = modelsData;
  const prevActiveRepo = state.activeRepo;
  const prevActiveQuant = state.activeQuant;
  const nextActiveRepo = modelsData.model_repo || "";
  const nextActiveQuant = modelsData.active_quant || "";
  state.activeRepo = nextActiveRepo;
  state.activeQuant = nextActiveQuant;
  if (modelsData.model_alias) {
    state.activeAlias = modelsData.model_alias;
  }

  const repos = Array.isArray(modelsData.repos) && modelsData.repos.length > 0
    ? modelsData.repos
    : [
        {
          repo: nextActiveRepo,
          alias: modelsData.model_alias || deriveModelAliasFromRepo(nextActiveRepo) || "Model",
          active: true,
          cached_count: modelsData.quants.filter((q) => q.downloaded).length,
          total_size_gb: 0,
          quants: modelsData.quants,
        },
      ];

  const repoSig = JSON.stringify(
    repos.map((r) => [r.repo, r.alias, r.active, r.cached_count, r.total_size_gb])
  );
  const selectedRepoBefore = repoSel ? repoSel.value : "";

  if (repoSel && repoSig !== state.repoSignature) {
    state.repoSignature = repoSig;
    repoSel.innerHTML = "";
    repos.forEach((r) => {
      const opt = document.createElement("option");
      opt.value = r.repo;
      const countText = r.cached_count > 0 ? `${r.cached_count} cached` : "on demand";
      opt.textContent = `${r.alias} · ${countText}`;
      opt.title = r.repo;
      repoSel.appendChild(opt);
    });
    if (state.sidebarRepoDirty && selectedRepoBefore && repos.some((r) => r.repo === selectedRepoBefore)) {
      repoSel.value = selectedRepoBefore;
    } else if (nextActiveRepo && repos.some((r) => r.repo === nextActiveRepo)) {
      repoSel.value = nextActiveRepo;
      state.sidebarRepoDirty = false;
    }
  } else if (repoSel && (nextActiveRepo !== prevActiveRepo || !state.sidebarRepoDirty)) {
    if (nextActiveRepo && repos.some((r) => r.repo === nextActiveRepo)) {
      repoSel.value = nextActiveRepo;
    }
    state.sidebarRepoDirty = false;
  }

  const targetRepo = (repoSel && repoSel.value) || nextActiveRepo;
  const targetEntry = repos.find((r) => r.repo === targetRepo);
  const quants = (targetEntry && targetEntry.quants) || modelsData.quants;
  const sig = JSON.stringify(
    [targetRepo, quants.map((q) => [q.id, q.downloaded, q.complete, q.size_gb, q.active, q.note, q.est_gb])]
  );

  if (sig !== state.quantSignature) {
    state.quantSignature = sig;
    const prevSelected = sel.value;
    populateSidebarQuantsForRepo(
      targetRepo,
      state.sidebarQuantDirty ? prevSelected : ""
    );
    if (!state.sidebarQuantDirty && targetRepo === nextActiveRepo && nextActiveQuant) {
      sel.value = nextActiveQuant;
    }
  } else if (nextActiveQuant !== prevActiveQuant || !state.sidebarQuantDirty) {
    if (targetRepo === nextActiveRepo && nextActiveQuant && quants.some((q) => q.id === nextActiveQuant)) {
      sel.value = nextActiveQuant;
    }
    state.sidebarQuantDirty = false;
  }

  updateQuantControlsState();
}

function syncSettingsQuantOptions(modelsData, currentQuant, targetRepo = null) {
  const quantSelect = $("#set-quant-select");
  const quantCustom = $("#set-quant-custom");
  let quants = [];
  if (targetRepo && modelsData && Array.isArray(modelsData.repos)) {
    const entry = modelsData.repos.find(
      (r) => String(r.repo || "").toLowerCase() === String(targetRepo).trim().toLowerCase()
    );
    if (entry && Array.isArray(entry.quants)) {
      quants = entry.quants;
    }
  } else if (modelsData && Array.isArray(modelsData.quants)) {
    quants = modelsData.quants;
  }

  quantSelect.innerHTML = "";
  quants.forEach((q) => {
    const opt = document.createElement("option");
    opt.value = q.id;
    opt.textContent = formatQuantOptionLabel(q, true);
    quantSelect.appendChild(opt);
  });
  const customOpt = document.createElement("option");
  customOpt.value = "custom";
  customOpt.textContent = "Custom quant...";
  quantSelect.appendChild(customOpt);

  const knownIds = quants.map((q) => q.id);
  if (currentQuant && knownIds.includes(currentQuant)) {
    quantSelect.value = currentQuant;
    quantCustom.classList.add("hidden");
    quantCustom.value = "";
  } else {
    quantSelect.value = "custom";
    quantCustom.classList.remove("hidden");
    quantCustom.value = currentQuant || "";
  }
}

function syncSettingsCachedRepos(modelsData, currentRepo) {
  const row = $("#set-cached-repo-row");
  const sel = $("#set-cached-repo-select");
  if (!row || !sel) return;
  const repos = (modelsData && Array.isArray(modelsData.repos) ? modelsData.repos : []).filter(
    (r) => r.cached_count > 0 || r.active
  );
  if (repos.length === 0) {
    row.classList.add("hidden");
    sel.innerHTML = "";
    return;
  }
  row.classList.remove("hidden");
  sel.innerHTML = "";
  repos.forEach((r) => {
    const opt = document.createElement("option");
    opt.value = r.repo;
    const sizeText = r.total_size_gb > 0 ? ` · ${r.total_size_gb} GB` : "";
    opt.textContent = `${r.repo} (${r.cached_count} cached${sizeText})`;
    sel.appendChild(opt);
  });
  const match = repos.find(
    (r) => String(r.repo || "").toLowerCase() === String(currentRepo || "").trim().toLowerCase()
  );
  if (match) {
    sel.value = match.repo;
  } else {
    const customOpt = document.createElement("option");
    customOpt.value = "";
    customOpt.textContent = "Custom repository below...";
    sel.insertBefore(customOpt, sel.firstChild);
    sel.value = "";
  }
}

async function switchModelQuant() {
  const repoSel = $("#sidebar-repo-select");
  const sel = $("#sidebar-quant-select");
  const targetRepo = (repoSel && repoSel.value) || state.activeRepo;
  const targetQuant = sel ? sel.value : "";
  const repoChanged = targetRepo && targetRepo.toLowerCase() !== String(state.activeRepo || "").toLowerCase();
  if (!targetQuant || (!repoChanged && targetQuant === state.activeQuant) || state.dockerActionBusy) return;

  const entry = getRepoEntry(targetRepo);
  const label = entry ? `${entry.alias} (${targetQuant})` : targetQuant;
  state.dockerActionBusy = true;
  state.switchingModel = label;
  updateDockerPowerButtons({ running: state.dockerRunning, available: state.dockerAvailable }, null);

  const banner = $("#server-banner");
  if (banner) {
    banner.classList.remove("hidden");
    $("#server-banner-text").textContent =
      `Switching to ${label}... downloading/loading in llama-server. Click View Logs to watch progress.`;
  }
  showToast(`Switching to ${label}... downloading/loading in llama-server`, "info", 5000);

  try {
    const res = await fetch("/api/models/switch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model_repo: targetRepo, quant: targetQuant }),
    });
    const data = await res.json();
    if (!res.ok) {
      const msg = extractErrorDetail(data, `HTTP ${res.status}`);
      showToast(`Switch failed: ${msg}`, "err", 6000);
    } else {
      state.sidebarRepoDirty = false;
      state.sidebarQuantDirty = false;
      if (data.models) {
        renderQuantSwitcher(data.models);
      }
      if (data.warning) {
        showToast(data.warning, "warn", 7000);
      }
      if (data.restart && data.restart.ok === false) {
        showToast(
          `Saved ${data.model_repo} (${data.quant}), but llama-server restart failed: ${data.restart.stderr || "Docker error"}`,
          "warn",
          6500
        );
      } else {
        showToast(`Switched to ${data.model_alias || data.model_repo} (${data.quant}). Loading in llama-server.`, "ok", 5000);
      }
    }
  } catch (err) {
    showToast(`Switch error: ${err.message}`, "err", 5500);
  } finally {
    state.dockerActionBusy = false;
    state.switchingModel = null;
    await fetchStatus();
  }
}

function updateDockerPowerButtons(docker, llama) {
  const running = Boolean((docker && docker.running) || (llama && llama.state === "ready"));
  state.dockerRunning = running;

  const toggleBtn = $("#btn-docker-toggle");
  const restartBtn = $("#btn-docker-restart");
  const dockerAvail = docker ? docker.available !== false : true;
  state.dockerAvailable = dockerAvail;

  toggleBtn.disabled = state.dockerActionBusy || !dockerAvail;
  restartBtn.disabled = state.dockerActionBusy || !dockerAvail || !running;
  updateQuantControlsState();

  toggleBtn.setAttribute("aria-busy", state.dockerActionBusy ? "true" : "false");
  if (state.dockerActionBusy) return;

  const label = running ? "Stop llama-server" : "Start llama-server";
  toggleBtn.className = running ? "btn btn-sq" : "btn btn-primary btn-sq";
  toggleBtn.setAttribute("aria-label", label);
  toggleBtn.querySelector(".i-start").classList.toggle("hidden", running);
  toggleBtn.querySelector(".i-stop").classList.toggle("hidden", !running);
}

async function fetchStatus() {
  if (state.shuttingDown) return;
  try {
    const res = await fetch("/api/status");
    const data = await res.json();

    if (Object.keys(state.presets).length > 0 && data.presets) {
      const sig = JSON.stringify(data.presets);
      if (sig !== state.presetsSig) {
        state.presetsSig = sig;
        setPresets(data.presets);
        updatePresetState();
      }
      if (data.harness_settings) state.harnessSettings = data.harness_settings;
    }
    if (Object.keys(state.presets).length === 0 && data.presets) {
      state.presetsSig = JSON.stringify(data.presets);
      setPresets(data.presets);
      state.toolGroups = data.tool_groups || [];
      if (data.harness_settings) state.harnessSettings = data.harness_settings;
      if (!state.activeConvId && state.presets[state.harnessSettings.default_preset]) {
        state.activePreset = state.harnessSettings.default_preset;
      }
      renderToolToggles();
      applyPreset(state.activePreset, false, !$("#system-prompt-input").value.trim());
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

    const labelMap = { ready: "Ready", loading: "Loading", offline: "Stopped" };
    $("#status-model").textContent = llama.model || cfg.model_alias || "Model";
    $("#status-label").textContent = labelMap[llama.state] || "Unknown";
    $("#status-detail").textContent = llama.detail || docker.status_text || "";
    $("#model-badge-sub").textContent = cfg.model_quant || "GGUF";
    $("#status-model-name").textContent = llama.model || cfg.model_alias || "—";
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
      vramBar.className = `bar-fill bar-vram ${barSeverityClass(vPct)}`;
    } else {
      $("#status-vram-text").textContent = "GPU N/A";
      vramBar.style.width = "0%";
      vramBar.className = "bar-fill bar-vram";
    }

    updateDockerPowerButtons(docker, llama);
    if (data.models) {
      renderQuantSwitcher(data.models);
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
    } else if (state.switchingModel) {
      banner.classList.remove("hidden");
      if (bannerMeter) bannerMeter.classList.add("hidden");
      $("#server-banner-text").textContent =
        `Switching to ${state.switchingModel}... downloading/loading in llama-server. Click View Logs to watch progress.`;
    } else if (llama.state !== "ready") {
      banner.classList.remove("hidden");
      if (bannerMeter) bannerMeter.classList.add("hidden");
      $("#server-banner-text").textContent =
        llama.state === "offline"
          ? `${llama.detail} Start it from the Model panel.`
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
      showToast(`${label} complete.`, "ok", 3500);
    }
  } catch (err) {
    showToast(`${label} error: ${err.message}`, "err", 5000);
  } finally {
    state.dockerActionBusy = false;
    await fetchStatus();
  }
}

// ---------------------------------------------------------------------------
// Sandbox & Security View + Right Drawer Workbench Tab
// ---------------------------------------------------------------------------
async function fetchSandboxStatus({ silent = false } = {}) {
  try {
    const res = await fetch("/api/sandbox/status");
    if (!res.ok) {
      if (res.status === 404 || res.status === 501) {
        state.sandboxAvailable = false;
        state.sandboxStatus = null;
        renderSandboxView();
        renderDrawerWorkbench();
        updateSecurityIndicators();
        return null;
      }
      throw new Error(`HTTP ${res.status}`);
    }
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

  // Secret mask patterns
  const patterns = Array.isArray(st.secret_mask_patterns) ? st.secret_mask_patterns : [];
  patternsEl.innerHTML = patterns.length
    ? patterns.map((p) => `<span class="pattern-pill">${escapeHtml(p)}</span>`).join("")
    : `<span class="empty-muted">Default secret patterns active</span>`;

  // Whitelisted directories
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

  // Discovered Git Repositories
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

  // NVMe Workbench Manager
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
    listEl.innerHTML = `<div class="empty-muted">No active workbench clones. Start a Repo Sandbox chat to isolate edits here.</div>`;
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
    const checkRes = await fetch("/api/sandbox/whitelist/check", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: rawPath }),
    });

    if (checkRes.status === 404 || checkRes.status === 501) {
      showWhitelistBlocked(["Sandbox API is not mounted on this backend yet."]);
      return;
    }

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
    const addRes = await fetch("/api/sandbox/whitelist", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: resolvedPath, confirm_risky: false }),
    });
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
    const res = await fetch("/api/sandbox/whitelist", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path, confirm_risky: true }),
    });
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
    const res = await fetch("/api/sandbox/workbench/prune", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ all, repo_name: repoName }),
    });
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
  await createNewConversation(presetId);
  const input = $("#prompt-input");
  const repoPath = repo.path || repo.name || "";
  input.value = `Work on the Git repository at ${repoPath} inside a sandbox workbench. First inspect its status and structure before proposing changes.\n\nTask: `;
  input.style.height = "auto";
  input.style.height = `${Math.min(input.scrollHeight, 180)}px`;
  input.focus();
  input.setSelectionRange(input.value.length, input.value.length);
  showToast(`Started Repo Sandbox chat for ${repo.name || repoPath}`, "ok", 3000);
}

// ---------------------------------------------------------------------------
// Structured Git Handoff Card & Diff/Merge Modal
// ---------------------------------------------------------------------------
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
  resetHandoffModalState();
  $("#hm-loading").classList.remove("hidden");
  $("#hm-content").classList.add("hidden");

  try {
    const res = await fetch(`/api/sandbox/handoff/${encodeURIComponent(repoName)}/diff`);
    const data = await res.json().catch(() => ({}));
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
    $("#hm-loading").classList.add("hidden");
    $("#hm-error").textContent = `Failed to load handoff diff: ${err.message}`;
    $("#hm-error").classList.remove("hidden");
  }
}

function closeHandoffModal() {
  $("#handoff-modal").classList.add("hidden");
}

async function applyHandoffMerge() {
  const repoName = state.handoffModal.repoName;
  if (!repoName || state.handoffModal.busy) return;

  const allowDirty = Boolean($("#chk-hm-allow-dirty").checked);
  const applyBtn = $("#btn-hm-apply-merge");
  state.handoffModal.busy = true;
  applyBtn.disabled = true;
  applyBtn.textContent = "Applying Merge...";
  $("#hm-error").classList.add("hidden");
  $("#hm-conflict-box").classList.add("hidden");

  try {
    const res = await fetch(`/api/sandbox/handoff/${encodeURIComponent(repoName)}/merge`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirm: true, allow_dirty: allowDirty }),
    });
    const data = await res.json().catch(() => ({}));
    const obj = extractPayloadObj(data);

    if (res.status === 409 && obj.conflict) {
      const conflictText = obj.conflict_output || obj.message || "Merge conflict detected.";
      state.handoffModal.conflictOutput = conflictText;
      $("#hm-conflict-output").textContent = conflictText;
      $("#hm-conflict-box").classList.remove("hidden");
      showToast("Merge conflicted and was safely aborted — repo untouched.", "warn", 5500);
      return;
    }

    if (!res.ok || obj.merged === false) {
      $("#hm-error").textContent = extractErrorDetail(data, `Merge failed (HTTP ${res.status})`);
      $("#hm-error").classList.remove("hidden");
      return;
    }

    const okBox = $("#hm-merge-success-box");
    const shaStr = obj.commit ? ` (${String(obj.commit).slice(0, 8)})` : "";
    okBox.innerHTML = `<strong>Merged into ${escapeHtml(obj.target_branch || "target branch")}${escapeHtml(shaStr)}.</strong> ${escapeHtml(obj.message || "")}`;
    okBox.classList.remove("hidden");
    showToast(`Merged ${repoName} into ${obj.target_branch || "target branch"}.`, "ok", 5000);
    await fetchSandboxStatus({ silent: true });
    await fetchStatus();
  } catch (err) {
    $("#hm-error").textContent = `Merge request error: ${err.message}`;
    $("#hm-error").classList.remove("hidden");
  } finally {
    state.handoffModal.busy = false;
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

// ---------------------------------------------------------------------------
// Live Server Logs Modal (SSE)
// ---------------------------------------------------------------------------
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

// ---------------------------------------------------------------------------
// Model & Tuning Settings Modal
// ---------------------------------------------------------------------------
function formatContextShort(ctx) {
  const n = Number(ctx);
  if (!Number.isFinite(n) || n <= 0) return "—";
  if (n % 1024 === 0) return `${n / 1024}K`;
  return `${(n / 1024).toFixed(1)}K`;
}

function getSelectedSettingsQuant() {
  const sel = $("#set-quant-select");
  if (!sel) return "";
  if (sel.value === "custom") {
    return ($("#set-quant-custom")?.value || "").trim();
  }
  return sel.value || "";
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
  const repo = $("#set-model-repo")?.value?.trim();
  if (repo) params.set("model_repo", repo);
  const quant = getSelectedSettingsQuant();
  if (quant) params.set("quant", quant);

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
  state.settingsAliasManuallyEdited = false;
  fillHarnessSettingsFields();
  if (state.maxContextDebounceTimer) {
    clearTimeout(state.maxContextDebounceTimer);
    state.maxContextDebounceTimer = null;
  }
  try {
    const [settingsRes, modelsRes] = await Promise.all([
      fetch("/api/settings"),
      fetch("/api/models").catch(() => null),
    ]);
    const data = await settingsRes.json();
    const s = data.settings || {};
    if (data.presets) setPresets(data.presets);
    if (data.harness_settings) state.harnessSettings = data.harness_settings;
    fillHarnessSettingsFields();

    let modelsData = state.modelsCatalog;
    if (modelsRes && modelsRes.ok) {
      modelsData = await modelsRes.json();
      renderQuantSwitcher(modelsData);
    }
    const currentRepo = s.MODEL_REPO ?? "";
    syncSettingsCachedRepos(modelsData, currentRepo);
    syncSettingsQuantOptions(modelsData, s.MODEL_QUANT, currentRepo);

    $("#set-ctx-size").value = s.CTX_SIZE ?? 32768;
    $("#set-vram-fit").value = s.VRAM_FIT_TARGET_MIB ?? 1024;
    $("#set-cpu-threads").value = s.CPU_THREADS ?? 12;
    $("#set-model-alias").value = s.MODEL_ALIAS ?? "";
    $("#set-model-repo").value = currentRepo;
    $("#set-extra-args").value = s.LLAMA_EXTRA_ARGS ?? "";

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
    opt.textContent = PRESET_SHORT_NAMES[p.id] || p.name;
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
  const res = await fetch("/api/settings/harness", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ changes }),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(extractErrorDetail(data, `HTTP ${res.status}`));
  if (data.harness_settings) state.harnessSettings = data.harness_settings;
  loadSettingsHistory();
}

async function saveSettings(applyRestart) {
  const quantSel = $("#set-quant-select").value;
  const quant = quantSel === "custom" ? $("#set-quant-custom").value.trim() : quantSel;
  if (!quant) {
    showToast("Please specify a MODEL_QUANT value.", "warn");
    return;
  }

  const payload = {
    MODEL_QUANT: quant,
    CTX_SIZE: parseInt($("#set-ctx-size").value, 10),
    VRAM_FIT_TARGET_MIB: parseInt($("#set-vram-fit").value, 10),
    CPU_THREADS: parseInt($("#set-cpu-threads").value, 10),
    IDLE_STOP_MINUTES: parseInt($("#set-idle-stop").value, 10),
    MODEL_ALIAS: $("#set-model-alias").value.trim(),
    MODEL_REPO: $("#set-model-repo").value.trim(),
    LLAMA_EXTRA_ARGS: $("#set-extra-args").value.trim(),
    apply_restart: applyRestart,
  };

  const saveBtn = $("#btn-settings-save");
  const restartBtn = $("#btn-settings-save-restart");
  saveBtn.disabled = true;
  restartBtn.disabled = true;

  try {
    await saveHarnessSettingsFields();
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(extractErrorDetail(data, `HTTP ${res.status}`));
    }
    state.sidebarQuantDirty = false;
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

// ---------------------------------------------------------------------------
// Quit Harness Modal
// ---------------------------------------------------------------------------
function openQuitModal() {
  if (state.shuttingDown) return;
  $("#quit-modal-warn").classList.toggle("hidden", !state.streaming);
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

// ---------------------------------------------------------------------------
// Task Manager (Telemetry & Safe Process Monitor)
// ---------------------------------------------------------------------------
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

function renderTelemetryCards(t) {
  const cpu = t.cpu || {};
  const cpuPct = Number(cpu.total_pct || 0);
  $("#tm-cpu-pct").textContent = `${cpuPct.toFixed(1)}%`;
  const freqTxt = cpu.freq_mhz ? `${(cpu.freq_mhz / 1000).toFixed(2)} GHz` : "";
  const loadTxt = Array.isArray(cpu.load_avg) ? cpu.load_avg.join(" / ") : "—";
  $("#tm-cpu-meta").textContent = `${cpu.cores_physical || "?"}C/${cpu.cores_logical || "?"}T${freqTxt ? " · " + freqTxt : ""} · Load ${loadTxt}`;

  const coreGrid = $("#tm-core-grid");
  const cores = cpu.per_core_pct || [];
  if (coreGrid.childElementCount !== cores.length) {
    coreGrid.innerHTML = "";
    cores.forEach((pct, i) => {
      const wrap = document.createElement("div");
      wrap.className = "core-bar-wrap";
      wrap.title = `Core ${i}: ${pct.toFixed(0)}%`;
      const bar = document.createElement("div");
      bar.className = "core-bar";
      wrap.appendChild(bar);
      coreGrid.appendChild(wrap);
    });
  }
  cores.forEach((pct, i) => {
    const wrap = coreGrid.children[i];
    if (!wrap) return;
    wrap.title = `Core ${i}: ${pct.toFixed(0)}%`;
    const bar = wrap.firstElementChild;
    bar.style.height = `${Math.max(6, Math.min(100, pct))}%`;
    bar.className = `core-bar ${pct >= 80 ? "high" : pct >= 50 ? "med" : ""}`;
  });

  const ram = t.ram || {};
  const ramPct = Number(ram.percent || 0);
  $("#tm-ram-pct").textContent = `${ramPct.toFixed(1)}%`;
  $("#tm-ram-meta").textContent = `${ram.used_gb} / ${ram.total_gb} GB`;
  $("#tm-ram-avail").textContent = `Available: ${ram.available_gb} GB`;
  const rBar = $("#tm-ram-bar");
  rBar.style.width = `${Math.min(100, ramPct)}%`;
  rBar.className = `bar-fill bar-ram ${barSeverityClass(ramPct)}`;

  const sw = t.swap || {};
  const swPct = Number(sw.percent || 0);
  $("#tm-swap-pct").textContent = sw.total_gb > 0 ? `${swPct.toFixed(1)}%` : "0%";
  $("#tm-swap-meta").textContent = sw.total_gb > 0 ? `${sw.used_gb} / ${sw.total_gb} GB` : "No swap configured";
  $("#tm-swap-free").textContent = `Free: ${sw.free_gb ?? 0} GB`;
  const sBar = $("#tm-swap-bar");
  sBar.style.width = `${Math.min(100, swPct)}%`;
  sBar.className = `bar-fill bar-swap ${barSeverityClass(swPct)}`;

  const gpu = t.gpu || {};
  const gBar = $("#tm-gpu-vram-bar");
  if (gpu.available) {
    $("#tm-gpu-name").textContent = gpu.name || "NVIDIA GPU";
    const vPct = Number(gpu.vram_pct || 0);
    $("#tm-gpu-vram-pct").textContent = `${vPct.toFixed(0)}%`;
    $("#tm-gpu-vram-meta").textContent = `VRAM: ${formatMib(gpu.vram_used_mib)} / ${formatMib(gpu.vram_total_mib)}`;
    gBar.style.width = `${Math.min(100, vPct)}%`;
    gBar.className = `bar-fill bar-vram ${barSeverityClass(vPct)}`;
    const utilStr = gpu.gpu_util_pct != null ? `${gpu.gpu_util_pct}%` : "—";
    const tempStr = gpu.temp_c != null ? `${Math.round(gpu.temp_c)}°C` : "—";
    const pwrStr =
      gpu.power_w != null
        ? `${gpu.power_w.toFixed(1)}${gpu.power_limit_w != null ? "/" + Math.round(gpu.power_limit_w) : ""}W`
        : "—";
    $("#tm-gpu-extra").textContent = `Util: ${utilStr} · Temp: ${tempStr} · Power: ${pwrStr}`;
  } else {
    $("#tm-gpu-name").textContent = "NVIDIA GPU";
    $("#tm-gpu-vram-pct").textContent = "N/A";
    $("#tm-gpu-vram-meta").textContent = "nvidia-smi unavailable";
    gBar.style.width = "0%";
    $("#tm-gpu-extra").textContent = "No NVIDIA GPU telemetry";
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
    if (key === "pid" && state.tmGrouped) {
      av = a.pid_count || 1;
      bv = b.pid_count || 1;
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
    tbody.innerHTML = `<tr><td colspan="7" class="tm-empty">No matching processes found.</td></tr>`;
    return;
  }

  if (state.tmConfirm && Date.now() > state.tmConfirm.expiresAt) {
    state.tmConfirm = null;
  }

  const frag = document.createDocumentFragment();
  items.forEach((proc) => {
    const tr = document.createElement("tr");
    if (proc.protected) tr.className = "row-protected";

    const pidDisplay =
      state.tmGrouped && proc.pid_count > 1
        ? `${proc.pid_count} procs`
        : String(proc.pid);

    const ramClass = proc.ram_mib >= 2048 ? "metric-crit" : proc.ram_mib >= 768 ? "metric-hot" : "";
    const vramClass = proc.vram_mib >= 2048 ? "metric-crit" : proc.vram_mib >= 256 ? "metric-hot" : "";
    const cpuClass = proc.cpu_pct >= 80 ? "metric-crit" : proc.cpu_pct >= 30 ? "metric-hot" : "";

    let actionsHtml = "";
    if (proc.protected || !proc.is_own_user) {
      const badgeIcon = proc.is_own_user ? iconSvg("shield-check") : iconSvg("lock");
      const badgeLabel = proc.is_own_user ? "Protected" : "System";
      actionsHtml = `<span class="shield-badge" title="${escapeHtml(proc.protected_reason || "Protected process")}">${badgeIcon}<span>${badgeLabel}</span></span>`;
    } else {
      const confirming = state.tmConfirm && state.tmConfirm.id === proc.id;
      if (confirming) {
        const label = state.tmConfirm.force ? "Force Kill?" : "Confirm End?";
        actionsHtml = `
          <div class="action-group">
            <button type="button" class="btn-confirm-go" data-action="confirm" data-id="${escapeHtml(proc.id)}">${label}</button>
            <button type="button" class="btn-tiny" data-action="cancel" aria-label="Cancel">${iconSvg("x")}</button>
          </div>
        `;
      } else {
        actionsHtml = `
          <div class="action-group">
            <button type="button" class="btn-end" data-action="end" data-id="${escapeHtml(proc.id)}" title="Gracefully terminate (SIGTERM)">End Task</button>
            <button type="button" class="btn-kill" data-action="kill" data-id="${escapeHtml(proc.id)}" title="Force kill (SIGKILL)">Kill</button>
          </div>
        `;
      }
    }

    tr.innerHTML = `
      <td class="proc-name-cell">
        <div class="proc-name">${escapeHtml(proc.name)}</div>
        <div class="proc-cmd" title="${escapeHtml(proc.command || "")}">${escapeHtml(proc.command || "")}</div>
      </td>
      <td class="num" title="PIDs: ${escapeHtml((proc.pids || [proc.pid]).join(", "))}">${escapeHtml(pidDisplay)}</td>
      <td class="num ${ramClass}">${escapeHtml(formatRamMib(proc.ram_mib))}</td>
      <td class="num ${vramClass}">${escapeHtml(formatMib(proc.vram_mib))}</td>
      <td class="num ${cpuClass}">${Number(proc.cpu_pct || 0).toFixed(1)}%</td>
      <td><span class="status-pill ${proc.status === "running" ? "running" : ""}">${escapeHtml(proc.status || "")}</span></td>
      <td class="col-actions">${actionsHtml}</td>
    `;

    frag.appendChild(tr);
  });

  tbody.innerHTML = "";
  tbody.appendChild(frag);
}

async function handleProcessActionClick(ev) {
  const btn = ev.target.closest("button[data-action]");
  if (!btn) return;
  const action = btn.dataset.action;
  const rowId = btn.dataset.id;

  if (action === "cancel") {
    state.tmConfirm = null;
    renderProcessTable();
    return;
  }

  if (action === "end" || action === "kill") {
    state.tmConfirm = {
      id: rowId,
      force: action === "kill",
      expiresAt: Date.now() + 4500,
    };
    renderProcessTable();
    return;
  }

  if (action === "confirm" && state.tmConfirm && state.tmConfirm.id === rowId) {
    const force = state.tmConfirm.force;
    const proc = state.tmProcesses.find((p) => p.id === rowId);
    state.tmConfirm = null;
    if (!proc) {
      renderProcessTable();
      return;
    }

    btn.disabled = true;
    btn.textContent = "...";
    try {
      const res = await fetch("/api/system/kill", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pids: proc.pids || [proc.pid], force }),
      });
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

// ---------------------------------------------------------------------------
// Conversation & Workspace API Calls (Preserved)
// ---------------------------------------------------------------------------
async function loadConversations() {
  const res = await fetch("/api/conversations");
  const data = await res.json();
  state.conversations = data.conversations || [];
  renderConversationList();

  if (!state.activeConvId) {
    if (state.conversations.length > 0) {
      await selectConversation(state.conversations[0].id);
    } else {
      startDraftChat();
    }
  }
}

function startDraftChat() {
  if (state.streaming) return;
  flushParamsSave();
  if (state.presets[state.harnessSettings.default_preset]) {
    applyPreset(state.harnessSettings.default_preset, true, true);
  }
  if (state.view !== "chat") setView("chat");
  if (state.compactModal.open) closeCompactModal();
  state.activeConvId = null;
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
  const res = await fetch("/api/conversations", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      title: ($("#chat-title-input").value || "").trim() || "New chat",
      preset: preset.id,
      system_prompt: draftParams ? draftParams.system_prompt : preset.system_prompt,
    }),
  });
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
  await flushParamsSave();
  if (state.view !== "chat") setView("chat");
  if (state.compactModal.open) closeCompactModal();
  state.activeConvId = convId;
  renderConversationList();
  const res = await fetch(`/api/conversations/${convId}`);
  if (!res.ok) return;
  const conv = await res.json();
  state.activeCompaction = conv.active_compaction || null;
  $("#chat-title-input").value = conv.title || "New Chat";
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
}

async function deleteConversation(convId, ev) {
  ev.stopPropagation();
  const wasActive = state.activeConvId === convId;
  const idx = state.conversations.findIndex((c) => c.id === convId);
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
        await fetch(`/api/workspace/files/${encodeURIComponent(f.path)}`, { method: "DELETE" });
        loadWorkspaceFiles();
      };
      list.appendChild(row);
    });
  } catch {}
}

// ---------------------------------------------------------------------------
// Chat UI Rendering (Grouped Conversations, Presets, Messages)
// ---------------------------------------------------------------------------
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
    btn.textContent = PRESET_SHORT_NAMES[p.id] || p.name;
    btn.onclick = () => {
      applyPreset(p.id, true);
      scheduleParamsSave();
    };
    wrap.appendChild(btn);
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
  if (!state.activeConvId) return;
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
  return fetch(`/api/conversations/${pending.convId}/params`, {
    method: "PUT",
    keepalive: true,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(pending.body),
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
    const res = await fetch("/api/presets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, params: generationParams() }),
    });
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
  setPresets(data.presets);
  if (state.harnessSettings.default_preset === p.id) state.harnessSettings.default_preset = "thinking";
  updatePresetState();
  scheduleParamsSave();
}

function applyPreset(presetId, updatePrompt = true, forcePrompt = false) {
  const p = state.presets[presetId];
  if (!p) return;
  const prev = state.presets[state.activePreset];
  const promptEl = $("#system-prompt-input");
  const promptEdited = prev && promptEl.value.trim() !== String(prev.system_prompt || "").trim();
  state.activePreset = presetId;
  $("#chk-thinking").checked = Boolean(p.enable_thinking);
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
  preserve_intent: "Preserve Intent",
  standard: "Standard",
  vague: "Vague",
  discard: "Discard",
};

const COMPACT_BREAKDOWN_META = [
  { key: "system_prompt", label: "System" },
  { key: "tool_schemas", label: "Tools" },
  { key: "compacted_memory", label: "Memory" },
  { key: "messages", label: "Messages" },
  { key: "attachments", label: "Attachments" },
  { key: "draft", label: "Draft" },
];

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
    const res = await fetch(`/api/conversations/${state.activeConvId}/context`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        system_prompt: $("#system-prompt-input")?.value ?? "",
        enabled_tools: [...state.enabledTools],
        draft_text: $("#prompt-input")?.value ?? "",
        draft_attachments: state.attachments || [],
      }),
    });
    if (!res.ok) return null;
    const data = await res.json();
    if (reqSeq !== state.contextReqSeq) return null;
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
  card.className = "compaction-checkpoint-card";

  const before = Number(compaction.tokens_before || 0);
  const after = Number(compaction.tokens_after || 0);
  const saved = before - after;
  const savedPct = before > 0 ? Math.round((saved / before) * 100) : 0;
  const statsText =
    after === 0 && !String(compaction.summary_markdown || "").trim()
      ? `All topics discarded · ${before.toLocaleString()} tok freed`
      : `${before.toLocaleString()} → ${after.toLocaleString()} tok · ${
          saved >= 0 ? `Saved ${saved.toLocaleString()} tok (-${savedPct}%)` : `Expanded +${Math.abs(saved).toLocaleString()} tok`
        }`;

  const sections = Array.isArray(compaction.sections) ? compaction.sections : [];
  const discarded = Array.isArray(compaction.discarded) ? compaction.discarded : [];

  let memoryInnerHtml = "";
  if (sections.length) {
    memoryInnerHtml = sections
      .map((sec) => {
        const lvl = sec.level || "standard";
        const label = COMPACT_LEVEL_LABELS[lvl] || "Standard";
        return `
          <div class="checkpoint-sec-card level-${escapeHtml(lvl)}">
            <div class="checkpoint-sec-head">
              <span class="checkpoint-sec-title">${escapeHtml(sec.title || "Topic")}</span>
              <span class="fidelity-tier-pill level-${escapeHtml(lvl)}">${escapeHtml(label)}</span>
            </div>
            <div class="checkpoint-sec-body">${escapeHtml(sec.content || "")}</div>
          </div>
        `;
      })
      .join("");
  } else if (compaction.summary_markdown) {
    memoryInnerHtml = `<div class="checkpoint-sec-card"><div class="checkpoint-sec-body">${escapeHtml(compaction.summary_markdown)}</div></div>`;
  } else {
    memoryInnerHtml = `<div class="empty-muted">All compacted topics were discarded (0 tokens injected).</div>`;
  }

  if (discarded.length) {
    memoryInnerHtml += `<div class="muted-note">Discarded topics: ${discarded
      .map((d) => escapeHtml(d.title || "Topic"))
      .join(", ")}</div>`;
  }

  card.innerHTML = `
    <div class="checkpoint-head">
      <div class="checkpoint-title-row">
        <span class="checkpoint-badge">${iconSvg("layers")}<span>Context Compacted</span></span>
        <span class="checkpoint-stats mono">${escapeHtml(statsText)}</span>
      </div>
      <button type="button" id="btn-undo-compaction" class="btn-tiny" title="Undo latest compaction and restore original turns into active context">
        ${iconSvg("rotate-ccw")}<span>Undo Compaction</span>
      </button>
    </div>
    <details class="checkpoint-memory-details">
      <summary>
        <span>Inspect Compacted Memory (${sections.length} section${sections.length === 1 ? "" : "s"})</span>
        <span class="muted-note">Injected after system prompt</span>
      </summary>
      <div class="checkpoint-sections-list">${memoryInnerHtml}</div>
    </details>
  `;

  card.querySelector("#btn-undo-compaction").onclick = undoActiveCompaction;
  return card;
}

async function undoActiveCompaction() {
  if (!state.activeConvId) return;
  const btn = $("#btn-undo-compaction");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Restoring...";
  }
  try {
    const res = await fetch(`/api/conversations/${state.activeConvId}/compact/undo`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        system_prompt: $("#system-prompt-input")?.value ?? "",
        enabled_tools: [...state.enabledTools],
        draft_text: $("#prompt-input")?.value ?? "",
        draft_attachments: state.attachments || [],
      }),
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
    showToast("Compaction undone — original messages restored.", "ok");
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
    group.className = "compacted-history-group";
    group.innerHTML = `
      <summary>
        <span class="compacted-summary-left">${iconSvg("layers")}<span>Show ${coveredMsgs.length} compacted message${coveredMsgs.length === 1 ? "" : "s"}</span></span>
        <span class="compacted-summary-note">Preserved non-destructively in SQLite</span>
      </summary>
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

  const roleLabel = document.createElement("div");
  roleLabel.className = "msg-role";
  roleLabel.textContent = msg.role === "user" ? "" : getActiveModelLabel();
  el.appendChild(roleLabel);

  const bubble = document.createElement("div");
  bubble.className = "msg-bubble";

  if (msg.role === "user") {
    if (msg.attachments && msg.attachments.length) {
      const chips = document.createElement("div");
      chips.className = "msg-att-chips";
      msg.attachments.forEach((a) => {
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
    const statusLine = document.createElement("div");
    statusLine.className = `msg-status-line ${msg.truncated ? "" : "hidden"}`;
    if (msg.truncated) statusLine.textContent = TRUNCATED_TEXT;
    bubble.appendChild(statusLine);

    const thinkBox = document.createElement("details");
    thinkBox.className = `think-box ${msg.thinking ? "" : "hidden"}`;
    thinkBox.innerHTML = `
      <summary>Thinking</summary>
      <div class="think-content"></div>
    `;
    thinkBox.querySelector(".think-content").textContent = msg.thinking || "";
    bubble.appendChild(thinkBox);

    const toolWrap = document.createElement("div");
    toolWrap.className = "tool-cards";
    const handoffWrap = document.createElement("div");
    handoffWrap.className = "handoff-cards";

    if (msg.tool_events && msg.tool_events.length) {
      msg.tool_events.forEach((ev) => {
        toolWrap.appendChild(createToolCard(ev));
        const handoff = parseHandoffPayload(ev);
        if (handoff) {
          handoffWrap.appendChild(createHandoffCard(handoff));
        }
        const settingsRef = parseSettingsPayload(ev);
        if (settingsRef) {
          const known = state.settingChanges[settingsRef.change_id];
          handoffWrap.appendChild(
            known ? createSettingsCard(known) : createSettingsCard({ id: settingsRef.change_id, status: settingsRef.status }, true),
          );
        }
      });
    }
    bubble.appendChild(toolWrap);

    const mdBody = document.createElement("div");
    mdBody.className = "md-body";
    if (msg.content) {
      mdBody.appendChild(renderMarkdown(msg.content));
    }
    bubble.appendChild(mdBody);
    bubble.appendChild(handoffWrap);

    const metricsEl = document.createElement("div");
    metricsEl.className = `msg-metrics ${msg.metrics && msg.metrics.completion_tokens ? "" : "hidden"}`;
    if (msg.metrics && msg.metrics.completion_tokens) {
      fillMetrics(metricsEl, msg.metrics);
    }
    bubble.appendChild(metricsEl);
  }

  el.appendChild(bubble);
  el.appendChild(buildMessageActions(el, msg));
  return el;
}

function appendMessageNode(msg) {
  const container = $("#messages");
  const empty = container.querySelector(".empty-state");
  if (empty) empty.remove();

  const el = buildMessageNode(msg);
  container.appendChild(el);
  return el;
}

function createToolCard(ev) {
  const details = document.createElement("details");
  details.className = "tool-card";
  details.dataset.toolId = ev.id || "";
  details.dataset.toolName = ev.name || "";
  const statusText = ev.result !== undefined ? "Done" : "Running...";
  details.innerHTML = `
    <summary><span class="tool-name">${escapeHtml(ev.name)}</span><span class="tool-state">${statusText}</span></summary>
    <div class="tool-card-body">
      <div><strong>Arguments</strong></div>
      <pre class="tool-pre tool-args"></pre>
      <div class="tool-res-label ${ev.result !== undefined ? "" : "hidden"}"><strong>Result</strong></div>
      <pre class="tool-pre tool-res ${ev.result !== undefined ? "" : "hidden"}"></pre>
    </div>
  `;
  details.querySelector(".tool-args").textContent = JSON.stringify(ev.arguments || {}, null, 2);
  if (ev.result !== undefined) {
    details.querySelector(".tool-res").textContent = ev.result;
  }
  return details;
}

function fillMetrics(el, m) {
  el.classList.remove("hidden");
  const n = (v) => Number(v || 0).toLocaleString();
  el.innerHTML = `
    <span title="Generation speed"><strong>${m.gen_tps || 0}</strong> tok/s</span>
    <span title="Prompt processing speed">prompt ${n(m.prompt_tps)} tok/s</span>
    <span title="Tokens generated / prompt tokens">${n(m.completion_tokens)} out · ${n(m.prompt_tokens)} in</span>
    <span title="Time to first token / total time">${m.ttft_sec || 0} s first token · ${m.elapsed_sec || 0} s total</span>
  `;
}

function buildMessageActions(el, msg) {
  const bar = document.createElement("div");
  bar.className = "msg-actions";
  const textOf = () => {
    const md = el.querySelector(".md-body");
    return md && md.innerText.trim() ? md.innerText : msg.content || "";
  };
  const add = (label, fn) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "btn-link";
    b.textContent = label;
    b.onclick = fn;
    bar.appendChild(b);
  };
  const notYet = (what) => () => showToast(`${what} needs a backend endpoint. Not built yet.`, "info");
  add("Copy", async () => {
    try {
      await navigator.clipboard.writeText(textOf());
      showToast("Copied", "success", 1500);
    } catch {
      showToast("Copy failed", "error");
    }
  });
  add("Edit", notYet("Edit"));
  if (msg.role === "assistant") {
    add("Regenerate", notYet("Regenerate"));
    if (msg.truncated && msg.id) {
      add("Continue", () => continueMessage(el, msg.id));
    }
  }
  add("Delete", notYet("Delete"));
  return bar;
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
  ["#nav-chat", "#nav-sandbox", "#nav-tm", "#btn-new-chat"].forEach((sel) => {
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

// ---------------------------------------------------------------------------
// Chat Streaming
// ---------------------------------------------------------------------------
async function sendMessage() {
  if (state.streaming || state.attachingFiles) return;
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
    await createNewConversation();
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

  await streamTurn(
    `/api/conversations/${state.activeConvId}/chat`,
    { ...generationParams(), message: text, attachments },
    assistantEl,
  );
}

const TRUNCATED_TEXT = "Stopped at the output token limit.";
const CONTINUE_WORDS = /^(continue|go on|keep going|carry on)[.!]?$/i;

function lastTruncatedAssistant() {
  const nodes = $("#messages").querySelectorAll(":scope > .msg");
  const last = nodes[nodes.length - 1];
  return last && last.classList.contains("assistant") && last.dataset.truncated === "true" ? last : null;
}

async function continueMessage(assistantEl, messageId) {
  if (state.streaming || !messageId || !state.activeConvId) return;
  state.stickToBottom = true;
  const actions = assistantEl.querySelector(".msg-actions");
  if (actions) actions.replaceWith(buildMessageActions(assistantEl, { role: "assistant" }));
  delete assistantEl.dataset.truncated;
  const result = await streamTurn(
    `/api/conversations/${state.activeConvId}/messages/${encodeURIComponent(messageId)}/continue`,
    generationParams(),
    assistantEl,
    {
      thinking: assistantEl.querySelector(".think-content").textContent || "",
      content: assistantEl.messageContent || "",
    },
  );
  if (!result.finished) {
    await selectConversation(state.activeConvId);
    showToast(`Continue did not finish: ${result.error || "unknown error"}`, "error");
  }
}

async function streamTurn(url, body, assistantEl, seed = { thinking: "", content: "" }) {
  const statusLine = assistantEl.querySelector(".msg-status-line");
  const thinkBox = assistantEl.querySelector(".think-box");
  const thinkContent = assistantEl.querySelector(".think-content");
  const toolWrap = assistantEl.querySelector(".tool-cards");
  const mdBody = assistantEl.querySelector(".md-body");
  const handoffWrap = assistantEl.querySelector(".handoff-cards");
  const metricsEl = assistantEl.querySelector(".msg-metrics");

  statusLine.classList.remove("hidden");
  statusLine.textContent = `Connecting to ${getActiveModelLabel()}...`;

  setStreaming(true);
  state.abortController = new AbortController();

  let accThinking = seed.thinking;
  let accContent = seed.content;
  let truncated = false;
  let finished = false;
  let error = "";
  let renderScheduled = false;

  const scheduleMarkdownRender = () => {
    if (renderScheduled) return;
    renderScheduled = true;
    requestAnimationFrame(() => {
      mdBody.innerHTML = "";
      mdBody.appendChild(renderMarkdown(accContent));
      scrollToBottom();
      renderScheduled = false;
    });
  };

  try {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal: state.abortController.signal,
      body: JSON.stringify(body),
    });

    if (!res.ok) {
      throw new Error(`HTTP ${res.status}: ${await res.text()}`);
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
          statusLine.classList.remove("hidden");
          statusLine.textContent = payload.text || "Working...";
        } else if (evName === "thinking_delta") {
          accThinking += payload.text || "";
          thinkBox.classList.remove("hidden");
          thinkBox.open = true;
          thinkContent.textContent = accThinking;
          thinkContent.scrollTop = thinkContent.scrollHeight;
          scrollToBottom();
        } else if (evName === "content_delta") {
          if (thinkBox.open && !accContent) {
            thinkBox.open = false;
          }
          accContent += payload.text || "";
          scheduleMarkdownRender();
        } else if (evName === "tool_call") {
          toolWrap.appendChild(createToolCard(payload));
          scrollToBottom();
        } else if (evName === "tool_result") {
          const card = toolWrap.querySelector(`[data-tool-id="${CSS.escape(payload.id || "")}"]`);
          const toolName = payload.name || (card && card.dataset.toolName) || "";
          if (card) {
            card.querySelector(".tool-state").textContent = "Done";
            card.querySelector(".tool-res-label").classList.remove("hidden");
            const resPre = card.querySelector(".tool-res");
            resPre.classList.remove("hidden");
            resPre.textContent = payload.result || "";
          }
          const handoff = parseHandoffPayload({ name: toolName, result: payload.result });
          if (handoff) {
            handoffWrap.appendChild(createHandoffCard(handoff));
            scrollToBottom();
          }
          loadWorkspaceFiles();
          if (toolName.startsWith("sandbox_")) {
            fetchSandboxStatus({ silent: true });
          }
        } else if (evName === "settings_change") {
          handoffWrap.appendChild(createSettingsCard(payload));
          if (payload.status === "applied" && payload.conversation_id) refreshChatParams(payload.conversation_id);
          loadSettingsHistory();
          scrollToBottom();
        } else if (evName === "metrics") {
          fillMetrics(metricsEl, payload);
        } else if (evName === "error") {
          error = payload.message || "Generation failed";
          accContent += `\n\n> **Error:** ${payload.message || "Generation failed"}`;
          scheduleMarkdownRender();
        } else if (evName === "done") {
          finished = true;
          truncated = !!payload.truncated;
          if (payload.message_id) assistantEl.dataset.messageId = payload.message_id;
          statusLine.classList.toggle("hidden", !truncated);
          statusLine.textContent = truncated ? TRUNCATED_TEXT : "";
        }
      }
    }
  } catch (err) {
    error = err.name === "AbortError" ? "Generation stopped" : err.message;
    if (err.name === "AbortError") {
      statusLine.textContent = "Generation stopped.";
    } else {
      statusLine.classList.add("hidden");
      accContent += `\n\n> **Connection error:** ${err.message}`;
      mdBody.innerHTML = "";
      mdBody.appendChild(renderMarkdown(accContent));
    }
  } finally {
    setStreaming(false);
    assistantEl.messageContent = accContent;
    if (finished) {
      const messageId = assistantEl.dataset.messageId;
      if (truncated) assistantEl.dataset.truncated = "true";
      else delete assistantEl.dataset.truncated;
      const actions = assistantEl.querySelector(".msg-actions");
      if (actions) {
        actions.replaceWith(
          buildMessageActions(assistantEl, { role: "assistant", id: messageId, truncated, content: accContent }),
        );
      }
    }
    try {
      const listRes = await fetch("/api/conversations");
      const listData = await listRes.json();
      state.conversations = listData.conversations || [];
      renderConversationList();
      const cur = state.conversations.find((c) => c.id === state.activeConvId);
      if (cur) $("#chat-title-input").value = cur.title;
      if (cur && finished && !error && cur.title_state === "pending") requestAutoTitle(cur.id);
    } catch {}
    refreshContextUsage();
  }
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
    chip.innerHTML = `${iconSvg("paperclip")}<span>${escapeHtml(a.name)}</span>${meta ? `<span class="chip-meta">${escapeHtml(meta)}</span>` : ""}<button type="button" aria-label="Remove attachment">${iconSvg("x")}</button>`;
    chip.querySelector("button").onclick = () => {
      state.attachments.splice(idx, 1);
      renderAttachmentsBar();
      scheduleContextUsageRefresh(60);
    };
    bar.appendChild(chip);
  });
}

// ---------------------------------------------------------------------------
// Two-Pass Semantic Thread Compactor Modal
// ---------------------------------------------------------------------------
function renderCompactModalHeaderAndBreakdown() {
  const usage = state.contextUsage;
  if (!usage) return;

  const used = Number(usage.used_tokens || 0);
  const nCtx = Math.max(1, Number(usage.n_ctx || 32768));
  const pct = Number(usage.percent || 0);
  const sev = contextSeverityClass(pct);
  const badge = $("#compact-modal-token-badge");
  if (badge) {
    badge.className = sev ? `compact-token-badge mono ${sev}` : "compact-token-badge mono";
    badge.textContent = `${used.toLocaleString()} / ${nCtx.toLocaleString()} tok (${pct.toFixed(1)}% · ${
      usage.exact ? "exact" : "est."
    })`;
  }

  const barEl = $("#compact-breakdown-bar");
  const legendEl = $("#compact-breakdown-legend");
  const bd = usage.breakdown || {};
  const denom = Math.max(1, used);

  if (barEl && legendEl) {
    barEl.innerHTML = "";
    legendEl.innerHTML = "";
    COMPACT_BREAKDOWN_META.forEach((meta) => {
      const val = Number(bd[meta.key] || 0);
      if (val > 0) {
        const seg = document.createElement("div");
        seg.className = `ctx-seg ctx-seg-${meta.key}`;
        seg.style.width = `${Math.max(1.5, (val / denom) * 100)}%`;
        seg.title = `${meta.label}: ${val.toLocaleString()} tokens`;
        barEl.appendChild(seg);
      }
      const leg = document.createElement("span");
      leg.className = "legend-item";
      leg.innerHTML = `<span class="legend-swatch ctx-seg-${meta.key}"></span><span>${meta.label}:</span><strong class="mono">${val.toLocaleString()}</strong>`;
      legendEl.appendChild(leg);
    });
    const freeTok = Math.max(0, nCtx - used);
    const freeLeg = document.createElement("span");
    freeLeg.className = "legend-item";
    freeLeg.innerHTML = `<span>Free:</span><strong class="mono">${freeTok.toLocaleString()}</strong>`;
    legendEl.appendChild(freeLeg);
  }

  renderFullConversationDrawer();
}

function renderFullConversationDrawer() {
  const listEl = $("#compact-full-conv-list");
  if (!listEl) return;
  const turns = (state.contextUsage && state.contextUsage.active_turns) || [];
  if (!turns.length) {
    listEl.innerHTML = `<div class="empty-muted">No active turns in this conversation yet.</div>`;
    return;
  }

  listEl.innerHTML = "";
  turns.forEach((t) => {
    const item = document.createElement("div");
    item.className = "compact-turn-item";
    const roleName =
      t.role === "memory" ? "Compacted Memory" : t.role === "assistant" ? getActiveModelLabel() : "You";
    const turnTag = t.turn_index === 0 ? "Memory" : `#${t.turn_index}`;
    const atts = Array.isArray(t.attachments) ? t.attachments : [];
    const attsHtml = atts.length
      ? `<div class="compact-turn-atts">${atts
          .map(
            (a) =>
              `<span class="compact-att-pill mono">${escapeHtml(a.name)} (${Number(a.tokens || 0).toLocaleString()} tok)</span>`
          )
          .join("")}</div>`
      : "";

    item.innerHTML = `
      <div class="compact-turn-head">
        <span class="compact-turn-role"><span class="turn-index-pill">${escapeHtml(turnTag)}</span><span>${escapeHtml(roleName)}</span></span>
        <span class="compact-turn-tok mono">${Number(t.tokens || 0).toLocaleString()} tok</span>
      </div>
      ${attsHtml}
      <div class="compact-turn-content">${escapeHtml(t.content || "(empty)")}</div>
    `;
    listEl.appendChild(item);
  });
}

function toggleFullConversationDrawer() {
  state.compactModal.fullConvOpen = !state.compactModal.fullConvOpen;
  const drawer = $("#compact-full-conv-drawer");
  const btn = $("#btn-toggle-full-conv");
  if (drawer) {
    drawer.classList.toggle("hidden", !state.compactModal.fullConvOpen);
  }
  if (btn) {
    const labelSpan = btn.querySelector("span");
    if (labelSpan) {
      labelSpan.textContent = state.compactModal.fullConvOpen
        ? "Hide Full Conversation"
        : "Reveal Full Conversation";
    }
  }
}

function setCompactModalStep(stepNum) {
  state.compactModal.step = stepNum;
  $("#compact-step-1").classList.toggle("hidden", stepNum !== 1);
  $("#compact-step-2").classList.toggle("hidden", stepNum !== 2);
  $("#compact-step1-footer").classList.toggle("hidden", stepNum !== 1);
  $("#compact-step2-footer").classList.toggle("hidden", stepNum !== 2);
}

async function openCompactModal() {
  if (!state.activeConvId) return;
  const cm = state.compactModal;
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
  $("#compact-full-conv-drawer").classList.add("hidden");
  const toggleSpan = $("#btn-toggle-full-conv")?.querySelector("span");
  if (toggleSpan) toggleSpan.textContent = "Reveal Full Conversation";

  $("#compact-offline-notice").classList.add("hidden");
  $("#compact-empty-notice").classList.add("hidden");
  $("#compact-modal").classList.remove("hidden");

  await refreshContextUsage();
  renderCompactModalHeaderAndBreakdown();

  const turns = (state.contextUsage && state.contextUsage.active_turns) || [];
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
  state.compactModal.open = false;
  $("#compact-modal").classList.add("hidden");
}

function updateCompactTriageSummary() {
  const threads = state.compactModal.threads || [];
  let keptCount = 0;
  let keptTok = 0;
  let discardCount = 0;
  let discardTok = 0;

  threads.forEach((th) => {
    const tok = Number(th.source_tokens || 0);
    if (th.level === "discard") {
      discardCount += 1;
      discardTok += tok;
    } else {
      keptCount += 1;
      keptTok += tok;
    }
  });

  $("#compact-triage-summary").textContent = `Keeping ${keptCount} thread${keptCount === 1 ? "" : "s"} (~${keptTok.toLocaleString()} src tok) · Discarding ${discardCount} (~${discardTok.toLocaleString()} src tok)`;
  $("#btn-compact-preview").disabled = state.compactModal.analyzing || threads.length === 0;
}

function renderCompactStep1() {
  const listEl = $("#compact-threads-list");
  const threads = state.compactModal.threads || [];
  const activeTurns = (state.contextUsage && state.contextUsage.active_turns) || [];
  const turnMap = new Map(activeTurns.map((t) => [t.turn_index, t]));

  listEl.innerHTML = "";
  threads.forEach((th) => {
    const card = document.createElement("div");
    card.className = `thread-card level-${th.level || "standard"}`;

    const allIndices = Array.isArray(th.all_turn_indices) && th.all_turn_indices.length
      ? th.all_turn_indices
      : activeTurns.map((t) => t.turn_index);
    const inThreadSet = new Set(th.turn_indices || []);
    const sharedSet = new Set(th.shared_turn_indices || []);

    const dotsHtml = allIndices
      .map((idx) => {
        const isIn = inThreadSet.has(idx);
        const isShared = isIn && sharedSet.has(idx);
        const cls = `thread-dot${isIn ? " active" : ""}${isShared ? " shared" : ""}`;
        const label = idx === 0 ? "Memory" : `Turn #${idx}`;
        return `<span class="${cls}" title="${escapeHtml(label)}${isShared ? " (shared)" : ""}"></span>`;
      })
      .join("");

    const turnListStr = (th.turn_indices || []).map((i) => (i === 0 ? "Memory" : `#${i}`)).join(", ");
    const supersededHtml = th.superseded_note
      ? `<span class="thread-badge-superseded" title="${escapeHtml(th.superseded_note)}">Superseded</span>`
      : "";
    const sharedHtml = sharedSet.size
      ? `<span class="thread-badge-shared" title="Turns referenced by multiple topic threads">Shared: ${[...sharedSet]
          .map((i) => (i === 0 ? "Memory" : `#${i}`))
          .join(", ")}</span>`
      : "";

    const levelButtonsHtml = ["preserve_intent", "standard", "vague", "discard"]
      .map((lvl) => {
        const activeCls = th.level === lvl ? " active" : "";
        return `<button type="button" class="fidelity-btn${activeCls}" data-level="${lvl}">${COMPACT_LEVEL_LABELS[lvl]}</button>`;
      })
      .join("");

    const isExpanded = state.compactModal.expandedThreadIds.has(th.id);
    const turnsDrawerHtml = isExpanded
      ? (th.turn_indices || [])
          .map((idx) => {
            const t = turnMap.get(idx);
            if (!t) return "";
            const roleName =
              t.role === "memory" ? "Compacted Memory" : t.role === "assistant" ? getActiveModelLabel() : "You";
            const tag = idx === 0 ? "Memory" : `#${idx}`;
            const atts = Array.isArray(t.attachments) ? t.attachments : [];
            const attStr = atts.length
              ? `<div class="compact-turn-atts">${atts
                  .map(
                    (a) =>
                      `<span class="compact-att-pill mono">${escapeHtml(a.name)} (${Number(a.tokens || 0).toLocaleString()} tok)</span>`
                  )
                  .join("")}</div>`
              : "";
            return `
              <div class="compact-turn-item">
                <div class="compact-turn-head">
                  <span class="compact-turn-role"><span class="turn-index-pill">${escapeHtml(tag)}</span><span>${escapeHtml(roleName)}</span></span>
                  <span class="compact-turn-tok mono">${Number(t.tokens || 0).toLocaleString()} tok</span>
                </div>
                ${attStr}
                <div class="compact-turn-content">${escapeHtml(t.content || "(empty)")}</div>
              </div>
            `;
          })
          .join("")
      : "";

    card.innerHTML = `
      <div class="thread-card-head">
        <div class="thread-title-group">
          <span class="thread-title">${escapeHtml(th.title)}</span>
          <span class="thread-tok-pill">${Number(th.source_tokens || 0).toLocaleString()} tok</span>
          ${supersededHtml}
          ${sharedHtml}
        </div>
        <div class="thread-timeline-dots" title="Turns in thread: ${escapeHtml(turnListStr)}">${dotsHtml}</div>
      </div>
      <div class="thread-gist">${escapeHtml(th.gist || "")}</div>
      <div class="thread-controls-row">
        <div class="fidelity-selector" role="group" aria-label="Fidelity level for ${escapeHtml(th.title)}">${levelButtonsHtml}</div>
        <button type="button" class="btn-tiny btn-thread-expand">${isExpanded ? "Collapse turns" : `Expand (${(th.turn_indices || []).length})`}</button>
      </div>
      <div class="thread-reason">Model pick: <strong>${escapeHtml(COMPACT_LEVEL_LABELS[th.recommended_level] || "Standard")}</strong> — ${escapeHtml(th.reason || "")}</div>
      <div class="thread-turns-drawer${isExpanded ? "" : " hidden"}">${turnsDrawerHtml}</div>
    `;

    card.querySelectorAll(".fidelity-btn").forEach((btn) => {
      btn.onclick = () => {
        th.level = btn.dataset.level;
        card.className = `thread-card level-${th.level}`;
        card.querySelectorAll(".fidelity-btn").forEach((b) => {
          b.classList.toggle("active", b.dataset.level === th.level);
        });
        updateCompactTriageSummary();
      };
    });

    card.querySelector(".btn-thread-expand").onclick = () => {
      if (state.compactModal.expandedThreadIds.has(th.id)) {
        state.compactModal.expandedThreadIds.delete(th.id);
      } else {
        state.compactModal.expandedThreadIds.add(th.id);
      }
      renderCompactStep1();
    };

    listEl.appendChild(card);
  });

  // Clarifying questions (if 1-2 present)
  const qBlock = $("#compact-questions-block");
  const qList = $("#compact-questions-list");
  const questions = state.compactModal.questions || [];
  if (questions.length > 0) {
    qBlock.classList.remove("hidden");
    qList.innerHTML = "";
    questions.forEach((q) => {
      const row = document.createElement("div");
      row.className = "compact-q-item";
      const inputId = `compact-q-input-${q.id}`;
      row.innerHTML = `
        <label for="${escapeHtml(inputId)}">${escapeHtml(q.question)}</label>
        <input type="text" id="${escapeHtml(inputId)}" class="compact-text-input" placeholder="Optional answer..." />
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
  cm.analyzing = true;
  cm.offlineError = null;
  setCompactModalStep(1);

  $("#compact-offline-notice").classList.add("hidden");
  $("#compact-step1-loading").classList.remove("hidden");
  $("#compact-step1-content").classList.add("hidden");
  $("#btn-compact-reanalyze").disabled = true;
  $("#btn-compact-preview").disabled = true;

  try {
    const res = await fetch(`/api/conversations/${state.activeConvId}/compact/analyze`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        system_prompt: $("#system-prompt-input")?.value ?? "",
        enabled_tools: [...state.enabledTools],
        draft_text: $("#prompt-input")?.value ?? "",
        draft_attachments: state.attachments || [],
        custom_instructions: $("#compact-custom-instructions")?.value ?? cm.customInstructions ?? "",
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const detail = extractErrorDetail(data, `HTTP ${res.status}`);
      if (res.status === 503) {
        cm.offlineError = detail;
        $("#compact-offline-detail").textContent = `${detail} Start llama-server in the sidebar to run semantic thread analysis. You can still inspect the live context breakdown and full conversation above.`;
        $("#compact-offline-notice").classList.remove("hidden");
        return;
      }
      throw new Error(detail);
    }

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
    showToast(`Thread analysis failed: ${err.message}`, "err", 5000);
  } finally {
    cm.analyzing = false;
    $("#compact-step1-loading").classList.add("hidden");
    $("#btn-compact-reanalyze").disabled = false;
    updateCompactTriageSummary();
  }
}

function renderCompactStep2(preview) {
  const statsEl = $("#compact-preview-stats");
  const sectionsEl = $("#compact-preview-sections");
  const discardedEl = $("#compact-preview-discarded");

  const before = Number(preview.tokens_before || 0);
  const after = Number(preview.tokens_after || 0);
  const saved = Number(preview.saved_tokens ?? before - after);
  const savedPct = Number(preview.saved_percent ?? (before > 0 ? Math.round((saved / before) * 100) : 0));

  statsEl.innerHTML = `
    <span class="preview-delta-main mono">${before.toLocaleString()} → ${after.toLocaleString()} tok</span>
    <span class="preview-delta-saved mono">${
      saved >= 0
        ? `Saved ${saved.toLocaleString()} tok (-${Math.round(savedPct)}%)`
        : `Expanded +${Math.abs(saved).toLocaleString()} tok`
    }</span>
  `;

  sectionsEl.innerHTML = "";
  const sections = state.compactModal.editedSections || [];
  if (!sections.length) {
    sectionsEl.innerHTML = `
      <div class="compact-empty-notice">
        <strong>All threads marked Discard (0 tokens).</strong>
        <span>Applying compaction will clear active turns from LLM context while keeping every original message safely in local history (undoable anytime).</span>
      </div>
    `;
  } else {
    sections.forEach((sec, idx) => {
      const lvl = sec.level || "standard";
      const label = COMPACT_LEVEL_LABELS[lvl] || "Standard";
      const card = document.createElement("div");
      card.className = `preview-section-card level-${lvl}`;
      card.innerHTML = `
        <div class="preview-section-head">
          <div class="preview-section-title-row">
            <span class="fidelity-tier-pill level-${escapeHtml(lvl)}">${escapeHtml(label)}</span>
            <span class="preview-section-title">${escapeHtml(sec.title || "Topic")}</span>
          </div>
          <span class="thread-tok-pill">${Number(sec.tokens || 0).toLocaleString()} tok</span>
        </div>
        <textarea class="preview-section-textarea" aria-label="Edit compacted section ${escapeHtml(sec.title || "")}"></textarea>
      `;
      const ta = card.querySelector("textarea");
      ta.value = sec.content || "";
      ta.oninput = (ev) => {
        state.compactModal.editedSections[idx].content = ev.target.value;
      };
      sectionsEl.appendChild(card);
    });
  }

  const discarded = Array.isArray(preview.discarded) ? preview.discarded : [];
  if (discarded.length > 0) {
    const freedTok = discarded.reduce((acc, d) => acc + Number(d.source_tokens || 0), 0);
    discardedEl.classList.remove("hidden");
    discardedEl.innerHTML = `
      <div><strong>Discarded Topics (${discarded.length}) · ${freedTok.toLocaleString()} source tok freed</strong></div>
      <ul class="compact-discarded-list">${discarded
        .map((d) => `<li>${escapeHtml(d.title || "Topic")} (${Number(d.source_tokens || 0).toLocaleString()} tok)</li>`)
        .join("")}</ul>
    `;
  } else {
    discardedEl.classList.add("hidden");
    discardedEl.innerHTML = "";
  }
}

async function runPass2Preview() {
  const cm = state.compactModal;
  if (!state.activeConvId || cm.previewing || !cm.threads.length) return;

  cm.previewing = true;
  cm.customInstructions = $("#compact-custom-instructions")?.value ?? "";
  setCompactModalStep(2);

  $("#compact-step2-loading").classList.remove("hidden");
  $("#compact-step2-content").classList.add("hidden");
  $("#btn-compact-back").disabled = true;
  $("#btn-compact-apply").disabled = true;

  try {
    const res = await fetch(`/api/conversations/${state.activeConvId}/compact/preview`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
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
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(extractErrorDetail(data, `HTTP ${res.status}`));
    }

    cm.preview = data;
    cm.editedSections = (data.sections || []).map((s) => ({ ...s }));
    $("#compact-step2-content").classList.remove("hidden");
    renderCompactStep2(data);
  } catch (err) {
    showToast(`Preview synthesis failed: ${err.message}`, "err", 5500);
    setCompactModalStep(1);
  } finally {
    cm.previewing = false;
    $("#compact-step2-loading").classList.add("hidden");
    $("#btn-compact-back").disabled = false;
    $("#btn-compact-apply").disabled = false;
  }
}

async function applyCompactionFromModal() {
  const cm = state.compactModal;
  if (!state.activeConvId || cm.applying || !cm.preview) return;

  cm.applying = true;
  const applyBtn = $("#btn-compact-apply");
  const backBtn = $("#btn-compact-back");
  applyBtn.disabled = true;
  backBtn.disabled = true;
  applyBtn.textContent = "Applying...";

  try {
    const res = await fetch(`/api/conversations/${state.activeConvId}/compact/apply`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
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
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(extractErrorDetail(data, `HTTP ${res.status}`));
    }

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

    const comp = data.compaction || state.activeCompaction || {};
    const saved = Math.max(0, Number(comp.tokens_before || 0) - Number(comp.tokens_after || 0));
    closeCompactModal();
    showToast(`Compaction applied cleanly (saved ${saved.toLocaleString()} tok).`, "ok", 4500);
  } catch (err) {
    showToast(`Apply compaction failed: ${err.message}`, "err", 5500);
  } finally {
    cm.applying = false;
    applyBtn.disabled = false;
    backBtn.disabled = false;
    applyBtn.textContent = "Apply Compaction";
  }
}

// ---------------------------------------------------------------------------
// Event Wiring
// ---------------------------------------------------------------------------
window.addEventListener("DOMContentLoaded", async () => {
  // Primary View Switcher & Rail Toggles
  $("#nav-chat").onclick = () => setView("chat");
  $("#nav-sandbox").onclick = () => setView("sandbox");
  $("#nav-tm").onclick = () => setView("task-manager");

  initScrollFollow();
  initResponsive();
  syncRanges();
  document.addEventListener("input", (ev) => {
    if (ev.target.matches && ev.target.matches('input[type="range"]')) syncRange(ev.target);
  }, true);
  $("#btn-toggle-sidebar").onclick = toggleSidebar;
  $("#btn-sandbox-sidebar").onclick = toggleSidebar;
  $("#btn-tm-sidebar").onclick = toggleSidebar;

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

  // Conversation Search
  $("#conv-search").oninput = (ev) => {
    state.convSearch = ev.target.value;
    renderConversationList();
  };

  // Right Inspector Tabs
  $("#tab-btn-model").onclick = () => setDrawerTab("model");
  $("#tab-btn-controls").onclick = () => setDrawerTab("controls");
  $("#tab-btn-workbench").onclick = () => setDrawerTab("workbench");
  $("#tab-btn-workspace").onclick = () => setDrawerTab("workspace");
  $("#btn-drawer-manage-whitelist").onclick = () => setView("sandbox");

  // Sandbox View Controls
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

  // Handoff Diff & Merge Modal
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

  // Sidebar Power & Lifecycle Controls
  $("#btn-docker-toggle").onclick = () => {
    if (state.dockerRunning) {
      runDockerAction("/api/docker/stop", "Stopping llama-server");
    } else {
      runDockerAction("/api/docker/start", "Starting llama-server");
    }
  };
  $("#btn-docker-restart").onclick = () => runDockerAction("/api/docker/restart", "Restarting llama-server");
  $("#sidebar-repo-select").onchange = () => {
    const selectedRepo = $("#sidebar-repo-select").value;
    state.sidebarRepoDirty = selectedRepo.toLowerCase() !== String(state.activeRepo || "").toLowerCase();
    state.sidebarQuantDirty = false;
    populateSidebarQuantsForRepo(selectedRepo);
    updateQuantControlsState();
  };
  $("#sidebar-quant-select").onchange = () => {
    state.sidebarQuantDirty = $("#sidebar-quant-select").value !== state.activeQuant;
    updateQuantControlsState();
  };
  $("#btn-quant-switch").onclick = switchModelQuant;
  $("#btn-open-logs").onclick = openLogsModal;
  $("#btn-banner-logs").onclick = openLogsModal;
  $("#btn-open-settings").onclick = openSettingsModal;
  $("#btn-quit-harness").onclick = openQuitModal;

  // Logs Modal
  $("#btn-logs-close").onclick = closeLogsModal;
  $("#btn-logs-clear").onclick = () => ($("#logs-output").textContent = "");
  $("#logs-modal").onclick = (ev) => {
    if (ev.target.id === "logs-modal") closeLogsModal();
  };

  // Settings Modal
  initNumberSteppers();
  $("#btn-settings-close").onclick = closeSettingsModal;
  $("#btn-settings-cancel").onclick = closeSettingsModal;
  $("#settings-modal").onclick = (ev) => {
    if (ev.target.id === "settings-modal") closeSettingsModal();
  };
  $("#set-model-alias").addEventListener("input", () => {
    state.settingsAliasManuallyEdited = true;
  });
  $("#set-cached-repo-select").onchange = (ev) => {
    const repo = ev.target.value;
    if (!repo) return;
    $("#set-model-repo").value = repo;
    const entry = getRepoEntry(repo);
    if (!state.settingsAliasManuallyEdited) {
      $("#set-model-alias").value = (entry && entry.alias) || deriveModelAliasFromRepo(repo);
    }
    const preferredQuant =
      (entry && entry.quants && (entry.quants.find((q) => q.downloaded && q.complete) || entry.quants.find((q) => q.downloaded) || entry.quants[0])?.id) ||
      "";
    syncSettingsQuantOptions(state.modelsCatalog, preferredQuant, repo);
    scheduleMaxContextRefresh(150);
  };
  $("#set-model-repo").addEventListener("input", () => {
    const repo = $("#set-model-repo").value.trim();
    if (!state.settingsAliasManuallyEdited && repo) {
      $("#set-model-alias").value = deriveModelAliasFromRepo(repo);
    }
    syncSettingsQuantOptions(state.modelsCatalog, getSelectedSettingsQuant(), repo);
    scheduleMaxContextRefresh(150);
  });
  $("#set-quant-select").onchange = (ev) => {
    const customInput = $("#set-quant-custom");
    customInput.classList.toggle("hidden", ev.target.value !== "custom");
    if (ev.target.value === "custom") customInput.focus();
    scheduleMaxContextRefresh(150);
  };
  $("#set-quant-custom").addEventListener("input", () => scheduleMaxContextRefresh(150));
  $("#set-quant-custom").addEventListener("change", () => scheduleMaxContextRefresh(150));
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

  // Quit Modal
  $("#btn-quit-cancel").onclick = closeQuitModal;
  $("#quit-modal").onclick = (ev) => {
    if (ev.target.id === "quit-modal") closeQuitModal();
  };
  $("#btn-quit-confirm").onclick = confirmQuitHarness;

  // Escape key closes open modals
  window.addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape") return;
    if (!$("#compact-modal").classList.contains("hidden")) closeCompactModal();
    if (!$("#handoff-modal").classList.contains("hidden")) closeHandoffModal();
    if (!$("#logs-modal").classList.contains("hidden")) closeLogsModal();
    if (!$("#settings-modal").classList.contains("hidden")) closeSettingsModal();
    if (!$("#quit-modal").classList.contains("hidden")) closeQuitModal();
  });

  // Context Meter & Semantic Thread Compactor Modal
  $("#btn-context-meter").onclick = openCompactModal;
  $("#btn-open-compact").onclick = openCompactModal;
  $("#btn-compact-close").onclick = closeCompactModal;
  $("#compact-modal").onclick = (ev) => {
    if (ev.target.id === "compact-modal") closeCompactModal();
  };
  $("#btn-toggle-full-conv").onclick = toggleFullConversationDrawer;
  $("#btn-compact-offline-retry").onclick = runPass1Analyze;
  $("#btn-compact-reanalyze").onclick = runPass1Analyze;
  $("#btn-compact-preview").onclick = runPass2Preview;
  $("#btn-compact-back").onclick = () => setCompactModalStep(1);
  $("#btn-compact-apply").onclick = applyCompactionFromModal;
  $("#compact-custom-instructions").addEventListener("input", (ev) => {
    state.compactModal.customInstructions = ev.target.value;
  });
  $("#btn-bulk-model-picks").onclick = () => {
    (state.compactModal.threads || []).forEach((th) => {
      th.level = th.recommended_level || "standard";
    });
    renderCompactStep1();
  };
  $("#btn-bulk-all-preserve").onclick = () => {
    (state.compactModal.threads || []).forEach((th) => {
      th.level = "preserve_intent";
    });
    renderCompactStep1();
  };
  $("#btn-bulk-all-standard").onclick = () => {
    (state.compactModal.threads || []).forEach((th) => {
      th.level = "standard";
    });
    renderCompactStep1();
  };

  // Task Manager Toolbar & Table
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
        state.tmSortDir = key === "name" || key === "status" ? "asc" : "desc";
      }
      renderProcessTable();
    };
  });
  $("#tm-proc-tbody").onclick = handleProcessActionClick;

  // Chat Controls
  $("#btn-new-chat").onclick = () => startDraftChat();

  $("#btn-toggle-drawer").onclick = () => setDrawerVisible(!state.drawerVisible);

  $("#btn-export").onclick = () => {
    if (state.activeConvId) {
      window.location.href = `/api/conversations/${state.activeConvId}/export`;
    }
  };

  $("#chat-title-input").onchange = async (ev) => {
    if (!state.activeConvId) return;
    await fetch(`/api/conversations/${state.activeConvId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: ev.target.value }),
    });
    loadConversations();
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

  $("#btn-stop").onclick = () => {
    if (state.abortController) state.abortController.abort();
  };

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
  await Promise.all([loadConversations(), loadWorkspaceFiles(), fetchSandboxStatus({ silent: true })]);
  setInterval(fetchStatus, 5000);
});
