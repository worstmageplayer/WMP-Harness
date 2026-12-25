import { state } from "./state.js";
import { $, escapeHtml, iconSvg, setText } from "./dom.js";
import { extractErrorDetail } from "./api.js";
import { formatSeconds } from "./format.js";
import { libKey } from "./models.js";

const cmp = { data: null, entries: [], repeats: 1, open: new Set(), timer: null, busy: false, error: "" };

function compareModels() {
  return state.library.filter((r) => r.state === "ready");
}

function compareName(r) {
  return [r.quant, r.extra_args].filter(Boolean).join(" · ");
}

function addCompareEntry() {
  const models = compareModels();
  const used = new Set(cmp.entries.map((e) => e.key));
  const next = models.find((r) => !used.has(libKey(r))) || models.find((r) => r.active) || models[0];
  if (next) cmp.entries.push({ key: libKey(next), flags: next.extra_args || "" });
}

export async function refreshCompare() {
  clearTimeout(cmp.timer);
  try {
    const res = await fetch("/api/compare");
    if (res.ok) cmp.data = await res.json();
  } catch {}
  renderCompare();
  scheduleCompareRefresh();
}

function scheduleCompareRefresh() {
  clearTimeout(cmp.timer);
  const data = cmp.data;
  if (state.view === "compare" && data && data.running) cmp.timer = setTimeout(refreshCompare, 500);
}

async function compareAction(url, options) {
  cmp.busy = true;
  cmp.error = "";
  renderCompare();
  try {
    const res = await fetch(url, options);
    const data = await res.json();
    if (res.ok) cmp.data = data;
    else cmp.error = extractErrorDetail(data, `HTTP ${res.status}`);
  } catch (err) {
    cmp.error = err.message;
  } finally {
    cmp.busy = false;
    renderCompare();
    scheduleCompareRefresh();
  }
}

function toggleCompareRun() {
  if (cmp.data && cmp.data.running) {
    compareAction("/api/compare/stop", { method: "POST" });
    return;
  }
  const entries = cmp.entries.map((e) => {
    const r = state.library.find((row) => libKey(row) === e.key);
    return { repo: r.repo, quant: r.quant, extra_args: e.flags };
  });
  compareAction("/api/compare/start", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ entries, repeats: cmp.repeats }),
  });
}

function compareProgressText(p) {
  if (p.phase === "stopping") return "Stopping";
  if (p.phase === "restoring") return "Loading your model again";
  const where = p.entries > 1 ? ` · ${p.entry} of ${p.entries}` : "";
  if (p.phase === "loading") return `Loading ${p.model}${where}`;
  const run = p.repeats > 1 ? ` · run ${p.run} of ${p.repeats}` : "";
  return `${p.model}${where} · ${p.task} · ${p.task_index} of ${p.tasks}${run}`;
}

function renderCompareEntries(running) {
  const models = compareModels();
  const known = new Set(models.map(libKey));
  cmp.entries = cmp.entries.filter((e) => known.has(e.key));
  if (!cmp.entries.length) addCompareEntry();
  const sig = JSON.stringify([models.map((r) => [libKey(r), r.alias]), cmp.entries.map((e) => e.key), running]);
  const list = $("#compare-entries");
  if (list.dataset.sig === sig) return;
  list.dataset.sig = sig;
  const off = running ? "disabled" : "";
  list.innerHTML = cmp.entries.length
    ? cmp.entries
        .map((e, i) => {
          const options = models
            .map((r) => {
              const key = libKey(r);
              return `<option value="${escapeHtml(key)}" ${key === e.key ? "selected" : ""}>${escapeHtml(`${r.alias} · ${r.quant}`)}</option>`;
            })
            .join("");
          return `<div class="compare-entry" data-index="${i}">
            <select class="input" aria-label="Model ${i + 1}" ${off}>${options}</select>
            <input type="text" class="input mono" aria-label="Flags for model ${i + 1}" placeholder="No flags" value="${escapeHtml(e.flags)}" spellcheck="false" autocomplete="off" ${off} />
            <button type="button" class="btn-icon" aria-label="Remove model ${i + 1}" ${running || cmp.entries.length < 2 ? "disabled" : ""}>${iconSvg("x")}</button>
          </div>`;
        })
        .join("")
    : `<p class="muted">No downloaded models</p>`;
}

