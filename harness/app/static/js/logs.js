import { state } from "./state.js";
import { $, onModalDismiss } from "./dom.js";
import { stripAnsi } from "./format.js";
import { renderDownloadProgress } from "./status.js";

let logsSource = null;

function openLogsModal() {
  const modal = $("#logs-modal");
  modal.classList.remove("hidden");
  renderDownloadProgress(state.downloadProgress || null);
  startLogsStream();
}

function closeLogsModal() {
  stopLogsStream();
  $("#logs-modal").classList.add("hidden");
}

export function stopLogsStream() {
  if (logsSource) {
    logsSource.close();
    logsSource = null;
  }
  const pill = $("#logs-stream-status");
  if (pill) {
    pill.textContent = "Disconnected";
    pill.classList.remove("connected");
  }
}

function startLogsStream() {
  stopLogsStream();
  const out = $("#logs-output");
  const pill = $("#logs-stream-status");
  out.textContent = "Connecting to llama-server log stream...\n";
  pill.textContent = "Connecting...";

  const es = new EventSource("/api/docker/logs?tail=250");
  logsSource = es;

  let firstChunk = true;
  es.addEventListener("open", () => {
    pill.textContent = "Live";
    pill.classList.add("connected");
  });

  es.addEventListener("log", (ev) => {
    try {
      const data = JSON.parse(ev.data);
      if (firstChunk) {
        out.textContent = "";
        firstChunk = false;
      }
      out.textContent += `${stripAnsi(data.line || "")}\n`;
      if (out.textContent.length > 220000) {
        out.textContent = out.textContent.slice(-180000);
      }
      if ($("#chk-logs-autoscroll").checked) {
        out.scrollTop = out.scrollHeight;
      }
    } catch {}
  });

  es.addEventListener("done", () => {
    pill.textContent = "Ended";
    pill.classList.remove("connected");
    es.close();
    logsSource = null;
  });

  es.onerror = () => {
    if (logsSource) {
      pill.textContent = "Closed";
      pill.classList.remove("connected");
      es.close();
      logsSource = null;
    }
  };
}

export function initLogs() {
  $("#btn-open-logs").onclick = openLogsModal;
  $("#btn-banner-logs").onclick = openLogsModal;
  $("#btn-logs-close").onclick = closeLogsModal;
  $("#btn-logs-clear").onclick = () => ($("#logs-output").textContent = "");
  onModalDismiss("#logs-modal", closeLogsModal);
}
