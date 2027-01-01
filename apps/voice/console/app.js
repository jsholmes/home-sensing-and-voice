"use strict";
// No third-party requests, storage, raw HTML from the journal or action API.
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => [...document.querySelectorAll(sel)];
const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (ch) =>
      ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;",
      })[ch],
  );
const D = {
  learn: "M3 5q5-2 9 1 4-3 9-1v15q-5-2-9 1-4-3-9-1z M12 6v15 M6 9h3m-3 4h3m6-4h3m-3 4h3",
  bulb: "M9 17h6m-5 4h4M8 14c0-2-3-2-3-6a7 7 0 0 1 14 0c0 4-3 4-3 6z",
  blind: "M3 3h18v16H3zM3 7h18M3 11h18M3 15h18m-4 4v3",
  relation: "M4 5h6v6H4zM14 13h6v6h-6zM7 11v5h7m-3-3 3 3-3 3",
  wave: "M3 10v4m4-8v12m5-15v18m5-14v10m4-7v4",
  comment: "M4 4h16a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H9l-5 4v-4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1Z M8 9h8m-8 4h5",
  review: "M3 4h18v13H9l-5 4v-4H3z M8 10l3 3 5-5",
  logs: "M3 4h18v16H3z M7 9l3 3-3 3m6 0h4",
  system: "M4 5h16v11H4z M9 20h6m-3-4v4 M7 11h3l2-3 2 5 1-2h2",
  refresh: "M20 11a8 8 0 0 0-14-5L3 9m0-6v6h6M4 13a8 8 0 0 0 14 5l3-3m0 6v-6h-6",
  search: "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0zm-2 5 6 6",
  filter:
    "M3 7h9m5 0h4M3 17h4m5 0h9M17 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0zM12 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0z",
  close: "M6 6l12 12M18 6 6 18",
  previous: "M15 6l-6 6 6 6",
  next: "M9 6l6 6-6 6",
  down: "M6 9l6 6 6-6",
  back: "M20 12H4m6-6-6 6 6 6",
  right: "M4 12h16m-6-6 6 6-6 6",
  home: "M3 10l9-7 9 7v11H3zM10 21v-7h4v7",
  device: "M3 8a9 4 0 1 0 18 0 9 4 0 1 0-18 0zm0 0v8a9 4 0 0 0 18 0V8m-9 8h.1",
  person: "M16 8a4 4 0 1 0-8 0 4 4 0 0 0 8 0zM4 21v-1a8 6 0 0 1 16 0v1",
  code: "M7 7l-5 5 5 5m10-10 5 5-5 5m-7 3 4-16",
  spark: "M10 4q0 8 8 8-8 0-8 8 0-8-8-8 8 0 8-8zM19 2v6m-3-3h6",
  timer: "M20 14a8 8 0 1 1-16 0 8 8 0 1 1 16 0zm-8 0 3-4M9 2h6m-3 0v4m6 2 2-2",
  tool: "M14 6a5 5 0 0 0-2 6l-8 6a2 2 0 1 0 3 3l6-8a5 5 0 0 0 7-6l-3 3-3-3 3-3a5 5 0 0 0-3 2Z",
  branch: "M7 3v11a4 4 0 0 0 4 4h10m-4-4 4 4-4 4M7 5h14m-4-4 4 4-4 4",
  music: "M9 17V5l12-2v12M9 17a3 3 0 1 1-6 0 3 3 0 0 1 6 0zm12-2a3 3 0 1 1-6 0 3 3 0 0 1 6 0zM9 9l12-2",
  cloud: "M7 19h11a4 4 0 0 0 .8-8A7 7 0 0 0 5 10a4.6 4.6 0 0 0 2 9z",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0zM12 7v5l3 2",
  lock: "M5 10h14v11H5zM8 10V7a4 4 0 1 1 8 0v3m-4 5v2",
  check: "M5 12l5 5L20 6",
  warn: "M12 3 2 21h20zM12 10v4m0 3v.1",
  circle: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0zM12 11v5m0-9v.1",
  play: "M7 4v16l13-8z",
  pause: "M6 5h4v14H6zM15 5h4v14h-4z",
  save: "M12 3v12m-5-5 5 5 5-5M4 15v6h16v-6",
  mic: "M8 11V6a4 4 0 0 1 8 0v5a4 4 0 0 1-8 0zM5 11a7 7 0 0 0 14 0m-7 7v4m-3 0h6",
  volume: "M11 4l-6 5H2v6h3l6 5zM15 8a5 5 0 0 1 0 8m3-11a9 9 0 0 1 0 14",
  note: "M5 3h10l4 4v14H5zM9 11h6m-6 4h5M14 3v5h5",
  copy: "M8 8h12v13H8zM15 8V3H3v12h5",
  link: "M9 15l6-6M6 12l-2 2a4 4 0 0 0 6 6l3-3m5-5 2-2a4 4 0 0 0-6-6l-3 3",
  chart: "M3 4v16h18M7 8h5m-2 4h8m-2 4h5",
};
const icon = (n, s = 18) =>
  `<svg class="icon" width="${s}" height="${s}" viewBox="0 0 24 24" fill="${["play", "pause"].includes(n) ? "currentColor" : "none"}" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path d="${D[n] || D.note}"/></svg>`;
