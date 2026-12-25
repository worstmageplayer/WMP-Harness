import { $, escapeHtml, iconSvg, onModalDismiss } from "./dom.js";
import { showToast } from "./toast.js";
import { extractErrorDetail, extractPayloadObj, postJson } from "./api.js";
import { plural } from "./format.js";
import { setView } from "./layout.js";
import { fetchStatus } from "./status.js";
import { fetchSandboxStatus } from "./sandbox.js";

const merge = {
  repoName: null,
  diffData: null,
  conflictOutput: null,
  busy: false,
  merged: false,
};

export function parseHandoffPayload(ev) {
  if (!ev || ev.name !== "sandbox_handoff" || !ev.result) return null;
  try {
    const parsed = typeof ev.result === "string" ? JSON.parse(ev.result) : ev.result;
    if (parsed && parsed.handoff_card === true) {
      return parsed;
    }
  } catch {}
  return null;
}

function handoffStat(diffStat) {
  const last = String(diffStat || "").trim().split("\n").pop();
  const num = (re) => Number((last.match(re) || [])[1] || 0);
  return { files: num(/(\d+) files? changed/), added: num(/(\d+) insertion/), removed: num(/(\d+) deletion/) };
}

function lineCounts(added, removed) {
  const add = added ? `<span class="mg-add">+${added}</span>` : "";
  const del = removed ? `<span class="mg-del">−${removed}</span>` : "";
  return `<span class="mg-counts">${add}${del}</span>`;
}

export function createHandoffCard(handoff) {
  const card = document.createElement("div");
  card.className = "handoff-card mg-card";
  const repoName = handoff.repo_name || "repository";
  const commits = Array.isArray(handoff.commits) ? handoff.commits.length : 0;
  const stat = handoffStat(handoff.diff_stat);
  const testsRan = handoff.tests_ran === true;
  card.innerHTML = `
    <div class="mg-card-head">
      ${iconSvg("git-merge")}
      <strong>${escapeHtml(repoName)}</strong>
      <span class="mg-branch mono">${escapeHtml(handoff.agent_branch || "wmp/proposal")} → ${escapeHtml(handoff.target_branch || "main")}</span>
    </div>
    ${handoff.summary ? `<p class="mg-summary">${escapeHtml(handoff.summary)}</p>` : ""}
    <div class="mg-claim">
      <span class="mg-claim-label${testsRan ? "" : " warn"}">${iconSvg(testsRan ? "terminal" : "alert-triangle")}<span>Model says ${testsRan ? "tests ran" : "no tests ran"}</span></span>
      ${handoff.test_notes ? `<span class="mg-claim-notes">${escapeHtml(handoff.test_notes)}</span>` : ""}
    </div>
    <div class="mg-card-foot">
      <span class="mg-card-stat">${plural(commits, "commit")} · ${plural(stat.files, "file")}${lineCounts(stat.added, stat.removed)}</span>
      <button type="button" class="btn">Review</button>
    </div>
  `;
  card.querySelector("button").onclick = () => openHandoffModal(repoName);
  return card;
}

function parseDiff(text) {
  const files = [];
  let file = null;
  let inHunk = false;
  let oldNo = 0;
  let newNo = 0;
  const pathOf = (raw) => raw.replace(/\t$/, "").replace(/^"(.*)"$/, "$1").replace(/^[ab]\//, "");
  String(text || "").replace(/\n$/, "").split("\n").forEach((line) => {
    if (line.startsWith("diff --git ")) {
      const same = line.match(/^diff --git "?a\/(.+?)"? "?b\/\1"?$/);
      file = { path: same ? same[1] : line.slice(11), from: "", note: "", added: 0, removed: 0, lines: [] };
      files.push(file);
      inHunk = false;
      return;
    }
    if (!file) return;
    const hunk = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@ ?(.*)$/);
    if (hunk) {
      inHunk = true;
      oldNo = Number(hunk[1]);
      newNo = Number(hunk[2]);
      if (hunk[3] || file.lines.length) file.lines.push({ kind: "hunk", text: hunk[3] });
    } else if (!inHunk) {
      if (line.startsWith("new file")) file.note = "New";
      else if (line.startsWith("deleted file")) file.note = "Deleted";
      else if (line.startsWith("rename from ")) file.from = pathOf(line.slice(12));
      else if (line.startsWith("rename to ")) {
        file.path = pathOf(line.slice(10));
        file.note = "Renamed";
      } else if (line.startsWith("new mode ")) file.note = "Mode changed";
      else if (line.startsWith("Binary files ")) file.lines.push({ kind: "info", text: "Binary file" });
    } else if (line.startsWith("+")) {
      file.added += 1;
      file.lines.push({ kind: "add", now: newNo++, text: line });
    } else if (line.startsWith("-")) {
      file.removed += 1;
      file.lines.push({ kind: "del", old: oldNo++, text: line });
    } else if (line.startsWith("\\")) {
      file.lines.push({ kind: "info", text: line.slice(2) });
    } else if (line.startsWith(" ")) {
      file.lines.push({ kind: "ctx", old: oldNo++, now: newNo++, text: line });
    }
  });
  return files;
}

