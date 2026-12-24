import { state } from "./state.js";
import { $, onModalDismiss } from "./dom.js";
import { stopLogsStream } from "./logs.js";
import { stopTaskManagerPolling } from "./system.js";

function openQuitModal() {
  if (state.shuttingDown) return;
  $("#quit-modal-warn").classList.toggle("hidden", !state.runningChats.size && !state.comparing);
  $("#quit-modal-status").textContent = "";
  $("#btn-quit-cancel").disabled = false;
  $("#btn-quit-confirm").disabled = false;
  $("#quit-modal").classList.remove("hidden");
  $("#btn-quit-cancel").focus();
}

function closeQuitModal() {
  if (state.shuttingDown) return;
  $("#quit-modal").classList.add("hidden");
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
  $("#quit-modal").classList.add("hidden");
  $("#shutdown-overlay").classList.remove("hidden");
}

export function initQuit() {
  $("#btn-quit-harness").onclick = openQuitModal;
  $("#btn-quit-cancel").onclick = closeQuitModal;
  onModalDismiss("#quit-modal", closeQuitModal);
  $("#btn-quit-confirm").onclick = confirmQuitHarness;
}