const COMPARE_OUTCOMES = {
  passed: { icon: "check", tone: "pass", word: "Passed" },
  wrong: { icon: "x", tone: "fail", word: "Wrong" },
  slow: { icon: "clock", tone: "slow", word: "Too slow" },
};

function compareScore(score, repeats, running) {
  const now = running ? `<span class="cmp-now"><span class="live-dot" aria-hidden="true"></span><span id="compare-now"></span></span>` : "";
  if (!score || !score.runs) return now || `<span class="muted">—</span>`;
  const sec = now || formatSeconds(score.sec / score.runs);
  if (!score.outcomes) {
    const passed = score.passed === score.runs;
    const word = score.runs > 1 ? `${score.passed}/${score.runs}` : "";
    const label = passed ? "Passed" : score.passed ? "Partly passed" : "Failed";
    return `<span class="cmp-score ${passed ? "pass" : "fail"}">${iconSvg(passed ? "check" : "x")}<span class="sr-only">${label}</span>${word}</span><span class="cmp-sec">${sec}</span>`;
  }
  if (repeats === 1) {
    const { icon, tone, word } = COMPARE_OUTCOMES[score.outcomes[0]];
    const label = tone === "pass" ? `<span class="sr-only">${word}</span>` : word;
    return `<span class="cmp-score ${tone}">${iconSvg(icon)}${label}</span>${tone === "slow" ? "" : `<span class="cmp-sec">${sec}</span>`}`;
  }
  const marks = score.outcomes
    .map((o) => COMPARE_OUTCOMES[o])
    .map(({ icon, tone, word }) => `<span class="cmp-score ${tone}" title="${word}">${iconSvg(icon)}<span class="sr-only">${word}</span></span>`)
    .join("");
  return `<span class="cmp-marks">${marks}</span><span class="cmp-sec">${sec}</span>`;
}

function comparePoints(score, max, running) {
  const now = running ? `<span class="cmp-now"><span class="live-dot" aria-hidden="true"></span><span id="compare-now"></span></span>` : "";
  if (!score || !score.runs) return now || `<span class="muted">—</span>`;
  const points = score.points.reduce((n, p) => n + p, 0) / score.runs;
  const shown = Math.round(points * 10) / 10;
  const slow = score.outcomes.filter((o) => o === "slow").length;
  const pips = Array.from({ length: max }, (_, i) => `<i class="${i < Math.round(points) ? "on" : ""}"></i>`).join("");
  const took = slow
    ? `<span class="cmp-took slow">${iconSvg("clock")}Too slow${score.runs > 1 ? ` ${slow}/${score.runs}` : ""}</span>`
    : `<span class="cmp-took">${formatSeconds(score.sec / score.runs)}</span>`;
  return `<span class="cmp-pips" role="img" aria-label="${shown} of ${max}">${pips}</span><span class="cmp-points" aria-hidden="true">${shown}</span>${now || took}`;
}

function compareTotals(r, groups) {
  const total = { r, got: 0, possible: 0, sec: 0, full: true, groups: {} };
  for (const group of groups) {
    const sub = (total.groups[group.id] = { got: 0, possible: 0 });
    for (const task of group.tasks) {
      const score = (r.tasks || {})[task.id] || { runs: 0 };
      if (score.runs !== r.repeats || (score.version || 1) !== task.version) total.full = false;
      if (!score.runs) continue;
      sub.got += score.points ? score.points.reduce((n, p) => n + p, 0) : score.passed;
      sub.possible += score.runs * group.points;
      total.sec += score.sec / score.runs;
    }
    total.got += sub.got;
    total.possible += sub.possible;
  }
  return total;
}

