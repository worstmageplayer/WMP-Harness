import { state } from "./state.js";
import { $, escapeHtml, iconSvg } from "./dom.js";
import { showToast } from "./toast.js";
import { addToPrompt } from "./composer.js";
import { confirmFirst } from "./confirm.js";
import { extractErrorDetail, extractPayloadObj, postJson } from "./api.js";
import { barSeverityClass } from "./format.js";
import { updateSecurityIndicators } from "./security.js";
import { fetchStatus } from "./status.js";
import { openHandoffModal } from "./merge.js";
import { createNewConversation } from "./chats.js";

let pendingRisk = null;
const shownRows = new Map();

export async function fetchSandboxStatus({ silent = false } = {}) {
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

function renderBwrap(bwrap) {
  const ok = Boolean(bwrap.available) && bwrap.userns_ok !== false;
  const badge = $("#sb-bwrap-badge");
  badge.className = ok ? "kernel-badge safe" : "kernel-badge danger";
  badge.innerHTML = ok
    ? `${iconSvg("shield-check")}<span>${escapeHtml(formatBwrapLabel(bwrap))}</span>`
    : `${iconSvg("shield-alert")}<span>Unavailable · Fail-Closed</span>`;
  const okDetail = bwrap.path ? `Binary: ${bwrap.path}` : "User namespaces verified";
  $("#sb-bwrap-detail").textContent = ok ? okDetail : bwrap.error || "bubblewrap unavailable; sandboxed execution blocked.";
}

function renderSecretPatterns(patterns) {
  $("#sb-secret-patterns").innerHTML = patterns.length
    ? patterns.map((p) => `<span class="pattern-pill">${escapeHtml(p)}</span>`).join("")
    : `<span class="empty-muted">Default secret patterns active</span>`;
}

function renderRows(sel, items, emptyText, buildRow) {
  const shown = JSON.stringify([items, emptyText]);
  if (shownRows.get(sel) === shown) return;
  shownRows.set(sel, shown);
  const list = $(sel);
  if (items.length) list.replaceChildren(...items.map(buildRow));
  else list.innerHTML = `<div class="empty-muted">${emptyText}</div>`;
}

function buildAllowedDir(d) {
  const row = document.createElement("div");
  row.className = "sb-dir-item";
  const isWarn = d.risk === "warn";
  const reasons = d.reasons.length ? d.reasons.join(" · ") : "Safe project directory";
  row.innerHTML = `
    <div class="sb-dir-info">
      <code class="sb-dir-path mono" title="${escapeHtml(d.path)}">${escapeHtml(d.path)}</code>
      <div class="sb-repo-top">
        <span class="${isWarn ? "risk-badge warn" : "risk-badge safe"}" title="${escapeHtml(reasons)}">${isWarn ? "High-Risk" : "Safe"}</span>
        ${d.exists ? "" : `<span class="risk-badge warn">Missing on disk</span>`}
      </div>
    </div>
    <button type="button" class="btn-danger-ghost btn-sm" title="Remove directory from whitelist">Remove</button>
  `;
  row.querySelector("button").onclick = () => removeWhitelistDir(d.path);
  return row;
}

function problemBadge({ problem }) {
  return problem ? `<span class="risk-badge warn" title="${escapeHtml(problem)}">Git failed</span>` : "";
}

function buildRepo(repo) {
  const card = document.createElement("div");
  card.className = "sb-repo-card";
  card.innerHTML = `
    <div class="sb-repo-info">
      <div class="sb-repo-top">
        <span class="sb-repo-name">${escapeHtml(repo.name || "Repository")}</span>
        <span class="risk-badge branch mono">${iconSvg("git-branch")}<span>${escapeHtml(repo.branch || "Unknown")}</span></span>
        ${problemBadge(repo)}
        ${repo.dirty ? `<span class="risk-badge dirty">Dirty</span>` : ""}
        ${repo.has_commits === false ? `<span class="risk-badge warn">No Commits</span>` : ""}
        ${repo.committed_secrets?.length ? `<span class="risk-badge warn" title="${escapeHtml(repo.committed_secrets.join("\n"))}">Secrets in git</span>` : ""}
      </div>
      <code class="sb-repo-path mono" title="${escapeHtml(repo.path || "")}">${escapeHtml(repo.path || "")}</code>
    </div>
    <button type="button" class="btn">Start chat</button>
  `;
  card.querySelector("button").onclick = () => startSandboxChat(repo);
  return card;
}

function renderWorkbenchUsage(st) {
  const usedMb = Number(st.workbench_size_mb || 0);
  const maxMb = Math.max(1, Number(st.max_workbench_mb || 2048));
  const pct = Math.min(100, Math.max(0, (usedMb / maxMb) * 100));
  $("#sb-wb-usage").textContent = `${usedMb.toFixed(1)} / ${maxMb} MB`;
  const bar = $("#sb-wb-bar");
  bar.style.width = `${pct}%`;
  bar.className = `bar-fill bar-ram ${barSeverityClass(pct)}`;
  $("#sb-wb-prune-policy").textContent = `Prune > ${st.prune_days ?? 3} days`;
  $("#btn-sb-clear-all").textContent = "Clear All";
}

function workbenchLabels(wb) {
  return {
    name: wb.name || wb.repo_name || "workbench",
    branches: `${escapeHtml(wb.agent_branch || wb.branch || "wmp/task")} -&gt; ${escapeHtml(wb.target_branch || "main")}`,
    size: wb.size_mb != null ? `${Number(wb.size_mb).toFixed(1)} MB` : "—",
    dirty: problemBadge(wb) || (wb.dirty ? `<span class="risk-badge dirty">Dirty</span>` : ""),
  };
}

function bindWorkbenchActions(el, name) {
  el.querySelector('[data-act="diff"]').onclick = () => openHandoffModal(name);
  el.querySelector('[data-act="delete"]').onclick = () => deleteWorkbench(name);
}

function buildWorkbench(wb) {
  const { name, branches, size, dirty } = workbenchLabels(wb);
  const ahead = Number(wb.commits_ahead || 0);
  const card = document.createElement("div");
  card.className = "sb-wb-card";
  card.innerHTML = `
    <div class="sb-wb-card-top">
      <span class="sb-wb-name">${escapeHtml(name)}</span>
      <span class="mono ws-size">${escapeHtml(size)}</span>
    </div>
    <code class="sb-repo-path mono" title="${escapeHtml(wb.source_repo || "")}">${escapeHtml(wb.source_repo || "")}</code>
    <div class="sb-wb-meta">
      <span class="risk-badge branch mono">${branches}</span>
      <span class="pattern-pill">${ahead} commit${ahead === 1 ? "" : "s"} ahead</span>
      ${dirty}
    </div>
    <div class="sb-wb-actions">
      <button type="button" class="btn-ghost btn-sm" data-act="diff">Review</button>
      <button type="button" class="btn-danger-ghost btn-sm" data-act="delete">Delete Clone</button>
    </div>
  `;
  bindWorkbenchActions(card, name);
  return card;
}

function buildDrawerWorkbench(wb) {
  const { name, branches, size, dirty } = workbenchLabels(wb);
  const item = document.createElement("div");
  item.className = "wb-mini-card";
  item.innerHTML = `
    <div class="wb-mini-top">
      <span class="wb-mini-name">${escapeHtml(name)}</span>
      <span class="ws-size">${escapeHtml(size)}</span>
    </div>
    <div class="wb-mini-meta">
      <span class="mono">${branches}</span>
      ${dirty}
    </div>
    <div class="wb-mini-actions">
      <button type="button" class="btn-tiny" data-act="diff">Review</button>
      <button type="button" class="btn-tiny" data-act="delete">Remove</button>
    </div>
  `;
  bindWorkbenchActions(item, name);
  return item;
}

function renderSandboxOffline() {
  renderBwrap({ error: "Sandbox backend endpoints (/api/sandbox/*) are offline or not mounted." });
  renderSecretPatterns([".env", "*.pem", "*.key", "id_rsa*"]);
  for (const sel of ["#sb-whitelist-list", "#sb-repos-list", "#sb-workbenches-list"]) {
    renderRows(sel, [], "Sandbox backend offline.");
  }
}

function renderSandboxView() {
  const online = Boolean(state.sandboxAvailable && state.sandboxStatus);
  $("#sandbox-unavailable-banner").classList.toggle("hidden", online);
  if (!online) {
    renderSandboxOffline();
    return;
  }
  const st = state.sandboxStatus;
  const listOf = (key) => (Array.isArray(st[key]) ? st[key] : []);
  renderBwrap(st.bwrap || {});
  renderSecretPatterns(listOf("secret_mask_patterns"));
  renderRows(
    "#sb-whitelist-list",
    listOf("allowed_dirs").map(normalizeAllowedDir),
    "No directories whitelisted yet. Add a project folder above to grant read-only access.",
    buildAllowedDir,
  );
  renderRows("#sb-repos-list", listOf("repos"), "No Git repositories discovered inside whitelisted folders yet.", buildRepo);
  renderWorkbenchUsage(st);

  const workbenches = listOf("workbenches");
  const badge = $("#drawer-workbench-badge");
  badge.textContent = String(workbenches.length);
  badge.classList.toggle("hidden", workbenches.length === 0);
  renderRows("#sb-workbenches-list", workbenches, "No active workbench clones in ./data/workbench/.", buildWorkbench);
}

function renderDrawerWorkbench() {
  const workbenches = state.sandboxAvailable && state.sandboxStatus ? state.sandboxStatus.workbenches || [] : [];
  const emptyText = state.sandboxAvailable
    ? "No active workbench clones. Start a Repo chat to isolate edits here."
    : "Sandbox API offline. Open Sandbox view once backend is running.";
  renderRows("#drawer-workbench-list", workbenches, emptyText, buildDrawerWorkbench);
}

function hideWhitelistAlerts() {
  $("#sb-whitelist-error").classList.add("hidden");
  $("#sb-whitelist-error").innerHTML = "";
  $("#sb-risk-confirm-box").classList.add("hidden");
  pendingRisk = null;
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
  pendingRisk = { path, reasons };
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
  if (!pendingRisk || !$("#chk-sb-confirm-risky").checked) return;
  const { path } = pendingRisk;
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

function unsavedWork(wb) {
  const parts = [];
  if (wb.problem) parts.push("changes that couldn't be checked");
  if (wb.dirty) parts.push("uncommitted changes");
  if (wb.unmerged) parts.push(`${wb.commits_ahead} unmerged commit${wb.commits_ahead === 1 ? "" : "s"}`);
  return parts.join(" and ");
}

function agreedToDelete(workbenches, title) {
  const losses = workbenches.filter(unsavedWork).map((wb) => `${wb.name} has ${unsavedWork(wb)}.`);
  return !losses.length || confirmFirst({ title, text: losses.join(" "), action: "Delete" });
}

async function deleteWorkbench(name) {
  const status = await fetchSandboxStatus({ silent: true });
  const wanted = (status?.workbenches || []).filter((wb) => wb.name === name);
  if (await agreedToDelete(wanted, `Delete ${name}?`)) await pruneWorkbenches({ all: false, repoName: name });
}

async function deleteStaleWorkbenches() {
  const status = await fetchSandboxStatus({ silent: true });
  const stale = (status?.workbenches || []).filter((wb) => wb.stale);
  if (await agreedToDelete(stale, "Delete old clones?")) await pruneWorkbenches({ all: false, repoName: null });
}

async function deleteAllWorkbenches() {
  const count = state.sandboxStatus?.workbenches?.length || 0;
  const text = `${count} clone${count === 1 ? "" : "s"} and any unmerged work will be deleted.`;
  if (!count || (await confirmFirst({ title: "Delete all clones?", text, action: "Delete all" }))) await pruneWorkbenches({ all: true, repoName: null });
}

async function pruneWorkbenches({ all = false, repoName = null }) {
  try {
    const res = await postJson("/api/sandbox/workbench/prune", { all, repo_name: repoName });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      showToast(`Prune failed: ${extractErrorDetail(data, `HTTP ${res.status}`)}`, "err");
      return;
    }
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
  try {
    await createNewConversation(presetId);
  } catch (err) {
    showToast(`Could not start the chat: ${err.message}`, "err", 6000);
    return;
  }
  const repoPath = repo.path || repo.name || "";
  addToPrompt(`Work on the Git repository at ${repoPath} inside a sandbox workbench. First inspect its status and structure before proposing changes.\n\nTask: `);
  showToast(`Started Repo chat for ${repo.name || repoPath}`, "ok", 3000);
}

export function initSandbox() {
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
  $("#btn-sb-prune-stale").onclick = deleteStaleWorkbenches;
  $("#btn-sb-clear-all").onclick = deleteAllWorkbenches;
}