const number = (n, label) => `${n} ${label}${n === 1 ? "" : "s"}`;
const short = (ms) =>
  !Number.isFinite(ms) ? "—" : ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(2)} s`;
const pretty = (s) => (s || "").replaceAll("_", " ").replace(/^./, (v) => v.toUpperCase());
const pre = (obj) => `<pre>${esc(JSON.stringify(obj, null, 2))}</pre>`;
const btn = (action, symbol, name, attr = "") =>
  `<button type="button" class="square" title="${esc(name)}" aria-label="${esc(name)}" data-action="${action}" ${attr}>${icon(symbol)}</button>`;
const sys = () => state.index?.system || {};
const fmt = (s, options) =>
  new Intl.DateTimeFormat("en-US", { timeZone: sys().timezone || "UTC", ...options }).format(new Date(s));
const hm = (s) => fmt(s, { hour: "numeric", minute: "2-digit" });
const hms = (s) => fmt(s, { hour: "numeric", minute: "2-digit", second: "2-digit" });
const day = (s) => fmt(s, { month: "short", day: "numeric", year: "numeric" });
const dateTitle = (s) =>
  day(s) === day(Date.now()) ? "Today" : day(s) === day(Date.now() - 86400000) ? "Yesterday" : day(s);

const state = {
  index: null,
  tab: "conversations",
  selection: null,
  current: null,
  rows: [],
  old: [],
  historyMore: false,
  query: "",
  filter: "all",
  historyPending: false,
  historyError: false,
  reviewFilter: "all",
  logFilter: "all",
  logQuery: "",
  currentReleaseOnly: false,
  logs: null,
  revision: "",
  version: 0,
  historySeq: 0,
  media: [],
  expires: null,
};
const status = {
  missed_capability: "Missed opportunity",
  unsupported_claim: "Unsupported claim",
  tool_failure: "Tool failure",
  missing_feature: "Missing feature",
  fulfilled: "Fulfilled",
  uncertain: "Uncertain",
  appropriate_limit: "Appropriate limit",
  insufficient_input: "Incomplete transcript",
  unavailable: "Review unavailable",
  not_assessed: "Unreviewed",
  pending: "Review pending",
  excluded: "Excluded",
  answer_written: "Reply sent",
  cue_written: "Error cue sent",
  aborted: "Aborted",
  partial_with_cue: "Partial reply",
  ignored_followup: "Follow-up declined",
  interrupted: "Interrupted",
  denied: "Denied",
  ok: "OK",
  grouped: "Grouped",
};
const label = (key) => (Object.hasOwn(status, key) ? status[key] : pretty(key));
const toolTitle = (name) =>
  ({
    home_status: "Home status",
    home_history: "Home history",
    light_status: "Lighting",
    room_program: "Room program",
    room_prepare: "Check room targets",
    room_run: "Run room steps",
    stopwatch: "Stopwatch",
    find_tv_app: "App search",
    home_control: "House controls",
    tv_volume: "TV volume",
    shopping: "Shopping",
    timer: "Timer",
    music: "Music",
    web_lookup: "Web search",
    "web.sources": "Cited sources",
    "catalog.find": "Music search",
    flag_feedback: "Feedback",
  })[name] || pretty(name);
const relevant = (turn) => turn.review?.verdict || turn.review?.state || "not_assessed";
const shipped = (r) => ["deployed", "verified"].includes(r.repair?.state);
const needsFix = (r) => r.flagged && !shipped(r);
function repairLabel(r) {
  return { deployed: "Deployed", verified: "Voice verified", reopened: "Reopened" }[r.repair?.state];
}
function repairSummary(r) {
  const fix = r.repair;
  if (!fix) return r.flagged ? '<p class="caution">This suggestion still needs investigation.</p>' : "";
  const status = {
    deployed: "Awaiting a voice check",
    verified: "Confirmed in use",
    reopened: "Needs another look",
  }[fix.state];
  return `<section class="repair-note ${shipped(r) ? "" : "reopened"}">
    <div>${icon(shipped(r) ? "check" : "spark", 16)} ${esc(repairLabel(r))} · ${esc(status)}</div>
    <p>${esc(fix.note)}</p>
    <small>${esc(fix.release.slice(0, 8))} · ${esc(fix.passed)} tests passed · ${esc(dateTitle(fix.at))} ${esc(hms(fix.at))}</small>
  </section>`;
}
function badge(turn) {
  const code = relevant(turn);
  const theme = turn.flagged ? "amber" : code === "fulfilled" ? "green" : "gray";
  return `<span class="badge ${theme}">${icon(turn.flagged ? "spark" : code === "fulfilled" ? "check" : "circle", 14)}${esc(label(code))}</span>`;
}
const jsonAt = async (path, term = "") => {
  const headers = { "X-Jarvis-Console": "1" };
  if (term) headers["X-Jarvis-Search"] = encodeURIComponent(term);
  const r = await fetch("/api/" + path, {
    headers,
    cache: "no-store",
    redirect: "error",
    credentials: "omit",
  });
  if (!r.ok) throw new Error(String(r.status));
  return r.json();
};
function notice(text = "") {
  const p = $("#notice");
  p.hidden = !text;
  p.textContent = text;
}
function navigation() {
  const n = new Set([
    ...(state.index?.turns.filter(needsFix).map((t) => t.id) || []),
    ...(state.index?.feedback || []).filter((r) => r.open).map((r) => r.case),
  ]).size;
  const before = document.activeElement?.closest("nav a")?.hash;
  $("#views").innerHTML = [
    ["conversations", "wave", "Conversations"],
    ["reviews", "review", "Reviews"],
    ...(sys().learning ? [["learning", "learn", "Learning"]] : []),
    ["logs", "logs", "Logs"],
    ["system", "system", "System"],
  ]
    .map(
      ([id, i, title]) =>
        `<a href="#${id}" ${state.tab === id ? 'aria-current="page"' : ""}>${icon(i, 17)}${title}${id === "reviews" && n ? `<b>${n}</b>` : ""}</a>`,
    )
    .join("");
  if (before)
    $$("nav a")
      .find((a) => a.hash === before)
      ?.focus({ preventScroll: true });
  const live = state.index?.online;
  $("#connection").className = live ? "live" : "";
  $("#connection span").textContent = live ? "Bridge online" : state.index ? "Bridge offline" : "Connecting";
  $("#connection").title = "Local bridge listener · View system details";
}
function rail() {
  if (!state.index) return;
  const f = state.filter,
    q = state.query.trim().toLowerCase();
  const recent = state.index.turns.filter((r) => {
    if (f === "archive") return false;
    if (
      (f === "flagged" && !r.flagged) ||
      (f === "tools" && !r.tools.length) ||
      (f === "missing" && r.state === "complete") ||
      (f === "audio" && !Object.keys(r.audio).length)
    )
      return false;
    return (
      !q ||
      [r.speech, r.reply, ...r.tools.map((t) => t.name), r.review.evidence, r.review.capability].some((s) =>
        s?.toLowerCase().includes(q),
      )
    );
  });
  const unique = new Set(recent.map((r) => r.id));
  state.rows = [...recent, ...state.old.filter((r) => !unique.has(r.id))];
  const selected = $("#filter").selectedOptions[0];
  $(".filter").classList.toggle("active", f !== "all");
  $("#scope").innerHTML =
    f !== "all"
      ? `<button class="scope" data-action="clear-filter">${esc(selected.text)} ${icon("close", 13)}</button>`
      : "";
  $("#total").textContent = state.rows.length + (state.historyMore ? "+" : "");
  let group = "",
    content = "";
  for (const r of state.rows) {
    const d = dateTitle(r.started);
    if (group !== d) {
      group = d;
      content += `<h2 class="date">${esc(d)}<span></span></h2>`;
    }
    const topic = r.tools?.[0];
    const topicText = topic
      ? topic.topic && topic.topic !== "other"
        ? pretty(topic.topic)
        : toolTitle(topic.name)
      : r.archived
        ? "Text archive"
        : r.followup
          ? "Follow-up"
          : "Wake";
    const title = r.speech.trim() || (r.outcome === "pending" ? "Capturing request…" : "No input transcript");
    content += `<button class="row ${r.id === state.selection ? "selected" : ""}" data-turn="${esc(r.id)}" ${r.id === state.selection ? 'aria-current="true"' : ""}>
      <span class="rowmeta"><time>${esc(hms(r.started))}</time><span class="rowtags">
      ${noteSummary(r.id)?.open ? icon("comment", 15) : ""}
      ${Object.keys(r.audio || {}).length ? icon("wave", 15) : ""}
      ${shipped(r) ? `<span class="shipped">${esc(repairLabel(r))}</span>` : r.flagged ? `<span class="opportunity">${icon("spark", 14)} Review</span>` : esc(topicText)}</span></span>
      <span class="preview ${!r.speech.trim() ? "missing" : ""}">${esc(title)}</span>
    </button>`;
  }
  if (state.historyMore)
    content += `<button data-action="more" class="next-page" ${state.historyPending ? "disabled" : ""}>Load older transcripts ${icon("down", 14)}</button>`;
  if (state.historyError)
    content += '<button class="next-page" data-action="older-retry">Retry loading history</button>';
  if (!state.rows.length)
    content += `<div class="blank">${state.historyPending ? "Searching…" : q ? "No matching transcripts." : "No turns in this view."}${f !== "all" || q ? '<button class="link" data-action="reset">Show all</button>' : ""}</div>`;
  const el = $("#inbox");
  if (el.innerHTML !== content) {
    const focused = document.activeElement?.dataset.turn;
    el.innerHTML = content;
    if (focused)
      $$(".row")
        .find((e) => e.dataset.turn === focused)
        ?.focus({ preventScroll: true });
  }
  $("#retention").innerHTML =
    `${icon("lock", 15)} <span>${sys().permanent ? "Text kept indefinitely" : "Private history"} · ${sys().hours}h traces</span>`;
}
async function older(more = false) {
  const seq = ++state.historySeq;
  state.historyError = false;
  if (!more) {
    state.old = [];
    state.historyMore = false;
  }
  if (!sys().permanent || !["archive", "all"].includes(state.filter)) {
    state.historyPending = false;
    rail();
    return;
  }
  state.historyPending = true;
  rail();
  try {
    const data = await jsonAt("history?offset=" + state.old.length, state.query.trim());
    if (seq !== state.historySeq) return;
    state.old.push(...data.rows);
    state.historyMore = data.more;
  } catch {
    if (seq === state.historySeq) state.historyError = true;
  } finally {
    if (seq === state.historySeq) {
      state.historyPending = false;
      rail();
      if (!state.current && !state.selection && state.rows.length && state.tab === "conversations")
        openTurn(state.rows[0].id);
    }
  }
}

function jsonFold(title, obj, open = false) {
  return `<details class="jsonfold" ${open ? "open" : ""}><summary>${esc(title)} ${icon("down", 15)}</summary>${pre(obj)}</details>`;
}
function webSources(calls) {
  const urls = new Set();
  for (const c of calls || []) {
    if (c.name !== "web.sources" || c.layer !== "catalog" || c.result?.status !== "ok") continue;
    if (!Array.isArray(c.result.sources)) continue;
    for (const raw of c.result.sources.slice(0, 4)) {
      if (typeof raw !== "string" || raw.length > 700 || !/^https:\/\/[a-z0-9.-]+(?:[/?]|$)/.test(raw)) continue;
      try {
        const url = new URL(raw);
        if (!/^(?:[a-z0-9-]+\.)+[a-z]{2,24}$/.test(url.hostname) ||
          /\.(local|internal|localhost|lan|home|arpa|ts\.net|onion|invalid)$/.test(url.hostname) ||
          url.protocol !== "https:" || url.port) continue;
        if (url.username || url.password) continue;
        urls.add(url.href);
      } catch {
        continue;
      }
    }
  }
  if (!urls.size) return "";
  return '<div class="web-sources" aria-label="Sources for this answer"><span>Sources</span>' +
    [...urls].slice(0, 4).map((href, idx) =>
      '<a class="link" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer" href="' +
      esc(href) + '">' + (idx + 1) + '. ' + esc(new URL(href).hostname.replace(/^www\./, "")) +
      ' ' + icon("link", 12) + '</a>'
    ).join("") + '</div>';
}

function callsHtml(list) {
  if (!list?.length) return "";
  const groups = [];
  for (const call of list) {
    if (call.combined_plan && call.layer === "adapter") {
      const model = groups.find((g) =>
        g[0]?.combined_plan && g[0].layer === "model" && g[0].name === call.name);
      if (model) {
        model.push(call);
        continue;
      }
    }
    if (call.layer === "model" || call.combined_plan || !groups.length) groups.push([]);
    groups.at(-1).push(call);
  }
  return groups
    .map((group) => {
      const c = group[0];
      const action = c.arguments?.action || c.arguments?.topic;
      const extra = typeof action === "string" ? " · " + pretty(action) : "";
      const outcome = c.result?.status || c.state;
      const timing = duration(c.start_ms ?? c.at_ms, c.end_ms);
      return `<details class="call">
    <summary>${icon(c.name === "music" ? "music" : c.name === "timer" ? "timer" : "tool", 17)}
      <strong>${esc(toolTitle(c.name) + extra)}</strong>
      <span class="state ${["ok", "sent", "returned"].includes(outcome) ? "ok" : ""}">${esc(label(outcome))}</span>
      <span class="mono">${short(timing)}</span>${icon("down", 14)}</summary>
      ${group
        .map(
          (g) => `<div class="call-stage">
       <div class="meta">${esc(g.layer === "model" ? "Model request" : g.layer === "adapter" ? "Home Assistant adapter" : pretty(g.layer))} · ${esc(g.name)}<span>${short(duration(g.start_ms ?? g.at_ms, g.end_ms))}</span></div>
       <div class="payloads"><div><h4>Arguments</h4>${pre(g.arguments ?? null)}</div>
       <div><h4>Result</h4>${pre(g.result ?? { state: g.state })}</div></div></div>`,
        )
        .join("")}
    </details>`;
    })
    .join("");
}
const duration = (a, b) => (Number.isFinite(a) && Number.isFinite(b) && b >= a ? b - a : null);
function speech(who, text, side, audio, warning) {
  const jarvis = side === "out";
  return `<div class="person">
  <span class="avatar ${side}">${jarvis ? icon("wave", 20) : icon("person", 19)}</span>
  <div class="utterance"><div class="speaker">${esc(who)}${warning ? `<small>${esc(warning)}</small>` : ""}</div>
   <p class="${!jarvis ? "prompt" : ""} ${!text ? "missing" : ""}">${esc(text || (jarvis ? "No reply transcript available." : "No usable speech transcript."))}</p>
   ${audio ? `<div class="player ${side}" data-audio="${side}" aria-label="${jarvis ? "Bridge reply" : "Microphone input"}"><span>Loading recording…</span></div>` : ""}
  </div></div>`;
}
function timing(d) {
  const t = d.times_ms || {},
    end = t.last_write ?? t.first_write;
  const latency = duration(t.input_end, t.first_write);
  const spans = [
    ["Speech input", t.first_input, t.input_end, "input"],
    ["Follow-up check", t.gate_start, t.gate_keep, "gate"],
    [
      t.skill_start ? "Caption & match" : "Response wait",
      t.gate_keep ?? t.submitted,
      t.skill_start ?? t.first_delta,
      "model",
    ],
    ["Skill check", t.skill_start, t.skill_end, "tool"],
    ...(d.calls || [])
      .filter((c) => c.layer === "model")
      .map((c) => [toolTitle(c.name), c.start_ms ?? c.at_ms, c.end_ms, "tool"]),
    ["Audio transfer", t.first_write, t.last_write, "output"],
  ].filter(([, a, b]) => duration(a, b) !== null);
  if (!spans.length) return "";
  const max = Math.max(1, end || 0, ...spans.map((s) => s[2]));
  const tick = (v) => (v ? `${((max * v) / 1000).toFixed(1)}s` : "0");
  return `<section class="timing"><div class="section-title"><h3>${icon("chart", 19)} Timing</h3>
    <span class="sub">${latency !== null ? `<span class="latency">${short(latency)}</span> to first audio` : "First audio unavailable"}</span></div>
    <div class="waterfall" role="img" aria-label="Time from turn start, overlapping intervals">
    ${spans.map(([name, a, b, theme]) => `<div class="lane"><span>${esc(name)}</span><div class="track"><i class="${theme}" data-start="${(a / max) * 100}" data-width="${((b - a) / max) * 100}"></i></div><time>${short(b - a)}</time></div>`).join("")}
    <div class="lane axis"><div>${[0, 0.25, 0.5, 0.75, 1].map((v) => `<span>${tick(v)}</span>`).join("")}</div></div>
    </div>
    <p class="explain">First audio measures the end of speech to the first reply chunk sent to Home Assistant. Intervals can overlap.</p>
    <details class="events"><summary>${icon("logs", 16)} All events ${icon("down", 14)}</summary>
    <div>${eventsHtml(d)}</div></details>
   </section>`;
}
function eventsHtml(d) {
  let rows = Object.entries(d.times_ms || {}).map(([name, ms]) => ({ name, ms, kind: "Bridge" }));
  for (const { event, ms, ...rest } of d.events || [])
    rows.push({ ms, name: event, kind: "Session", data: rest });
  for (const c of d.calls || [])
    rows.push({ ms: c.at_ms ?? c.start_ms, name: c.name, kind: pretty(c.layer), data: c });
  if (d.review_request)
    rows.push(
      { ms: d.review_request.start_ms, name: "Assessment started", kind: "Review", data: d.review_request },
      { ms: d.review_request.end_ms, name: "Assessment returned", kind: "Review", data: d.assessment },
    );
  return rows
    .sort((a, b) => a.ms - b.ms)
    .map((row) => {
      const el = `<time>${short(row.ms)}</time><small>${esc(row.kind)}</small><span>${esc(pretty(row.name))}</span>`;
      return row.data && Object.keys(row.data).length
        ? `<details><summary>${el}${icon("down", 14)}</summary>${pre(row.data)}</details>`
        : `<div>${el}</div>`;
    })
    .join("");
}
// Drafts and retry IDs live only in this tab. Never send a draft during navigation.
const drafts = new Map(),
  writing = new Set(),
  feedbackErrors = new Map();
const noteSummary = (id) => state.index?.feedback?.find((item) => item.case === id);
function commentsHtml(t) {
  if (!t.feedback) return "";
  const key = t.record.id,
    draft = drafts.get(key),
    busy = writing.has(key),
    error = feedbackErrors.get(key);
  const cards = t.feedback
    .map(
      (n) => `<article class="owner-comment">
    <div class="comment-line"><span class="comment-status ${n.resolved ? "resolved" : ""}">${icon(n.resolved ? "check" : "clock", 14)}${n.resolved ? "Resolved" : "Queued for review"}</span>
      <time title="${esc(day(n.at))}">${esc(dateTitle(n.at))} · ${esc(hm(n.at))}</time></div>
    <p dir="auto">${esc(n.text)}</p>
    <div class="comment-actions">
      <button class="link" data-comment="${n.resolved ? "reopen" : "resolve"}" data-id="${esc(n.id)}" ${busy ? "disabled" : ""}>${n.resolved ? "Reopen" : "Resolve"}</button>
      <button class="link remove" data-comment="delete" data-id="${esc(n.id)}" ${busy ? "disabled" : ""}>Delete</button>
    </div>
  </article>`,
    )
    .reverse()
    .join("");
  return `<section class="comments" aria-labelledby="comment-label" data-key="${esc(key)}">
    <h3><label id="comment-label" for="comment-text">${icon("comment", 18)} Comment for the agent</label></h3>
    <textarea id="comment-text" autocomplete="off" maxlength="2000" rows="3" spellcheck="false" dir="auto" aria-describedby="comment-help" placeholder="What should Jarvis do differently?" ${busy ? "readonly" : ""}>${esc(draft?.text || "")}</textarea>
    <div class="comment-line">
      <span id="comment-help">${icon("lock", 13)} Private</span>
      <button class="queue" data-comment="add" ${busy || !draft?.text.trim() ? "disabled" : ""}>${busy ? "Saving…" : "Queue for review"} ${icon("right", 15)}</button>
    </div>
    <p class="comment-error" role="alert" ${!error ? "hidden" : ""}>${esc(error)}</p>
    ${cards}
  </section>`;
}
function changeDraft(input) {
  const key = input.closest(".comments").dataset.key;
  if (writing.has(key)) return;
  if (input.value) drafts.set(key, { id: crypto.randomUUID().replaceAll("-", ""), text: input.value });
  else drafts.delete(key);
  input.closest(".comments").querySelector(".queue").disabled = !input.value.trim();
  feedbackErrors.delete(key);
  $(".comment-error").hidden = true;
}
async function submitComment(button) {
  const key = button.closest(".comments").dataset.key;
  if (writing.has(key) || state.current?.record.id !== key || state.selection !== key) return;
  const action = button.dataset.comment,
    draft = drafts.get(key);
  if (action === "add" && !draft?.text.trim()) return;
  if (action === "delete" && !window.confirm("Delete this comment from the turn and the review queue?"))
    return;
  const payload = action === "add" ? { action, ...draft } : { action, id: button.dataset.id };
  writing.add(key);
  feedbackErrors.delete(key);
  $("#comment-text").readOnly = true;
  $$(".comments button").forEach((b) => (b.disabled = true));
  button.textContent = "Saving…";
  try {
    const r = await fetch("/api/turn/" + key + "/comments", {
      method: "POST",
      cache: "no-store",
      redirect: "error",
      credentials: "omit",
      headers: { "Content-Type": "application/json", "X-Jarvis-Console": "1" },
      body: JSON.stringify(payload),
    });
    if (!r.ok) throw new Error(String(r.status));
    const data = await r.json();
    if (action === "add") drafts.delete(key);
    state.index.feedback = data.index;
    if (state.current?.record.id === key) {
      state.current.feedback = data.feedback;
      state.current.noteRevision = JSON.stringify(noteSummary(key));
    }
    navigation();
    rail();
    if (state.tab === "reviews") reviews();
    tell(
      {
        add: "Comment queued for review.",
        resolve: "Comment resolved.",
        reopen: "Comment queued again.",
        delete: "Comment deleted.",
      }[action],
    );
  } catch (err) {
    feedbackErrors.set(
      key,
      err.message === "400"
        ? "Check the comment. Use plain text up to 2,000 characters. Each turn holds 64 comments."
        : "Couldn’t confirm the change. Check your connection and retry.",
    );
  } finally {
    writing.delete(key);
    if (state.current?.record.id === key && $(".comments")?.dataset.key === key) {
      $(".comments").outerHTML = commentsHtml(state.current);
      const focus =
        action === "add" && !feedbackErrors.has(key) ? $(".owner-comment .link") : $("#comment-text");
      focus?.focus({ preventScroll: true });
    }
  }
}
function commentQueue() {
  const items = state.index.feedback || [];
  if (!items.length) return "";
  const card = (item) => {
    const row = state.index.turns.find((t) => t.id === item.case);
    return `<button class="review-card comment-card" data-turn="${esc(item.case)}">
     <div class="review-topic"><span class="badge ${item.open ? "purple" : "gray"}">${icon(item.open ? "comment" : "check", 14)}${item.open ? number(item.open, "open comment") : "Resolved"}</span>
       <time>${esc(dateTitle(item.started))} · ${esc(hms(item.started))}</time></div>
     <div class="review-words"><strong>${esc(item.preview)}${item.preview?.length === 180 ? "…" : ""}</strong>
       <p>${esc(row ? row.speech || row.reply || "No input transcript" : "Earlier conversation")}</p></div>
     ${icon("next")}
    </button>`;
  };
  const resolved = items.filter((i) => !i.open),
    open = items.filter((i) => i.open);
  return `<section class="review-group comment-group">
    <h2>Your comments</h2>${open.map(card).join("")}
    ${resolved.length ? `<details><summary>Resolved (${resolved.length})</summary>${resolved.map(card).join("")}</details>` : ""}
    </section>`;
}

function assessmentHtml(r, d) {
  if (r.archived) return "";
  const a = r.review,
    code = relevant(r);
  const why = {
    insufficient_input:
      "The automatic reviewer skipped this turn because the input transcript was empty or incomplete.",
    pending: "The reviewer is still processing this exchange.",
    unavailable: "The review did not complete. There is no verdict for this turn.",
    not_assessed: "No review is on file for this turn.",
    excluded: "This exchange was excluded from review.",
  };
  const time = duration(d.review_request?.start_ms, d.review_request?.end_ms);
  const previous = d.review_request?.previous_id;
  const next = state.index.turns.find(
    (o) => o.session === d.session && o.sequence === d.sequence + 1 && o.followup,
  );
  return `<section class="assessment">
   <div class="section-title"><h3>${icon("spark", 18)} Agent review</h3>
   <button data-action="system" class="info" title="How the reviewer works" aria-label="How the reviewer works">${icon("circle", 16)}</button></div>
   <div class="verdict">${badge(r)}</div>
   ${a.confidence ? `<div class="scope-line">${esc(pretty(a.capability))} <b>·</b> ${esc(pretty(a.confidence))} confidence</div>` : ""}
   <p>${esc(a.evidence || why[code])}</p>
   ${a.expected ? `<h4>Suggested behavior</h4><p>${esc(a.expected)}</p>` : ""}
   ${a.test ? `<h4>Proposed test</h4><p>${esc(a.test)}</p>` : ""}
   ${repairSummary(r)}
   ${r.flagged && next ? `<button class="link" data-turn="${esc(next.id)}">Check the next turn ${icon("right", 14)}</button>` : ""}
   ${previous && state.index.turns.some((t) => t.id === previous) ? `<button class="link" data-turn="${esc(previous)}">Previous turn used ${icon("right", 14)}</button>` : ""}
   ${d.review_request ? `<button class="link" data-action="evidence">Review input ${time !== null ? " · " + short(time) : ""} ${icon("code", 15)}</button>` : ""}
  </section>`;
}
function facts(rows) {
  return `<dl>${rows
    .filter(([, v]) => v !== undefined && v !== null && v !== "")
    .map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`)
    .join("")}</dl>`;
}
function turnFacts(t, r) {
  const d = t.record;
  return `<section class="turn-facts"><h3>Turn details</h3>
 ${facts([
   ["Room", d.voice_area || sys().title],
   ["Source", d.followup ? "Follow-up" : "Wake word"],
   ["Delivery", label(d.outcome)],
   [
     "Learning",
     d.learning?.path
       ? d.learning.path === "model"
         ? d.learning.status === "ok"
           ? "Standard · verified"
           : "Standard · check required"
         : pretty(d.learning.path) + " · " + pretty(d.learning.status)
       : null,
   ],
   ["Voice model", d.model],
   ["Transcription", d.user.model],
   ["ASR retry", d.user.source === "backup" ? "Used" : null],
   ["Socket", d.socket_reused === undefined ? null : d.socket_reused ? "Reused" : "New"],
   ["Reviewer", d.review_request?.model],
   ["Error", d.failure],
 ])}
 ${r.signals?.length ? `<div class="signals">${r.signals.map((signal) => `<span>${esc(signal)}</span>`).join("")}</div>` : ""}
 ${d.learning && sys().learning ? '<a class="link" href="#learning">View learning history</a><br>' : ""}
 <button class="link" data-action="raw">${icon("code", 16)} View raw ${t.archived ? "transcript" : "record"}</button>
 </section>`;
}