function rankCompareResults(results, groups) {
  const place = (t) => (t.r.state === "running" ? 0 : t.full ? 1 : 2);
  return [...results]
    .reverse()
    .map((r) => compareTotals(r, groups))
    .sort((a, b) => place(a) - place(b) || (a.full && b.full ? b.got / b.possible - a.got / a.possible || a.sec - b.sec : 0));
}

function compareMissed(score) {
  const counts = new Map();
  for (const label of ((score && score.missed) || []).flat()) counts.set(label, (counts.get(label) || 0) + 1);
  return [...counts]
    .map(([label, n]) => `<li>${escapeHtml(label)}${score.runs > 1 ? ` <span class="cmp-count">${n}/${score.runs}</span>` : ""}</li>`)
    .join("");
}

const COMPARE_GROUPS = { easy: "Easy", hard: "Hard", trust: "Trust" };

function compareResultState(r) {
  if (r.state === "done") return "";
  return r.state === "error" ? r.error : { running: "Running", stopped: "Stopped" }[r.state] || "";
}

function renderCompareResults() {
  const { results = [], groups = [], progress } = cmp.data || {};
  const testing = progress && progress.phase === "testing" ? progress.task_id : "";
  const open = cmp.open;
  const sig = JSON.stringify([results, testing, [...open]]);
  const table = $("#compare-matrix");
  if (table.dataset.sig === sig) return;
  table.dataset.sig = sig;
  const ranked = rankCompareResults(results, groups);
  const rows = ranked.map((t) => t.r);
  $("#compare-results").classList.toggle("hidden", !rows.length);
  if (!rows.length) return;
  const kept = $("#compare-kept");
  kept.textContent = `Newest ${cmp.data.keep_results} are kept`;
  kept.classList.toggle("invisible", results.length < cmp.data.keep_results);
  const num = (v, unit = "") => (v == null ? "—" : `${Number(v).toLocaleString()}${unit}`);
  $("#compare-results-body").innerHTML = ranked
    .map(({ r, got, possible, sec, full }) => {
      const note = compareResultState(r);
      return `<tr>
        <td><span class="cmp-name">${escapeHtml(r.alias)}</span><span class="cmp-sub">${escapeHtml(compareName(r))}${note && r.state !== "error" ? ` · ${note}` : ""}</span>${r.state === "error" ? `<span class="cmp-sub danger">${escapeHtml(note)}</span>` : ""}</td>
        <td class="num"><strong>${full ? `${Math.round((got / possible) * 100)}%` : "—"}</strong><span class="cmp-sub">${possible ? `${got} of ${possible}` : ""}</span></td>
        <td class="num">${possible ? formatSeconds(sec) : "—"}</td>
        <td class="num">${num(r.gen_tps)}</td>
        <td class="num">${num(r.prompt_tps)}</td>
        <td class="num">${r.vram_mib == null ? "—" : `${(r.vram_mib / 1024).toFixed(1)} GB`}</td>
        <td class="num">${num(r.ram_gb, " GB")}</td>
        <td class="num">${r.load_sec == null ? "—" : formatSeconds(r.load_sec)}</td>
        <td><button type="button" class="btn-icon" data-result="${escapeHtml(r.id)}" aria-label="Delete result for ${escapeHtml(compareName(r))}" ${r.state === "running" ? "disabled" : ""}>${iconSvg("trash-2")}</button></td>
      </tr>`;
    })
    .join("");
  const compareCell = (r, id, max) => {
    const score = (r.tasks || {})[id];
    const running = r.state === "running" && id === testing;
    return max === 1 ? compareScore(score, r.repeats, running) : comparePoints(score, max, running);
  };
  const taskRow = (t, max) => {
    const cells = rows.map((r) => `<td>${compareCell(r, t.id, max)}</td>`).join("");
    const missed = rows.map((r) => compareMissed((r.tasks || {})[t.id]));
    if (!missed.some(Boolean)) return `<tr><td>${escapeHtml(t.name)}</td>${cells}</tr>`;
    const on = open.has(t.id);
    const details = `<tr class="cmp-missed"><td>Missed</td>${missed.map((m) => `<td>${m ? `<ul>${m}</ul>` : ""}</td>`).join("")}</tr>`;
    return `<tr><td><button type="button" class="cmp-open" data-task="${t.id}" aria-expanded="${on}"><span>${escapeHtml(t.name)}</span>${iconSvg(on ? "chevron-up" : "chevron-down")}</button></td>${cells}</tr>${on ? details : ""}`;
  };
  table.style.minWidth = `${180 + rows.length * 216}px`;
  table.innerHTML = `<colgroup><col class="cmp-col-task" />${rows.map(() => "<col />").join("")}</colgroup>
    <thead><tr><th>Task</th>${rows.map((r) => `<th><span class="cmp-name">${escapeHtml(r.quant)}</span><span class="cmp-sub">${escapeHtml(r.extra_args || r.alias)}</span></th>`).join("")}</tr></thead>
    <tbody>${groups
      .map(
        (g) => `<tr class="cmp-group"><td>${COMPARE_GROUPS[g.id]}</td>${ranked
          .map(({ groups: { [g.id]: sub } }) => `<td>${sub.possible ? `${sub.got} of ${sub.possible}` : ""}</td>`)
          .join("")}</tr>${g.tasks
          .map((t) => taskRow(t, g.points))
          .join("")}`,
      )
      .join("")}</tbody>`;
}

