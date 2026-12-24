import { $, escapeHtml } from "./dom.js";

export function showToast(message, kind = "info", durationMs = 4200) {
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

export function showUndoToast(message, undo) {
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
