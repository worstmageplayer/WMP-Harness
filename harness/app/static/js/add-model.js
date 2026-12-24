import { $, escapeHtml, onModalDismiss } from "./dom.js";
import { extractErrorDetail, postJson } from "./api.js";
import { formatContextShort, formatGb } from "./format.js";
import { renderModelLibrary } from "./models.js";

let addModel = { result: null, selected: null, busy: false };

function openAddModelModal() {
  addModel = { result: null, selected: null, busy: false };
  $("#add-model-ref").value = "";
  $("#add-model-flags").value = "";
  $("#add-model-status").textContent = "";
  $("#add-model-result").classList.add("hidden");
  updateAddModelControls();
  $("#add-model-modal").classList.remove("hidden");
  $("#add-model-ref").focus();
}

function closeAddModelModal() {
  $("#add-model-modal").classList.add("hidden");
}

function renderAddModelQuants() {
  const res = addModel.result;
  const wrap = $("#add-model-quants");
  if (!res) {
    wrap.innerHTML = "";
    return;
  }
  const head = `<div class="qrow qhead"><span>Quant</span><span>Size</span><span>Context</span></div>`;
  wrap.innerHTML =
    head +
    res.quants
      .map((q) => {
        const ctx = q.state === "ready" ? "Ready" : q.max_ctx ? formatContextShort(q.max_ctx) : "Too big";
        const off = !q.max_ctx || q.state === "ready" ? " off" : "";
        return `<button type="button" class="qrow${off}" role="radio" aria-checked="${q.id === addModel.selected}" data-quant="${escapeHtml(q.id)}"><span>${escapeHtml(q.id)}</span><span>${escapeHtml(formatGb(q.size_bytes))}</span><span>${escapeHtml(ctx)}</span></button>`;
      })
      .join("");
}

function updateAddModelControls() {
  const am = addModel;
  const q = am.result && am.result.quants.find((x) => x.id === am.selected);
  $("#btn-model-lookup").disabled = am.busy;
  const dl = $("#btn-model-download");
  dl.disabled = am.busy || !q || q.state === "ready";
  dl.textContent = q && q.state === "partial" ? "Resume" : "Download";
}

async function lookupModel() {
  const ref = $("#add-model-ref").value.trim();
  if (!ref || addModel.busy) return;
  const status = $("#add-model-status");
  addModel = { result: null, selected: null, busy: true };
  $("#add-model-result").classList.add("hidden");
  status.textContent = "Looking up";
  updateAddModelControls();
  try {
    const res = await fetch(`/api/models/lookup?ref=${encodeURIComponent(ref)}`);
    const data = await res.json();
    if (!res.ok) {
      status.textContent = extractErrorDetail(data, `HTTP ${res.status}`);
      return;
    }
    addModel.result = data;
    $("#add-model-repo").textContent = data.repo;
    $("#add-model-arch").textContent = data.arch || "—";
    $("#add-model-disk").textContent = `${formatGb(data.disk_free_bytes)} free`;
    $("#add-model-flags").value = data.extra_args || "";
    $("#add-model-result").classList.remove("hidden");
    renderAddModelQuants();
    status.textContent = "";
  } catch (err) {
    status.textContent = err.message;
  } finally {
    addModel.busy = false;
    updateAddModelControls();
  }
}

async function downloadAddedModel() {
  const am = addModel;
  if (!am.result || !am.selected || am.busy) return;
  const status = $("#add-model-status");
  am.busy = true;
  status.textContent = "";
  updateAddModelControls();
  try {
    const body = { repo: am.result.repo, quant: am.selected, extra_args: $("#add-model-flags").value.trim() };
    const res = await postJson("/api/models/download", body);
    const data = await res.json();
    if (!res.ok) {
      status.textContent = extractErrorDetail(data, `HTTP ${res.status}`);
      return;
    }
    if (data.models) renderModelLibrary(data.models);
    closeAddModelModal();
  } catch (err) {
    status.textContent = err.message;
  } finally {
    am.busy = false;
    updateAddModelControls();
  }
}

export function initAddModel() {
  $("#btn-add-model").onclick = openAddModelModal;
  $("#btn-add-model-close").onclick = closeAddModelModal;
  onModalDismiss("#add-model-modal", closeAddModelModal);
  $("#add-model-form").onsubmit = (ev) => {
    ev.preventDefault();
    lookupModel();
  };
  $("#add-model-quants").addEventListener("click", (ev) => {
    const row = ev.target.closest(".qrow[data-quant]");
    if (!row) return;
    addModel.selected = row.dataset.quant;
    renderAddModelQuants();
    updateAddModelControls();
  });
  $("#btn-model-download").onclick = downloadAddedModel;
}