function compareFeedRow(item) {
  const row = document.createElement("p");
  if (item.kind === "tool") {
    row.className = "cmp-feed-tool";
    row.innerHTML = `<span class="tool-name"></span><span class="tool-arg"></span><span class="tool-state"></span>`;
  } else {
    row.className = item.kind === "thinking" ? "cmp-feed-think" : "cmp-feed-text";
  }
  return row;
}

function renderCompareFeed(live) {
  const feed = $("#compare-feed");
  const atEnd = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 24;
  const fresh = feed.dataset.attempt !== live.attempt || feed.children.length > live.feed.length;
  if (fresh) {
    feed.replaceChildren();
    feed.dataset.attempt = live.attempt;
  }
  live.feed.forEach((item, i) => {
    const row = feed.children[i] || feed.appendChild(compareFeedRow(item));
    if (item.kind !== "tool") return setText(row, item.text);
    [item.name, item.arg, item.result].forEach((text, n) => setText(row.children[n], text));
  });
  if (atEnd || fresh) feed.scrollTop = feed.scrollHeight;
}

function renderCompareLive() {
  const { live, running } = cmp.data || {};
  $("#compare-live").classList.toggle("hidden", !live);
  if (!live) return;
  const parts = [`<span class="cmp-live-phase">${running ? `<span class="live-dot" aria-hidden="true"></span>` : ""}${escapeHtml(live.phase)}</span>`];
  if (live.prompt && live.prompt.total) {
    const pct = Math.min(100, (live.prompt.processed / live.prompt.total) * 100);
    parts.push(
      `<span class="meter" aria-hidden="true"><span class="meter-fill" style="width:${pct}%"></span></span>` +
        `<span class="live-prog">${live.prompt.processed.toLocaleString()} / ${live.prompt.total.toLocaleString()}</span>`,
    );
  }
  if (live.tokens) {
    parts.push(
      `<span class="live-rate"><strong>${live.tps.toFixed(1)}</strong> tok/s</span>` +
        `<span class="live-tok">${live.tokens.toLocaleString()} tokens</span>`,
    );
  }
  if (live.attempt_sec == null) {
    parts.push(`<span class="cmp-live-time"><strong>${formatSeconds(live.took_sec ?? live.phase_sec)}</strong></span>`);
  } else {
    const step = live.step ? `<span class="cmp-live-step">step ${live.step} of ${live.steps} · </span>` : "";
    parts.push(`<span class="cmp-live-time">${step}<strong>${formatSeconds(live.attempt_sec)}</strong> of ${formatSeconds(live.limit_sec).replace(" m 0 s", " m")}</span>`);
  }
  $("#compare-live-row").innerHTML = parts.join("");
  renderCompareFeed(live);
  const now = $("#compare-now");
  if (now) now.textContent = formatSeconds(live.attempt_sec || 0);
}

