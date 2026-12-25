import { state } from "./state.js";
import { $, CONFIRM_MS, escapeHtml, iconSvg, onEscape } from "./dom.js";
import { showToast } from "./toast.js";
import { extractErrorDetail, postJson } from "./api.js";
import { formatMib, formatRamMib, gbText } from "./format.js";
import { fetchStatus } from "./status.js";

const tm = {
  grouped: true,
  includeSystem: false,
  autoRefresh: true,
  timer: null,
  search: "",
  sortKey: "ram_mib",
  sortDir: "desc",
  processes: [],
  confirm: null,
  confirmTimer: null,
};

export function startTaskManagerPolling() {
  stopTaskManagerPolling();
  if (!tm.autoRefresh || state.view !== "task-manager") return;
  tm.timer = setInterval(() => {
    if (state.view === "task-manager" && tm.autoRefresh && !state.shuttingDown) {
      refreshTaskManager();
    }
  }, 2000);
}

export function stopTaskManagerPolling() {
  if (tm.timer) {
    clearInterval(tm.timer);
    tm.timer = null;
  }
}

export async function refreshTaskManager() {
  if (state.shuttingDown) return;
  try {
    const [telRes, procRes] = await Promise.all([
      fetch("/api/system/telemetry"),
      fetch(`/api/system/processes?grouped=${tm.grouped}&include_system=${tm.includeSystem}`),
    ]);
    if (telRes.ok) {
      renderTelemetryCards(await telRes.json());
    }
    if (procRes.ok) {
      const pData = await procRes.json();
      tm.processes = pData.processes || [];
      renderProcessTable();
    }
    const failed = [telRes, procRes].find((res) => !res.ok);
    if (failed) throw new Error(`HTTP ${failed.status}`);
    const now = new Date();
    $("#tm-updated-label").textContent = `Updated ${now.toLocaleTimeString()}`;
  } catch (err) {
    $("#tm-updated-label").textContent = `Could not refresh: ${err.message}`;
  }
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
  const q = tm.search.trim().toLowerCase();
  let list = tm.processes;
  if (q) {
    list = list.filter((p) => {
      const name = String(p.name || "").toLowerCase();
      const cmd = String(p.command || "").toLowerCase();
      const pids = (p.pids || [p.pid]).join(" ");
      return name.includes(q) || cmd.includes(q) || pids.includes(q);
    });
  }

  const key = tm.sortKey;
  const dir = tm.sortDir === "asc" ? 1 : -1;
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
    const isActive = k === tm.sortKey;
    th.classList.toggle("active-sort", isActive);
    if (isActive) th.setAttribute("aria-sort", tm.sortDir === "asc" ? "ascending" : "descending");
    else th.removeAttribute("aria-sort");
    const ind = th.querySelector(".sort-ind");
    if (ind) {
      ind.textContent = isActive ? (tm.sortDir === "asc" ? "▲" : "▼") : "";
    }
  });
}