function renderTurn(t) {
  const d = t.record;
  const r = state.index.turns.find((row) => row.id === d.id) || { ...d, archived: true };
  const session = (r.archived ? state.rows : state.index.turns)
    .filter((row) => row.session === d.session)
    .slice()
    .reverse();
  const i = session.findIndex((row) => row.id === d.id);
  const reply = d.assistant
    .map((p) => p.text)
    .join(" ")
    .trim();
  const both = t.audio.in && t.audio.out;
  const audioCopy = t.archived
    ? t.missing
      ? "The trace expired without a saved transcript."
      : "The transcript remains. Audio and diagnostics expired."
    : both
      ? ""
      : t.audio.in
        ? "No reply recording is available."
        : t.audio.out
          ? "No input recording is available."
          : new Date(d.started) < new Date(sys().started_at)
            ? "Recording was off for this turn."
            : "No recording is available for this turn.";
  const details = t.expires
    ? `Trace expires ${fmt(t.expires * 1000, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}.`
    : "";
  $("#detail").innerHTML = `
 <header class="turn-header">
  <button class="mobile-back" data-action="list">${icon("previous")} History</button>
  <div class="location">${icon("device", 19)}<strong>${esc(d.voice_area || sys().title)}</strong><span>/</span>${d.followup ? "Follow-up" : "Wake word"}</div>
  <div class="stepper">${
    !r.archived && session.length > 1
      ? `<span>Turn ${i + 1} of ${session.length}</span>
   ${btn("prev", "previous", "Previous turn", i > 0 ? `data-turn="${session[i - 1].id}"` : "disabled")}
   ${btn("next", "next", "Next turn", i >= 0 && i + 1 < session.length ? `data-turn="${session[i + 1].id}"` : "disabled")}`
      : ""
  }
  </div>
 </header>
 <div class="cols">
  <div class="primary">
   <section class="exchange">
    <div class="section-title"><h2>${esc(hms(d.started))}</h2><span class="date-span">${esc(fmt(d.started, { weekday: "short", month: "short", day: "numeric", year: "numeric" }))}</span>
      ${btn("copy-link", "link", "Copy private turn link")}</div>
    ${speech("Speaker", d.user.text, "in", t.audio.in, d.user.state !== "complete" ? pretty(d.user.state) : "")}
    ${callsHtml(d.calls)}
    ${speech("Jarvis", reply, "out", t.audio.out, d.assistant.some((a) => a.state === "partial") ? "Partial" : d.outcome && d.outcome !== "answer_written" ? label(d.outcome) : "")}
    ${webSources(d.calls)}
    <div class="retention">${icon("clock", 15)}<span>${esc(audioCopy)} ${esc(details)}</span>${t.feedback ? `<button class="link jump-comment" data-action="comment">${icon("comment", 16)} Comment</button>` : ""}</div>
   </section>
   ${t.archived ? "" : timing(d)}
  </div><aside class="inspector">${assessmentHtml(r, d)}${commentsHtml(t)}${turnFacts(t, r)}</aside>
 </div>`;
  $$(".track i").forEach((el) => {
    el.style.setProperty("--start", el.dataset.start + "%");
    el.style.setProperty("--width", el.dataset.width + "%");
  });
  $$(".player").forEach((el) => loadAudio(el, d.id, el.dataset.audio));
}
function releaseMedia() {
  for (const { player, url, observer } of state.media) {
    player.pause();
    player.removeAttribute("src");
    player.load();
    URL.revokeObjectURL(url);
    observer.disconnect();
  }
  state.media = [];
}
const playerClock = (n) =>
  Number.isFinite(n) ? `${Math.floor(n / 60)}:${String(Math.floor(n % 60)).padStart(2, "0")}` : "–:––";
