export const state = {
  view: "chat",
  drawerVisible: true,
  conversations: [],
  activeConvId: null,
  presets: {},
  toolGroups: [],
  activePreset: "thinking",
  harnessSettings: { default_preset: "thinking", auto_titles: true },
  paramsSave: null,
  settingChanges: {},
  shownConvId: null,
  enabledTools: new Set(["get_datetime", "web_search", "fetch_url", "run_python", "workspace_files", "harness_help", "harness_settings"]),
  stickToBottom: true,
  attachments: [],
  turn: null,
  turnEndedAt: 0,
  runningChats: new Set(),
  thinkingLevel: "high",
  thinkingLevels: [],
  vision: false,
  comparing: false,
  dockerRunning: false,
  dockerAvailable: true,
  dockerActionBusy: false,
  shuttingDown: false,
  modelsCatalog: null,
  downloadProgress: null,
  activeAlias: "",
  library: [],
  llamaState: "offline",
  switchingModel: null,
  sandboxSummary: null,
  sandboxStatus: null,
  sandboxAvailable: true,
  activeCompaction: null,
  contextUsage: null,
};

export function getActiveModelLabel() {
  return (
    state.activeAlias ||
    (state.modelsCatalog && state.modelsCatalog.model_alias) ||
    "Assistant"
  );
}