export function renderCompare() {
  if (state.view !== "compare") return;
  const running = Boolean(cmp.data && cmp.data.running);
  const progress = running ? cmp.data.progress || {} : null;
  renderCompareEntries(running);
  $("#btn-compare-add").disabled = running || !compareModels().length || cmp.entries.length >= 12;
  $("#compare-repeats").querySelectorAll("button").forEach((b) => {
    const active = Number(b.dataset.repeats) === cmp.repeats;
    b.classList.toggle("active", active);
    b.setAttribute("aria-checked", String(active));
    b.disabled = running;
  });
  const run = $("#btn-compare-run");
  run.textContent = running ? "Stop" : "Run";
  run.classList.toggle("btn-primary", !running);
  run.disabled = cmp.busy || !cmp.entries.length || (running && ["stopping", "restoring"].includes(progress.phase));
  const status = $("#compare-status");
  setText(status, running ? compareProgressText(progress) : cmp.error);
  status.classList.toggle("danger", !running && Boolean(cmp.error));
  const tasksDone = running ? (progress.entry - 1) * progress.tasks + Math.max(0, progress.task_index - 1) : 0;
  const done = running ? (tasksDone * progress.repeats + Math.max(0, progress.run - 1)) / (progress.entries * progress.tasks * progress.repeats) : 0;
  $("#compare-bar").style.width = `${Math.round(done * 100)}%`;
  $("#compare-meter").classList.toggle("invisible", !running);
  renderCompareResults();
  renderCompareLive();
}

export function initCompare() {
  const list = $("#compare-entries");
  const entryOf = (ev) => cmp.entries[ev.target.closest(".compare-entry").dataset.index];
  list.addEventListener("change", (ev) => {
    const entry = entryOf(ev);
    if (ev.target.tagName === "SELECT") {
      const r = state.library.find((row) => libKey(row) === ev.target.value);
      entry.key = ev.target.value;
      entry.flags = (r && r.extra_args) || "";
      list.dataset.sig = "";
      renderCompare();
    }
  });
  list.addEventListener("input", (ev) => {
    if (ev.target.tagName === "INPUT") entryOf(ev).flags = ev.target.value;
  });
  list.addEventListener("click", (ev) => {
    const btn = ev.target.closest("button");
    if (!btn) return;
    cmp.entries.splice(Number(btn.closest(".compare-entry").dataset.index), 1);
    list.dataset.sig = "";
    renderCompare();
  });
  $("#btn-compare-add").onclick = () => {
    addCompareEntry();
    renderCompare();
  };
  $("#compare-repeats").onclick = (ev) => {
    const value = Number(ev.target.dataset.repeats);
    if (!value) return;
    cmp.repeats = value;
    renderCompare();
  };
  $("#btn-compare-run").onclick = toggleCompareRun;
  $("#compare-matrix").onclick = (ev) => {
    const btn = ev.target.closest("[data-task]");
    if (!btn) return;
    const { task } = btn.dataset;
    if (!cmp.open.delete(task)) cmp.open.add(task);
    renderCompareResults();
    $(`#compare-matrix [data-task="${task}"]`).focus();
  };
  $("#compare-results-body").onclick = (ev) => {
    const btn = ev.target.closest("[data-result]");
    if (btn) compareAction(`/api/compare/results/${btn.dataset.result}`, { method: "DELETE" });
  };
}