function drawWave(canvas, buffer, progress) {
  const rect = canvas.getBoundingClientRect(),
    scale = devicePixelRatio || 1;
  if (rect.width < 1) return;
  canvas.width = Math.round(rect.width * scale);
  canvas.height = Math.round(rect.height * scale);
  const ctx = canvas.getContext("2d"),
    samples = new Int16Array(buffer, 44);
  ctx.scale(scale, scale);
  const count = Math.max(1, Math.floor(rect.width / 4)),
    step = samples.length / count;
  const bars = Array.from({ length: count }, (_, i) => {
    let peak = 0;
    for (let j = Math.floor(i * step); j < Math.floor((i + 1) * step); j++)
      peak = Math.max(peak, Math.abs(samples[j]));
    return peak;
  });
  const peak = Math.max(1, ...bars);
  const style = getComputedStyle(canvas);
  const played = style.getPropertyValue("--played"),
    rest = style.getPropertyValue("--rest");
  for (let i = 0; i < count; i++) {
    const h = Math.max(2, (rect.height - 3) * Math.sqrt(bars[i] / peak));
    ctx.fillStyle = i / count < progress ? played : rest;
    ctx.fillRect((i * rect.width) / count + 1, (rect.height - h) / 2, 2.25, h);
  }
}
async function loadAudio(box, id, side) {
  try {
    const res = await fetch(`/api/audio/${id}/${side}`, {
      headers: { "X-Jarvis-Console": "1" },
      redirect: "error",
      credentials: "omit",
      cache: "no-store",
    });
    if (!res.ok) throw new Error();
    const buffer = await res.arrayBuffer();
    if (!box.isConnected || state.selection !== id) return;
    const who = side === "in" ? "microphone input" : "reply";
    const player = new Audio(),
      url = URL.createObjectURL(new Blob([buffer], { type: "audio/wav" }));
    const name = `turn-${id}-${side}.wav`;
    box.innerHTML = `<button class="play" aria-label="Play ${who}">${icon("play", 16)}</button>
     <div class="wave"><canvas></canvas><input type="range" min="0" max="1000" value="0" aria-label="Seek in ${who}"></div>
     <time></time><a class="download" title="Save a separate copy of the WAV" aria-label="Download ${who} WAV" download="${name}">${icon("save", 15)}</a>`;
    const canvas = box.querySelector("canvas"),
      range = box.querySelector("input"),
      button = box.querySelector("button"),
      clock = box.querySelector("time");
    box.querySelector("a").href = url;
    const update = () => {
      const seconds = Number.isFinite(player.duration)
        ? player.duration
        : (buffer.byteLength - 44) / (side === "in" ? 32000 : 48000);
      const p = Math.min(1, player.currentTime / seconds);
      button.innerHTML = icon(player.paused ? "play" : "pause", 16);
      button.setAttribute("aria-label", `${player.paused ? "Play" : "Pause"} ${who}`);
      clock.textContent =
        player.currentTime > 0 && !player.ended ? playerClock(player.currentTime) : playerClock(seconds);
      range.value = Math.round(p * 1000);
      range.setAttribute("aria-valuetext", playerClock(player.currentTime) + " of " + playerClock(seconds));
      drawWave(canvas, buffer, p);
    };
    const observer = new ResizeObserver(update);
    observer.observe(canvas);
    state.media.push({ player, url, observer });
    for (const event of ["loadedmetadata", "play", "pause", "timeupdate", "ended", "seeked"])
      player.addEventListener(event, update);
    button.onclick = async () => {
      if (!player.paused) {
        player.pause();
        return;
      }
      for (const m of state.media) if (m.player !== player) m.player.pause();
      if (player.ended) player.currentTime = 0;
      try {
        await player.play();
      } catch {
        notice("This browser could not play the WAV. You can still download it.");
      }
    };
    range.oninput = () => {
      if (Number.isFinite(player.duration)) {
        player.currentTime = (Number(range.value) * player.duration) / 1000;
        update();
      }
    };
    player.src = url;
    update();
  } catch {
    box.textContent = "This recording is unavailable. Refresh to check again.";
  }
}

