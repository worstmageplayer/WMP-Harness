import { state } from "./state.js";
import { $ } from "./dom.js";
import { showToast } from "./toast.js";
import { confirmCutReplies } from "./confirm.js";
import { fetchStatus } from "./status.js";
import { updateModelControls } from "./models.js";

export function updateDockerPowerButtons(docker, llama) {
  const running = Boolean((docker && docker.running) || (llama && llama.state === "ready"));
  state.dockerRunning = running;

  const restartBtn = $("#btn-docker-restart");
  const dockerAvail = docker ? docker.available !== false : true;
  state.dockerAvailable = dockerAvail;

  restartBtn.disabled = state.dockerActionBusy || !dockerAvail || !running;
  updateModelControls();
}

export async function runDockerAction(endpoint, label) {
  if (state.dockerActionBusy) return;
  state.dockerActionBusy = true;
  updateDockerPowerButtons({ running: state.dockerRunning, available: true }, null);
  showToast(`${label}...`, "info", 2500);
  try {
    const res = await fetch(endpoint, { method: "POST" });
    const data = await res.json();
    if (!res.ok || data.ok === false) {
      showToast(`${label} failed: ${data.stderr || data.detail || "unknown error"}`, "err", 6000);
    } else {
      showToast(data.downloading_image ? "Downloading the Docker image first" : `${label} complete.`, "ok", 3500);
    }
  } catch (err) {
    showToast(`${label} error: ${err.message}`, "err", 5000);
  } finally {
    state.dockerActionBusy = false;
    await fetchStatus();
  }
}

async function copyApiKey() {
  try {
    const res = await fetch("/api/docker/api-key");
    const data = await res.json();
    if (!res.ok || !data.api_key) throw new Error("No key is set");
    await navigator.clipboard.writeText(data.api_key);
    showToast("Key copied", "ok", 1500);
  } catch (err) {
    showToast(`Couldn't copy the key: ${err.message}`, "err");
  }
}

export function initServer() {
  $("#btn-copy-api-key").onclick = copyApiKey;
  $("#btn-docker-restart").onclick = async () => {
    if (await confirmCutReplies("Restart the model?", "Restart")) runDockerAction("/api/docker/restart", "Restarting llama-server");
  };
}
