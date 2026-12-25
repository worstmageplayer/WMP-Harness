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
    const total = data.total ?? files.length;

    const badge = $("#drawer-workspace-badge");
    if (badge) {
      badge.textContent = String(total);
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
    if (total > files.length) {
      list.insertAdjacentHTML("beforeend", `<div class="empty-muted">Newest ${files.length} of ${total.toLocaleString()} files</div>`);
    }
  } catch {}
}

async function uploadFile(file) {
  const fd = new FormData();
  fd.append("file", file);
  try {
    const res = await fetch("/api/workspace/upload", { method: "POST", body: fd });
    const data = await res.json().catch(() => null);
    if (!res.ok) throw new Error(extractErrorDetail(data, `HTTP ${res.status}`));
    if (data.path !== file.name) showToast(`Saved as ${data.path}`, "ok");
  } catch (err) {
    showToast(`Could not upload ${file.name}: ${err.message}`, "err", 6000);
  }
}

export function initFiles() {
  $("#workspace-upload-input").onchange = async (ev) => {
    const files = [...ev.target.files];
    ev.target.value = "";
    for (const file of files) await uploadFile(file);
    loadWorkspaceFiles();
  };
}