function renderHandoffDiff(data) {
  const files = parseDiff(data.diff);
  const view = $("#hm-diff-view");
  view.innerHTML = files
    .map((f) => {
      const lines = f.lines
        .map((l) => `<div class="mg-line ${l.kind}"><i>${l.old || ""}</i><i>${l.now || ""}</i><span>${escapeHtml(l.text) || " "}</span></div>`)
        .join("");
      return `<details class="mg-file" open>
        <summary><span class="mg-path">${f.from ? `${escapeHtml(f.from)} → ` : ""}${escapeHtml(f.path)}</span>${f.note ? `<span class="mg-note">${f.note}</span>` : ""}${lineCounts(f.added, f.removed)}</summary>
        <div class="mg-lines"><div>${lines}</div></div>
      </details>`;
    })
    .join("");
  const list = $("#hm-files");
  list.innerHTML = files
    .map((f) => `<li><button type="button"><span class="mg-path"><bdi>${escapeHtml(f.path)}</bdi></span>${lineCounts(f.added, f.removed)}</button></li>`)
    .join("");
  list.querySelectorAll("button").forEach((btn, i) => {
    btn.onclick = () => {
      view.children[i].open = true;
      view.children[i].scrollIntoView({ block: "start" });
    };
  });
  $("#hm-files-count").textContent = String(files.length);
  $("#hm-truncated").classList.toggle("hidden", !data.diff_truncated);
}

function setHandoffStatus(text, kind = "") {
  const el = $("#hm-status");
  el.className = `mg-status ${kind}`;
  el.innerHTML = text ? `${kind ? iconSvg(kind === "ok" ? "check" : "circle-alert") : ""}<span>${escapeHtml(text)}</span>` : "";
}

function updateHandoffMerge() {
  const { diffData: data, busy, merged } = merge;
  const blocked =
    !data ||
    data.branch_matches === false ||
    data.workbench_dirty ||
    !(data.commits || []).length ||
    (data.source_dirty && !$("#chk-hm-allow-dirty").checked);
  $("#btn-hm-apply-merge").disabled = busy || merged || blocked;
  $("#btn-hm-refresh").disabled = busy;
}

export async function openHandoffModal(repoName) {
  merge.repoName = repoName;
  $("#handoff-modal-title").textContent = `Review ${repoName}`;
  $("#btn-hm-apply-merge").textContent = "Merge";
  $("#handoff-modal").classList.remove("hidden");
  await loadHandoffDiff(repoName);
}

async function loadHandoffDiff(repoName) {
  const load = {};
  Object.assign(merge, { load, diffData: null, conflictOutput: null, merged: false });
  ["#hm-error", "#hm-branch-mismatch", "#hm-source-dirty-box", "#hm-workbench-dirty", "#hm-conflict-box", "#hm-content"].forEach((sel) =>
    $(sel).classList.add("hidden")
  );
  $("#chk-hm-allow-dirty").checked = false;
  $("#hm-loading").classList.remove("hidden");
  setHandoffStatus("");
  updateHandoffMerge();

  let data = null;
  let error = "";
  try {
    const res = await fetch(`/api/sandbox/handoff/${encodeURIComponent(repoName)}/diff`);
    data = await res.json().catch(() => null);
    if (!res.ok || !data) error = extractErrorDetail(data, `HTTP ${res.status}`);
  } catch (err) {
    error = err.message;
  }
  if (merge.load !== load) return;
  $("#hm-loading").classList.add("hidden");
  if (error) {
    $("#hm-error-text").textContent = error;
    $("#hm-error").classList.remove("hidden");
    return;
  }

  merge.diffData = data;
  const commits = data.commits || [];
  $("#hm-branch-pill").textContent = data.agent_branch;
  $("#hm-target-branch").textContent = data.target_branch;
  $("#hm-source-repo").textContent = data.source_repo;
  $("#btn-hm-apply-merge").textContent = `Merge into ${data.target_branch}`;
  $("#hm-mismatch-text").textContent = `Your repo is on ${data.current_source_branch}. Switch it to ${data.target_branch} to merge.`;
  $("#hm-branch-mismatch").classList.toggle("hidden", data.branch_matches !== false);
  $("#hm-source-dirty-box").classList.toggle("hidden", !data.source_dirty);
  $("#hm-workbench-dirty").classList.toggle("hidden", !data.workbench_dirty);
  $("#hm-commits-count").textContent = String(commits.length);
  $("#hm-commits").innerHTML = commits.map((c) => `<li><code>${escapeHtml(c.sha)}</code><span>${escapeHtml(c.subject)}</span></li>`).join("");
  $("#hm-commands-block").textContent = data.commands || "";
  renderHandoffDiff(data);
  $("#hm-content").classList.remove("hidden");
  $("#hm-diff-view").scrollTop = 0;
  if (!commits.length) setHandoffStatus("Nothing to merge");
  updateHandoffMerge();
}

