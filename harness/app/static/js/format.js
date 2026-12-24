export function stripAnsi(str) {
  return String(str).replace(/\x1b\[[0-9;]*[a-zA-Z]/g, "");
}

export function barSeverityClass(pct) {
  if (pct >= 88) return "high";
  if (pct >= 72) return "warn";
  return "";
}

export function formatMib(mib) {
  const val = Number(mib || 0);
  if (val <= 0) return "—";
  if (val >= 1024) return `${(val / 1024).toFixed(2)} GB`;
  return `${val.toFixed(0)} MB`;
}

export function formatRamMib(mib) {
  const val = Number(mib || 0);
  if (val >= 1024) return `${(val / 1024).toFixed(2)} GB`;
  return `${val.toFixed(0)} MB`;
}

export function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function formatGb(bytes) {
  return `${(Number(bytes || 0) / 1073741824).toFixed(1)} GB`;
}

export function formatSpeed(bps) {
  const mb = Math.max(0, Number(bps) || 0) / 1048576;
  return mb > 0 && mb < 1 ? `${Math.max(1, Math.round(mb * 1024))} KB/s` : `${mb.toFixed(1)} MB/s`;
}

export function formatEta(seconds) {
  const s = Number(seconds);
  if (!Number.isFinite(s) || s < 0) return "";
  if (s < 60) return `${Math.round(s)}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${String(Math.round(s % 60)).padStart(2, "0")}s`;
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
}

export function formatChangeTime(iso) {
  const d = new Date(iso);
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

export function plural(count, noun) {
  return `${count} ${noun}${count === 1 ? "" : "s"}`;
}

export function formatContextShort(ctx) {
  const n = Number(ctx);
  if (!Number.isFinite(n) || n <= 0) return "—";
  if (n % 1024 === 0) return `${n / 1024}K`;
  return `${(n / 1024).toFixed(1)}K`;
}

export function gbText(gb) {
  return `${Number(gb || 0).toFixed(1)} GB`;
}

export function formatTokShort(n) {
  const num = Number(n || 0);
  if (num >= 1000) return `${(num / 1000).toFixed(1)}k`;
  return `${Math.round(num)}`;
}

export function tokText(n) {
  return `${Number(n || 0).toLocaleString()} tok`;
}

export function formatSeconds(sec) {
  const s = Math.max(0, Math.round(sec));
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} m ${s % 60} s`;
}