function renderProcessTable() {
  const tbody = $("#tm-proc-tbody");
  const items = getSortedFilteredProcesses();
  const unitLabel = tm.grouped ? "apps" : "processes";
  $("#tm-proc-count").textContent = `${items.length} ${unitLabel}`;
  updateSortIndicators();

  if (!items.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="tm-empty">Nothing matches.</td></tr>`;
    return;
  }

  if (tm.confirm && Date.now() > tm.confirm.expiresAt) {
    tm.confirm = null;
  }
  const keepFocus = tbody.contains(document.activeElement);

  const frag = document.createDocumentFragment();
  items.forEach((proc) => {
    const tr = document.createElement("tr");
    if (proc.protected) tr.className = "row-protected";

    const count = proc.pid_count || 1;
    const subline = tm.grouped
      ? proc.model_mib > 0 ? proc.command || "" : `${count} ${count === 1 ? "process" : "processes"}`
      : `PID ${proc.pid} · ${proc.command || ""}`;
    const modelLine = proc.model_mib > 0 ? `<span class="proc-model">+ ${gbText(proc.model_mib / 1024)} model</span>` : "";

    let actionsHtml = "";
    if (proc.protected || !proc.is_own_user) {
      const badgeIcon = proc.is_own_user ? iconSvg("shield-check") : iconSvg("lock");
      const badgeLabel = proc.is_own_user ? "Protected" : "Read-only";
      actionsHtml = `<span class="shield-badge" title="${escapeHtml(proc.protected_reason || "Protected process")}">${badgeIcon}<span>${badgeLabel}</span></span>`;
    } else {
      const confirming = tm.confirm && tm.confirm.id === proc.id;
      const id = escapeHtml(proc.id);
      const hidden = confirming ? ' tabindex="-1" aria-hidden="true"' : "";
      let confirmHtml = "";
      if (confirming) {
        const label = tm.confirm.force ? "Confirm kill" : "Confirm end";
        const elapsed = Math.max(0, Date.now() - (tm.confirm.expiresAt - CONFIRM_MS));
        confirmHtml = `<button type="button" class="btn-confirm" data-motion="countdown" data-action="confirm" data-id="${id}" style="--countdown-ms:${CONFIRM_MS}ms;--countdown-elapsed:-${elapsed}ms"><span>${label}</span></button>`;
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
  clearTimeout(tm.confirmTimer);
  tm.confirmTimer = null;
  if (!tm.confirm) return;
  tm.confirm = null;
  renderProcessTable();
}

async function handleProcessActionClick(ev) {
  const btn = ev.target.closest("button[data-action]");
  if (!btn) return;
  const action = btn.dataset.action;
  const rowId = btn.dataset.id;

  if (action === "end" || action === "kill") {
    clearTimeout(tm.confirmTimer);
    tm.confirm = {
      id: rowId,
      force: action === "kill",
      expiresAt: Date.now() + CONFIRM_MS,
    };
    tm.confirmTimer = setTimeout(cancelTmConfirm, CONFIRM_MS);
    btn.focus({ preventScroll: true });
    renderProcessTable();
    return;
  }

  if (action === "confirm" && tm.confirm && tm.confirm.id === rowId) {
    const force = tm.confirm.force;
    const proc = tm.processes.find((p) => p.id === rowId);
    clearTimeout(tm.confirmTimer);
    tm.confirmTimer = null;
    tm.confirm = null;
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

export function initSystem() {
  $("#btn-tm-refresh").onclick = refreshTaskManager;
  $("#btn-tm-autorefresh").onclick = () => {
    tm.autoRefresh = !tm.autoRefresh;
    const btn = $("#btn-tm-autorefresh");
    btn.classList.toggle("active", tm.autoRefresh);
    btn.setAttribute("aria-pressed", String(tm.autoRefresh));
    btn.textContent = tm.autoRefresh ? "Auto-refresh on" : "Auto-refresh off";
    if (tm.autoRefresh) {
      refreshTaskManager();
      startTaskManagerPolling();
    } else {
      stopTaskManagerPolling();
    }
  };
  $("#btn-tm-grouped").onclick = () => {
    if (tm.grouped) return;
    tm.grouped = true;
    tm.confirm = null;
    $("#btn-tm-grouped").classList.add("active");
    $("#btn-tm-allpids").classList.remove("active");
    refreshTaskManager();
  };
  $("#btn-tm-allpids").onclick = () => {
    if (!tm.grouped) return;
    tm.grouped = false;
    tm.confirm = null;
    $("#btn-tm-allpids").classList.add("active");
    $("#btn-tm-grouped").classList.remove("active");
    refreshTaskManager();
  };
  $("#chk-tm-system").onchange = (ev) => {
    tm.includeSystem = Boolean(ev.target.checked);
    tm.confirm = null;
    refreshTaskManager();
  };
  $("#tm-search").oninput = (ev) => {
    tm.search = ev.target.value;
    renderProcessTable();
  };
  document.querySelectorAll(".tm-table th.sortable").forEach((th) => {
    th.onclick = () => {
      const key = th.dataset.sort;
      if (tm.sortKey === key) {
        tm.sortDir = tm.sortDir === "desc" ? "asc" : "desc";
      } else {
        tm.sortKey = key;
        tm.sortDir = key === "name" ? "asc" : "desc";
      }
      renderProcessTable();
    };
  });
  $("#tm-proc-tbody").onclick = handleProcessActionClick;
  onEscape(cancelTmConfirm);
  document.addEventListener("click", (ev) => {
    if (!ev.target.closest(".action-group")) cancelTmConfirm();
  });
}
