import { getActiveModelLabel, state } from "./state.js";
import { $ } from "./dom.js";
import { barSeverityClass } from "./format.js";
import { updateSecurityIndicators } from "./security.js";
import { updateDockerPowerButtons } from "./server.js";
import { renderModelLibrary } from "./models.js";
import { fetchSandboxStatus } from "./sandbox.js";
import { refreshConversationList, renderConversationList, requestAutoTitle, retryWaitingTitles, selectConversation } from "./chats.js";
import { applyPreset, renderThinkingLevels, renderToolToggles, setPresets, updatePresetState } from "./params.js";
import { refreshContextUsage } from "./context.js";

let presetsSig = "";

async function syncRunningChats(ids, askedAt) {
  const before = state.runningChats;
  state.runningChats = new Set(ids || []);
  const ended = [...before].filter((id) => !state.runningChats.has(id));
  if (ended.length) {
    await refreshConversationList();
    retryWaitingTitles();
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

function applyPresets(data) {
  if (!data.presets) return;
  const firstLoad = Object.keys(state.presets).length === 0;
  const sig = JSON.stringify(data.presets);
  if (firstLoad || sig !== presetsSig) {
    presetsSig = sig;
    setPresets(data.presets);
    if (!firstLoad) updatePresetState();
  }
  if (data.harness_settings) state.harnessSettings = data.harness_settings;
  if (!firstLoad) return;
  state.toolGroups = data.tool_groups || [];
  if (!state.activeConvId && state.presets[state.harnessSettings.default_preset]) {
    state.activePreset = state.harnessSettings.default_preset;
  }
  renderToolToggles();
  applyPreset(state.activePreset, false, !$("#system-prompt-input").value.trim());
}

function applySandboxSummary(summary) {
  if (summary === undefined) return;
  const before = state.sandboxSummary;
  state.sandboxSummary = summary;
  state.sandboxAvailable = true;
  const watched = ["allowed_dir_count", "workbench_count", "bwrap_available"];
  if (before && watched.some((key) => before[key] !== summary[key])) fetchSandboxStatus({ silent: true });
}

function renderServerStatus(llama, docker, cfg) {
  const labels = { ready: "Ready", loading: "Loading", offline: "Stopped" };
  $("#status-model").textContent = llama.model || cfg.model_alias || "Model";
  $("#status-label").textContent = labels[llama.state] || "Unknown";
  $("#status-detail").textContent = llama.detail || docker.status_text || "";
  $("#prompt-input").placeholder = `Message ${getActiveModelLabel()}`;
  const emptyName = $(".empty-state p");
  if (emptyName) emptyName.textContent = getActiveModelLabel();

  const ctx = Number(llama.n_ctx || cfg.ctx_size || 0);
  $("#status-ctx").textContent = ctx ? `${ctx.toLocaleString()} tokens` : "CTX: —";
  if (cfg.llama_port) $("#openai-api-hint").textContent = `127.0.0.1:${cfg.llama_port}/v1`;
}

function refreshContextIfResized(llama, cfg) {
  const liveCtx = llama.state === "ready" && llama.n_ctx ? Number(llama.n_ctx) : Number(cfg.ctx_size || 0);
  if (state.activeConvId && liveCtx > 0 && state.contextUsage && Number(state.contextUsage.n_ctx) !== liveCtx) {
    refreshContextUsage();
  }
}

function renderMemory(sys, gpu) {
  const ramPct = Number(sys.ram_percent || 0);
  $("#status-ram-text").textContent = `${sys.ram_used_gb}/${sys.ram_total_gb}G (${Math.round(ramPct)}%)`;
  const ramBar = $("#status-ram-bar");
  ramBar.style.width = `${Math.min(100, Math.max(0, ramPct))}%`;
  ramBar.className = `bar-fill bar-ram ${barSeverityClass(ramPct)}`;

  const vramBar = $("#status-vram-bar");
  if (!gpu.available || !gpu.vram_total_mib) {
    $("#status-vram-text").textContent = "GPU N/A";
    vramBar.style.width = "0%";
    return;
  }
  const used = (gpu.vram_used_mib / 1024).toFixed(1);
  const total = (gpu.vram_total_mib / 1024).toFixed(1);
  const temp = gpu.temp_c != null ? ` · ${Math.round(gpu.temp_c)}°C` : "";
  $("#status-vram-text").textContent = `${used}/${total}G${temp}`;
  vramBar.style.width = `${Math.min(100, Math.max(0, Number(gpu.vram_pct || 0)))}%`;
}

function renderWorkbenchCount() {
  if (!state.sandboxSummary) return;
  const count = Number(state.sandboxSummary.workbench_count || 0);
  const badge = $("#drawer-workbench-badge");
  badge.textContent = String(count);
  badge.classList.toggle("hidden", count === 0);
}

function bannerText(llama, download) {
  if (download) return download.summary || "Downloading model weights...";
  if (state.comparing) return "Compare is running";
  if (state.switchingModel) return `Loading ${state.switchingModel}`;
  if (llama.state === "ready") return "";
  if (llama.state !== "offline") return `${llama.detail} Click View Logs to watch download & GPU offload progress.`;
  if (String(llama.detail || "").startsWith("llama-server failed")) return llama.detail;
  return `${llama.detail} Start it from the Model panel.`;
}

function renderBanner(llama, download) {
  const text = bannerText(llama, download);
  $("#server-banner").classList.toggle("hidden", !text);
  if (text) $("#server-banner-text").textContent = text;
  $("#banner-download-meter").classList.toggle("hidden", !download);
  if (download) $("#banner-download-bar").style.width = `${Math.min(100, Math.max(0, Number(download.percent || 0)))}%`;
}

function applyStatus(data, askedAt) {
  const llama = data.llama || {};
  const docker = data.docker || {};
  const cfg = data.config || {};
  const download = data.download && data.download.active ? data.download : null;
  applyPresets(data);
  state.downloadProgress = download;
  applySandboxSummary(data.sandbox);

  $("#status-dot").className = `status-dot ${llama.state || "offline"}`;
  state.activeAlias = llama.model || cfg.model_alias || state.activeAlias;
  state.llamaState = llama.state || "offline";
  state.comparing = Boolean(data.comparing);
  if (llama.state === "ready") {
    state.vision = Boolean(llama.vision);
    state.thinkingLevels = llama.thinking_levels || [];
    renderThinkingLevels();
  }
  syncRunningChats(data.running_chats, askedAt).catch(() => {});
  renderServerStatus(llama, docker, cfg);
  refreshContextIfResized(llama, cfg);
  const idleMinutes = Number(data.idle_stop_minutes || 0);
  $("#status-idle").textContent = idleMinutes > 0 ? `After ${idleMinutes} min` : "Off";
  renderMemory(data.system || {}, data.gpu || {});

  updateDockerPowerButtons(docker, llama);
  if (data.models) renderModelLibrary({ ...data.models, library: data.library });
  renderWorkbenchCount();
  updateSecurityIndicators();
  renderDownloadProgress(download);
  renderBanner(llama, download);
}

export async function fetchStatus() {
  if (state.shuttingDown) return;
  const askedAt = Date.now();
  try {
    const res = await fetch("/api/status");
    applyStatus(await res.json(), askedAt);
  } catch {
    if (state.shuttingDown) return;
    $("#status-dot").className = "status-dot offline";
    $("#status-model").textContent = "";
    $("#status-label").textContent = "Harness unreachable";
  }
}

export function renderDownloadProgress(download) {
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