function empty(text) {
  $("#detail").innerHTML =
    `<button class="mobile-back" data-action="list">${icon("previous")} History</button><p class="blank">${esc(text)}</p>`;
}
async function openTurn(id, focus = false, force = false) {
  if (state.tab !== "conversations" || !id) return;
  const row = state.index.turns.find((r) => r.id === id);
  const revision = JSON.stringify([row?.revision || "archive", row?.audio]);
  if (
    !force &&
    state.current &&
    state.selection === id &&
    state.revision === revision &&
    state.current.feedback &&
    state.current.noteRevision !== JSON.stringify(noteSummary(id))
  ) {
    const current = state.current;
    const t = await jsonAt("turn/" + id).catch(() => null);
    if (current !== state.current) return;
    if (t && !writing.has(id) && t.feedback) {
      current.feedback = t.feedback;
      current.noteRevision = JSON.stringify(noteSummary(id));
      if (document.activeElement !== $("#comment-text") && $(".comments")) {
        $(".comments").outerHTML = commentsHtml(current);
      } else {
        current.noteRevision = null;
      }
    }
  }
  if (!force && state.current && state.selection === id && state.revision === revision) {
    if (focus) document.body.classList.add("reading");
    return;
  }
  const seq = ++state.version;
  const fresh = state.selection !== id;
  const scroll = $("#detail").scrollTop;
  const details = $$("#detail details").map((e) => e.open);
  releaseMedia();
  clearTimeout(state.expires);
  state.selection = id;
  state.revision = revision;
  state.current = null;
  if (fresh) empty("Loading exchange…");
  if (focus) document.body.classList.add("reading");
  rail();
  try {
    const t = await jsonAt("turn/" + id);
    if (seq !== state.version) return;
    const editor = !fresh && document.activeElement === $("#comment-text") ? $("#comment-text") : null;
    state.current = t;
    t.noteRevision = JSON.stringify(noteSummary(id));
    renderTurn(t);
    if (editor && $("#comment-text")) {
      $("#comment-text").focus({ preventScroll: true });
      $("#comment-text").setSelectionRange(editor.selectionStart, editor.selectionEnd);
    }
    if (!fresh)
      $$("#detail details").forEach((el, i) => {
        el.open = !!details[i];
      });
    $("#detail").scrollTop = fresh ? 0 : scroll;
    if (t.expires) {
      state.expires = setTimeout(
        () => {
          if (state.selection === id && state.current === t) {
            releaseMedia();
            $("#inspect").close();
            state.current = null;
            empty("Trace expired. Checking the text archive…");
            refresh();
          }
        },
        Math.max(0, t.expires * 1000 - Date.now()) + 150,
      );
    }
    if (focus) {
      $("#detail").focus({ preventScroll: true });
      $(".selected")?.scrollIntoView({ block: "nearest" });
    }
  } catch {
    if (seq === state.version) empty("This turn is no longer available. Choose a turn from History.");
  }
}

function pageHeader(kicker, title, body) {
  return `<div class="page-header"><div class="kicker">${esc(kicker)}</div><h1>${esc(title)}</h1><p>${esc(body)}</p></div>`;
}
function filters(name, items, current) {
  return `<div class="segments">${items.map(([k, v]) => `<button data-${name}="${k}" aria-pressed="${current === k}">${esc(v)}</button>`).join("")}</div>`;
}
// Learning is an owner view of past decisions. There is no device action endpoint.
let lessonSequence = 0,
  library = null,
  lessonFilter = "all",
  savingLesson = false;
const savedDuration = (ms) => (ms === null ? "—" : (ms < 0 ? "−" : "") + short(Math.abs(ms)));
const skillState = (s) => (s.paused ? "Paused" : s.issue ? "Needs review" : "Ready");
const learningLink = (turn, caption) =>
  `<button class="link" data-turn="${esc(turn)}">${esc(caption)} ${icon("right", 14)}</button>`;

function lessonControls(item, noun) {
  if (!library.editable) return "";
  return `<div class="lesson-controls">
    <button data-lesson="${item.paused ? "resume" : "pause"}" data-sid="${esc(item.id)}">${icon(item.paused ? "play" : "pause", 13)} ${item.paused ? "Resume" : "Pause"} ${noun}</button>
    <button data-lesson="forget" data-sid="${esc(item.id)}">Forget</button></div>`;
}

function comparison(s) {
  const peak = Math.max(1, s.first_ms || 0, s.repeat_ms || 0);
  const bar = (text, ms, color) =>
    `<div class="measured ${color}"><span>${text}</span>
     <svg viewBox="0 0 100 5" preserveAspectRatio="none" aria-hidden="true">
     <rect class="rail-line" width="100" height="5" rx="2"/>
     ${ms === null ? "" : `<rect width="${(100 * ms) / peak}" height="5" rx="2" fill="currentColor"/>`}</svg>
     <strong>${ms === null ? "—" : short(ms)}</strong></div>`;
  return `<div class="compare" title="End of speech to start of the action">
    ${bar("First", s.first_ms, "before")}${bar("Repeat", s.repeat_ms, "after")}</div>`;
}

