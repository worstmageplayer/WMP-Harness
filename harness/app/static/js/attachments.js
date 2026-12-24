import { state } from "./state.js";
import { $, escapeHtml, iconSvg } from "./dom.js";
import { scheduleContextUsageRefresh } from "./context.js";
import { IMAGE_DATA } from "./messages.js";

export function formatAttachmentMeta(a) {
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

export function renderAttachmentsBar() {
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

export function initAttachments() {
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
  $("#prompt-input").addEventListener("paste", async (ev) => {
    const files = Array.from(ev.clipboardData?.files || []);
    if (!files.length) return;
    ev.preventDefault();
    await attachFiles(files);
  });
}
