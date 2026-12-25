import { showToast } from "./toast.js";

const SVG_PATHS = {
  "chevron-down": '<path d="m6 9 6 6 6-6"/>',
  "chevron-up": '<path d="m18 15-6-6-6 6"/>',
  "play": '<polygon points="6 3 20 12 6 21 6 3"/>',
  "square": '<rect width="12" height="12" x="6" y="6" rx="2"/>',
  "loader": '<path d="M21 12a9 9 0 1 1-6.219-8.56"/>',
  "trash-2": '<path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/><line x1="10" x2="10" y1="11" y2="17"/><line x1="14" x2="14" y1="11" y2="17"/>',
  "x": '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
  "paperclip": '<path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48"/>',
  "brain": '<path d="M12 5a3 3 0 1 0-5.997.125 4 4 0 0 0-2.526 5.77 4 4 0 0 0 .556 6.588A4 4 0 1 0 12 18Z"/><path d="M12 5a3 3 0 1 1 5.997.125 4 4 0 0 1 2.526 5.77 4 4 0 0 1-.556 6.588A4 4 0 1 1 12 18Z"/><path d="M15 13a4.5 4.5 0 0 1-3-4 4.5 4.5 0 0 1-3 4"/><path d="M12 18v4"/>',
  "wrench": '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>',
  "copy": '<rect width="14" height="14" x="8" y="8" rx="2" ry="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>',
  "check": '<polyline points="20 6 9 17 4 12"/>',
  "zap": '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>',
  "shield": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>',
  "shield-check": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="m9 12 2 2 4-4"/>',
  "shield-alert": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="M12 8v4"/><path d="M12 16h.01"/>',
  "lock": '<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
  "git-branch": '<line x1="6" x2="6" y1="3" y2="15"/><circle cx="18" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M18 9a9 9 0 0 1-9 9"/>',
  "git-merge": '<circle cx="18" cy="18" r="3"/><circle cx="6" cy="6" r="3"/><path d="M6 21V9a9 9 0 0 0 9 9"/>',
  "terminal": '<polyline points="4 17 10 11 4 5"/><line x1="12" x2="20" y1="19" y2="19"/>',
  "search": '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
  "folder": '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>',
  "alert-triangle": '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
  "arrow-right": '<path d="M5 12h14"/><path d="m12 5 7 7-7 7"/>',
  "file-diff": '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M9 13h6"/><path d="M12 10v6"/><path d="M9 18h6"/>',
  "layers": '<polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/>',
  "pause": '<rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/>',
  "circle-alert": '<circle cx="12" cy="12" r="9"/><path d="M12 8v4"/><path d="M12 16h.01"/>',
  "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  "rotate-ccw": '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/>',
};

export function iconSvg(name, extraClass = "") {
  const inner = SVG_PATHS[name] || "";
  const cls = extraClass ? `icon ${extraClass}` : "icon";
  return `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${inner}</svg>`;
}

export const $ = (sel) => document.querySelector(sel);

export function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

export function initNumberSteppers() {
  document.querySelectorAll(".num-stepper").forEach((stepper) => {
    const input = stepper.querySelector('input[type="number"]');
    if (!input) return;
    stepper.querySelectorAll(".stepper-btn").forEach((btn) => {
      btn.onclick = () => {
        const dir = parseInt(btn.dataset.dir || "1", 10);
        const step = parseFloat(input.step || "1") || 1;
        const min = input.min !== "" ? parseFloat(input.min) : -Infinity;
        const max = input.max !== "" ? parseFloat(input.max) : Infinity;
        const cur = parseFloat(input.value);
        const base = Number.isFinite(cur) ? cur : Number.isFinite(min) ? min : 0;
        let next = base + dir * step;
        if (Number.isFinite(min)) next = Math.max(min, next);
        if (Number.isFinite(max)) next = Math.min(max, next);
        const formatted = Number.isInteger(step) ? Math.round(next) : Number(next.toFixed(4));
        input.value = String(formatted);
        input.dispatchEvent(new Event("input", { bubbles: true }));
        input.dispatchEvent(new Event("change", { bubbles: true }));
      };
    });
  });
}

export function setText(el, text) {
  if (el.textContent !== text) el.textContent = text;
}

export function copyButton(textOf) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "btn-link";
  b.textContent = "Copy";
  b.onclick = async () => {
    try {
      await navigator.clipboard.writeText(textOf());
      showToast("Copied", "success", 1500);
    } catch {
      showToast("Copy failed", "error");
    }
  };
  return b;
}

function syncRange(el) {
  const min = parseFloat(el.min || "0");
  const max = parseFloat(el.max || "100");
  const pct = max > min ? ((parseFloat(el.value) - min) / (max - min)) * 100 : 0;
  el.style.setProperty("--p", `${pct}%`);
}

export function syncRanges() {
  document.querySelectorAll('input[type="range"]').forEach(syncRange);
}

export function initRanges() {
  syncRanges();
  document.addEventListener("input", (ev) => {
    if (ev.target.matches && ev.target.matches('input[type="range"]')) syncRange(ev.target);
  }, true);
}

export const CONFIRM_MS = 5000;

export function onEscape(action) {
  window.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") action(ev);
  });
}

const openModals = [];

export function modalIsOpen() {
  return openModals.length > 0;
}

export function openModal(sel, focusSel = null) {
  const modal = $(sel);
  if (openModals.some((m) => m.modal === modal)) return;
  const below = openModals.length ? openModals[openModals.length - 1].modal : $(".app-shell");
  openModals.push({ modal, below, cameFrom: document.activeElement });
  below.inert = true;
  modal.classList.remove("hidden");
  const target = focusSel ? $(focusSel) : modal.firstElementChild;
  if (!focusSel) target.tabIndex = -1;
  target.focus({ preventScroll: true });
}

export function closeModal(sel) {
  const at = openModals.findIndex((m) => m.modal === $(sel));
  if (at < 0) return;
  const [{ modal, below, cameFrom }] = openModals.splice(at, 1);
  modal.classList.add("hidden");
  below.inert = false;
  if (cameFrom && cameFrom.isConnected) cameFrom.focus({ preventScroll: true });
}

export function onModalDismiss(sel, close) {
  const modal = $(sel);
  modal.onclick = (ev) => {
    if (ev.target === modal) close();
  };
  onEscape((ev) => {
    const top = openModals[openModals.length - 1];
    if (ev.defaultPrevented || !top || top.modal !== modal) return;
    ev.preventDefault();
    close();
  });
}
