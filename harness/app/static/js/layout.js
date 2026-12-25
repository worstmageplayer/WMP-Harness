import { state } from "./state.js";
import { $, modalIsOpen } from "./dom.js";
import { fetchSandboxStatus } from "./sandbox.js";
import { refreshTaskManager, startTaskManagerPolling, stopTaskManagerPolling } from "./system.js";
import { refreshCompare } from "./compare.js";
import { loadWorkspaceFiles } from "./files.js";

let sidebarCollapsed = false;

function toggleSidebar() {
  setSidebarCollapsed(!sidebarCollapsed);
}

const DRAWER_TAB_SELECTORS = {
  model: { btn: "#tab-btn-model", panel: "#tab-panel-model" },
  controls: { btn: "#tab-btn-controls", panel: "#tab-panel-controls" },
  workbench: { btn: "#tab-btn-workbench", panel: "#tab-panel-workbench" },
  workspace: { btn: "#tab-btn-workspace", panel: "#tab-panel-workspace" },
};

export function setDrawerTab(tabName) {
  Object.entries(DRAWER_TAB_SELECTORS).forEach(([t, sel]) => {
    const btn = $(sel.btn);
    const panel = $(sel.panel);
    const active = t === tabName;
    if (btn) {
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    }
    if (panel) {
      panel.classList.toggle("hidden", !active);
    }
  });
  if (tabName === "workbench") {
    fetchSandboxStatus({ silent: true });
  } else if (tabName === "workspace") {
    loadWorkspaceFiles();
  }
}

export function setView(viewName) {
  state.view = viewName;
  const isChat = viewName === "chat";
  const isSandbox = viewName === "sandbox";
  const isTm = viewName === "task-manager";
  const isCompare = viewName === "compare";

  $("#nav-chat").classList.toggle("active", isChat);
  $("#nav-sandbox").classList.toggle("active", isSandbox);
  $("#nav-tm").classList.toggle("active", isTm);
  $("#nav-compare").classList.toggle("active", isCompare);

  $("#chat-view").classList.toggle("hidden", !isChat);
  $("#sandbox-view").classList.toggle("hidden", !isSandbox);
  $("#task-manager-view").classList.toggle("hidden", !isTm);
  $("#compare-view").classList.toggle("hidden", !isCompare);

  const drawer = $("#harness-drawer");
  if (isChat) {
    drawer.classList.toggle("collapsed", !state.drawerVisible);
    stopTaskManagerPolling();
  } else {
    drawer.classList.add("collapsed");
    if (isTm) {
      refreshTaskManager();
      startTaskManagerPolling();
    } else {
      stopTaskManagerPolling();
      if (isCompare) refreshCompare();
      else fetchSandboxStatus({ silent: true });
    }
  }
}

const MQ_DRAWER_OVERLAY = window.matchMedia("(max-width: 1199px)");
const MQ_SIDEBAR_OVERLAY = window.matchMedia("(max-width: 767px)");

function setSidebarCollapsed(collapsed) {
  sidebarCollapsed = collapsed;
  $("#sidebar").classList.toggle("collapsed", collapsed);
}

function setDrawerVisible(visible) {
  state.drawerVisible = visible;
  if (state.view === "chat" || !state.view) $("#harness-drawer").classList.toggle("collapsed", !visible);
  $("#btn-toggle-drawer").classList.toggle("active", visible);
}

function applyResponsiveDefaults() {
  setSidebarCollapsed(MQ_SIDEBAR_OVERLAY.matches);
  setDrawerVisible(!MQ_DRAWER_OVERLAY.matches);
}

function closeOverlays() {
  if (MQ_SIDEBAR_OVERLAY.matches) setSidebarCollapsed(true);
  if (MQ_DRAWER_OVERLAY.matches) setDrawerVisible(false);
}

function initResponsive() {
  applyResponsiveDefaults();
  MQ_DRAWER_OVERLAY.addEventListener("change", applyResponsiveDefaults);
  MQ_SIDEBAR_OVERLAY.addEventListener("change", applyResponsiveDefaults);
  const scrim = $("#scrim");
  if (scrim) scrim.onclick = closeOverlays;
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && !modalIsOpen()) closeOverlays();
  });
  $("#conv-list").addEventListener("click", (ev) => {
    if (MQ_SIDEBAR_OVERLAY.matches && ev.target.closest(".conv-item") && !ev.target.closest(".conv-del-btn")) {
      setSidebarCollapsed(true);
    }
  });
  ["#nav-chat", "#nav-sandbox", "#nav-tm", "#nav-compare", "#btn-new-chat"].forEach((sel) => {
    const el = $(sel);
    if (el) el.addEventListener("click", () => { if (MQ_SIDEBAR_OVERLAY.matches) setSidebarCollapsed(true); });
  });
}

export function initLayout() {
  $("#nav-chat").onclick = () => setView("chat");
  $("#nav-sandbox").onclick = () => setView("sandbox");
  $("#nav-tm").onclick = () => setView("task-manager");
  $("#nav-compare").onclick = () => setView("compare");
  initResponsive();
  $("#btn-toggle-sidebar").onclick = toggleSidebar;
  $("#btn-sandbox-sidebar").onclick = toggleSidebar;
  $("#btn-tm-sidebar").onclick = toggleSidebar;
  $("#btn-compare-sidebar").onclick = toggleSidebar;
  $("#sandbox-trust-pill").onclick = () => setView("sandbox");
  $("#btn-exfil-open-sandbox").onclick = () => setView("sandbox");
  $("#tab-btn-model").onclick = () => setDrawerTab("model");
  $("#tab-btn-controls").onclick = () => setDrawerTab("controls");
  $("#tab-btn-workbench").onclick = () => setDrawerTab("workbench");
  $("#tab-btn-workspace").onclick = () => setDrawerTab("workspace");
  $("#btn-drawer-manage-whitelist").onclick = () => setView("sandbox");
  $("#btn-toggle-drawer").onclick = () => setDrawerVisible(!state.drawerVisible);
}
