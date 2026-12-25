import { state } from "./state.js";
import { $, closeModal, onModalDismiss, openModal } from "./dom.js";

let settle = null;

function answer(agreed) {
  if (!settle) return;
  const done = settle;
  settle = null;
  closeModal("#confirm-modal");
  done(agreed);
}

export function confirmFirst({ title, text, action }) {
  answer(false);
  $("#confirm-modal-title").textContent = title;
  $("#confirm-modal-text").textContent = text;
  $("#btn-confirm-ok").textContent = action;
  openModal("#confirm-modal", "#btn-confirm-cancel");
  return new Promise((resolve) => {
    settle = resolve;
  });
}

export async function confirmCutReplies(title, action) {
  const running = state.runningChats.size;
  if (!running) return true;
  const text = running === 1 ? "A reply is still generating and will be cut off." : `${running} replies are still generating and will be cut off.`;
  return confirmFirst({ title, text, action });
}

export function initConfirm() {
  $("#btn-confirm-cancel").onclick = () => answer(false);
  $("#btn-confirm-ok").onclick = () => answer(true);
  onModalDismiss("#confirm-modal", () => answer(false));
}