function closeHandoffModal() {
  merge.load = null;
  $("#handoff-modal").classList.add("hidden");
}

async function applyHandoffMerge() {
  const { repoName, load, busy, diffData } = merge;
  if (!repoName || busy || !diffData) return;
  const stillOpen = () => merge.load === load;
  const report = (text, kind) => {
    if (stillOpen()) setHandoffStatus(text, kind);
    else showToast(`${repoName}: ${text}`, kind, 6000);
  };
  const allowDirty = $("#chk-hm-allow-dirty").checked;
  merge.busy = true;
  $("#hm-conflict-box").classList.add("hidden");
  setHandoffStatus("Merging…");
  updateHandoffMerge();

  try {
    const res = await postJson(`/api/sandbox/handoff/${encodeURIComponent(repoName)}/merge`, {
      confirm: true,
      allow_dirty: allowDirty,
      commit: diffData.commit,
    });
    const data = await res.json().catch(() => ({}));
    const obj = extractPayloadObj(data);
    if (obj.conflict || obj.output) {
      if (stillOpen()) {
        merge.conflictOutput = obj.conflict_output || obj.output || obj.message || "";
        $("#hm-conflict-output").textContent = merge.conflictOutput;
        $("#hm-conflict-text").textContent = obj.conflict ? "The changes conflict. Your repo is unchanged." : obj.message;
        $("#btn-hm-send-conflict").classList.toggle("hidden", !obj.conflict);
        $("#hm-conflict-box").classList.remove("hidden");
      }
      report("Not merged", "err");
      return;
    }
    if (!res.ok || obj.merged === false) throw new Error(extractErrorDetail(data, `HTTP ${res.status}`));
    if (stillOpen()) merge.merged = true;
    report(`Merged into ${obj.target_branch}${obj.commit ? ` (${obj.commit})` : ""}`, "ok");
    fetchSandboxStatus({ silent: true });
    fetchStatus();
  } catch (err) {
    report(err.message, "err");
  } finally {
    merge.busy = false;
    updateHandoffMerge();
  }
}

function sendConflictToAssistant() {
  const repoName = merge.repoName || "repository";
  const diffData = merge.diffData || {};
  const targetBranch = diffData.target_branch || "main";
  const agentBranch = diffData.agent_branch || "wmp/proposal";
  const conflictOut = merge.conflictOutput || "";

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

export function initMerge() {
  $("#btn-handoff-close").onclick = closeHandoffModal;
  onModalDismiss("#handoff-modal", closeHandoffModal);
  $("#btn-hm-refresh").onclick = () => {
    loadHandoffDiff(merge.repoName);
  };
  $("#btn-hm-copy-commands").onclick = () => {
    const text = $("#hm-commands-block").textContent || "";
    if (!text) return;
    navigator.clipboard.writeText(text);
    const btn = $("#btn-hm-copy-commands");
    btn.textContent = "Copied";
    setTimeout(() => (btn.textContent = "Copy"), 1400);
  };
  $("#chk-hm-allow-dirty").onchange = updateHandoffMerge;
  $("#btn-hm-apply-merge").onclick = applyHandoffMerge;
  $("#btn-hm-send-conflict").onclick = sendConflictToAssistant;
}