function lessonRow(s, expanded) {
  const stateLabel = skillState(s);
  const date = s.validated * 1000;
  const failure =
    {
      correction: "You corrected the last action.",
      changed: "The current device group differs from the verified one.",
      expired: "This skill needs a recent confirmation.",
      partial: "Only part of the last command was confirmed.",
      interrupted: "The last request was interrupted.",
    }[s.issue] || "Home Assistant could not verify the full action.";
  const history = s.recent
    .map(
      (a) =>
        `<li><button data-turn="${esc(a.turn)}">${esc(dateTitle(a.ts * 1000))} · ${hm(a.ts * 1000)} ${icon("right", 13)}</button>
       <span>${a.path === "model" ? "Standard" : a.rounds === 0 ? "Direct" : "Direct · draft started"}</span>
       <span>${a.ok ? "Verified" : esc(pretty(a.reason))}</span>
       <strong>${short(a.action_ms)}</strong></li>`,
    )
    .join("");
  return `<details class="lesson" data-plan="${esc(s.id)}" ${expanded ? "open" : ""}>
    <summary>
      <div class="lesson-name"><span class="object-glyph">${icon(s.kind === "light" ? "bulb" : s.kind === "tv" ? "system" : s.kind === "routine" ? "relation" : "blind", 21)}</span>
      <div><strong>${esc(s.phrase)}</strong><small>From ${esc(s.area)} · ${number(s.targets, "device")}</small></div></div>
      <div class="result-stat"><span class="badge ${s.paused ? "gray" : s.issue ? "amber" : "green"}">${esc(stateLabel)}</span>
      <small>${s.success} of ${s.attempts} verified</small></div>
      ${comparison(s)}
      <span class="expand-icon">${icon("down", 16)}</span>
    </summary>
    <div class="lesson-info">
      ${s.issue ? `<p class="lesson-warning">${icon("warn", 16)} ${esc(failure)} Jarvis will use normal conversation until it verifies a new request.</p>` : ""}
      <div class="receipt-grid">
        <div><h3>How it works</h3>
          <p>From ${esc(s.area)}, Jarvis checks the same ${number(s.targets, "device")} before acting. A rising tone follows a verified result.</p>
          ${s.inverse ? `<p>For the opposite action, say “${esc(s.inverse)}.”</p>` : s.kind === "tv" ? "<p>The previous TV app cannot be restored automatically.</p>" : "<p>All steps must match. A different setting or target goes through normal conversation.</p>"}
          ${learningLink(s.first, "First verified turn")}
        </div>
        <div><h3>Last verified</h3><p>${esc(day(date))} at ${hm(date)}</p>
          <p>${number(s.fast, "direct repeat")} · ${s.no_generation} without a generated answer</p>
          <p>${s.repeat_ms === null ? "Waiting for a direct repeat." : `Estimated time saved · ${savedDuration(s.saved_ms)}`}</p>
        </div>
      </div>
      <h3>Recent attempts</h3><ul class="lesson-history">${history}</ul>
      ${lessonControls(s, "skill")}
    </div>
  </details>`;
}

function renderLearning() {
  if (!library || state.tab !== "learning") return;
  const { skills, relations, expiry_days } = library;
  const page = $("#page"),
    expanded = new Set($$(".lesson[open]").map((e) => e.dataset.plan));
  const flagged = skills.filter((s) => s.issue && !s.paused);
  const ready = skills.filter((s) => !s.issue && !s.paused);
  const paused = skills.filter((s) => s.paused);
  const selected = { all: skills, issue: flagged, paused }[lessonFilter] || skills;
  const sum = (k) => skills.reduce((n, s) => n + (s[k] || 0), 0);
  const estimated = skills.some((s) => s.saved_ms !== null) ? savedDuration(sum("saved_ms")) : "—";
  const expense = skills.some((s) => s.saved_tokens !== null)
    ? sum("saved_tokens").toLocaleString("en-US")
    : "—";
  const priced = skills.filter((s) => Number.isFinite(s.saved_usd));
  const knownCosts =
    priced.length && priced.reduce((n, s) => n + s.no_generation, 0) === sum("no_generation");
  const savedCost = knownCosts
    ? new Intl.NumberFormat("en-US", {
        style: "currency",
        currency: "USD",
        maximumFractionDigits: 4,
      }).format(sum("saved_usd"))
    : "";
  const counts = [
    [
      "Ready skills",
      ready.length,
      skills.length ? `${skills.length} learned in total` : "Awaiting a first action",
    ],
    ["Direct repeats", sum("fast"), `${sum("no_generation")} without a generated reply`],
    ["Time saved", estimated, "Estimated across repeats"],
    ["Tokens avoided", expense, savedCost ? "Est. " + savedCost + " saved" : "Estimated from first turns"],
  ];
  const links = relations
    .map(
      (f) => `<div class="lesson-fact">
    <div><span class="object-glyph">${icon("relation", 20)}</span>
      <div><strong>“The hallway outside” ${icon("right", 15)} ${esc(f.hall)}</strong>
      <small>Lights requested from ${esc(f.area)}${f.paused ? " · Paused" : ""}</small></div>
    </div>
    ${learningLink(f.evidence, "Source")} ${lessonControls(f, "fact")}</div>`,
    )
    .join("");
  const focus = document.activeElement;
  const offset = page.scrollTop;
  const key = focus?.closest(".lesson")?.dataset.plan;
  page.innerHTML = `<div class="section-page workbook">
    ${pageHeader("Household memory", "Learning", "What Jarvis has verified, when it can act directly and how much faster repeat requests are.")}
    <dl class="lesson-metrics">${counts.map(([title, n, foot]) => `<div><dt>${title}</dt><dd>${esc(n)}</dd><small>${esc(foot)}</small></div>`).join("")}</dl>
    <section class="lesson-list">
      <div class="lesson-head"><h2>Skills</h2>
      ${filters(
        "learnfilter",
        [
          ["all", "All " + skills.length],
          ["issue", "Needs review " + flagged.length],
          ["paused", "Paused " + paused.length],
        ],
        lessonFilter,
      )}</div>
      ${
        selected.length
          ? `<div class="lesson-labels"><span>Request</span><span>Reliability</span><span>Time to action</span></div>` +
            selected.map((s) => lessonRow(s, expanded.has(s.id))).join("")
          : `<p class="lesson-blank">${!skills.length ? "Ask Jarvis to turn room lights on or off, open or close shades, or pause the TV. The first confirmed action gives Jarvis a pattern to check next time." : lessonFilter === "issue" ? "No skills need review." : "No skills are paused."}</p>`
      }
      <p class="lesson-note">Timing starts when speech ends and stops when Jarvis sends the command. Repeat shows the median for verified shortcuts. A dash means there’s no measurement yet.</p>
    </section>
    ${links ? `<section class="lesson-relations"><h2>Household facts</h2>${links}</section>` : ""}
    <details class="learning-method"><summary>${icon("circle", 16)} How learning and estimates work ${icon("down", 14)}</summary>
       <p>Jarvis can learn a whole combination after every requested action is verified. It keeps room names, settings, device checks, outcomes and timing here. It uses a shortcut only for a clear matching request from the same room. Home Assistant rechecks access and reads the device state. A change, failure, correction or ${expiry_days} days without verification sends the next request through normal conversation.</p>
       <p>Time saved compares each direct request with its first verified action. Token estimates count the original response rounds only when no answer generation started on the repeat. Voice recognition, the follow-up check and background reviews may still run. Dollar estimates use published standard rates only when all original audio, text and cache counts are available. Billing can differ.</p>
       <p>Pause keeps the history and disables the shortcut. Forget deletes its learning record and any dependent fact. Conversation history is separate. Jarvis can learn again after a new verified request.</p>
    </details>
    </div>`;
  page.scrollTop = offset;
  if (key) $("[data-plan='" + key + "'] summary")?.focus({ preventScroll: true });
}

async function learning(silent = false) {
  if (savingLesson) return;
  const version = ++lessonSequence;
  if (!silent && !$("#page .workbook")) $("#page").innerHTML = '<p class="blank">Loading private skills…</p>';
  try {
    const next = await jsonAt("learning");
    if (version !== lessonSequence || state.tab !== "learning") return;
    if (!silent || JSON.stringify(library) !== JSON.stringify(next)) {
      library = next;
      renderLearning();
    }
  } catch {
    if (state.tab !== "learning" || version !== lessonSequence) return;
    if (silent && $("#page .workbook")) tell("Learning couldn’t refresh. Showing the last known data.");
    else $("#page").innerHTML = '<p class="blank">Learning is unavailable. Refresh to try again.</p>';
  }
}

async function changeLesson(hit) {
  const { sid, lesson } = hit.dataset;
  if (savingLesson || !library?.editable || !/^[0-9a-f]{24}$/.test(sid)) return;
  if (
    lesson === "forget" &&
    !window.confirm(
      "Forget this learning record and any fact that depends on it? The conversation history stays intact.",
    )
  )
    return;
  savingLesson = true;
  ++lessonSequence;
  hit.disabled = true;
  try {
    const response = await fetch("/api/learning/" + sid, {
      method: "POST",
      cache: "no-store",
      credentials: "omit",
      redirect: "error",
      headers: { "Content-Type": "application/json", "X-Jarvis-Console": "1" },
      body: JSON.stringify({ action: lesson }),
    });
    if (!response.ok) throw new Error();
    library = await response.json();
    renderLearning();
    tell({ pause: "Paused.", resume: "Resumed.", forget: "Learning record removed." }[lesson]);
  } catch {
    tell("Couldn’t save that change. Refresh and try again.");
  } finally {
    hit.disabled = false;
    savingLesson = false;
  }
}

