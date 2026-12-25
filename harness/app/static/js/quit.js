import { state } from "./state.js";
import { $, closeModal, onModalDismiss, openModal } from "./dom.js";
import { stopLogsStream } from "./logs.js";
import { stopTaskManagerPolling } from "./system.js";

function openQuitModal() {
  if (state.shuttingDown) return;
  const warning = state.runningChats.size ? "A reply is still running and will be cut off." : state.comparing ? "Compare is still running and will stop." : "";
  $("#quit-modal-warn").classList.toggle("hidden", !warning);
  $("#quit-modal-warn-text").textContent = warning;
  $("#quit-modal-status").textContent = "";
  $("#btn-quit-cancel").disabled = false;
  $("#btn-quit-confirm").disabled = false;
  openModal("#quit-modal", "#btn-quit-cancel");
}

function closeQuitModal() {
  if (state.shuttingDown) return;
  closeModal("#quit-modal");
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
  closeModal("#quit-modal");
  $("#shutdown-overlay").classList.remove("hidden");
}

export function initQuit() {
  $("#btn-quit-harness").onclick = openQuitModal;
  $("#btn-quit-cancel").onclick = closeQuitModal;
  onModalDismiss("#quit-modal", closeQuitModal);
  $("#btn-quit-confirm").onclick = confirmQuitHarness;
}
