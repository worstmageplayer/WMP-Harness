import { getActiveModelLabel } from "./state.js";
import { $, escapeHtml, iconSvg } from "./dom.js";
import { showToast, showUndoToast } from "./toast.js";
import { extractErrorDetail, undoDelete } from "./api.js";
import { formatBytes } from "./format.js";

export async function loadWorkspaceFiles() {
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

export function initFiles() {
  $("#workspace-upload-input").onchange = async (ev) => {
    const file = ev.target.files[0];
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    await fetch("/api/workspace/upload", { method: "POST", body: fd });
    ev.target.value = "";
    loadWorkspaceFiles();
  };
}