function reviews() {
  const { turns, ignored, coverage } = state.index,
    done = coverage.complete || 0;
  const flags = turns.filter(needsFix).length;
  const repairs = turns.filter(shipped).length;
  const missing = turns.filter((t) => t.review.state !== "complete");
  const rows = turns.filter((t) =>
    state.reviewFilter === "flagged"
      ? needsFix(t)
      : state.reviewFilter === "deployed"
        ? shipped(t)
        : state.reviewFilter === "gaps"
          ? t.review.state !== "complete"
          : t.review.state === "complete",
  );
  const sets = {};
  for (const r of rows) {
    const name =
      state.reviewFilter === "gaps"
        ? label(relevant(r))
        : shipped(r)
          ? r.repair.state === "verified"
            ? "Verified in use"
            : "Awaiting a voice check"
          : r.flagged
            ? "Suggested improvements"
            : "Other assessments";
    (sets[name] ??= []).push(r);
  }
  const coverageLabel = [
    ["insufficient_input", "missing usable speech"],
    ["not_assessed", "without an assessment"],
    ["pending", "in progress"],
    ["unavailable", "unavailable"],
  ]
    .filter(([key]) => coverage[key])
    .map(([key, val]) => `${coverage[key]} ${val}`)
    .join(" · ");
  $("#page").innerHTML = `<div class="section-page">
 ${pageHeader("Quality checks", "Agent reviews", `${done} of ${number(turns.length, "accepted turn")} reviewed in the last ${sys().hours} hours. ${state.index.feedback ? "Your comments stay in the coding queue until you resolve or delete them." : "The reviewer checks the request, tool results and reply."}`)}
 ${commentQueue()}
 <div class="toolbar review-toolbar">${filters(
   "review",
   [
     ["all", "Reviewed " + done],
     ["flagged", "Open " + flags],
     ["deployed", "Deployed " + repairs],
     ["gaps", "Unreviewed " + missing.length],
   ],
   state.reviewFilter,
 )}
 <button class="link" data-action="system">How it works ${icon("right", 15)}</button></div>
 ${
   Object.entries(sets)
     .sort(([a], [b]) =>
       a === b ? 0 : a === "Suggested improvements" ? -1 : b === "Suggested improvements" ? 1 : 0,
     )
     .map(
       ([name, items]) => `<section class="review-group">
  <h2>${esc(name)}</h2>
  ${items
    .map(
      (t) => `<button class="review-card" data-turn="${t.id}">
    <div class="review-topic">${t.repair ? `<span class="badge ${shipped(t) ? "green" : "amber"}">${icon(shipped(t) ? "check" : "spark", 14)}${esc(repairLabel(t))}</span>` : badge(t)}
      <time>${esc(dateTitle(t.started))} · ${esc(hms(t.started))}</time>
    </div>
    <div class="review-words"><strong>${esc(t.speech || "No input transcript")}</strong>
      <p>${esc(t.repair?.note || t.review.evidence || t.reply || "No reply transcript")}</p>
      ${t.repair ? `<small>${esc(pretty(t.review.capability))} · ${esc(t.repair.release.slice(0, 8))} · ${esc(t.repair.passed)} tests passed</small>` : t.review.capability ? `<small>${esc(pretty(t.review.capability))} · ${esc(pretty(t.review.confidence))} confidence</small>` : ""}</div>
      ${icon("next")}
  </button>`,
    )
    .join("")}
 </section>`,
     )
     .join("") || '<p class="blank">No entries in this view.</p>'
 }
 <p class="explain">${esc(coverageLabel)}${coverageLabel ? " · " : ""}${number(ignored, "rejected follow-up")} excluded</p>
 </div>`;
}
function matchingTurn(log) {
  if (log.kind !== "timing") return;
  const choices = state.index.turns.filter(
    (t) =>
      t.sequence === log.sequence &&
      t.outcome === log.event &&
      Number.isFinite(t.latency) &&
      Number.isFinite(log.latency) &&
      Math.abs(t.latency - log.latency) < 0.15,
  );
  if (choices.length === 1) return choices[0];
}
function logRows() {
  const rows = state.logs.rows;
  const q = state.logQuery.toLowerCase().trim();
  const filtered = rows.filter(
    (r) =>
      (!state.currentReleaseOnly || r.release === sys().release) &&
      (state.logFilter === "all" || r.kind === state.logFilter) &&
      (!q || JSON.stringify(r).toLowerCase().includes(q)),
  );
  $("#log-count").textContent = number(filtered.length, "event");
  $("#log-list").innerHTML =
    filtered
      .map((r) => {
        const turn = matchingTurn(r);
        return `<details class="log">
    <summary><span class="log-time mono" title="Version ${esc(r.release)} · Line ${r.line}">${r.logged_at ? esc(fmt(r.logged_at, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit", second: "2-digit" })) : `${esc(r.release)} · L${r.line}`}</span>
     <span class="kind ${r.kind}">${r.kind}</span>
     <span class="log-name">${r.sequence ? "#" + r.sequence + " · " : ""}${esc(pretty(r.event))}</span>
     <span class="mono">${r.latency != null ? short(r.latency) : ""}</span>${icon("down", 14)}</summary>
     <div class="log-body">${turn ? `<button class="link" data-turn="${turn.id}">Possible match by sequence and latency ${icon("right", 15)}</button>` : ""}
       ${pre(r)}
     </div>
    </details>`;
      })
      .join("") || '<p class="blank">No matching events.</p>';
}
async function logs(refreshOnly = false) {
  const page = $("#page");
  if (!state.logs) page.innerHTML = '<p class="blank">Reading bridge logs…</p>';
  try {
    const data = await jsonAt("logs");
    if (state.tab !== "logs") return;
    if (refreshOnly && JSON.stringify(data) === JSON.stringify(state.logs)) return;
    state.logs = data;
    if (!refreshOnly || !$("#log-list")) {
      page.innerHTML = `<div class="section-page">
    ${pageHeader("Local diagnostics", "Bridge logs", "Timing records and service events across bridge versions. Older records use the release and line number when no timestamp was saved.")}
    <div class="toolbar">${filters(
      "kind",
      [
        ["all", "All"],
        ["timing", "Timing"],
        ["warning", "Warnings"],
        ["service", "Service"],
      ],
      state.logFilter,
    )}
     <label class="search">${icon("search", 16)}<input type="search" maxlength="100" placeholder="Search events" aria-label="Search events" id="logquery" autocomplete="off" value="${esc(state.logQuery)}"></label>
    </div>
    <div class="log-summary"><label class="only-active"><input type="checkbox" id="only-current" ${state.currentReleaseOnly ? "checked" : ""}> Current version only</label><strong id="log-count"></strong><span>Newest releases first · ${number(data.omitted, "unstructured line")} hidden · ${data.unreadable} unreadable files</span></div>
    <div id="log-list"></div></div>`;
      $("#only-current").onchange = (e) => {
        state.currentReleaseOnly = e.target.checked;
        logRows();
      };
      $("#logquery").oninput = (e) => {
        state.logQuery = e.target.value;
        logRows();
      };
    }
    if (!refreshOnly || !$(".log[open]")) logRows();
  } catch {
    if (state.tab === "logs")
      page.innerHTML = '<p class="blank">Could not load bridge logs. Try refreshing.</p>';
  }
}
function system() {
  const s = sys(),
    view = state.index;
  const steps = [
    [
      "device",
      "Voice PE",
      "In the room",
      `${s.title} listens locally for the wake word. An accepted follow-up can continue the same conversation.`,
    ],
    [
      "home",
      "Home Assistant",
      "At home",
      "The paired adapter streams speech to the bridge and handles authorized household tools. Intercom messages stay outside this journal.",
    ],
    [
      "system",
      s.bridge,
      "Voice server",
      "The bridge manages the voice session, routes tools and writes the private journal. It runs on the host shown here.",
    ],
    [
      "cloud",
      s.model,
      "OpenAI · Voice",
      "The active request goes to the realtime model. It can ask for tools and streams a spoken reply. Speech recognition can miss words.",
    ],
    [
      "spark",
      s.assessment_model || "Off",
      "OpenAI · Review",
      s.assessment_model
        ? "After the reply, a separate text request checks the transcript, offered tools, status summaries and selected counts. It can see the previous exchange and a marker for an earlier weather lookup within two minutes. It gets no audio or house controls."
        : "This bridge has no review model configured.",
    ],
  ];
  $("#page").innerHTML = `<div class="section-page system">
 ${pageHeader("System", "How Jarvis works", "The reviewer suggests changes after accepted turns. A separate, manually started coding pass investigates the evidence, tests changes and records deployments. A voice check confirms the result.")}
 <div class="system-grid"><div class="flow">
 ${steps
   .map(
     ([
       symbol,
       name,
       loc,
       desc,
     ]) => `<section><div class="node">${icon(symbol, 21)}</div><div><span class="meta">${esc(loc)}</span>
      <h3>${esc(name)}</h3><p>${esc(desc)}</p></div></section>`,
   )
   .join("")}
 </div>
 <div class="sysinfo"><section><h3>Bridge</h3>
 ${facts([
   ["Listener", view.online ? "Online" : "Offline"],
   ["Release", s.release],
   ["Voice", pretty(s.voice)],
   ["Transcription", s.asr],
   ["Catalog", s.catalog_model],
   ["Session idle", s.idle_seconds ? s.idle_seconds + " s" : null],
   ["Time zone", s.timezone],
   ["Last checked", hms(view.asof * 1000)],
 ])}
 <p>Online means the local bridge is listening. Speaker delivery and model availability require a live turn.</p></section>
 <section><h3>${icon("lock", 16)} Storage & access</h3>
 ${facts([
   ["This connection", view.access === "tailnet" ? "Private Tailscale" : "Local account"],
   ["History", s.permanent ? "Indefinite" : "Journal only"],
   ["Saved transcripts", view.archive_count],
   ["Your comments", view.feedback ? "Until deleted" : null],
   ["Recordings", s.record_audio ? s.hours + " hours" : "Off"],
   ["Requests and reviews", s.hours + " hours"],
   ["Audio since", s.started_at ? day(s.started_at) + " · " + hm(s.started_at) : null],
 ])}
 ${view.feedback ? `<p>Your comments go into the private coding review queue. Resolve a comment to remove it from that queue. It stays on the turn until you delete it.</p>` : ""}
 <p>Audio includes nearby speech during accepted requests and the reply sent to Home Assistant. The microphone and reply tracks are separate.</p>
 <p>Expired traces disappear from this view. The bridge cleans up files once a minute while running and at startup. Downloaded copies are separate.</p>
 <p>${view.skipped} unreadable records. ${view.ignored} rejected follow-ups omitted. Timing logs have a separate lifetime.</p></section>
 </div></div></div>`;
}

function showRecord(kind) {
  const t = state.current;
  if (!t) return;
  $("#inspect-title").textContent = kind === "raw" ? "Raw record" : "Review input";
  $("#inspect-body").innerHTML =
    kind === "raw"
      ? `<p>${t.archived ? "Permanent text only." : "Private journal entry. Common credentials are masked. Times ending in ms start at the beginning of this turn."}</p>${pre(t.record)}`
      : `<p>Text evidence and available tools used for this review. A previous turn is linked by ID when one contributed. The model has no tools during review.</p>
 ${jsonFold("Evidence", t.record.review_request.current, true)}
 ${jsonFold("Available capabilities", t.record.review_request.available)}
 ${jsonFold("Assessment", t.record.assessment, true)}`;
  $("#inspect").showModal();
  $("#inspect-body").scrollTop = 0;
}
function choose() {
  const rows = state.index.turns;
  return rows.find((r) => r.audio.in || r.speech.trim())?.id || rows[0]?.id || state.old[0]?.id;
}
function navigate(id) {
  if (state.tab !== "conversations" || state.rows.every((r) => r.id !== id)) resetFilter();
  if (location.hash === "#turn/" + id) {
    openTurn(id, true, true);
    return;
  }
  location.hash = "turn/" + id;
}
function resetFilter() {
  clearTimeout(searchTimer);
  state.query = $("#query").value = "";
  state.filter = $("#filter").value = "all";
  older();
}
function page() {
  if (!state.index) return;
  const target = location.hash.slice(1);
  const id = /^turn\/([a-f0-9]{16})$/.exec(target)?.[1];
  const tab =
    ["reviews", "logs", "system"].includes(target) || (target === "learning" && sys().learning)
      ? target
      : "conversations";
  const changed = state.tab !== tab;
  state.tab = tab;
  if (changed) {
    $("#page").scrollTop = 0;
    $("#page").replaceChildren();
    $("#inspect").close();
  }
  historyTitle();
  $("#workspace").hidden = tab !== "conversations";
  $("#page").hidden = tab === "conversations";
  if (tab !== "conversations") {
    state.version++;
    releaseMedia();
    clearTimeout(state.expires);
    state.current = null;
    state.revision = "";
    document.body.classList.remove("reading");
  }
  switch (tab) {
    case "conversations": {
      rail();
      const next = id || state.selection || choose();
      if (next) openTurn(next, !!id, changed);
      else empty("No paired turns are available yet.");
      if (!id) document.body.classList.remove("reading");
      break;
    }
    case "reviews":
      reviews();
      break;
    case "learning":
      learning();
      break;
    case "logs":
      logs();
      break;
    case "system":
      system();
      break;
  }
}
function historyTitle() {
  document.title = "Jarvis · " + pretty(state.tab);
  navigation();
}
let refreshing = false,
  lastStamp = "",
  searchTimer;
async function refresh(manual = false) {
  if (refreshing) return;
  refreshing = true;
  if (manual) $("#refresh").classList.add("spin");
  try {
    const index = await jsonAt("index");
    const start = !state.index;
    const stamp = JSON.stringify([
      index.turns.map((t) => [t.id, t.revision, t.audio]),
      index.ignored,
      index.skipped,
      index.archive_count,
      index.feedback,
    ]);
    const changed = stamp !== lastStamp;
    state.index = index;
    lastStamp = stamp;
    notice();
    if (start) {
      page();
      older();
      return;
    }
    navigation();
    if (state.tab === "conversations") {
      if (changed || manual) {
        rail();
        older();
      }
      const id = state.selection || choose();
      if (id && (changed || !state.current || manual || state.current.noteRevision === null))
        openTurn(id, false, manual);
    }
    if (state.tab === "reviews" && (changed || manual)) reviews();
    if (state.tab === "learning") learning(!manual);
    if (state.tab === "system") system();
    if (state.tab === "logs") logs(!manual);
  } catch {
    notice("Console unavailable. The last view may be out of date. Refresh to reconnect.");
    $("#connection").className = "";
    $("#connection span").textContent = "Disconnected";
    if (!state.index) empty("Check that the private console is running and this device can reach it.");
  } finally {
    refreshing = false;
    $("#refresh").classList.remove("spin");
  }
}
let toast;
function tell(text) {
  clearTimeout(toast);
  notice(text);
  toast = setTimeout(() => notice(), 2500);
}
document.addEventListener("click", async (e) => {
  const hit = e.target.closest("button,a");
  if (!hit || hit.disabled) return;
  const d = hit.dataset;
  if (d.lesson) {
    await changeLesson(hit);
    return;
  }
  if (d.learnfilter !== undefined) {
    lessonFilter = d.learnfilter;
    renderLearning();
    return;
  }
  if (d.comment) {
    await submitComment(hit);
    return;
  }
  if (d.turn) {
    navigate(d.turn);
    return;
  }
  if (d.review !== undefined) {
    state.reviewFilter = d.review;
    reviews();
    return;
  }
  if (d.kind !== undefined) {
    state.logFilter = d.kind;
    $$("[data-kind]").forEach((b) => b.setAttribute("aria-pressed", String(b === hit)));
    logRows();
    return;
  }
  if (!d.action) return;
  switch (d.action) {
    case "list":
      history.replaceState(null, "", "#conversations");
      document.body.classList.remove("reading");
      for (const m of state.media) m.player.pause();
      $(".selected")?.scrollIntoView({ block: "nearest" });
      break;
    case "raw":
    case "evidence":
      showRecord(d.action);
      break;
    case "close":
      $("#inspect").close();
      break;
    case "system":
      location.hash = "system";
      break;
    case "refresh":
      refresh(true);
      break;
    case "more":
      older(true);
      break;
    case "older-retry":
      older();
      break;
    case "reset":
      resetFilter();
      break;
    case "clear-filter":
      state.filter = $("#filter").value = "all";
      older();
      break;
    case "comment":
      $("#comment-text")?.focus({ preventScroll: true });
      $("#comment-text")?.scrollIntoView({ block: "center" });
      break;
    case "copy-link":
      try {
        await navigator.clipboard.writeText(location.origin + "/#turn/" + state.selection);
        tell(state.index.access === "tailnet" ? "Private link copied." : "Link copied for this computer.");
      } catch {
        tell("Copy the turn link from the address bar.");
        history.replaceState(null, "", "#turn/" + state.selection);
      }
      break;
  }
});
$("#filter").onchange = (e) => {
  state.filter = e.target.value;
  older();
};
$("#query").oninput = (e) => {
  clearTimeout(searchTimer);
  state.historySeq++;
  state.query = e.target.value;
  state.old = [];
  state.historyMore = false;
  rail();
  searchTimer = setTimeout(older, 200);
};
document.addEventListener("input", (e) => {
  if (e.target.id === "comment-text") changeDraft(e.target);
});
document.addEventListener("keydown", (e) => {
  if (e.target.id === "comment-text" && (e.metaKey || e.ctrlKey) && e.key === "Enter" && !e.isComposing) {
    e.preventDefault();
    e.target.closest(".comments").querySelector(".queue")?.click();
    return;
  }
  if ($("#inspect").open || e.metaKey || e.altKey || e.ctrlKey) return;
  if (e.target.matches("input,select,textarea")) {
    if (e.key === "Enter" && e.target.id === "query" && state.rows[0]) {
      e.preventDefault();
      navigate(state.rows[0].id);
    }
    return;
  }
  if (e.key === "/" && state.tab !== "system") {
    const el = state.tab === "logs" ? $("#logquery") : state.tab === "conversations" ? $("#query") : null;
    if (el) {
      e.preventDefault();
      el.focus();
      el.select();
    }
  }
  if (state.tab === "conversations" && ["ArrowDown", "ArrowUp"].includes(e.key)) {
    const i = state.rows.findIndex((t) => t.id === state.selection);
    const next = state.rows[i < 0 ? 0 : i + (e.key === "ArrowDown" ? 1 : -1)];
    if (next) {
      e.preventDefault();
      navigate(next.id);
    }
  }
});
$("#magnifier").innerHTML = icon("search", 16);
$("#sliders").innerHTML = icon("filter", 17);
$("#refresh").innerHTML = icon("refresh", 17);
$("#close").innerHTML = icon("close", 20);
window.addEventListener("hashchange", page);
window.addEventListener("pagehide", () => {
  releaseMedia();
  state.current = null;
});
window.addEventListener("pageshow", (e) => {
  if (e.persisted) refresh(true);
});
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) refresh();
});
navigation();
refresh();
setInterval(() => {
  if (!document.hidden && !$("#inspect").open) refresh();
}, 15000);
