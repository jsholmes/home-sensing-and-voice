"use strict";
const icons = {
  grid: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  list: "M8 5h13 M8 12h13 M8 19h13 M3 5h.4 M3 12h.4 M3 19h.4",
  off: "M3 3l18 18 M9 5h5q2 0 2 2v5l5-4v9 M3 7v10q0 2 2 2h10",
  download: "M12 3v12m-5-5 5 5 5-5 M3 15v5h18v-5",
  activity: "M2 12h5l3-9 4 18 3-9h5",
  arrow: "M4 12h16m-6-6 6 6-6 6",
  close: "M6 6l12 12M18 6 6 18",
  expand: "M3 9V3h6 M15 3h6v6 M21 15v6h-6 M9 21H3v-6",
  lock: "M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0v3",
  pause: "M8 5v14 M16 5v14",
  resume: "M6 4l13 8-13 8z",
  screen: "M2 4h20v13H2z M12 17v3M7 20h10",
  cube: "M12 2l9 5v10l-9 5-9-5V7z M3 7l9 5 9-5 M12 12v10",
};
const $ = (id) => document.getElementById(id);
const icon = (k) =>
  '<i><svg aria-hidden="true" viewBox="0 0 24 24"><path d="' +
  icons[k] +
  '"/></svg></i>';
document
  .querySelectorAll("[data-icon]")
  .forEach((i) => (i.outerHTML = icon(i.dataset.icon)));
// Put the stop control before the previews even when the sidebar stacks.
const narrow = matchMedia("(max-width: 1040px)");
function placePause() {
  document.querySelector(narrow.matches ? "nav" : ".session .row").append($("pause"));
}
narrow.addEventListener("change", placePause);
placePause();
const key = location.hash.slice(1) || "demo";
if (location.hash) history.replaceState(null, "", "/");
const api = (path, method = "GET") =>
  fetch(path, {
    method,
    headers: { "X-Bench": key },
    cache: "no-store",
    redirect: "error",
    signal: AbortSignal.timeout(method === "GET" ? 2000 : 5000),
  });
const pad = (n) => String(n).padStart(2, "0");
const clock = (t) =>
  [Math.floor(t / 3600), Math.floor(t / 60) % 60, Math.floor(t) % 60]
    .map(pad)
    .join(":");
const label = (v) =>
  v.id === "wide" || v.id === "tele"
    ? "C246D " + v.role.toLowerCase()
    : v.name.split(" ")[1];
const states = {
  online: "Online",
  offline: "Unknown",
  unknown: "Unknown",
  paused: "Paused",
  connecting: "Connecting",
};
const actions = {
  online: "connected",
  offline: "lost signal",
  paused: "paused",
  connecting: "restarting",
};
// Match the bench freshness limit. Charge the entire request time to
// each age so even a delayed response cannot renew an expired reading.
const FRESH = 2000;
const images = new Map(),
  pending = new Map(),
  failed = new Set();
let latest = null,
  selected = null,
  sampled = 0,
  version = 0;
let polling = false,
  controlling = false;
function notice(message = "", error = false) {
  $("notice").hidden = !message;
  $("notice").className = error ? "error" : "";
  $("notice").textContent = message;
}
function build(views) {
  $("grid").innerHTML = views
    .map(
      (v, i) => `<article class="card" id="card-${v.id}">
 <div class="screen"><span></span><img alt="${v.name} ${v.role} preview"><div class="id">CH ${pad(i + 1)}</div>
 <button class="icon" aria-label="Enlarge ${label(v)}">${icon("expand")}</button></div>
 <div class="info"><div class="heading"><h2>${v.name}</h2><span>${v.role}</span><em class="state"></em></div>
 <dl class="metrics"></dl><div class="source"></div></div></article>`,
    )
    .join("");
  $("timeline").innerHTML = views
    .map(
      (v) =>
        `<div class="trace">${label(v)}<canvas width="600" height="30" id="trace-${v.id}" aria-label="${label(v)} signal history"></canvas></div>`,
    )
    .join("");
  for (const v of views) {
    $("card-" + v.id).querySelector("button").onclick = () => {
      selected = v.id;
      $("focusTitle").textContent = v.name + " · " + v.role;
      $("enlarged").innerHTML =
        '<div class="screen"><span></span><img alt="Enlarged view"></div>';
      paint(latest.views.find((row) => row.id === selected));
      $("focus").showModal();
    };
  }
}
const reasons = {
  auth_failed: "Authentication failed",
  redirect_blocked: "Redirect blocked",
};
const ms = (n) => (Number.isFinite(n) ? n + " ms" : "—");
const metric = (name, value) =>
  `<div><dt>${name}</dt><dd>${value ?? "—"}</dd></div>`;
function fresh(v) {
  return (
    v.state === "online" &&
    v.pts_status !== "discontinuity" &&
    Number.isFinite(v.age_ms) &&
    v.age_ms >= 0 &&
    performance.now() - sampled + v.age_ms < FRESH
  );
}
function paint(v) {
  const card = $("card-" + v.id);
  const image = images.get(v.id);
  const ready = fresh(v) && image && image.expires > performance.now();
  const state = v.state !== "online" ? v.state : ready ? "online" : "unknown";
  const message =
    reasons[v.reason] ||
    (v.pts_status === "discontinuity" && "Source timing unknown · Pause and resume") ||
    (state === "offline"
      ? "Signal lost · Status unknown"
      : state !== "unknown"
        ? states[state]
        : !fresh(v)
          ? "Stale input · Status unknown"
          : failed.has(v.id)
            ? "Preview unavailable"
            : "Loading preview…");
  const badge = card.querySelector(".state");
  badge.className = "state " + state;
  badge.textContent = states[state];
  const metrics =
    metric("Receipt age", ms(ready && v.age_ms)) +
    metric("FPS", ready ? v.fps : null) +
    metric("Decode p95", ms(ready && v.decode_p95_ms)) +
    metric("Preview", ms(ready && v.preview_ms));
  card.querySelector(".metrics").innerHTML = metrics;
  const pts =
    (ready || v.pts_status === "discontinuity") &&
    ["advancing", "discontinuity", "synthetic"].includes(v.pts_status)
      ? v.pts_status
      : "unknown";
  const dimensions = ready && v.width ? v.width + "×" + v.height : "—";
  card.querySelector(".source").innerHTML =
    `<span>${dimensions}</span><span>PTS ${pts}</span><span>${v.outages} outage${v.outages === 1 ? "" : "s"} · ${v.outage_s} s</span>`;
  function display(container) {
    container.querySelector(".screen span").textContent = message;
    const img = container.querySelector("img");
    if (!ready) img.removeAttribute("src");
    else if (img.src !== image.url) img.src = image.url;
  }
  display(card);
  if (selected === v.id) {
    display($("enlarged"));
    $("details").innerHTML =
      metrics +
      metric("Source", dimensions) +
      metric("Source PTS", pts) +
      metric("Frames", v.frames) +
      metric("Startup", ms(v.startup_ms)) +
      metric("View outages", v.outages + " · " + v.outage_s + " s") +
      metric("Last recovery", ms(v.recovery_ms)) +
      metric("Reconnects", v.reconnects) +
      metric("Retry attempts", v.retries);
  }
  const online = document.querySelectorAll(".card .online").length;
  $("online").textContent = online + " / " + latest.views.length;
  $("exercise").disabled =
    controlling ||
    latest.recovery_test.status === "running" ||
    online !== latest.views.length;
}
$("focus").querySelector("button").onclick = () => $("focus").close();
$("focus").onclose = () => {
  selected = null;
  $("enlarged").replaceChildren();
  $("details").replaceChildren();
};
function clearFrame(id) {
  pending.delete(id);
  if (images.has(id)) URL.revokeObjectURL(images.get(id).url);
  images.delete(id);
  failed.delete(id);
}
async function preview(id) {
  if (pending.has(id)) return;
  const start = performance.now();
  pending.set(id, start);
  let url;
  try {
    const response = await api("/frame/" + id);
    if (response.status !== 200) throw Error();
    const rawAge = response.headers.get("X-Preview-Age-Ms");
    if (!rawAge?.trim()) throw Error();
    const age = Number(rawAge);
    const expires = start + FRESH - age;
    if (!Number.isFinite(age) || age < 0 || expires <= performance.now())
      throw Error();
    url = URL.createObjectURL(await response.blob());
    const img = new Image();
    img.src = url;
    await img.decode();
    if (pending.get(id) !== start) return;
    const v = latest.views.find((row) => row.id === id);
    if (!fresh(v) || expires <= performance.now()) throw Error();
    const changed =
      !images.has(id) || images.get(id).expires <= performance.now();
    clearFrame(id);
    images.set(id, { url, expires });
    url = null;
    if (changed) paint(v);
    else {
      $("card-" + id).querySelector("img").src = img.src;
      if (selected === id) $("enlarged").querySelector("img").src = img.src;
    }
  } catch {
    if (pending.get(id) === start) {
      clearFrame(id);
      failed.add(id);
      paint(latest.views.find((row) => row.id === id));
    }
  } finally {
    if (url) URL.revokeObjectURL(url);
  }
}
function trace(v, t) {
  const ctx = $("trace-" + v.id).getContext("2d");
  ctx.clearRect(0, 0, 600, 30);
  for (let i = 0; i < 60; i++) {
    const tick = t - 59 + i;
    // Preserve outages shorter than a column, even if already recovered.
    const lost = v.history.some(
      ([at, state]) => state === "offline" && at > tick - 1 && at <= tick,
    );
    const state = lost
      ? "offline"
      : v.history.findLast(([at]) => at <= tick)?.[1];
    ctx.fillStyle =
      state === "online"
        ? "#1b9e80"
        : state === "offline"
          ? "#e3684e"
          : "#dce3ed";
    ctx.fillRect(i * 10, 0, 7, 30);
  }
}
function render(s, start) {
  if (!s.views.length) throw Error();
  if (
    latest &&
    (s.started_utc !== latest.started_utc ||
      s.views.length !== latest.views.length ||
      s.views.some((v, i) => v.id !== latest.views[i].id))
  )
    reset();
  if (!latest) build(s.views);
  // An outage can begin and end between two polls. Invalidate frames
  // requested before the gap even when the source is already back.
  else
    s.views.forEach((v, i) => {
      if (v.outages !== latest.views[i].outages) clearFrame(v.id);
    });
  latest = s;
  sampled = start;
  const demo = s.mode === "synthetic",
    test = s.recovery_test;
  const counts = s.device_count;
  $("mode").innerHTML =
    icon(demo ? "cube" : "screen") + (demo ? "Synthetic mode" : "Live video");
  $("mode").classList.toggle("live", !demo);
  $("summary").textContent =
    counts +
    " device" +
    (counts === 1 ? "" : "s") +
    " · " +
    s.views.length +
    " view" +
    (s.views.length === 1 ? "" : "s") +
    " · " +
    (s.paused
      ? "Session paused"
      : demo
        ? "Offline simulation"
        : "Private local inputs");
  $("clock").textContent = clock(s.elapsed_s);
  for (const id of ["outages", "retries", "reconnects"]) {
    const total = s.views.reduce((n, v) => n + v[id], 0);
    $(id).textContent = Number.isFinite(total) ? total : "—";
  }
  $("pause").disabled = $("export").disabled = false;
  $("pause").innerHTML = s.paused
    ? icon("resume") + "Resume"
    : icon("pause") + "Pause";
  $("exercise").hidden = !demo;
  const messages = {
    running: "Recovery test in progress. Waiting for fresh frames…",
    passed: "Recovery test passed. All selected views delivered fresh frames.",
    failed: "Recovery test failed. Check the event log for missing views.",
    cancelled: "Recovery test cancelled.",
  };
  notice(
    s.paused
      ? "Input stopped. Resume to restart the decoders."
      : messages[test.status],
    test.status === "failed",
  );
  for (const v of s.views) {
    if (!fresh(v)) clearFrame(v.id);
    else preview(v.id);
    paint(v);
    trace(v, s.elapsed_s);
  }
  const rows = s.events.map(
    (e) =>
      `<div class="event"><b class="${e.state}"></b>${label(s.views.find((v) => v.id === e.id))} ${actions[e.state]}<time>${clock(e.at)}</time></div>`,
  );
  $("rows").innerHTML = rows.join("") || "<p>Waiting for activity…</p>";
  $("latest").innerHTML =
    rows.slice(0, 4).join("") || "<p>Waiting for activity…</p>";
}
function reset(message, error = false) {
  ++version;
  for (const v of latest?.views || []) clearFrame(v.id);
  latest = null;
  $("focus").close();
  selected = null;
  $("enlarged").replaceChildren();
  $("details").replaceChildren();
  $("test").close();
  for (const id of ["grid", "timeline", "rows", "latest"])
    $(id).replaceChildren();
  for (const id of ["online", "clock", "outages", "retries", "reconnects"])
    $(id).textContent = "—";
  $("pause").innerHTML = icon("pause") + "Pause";
  $("mode").textContent = "Unknown";
  $("mode").classList.remove("live");
  $("summary").textContent = error
    ? "Session unavailable"
    : "Updating session…";
  $("pause").disabled = $("export").disabled = $("exercise").disabled = true;
  notice(message, error);
}
function disconnect() {
  reset(
    "No connection. Check the local process and reopen the original session link.",
    true,
  );
}
async function poll() {
  if (polling || controlling || document.hidden) return;
  polling = true;
  const attempt = version,
    start = performance.now();
  try {
    const r = await api("/status");
    if (!r.ok) throw Error();
    const s = await r.json();
    if (performance.now() - start >= FRESH) throw Error();
    if (attempt === version) render(s, start);
  } catch {
    if (attempt === version) disconnect();
  } finally {
    polling = false;
  }
}
setInterval(poll, 650);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) reset();
  else poll();
});
setInterval(() => {
  if (!latest) return;
  if (performance.now() - sampled >= FRESH) return disconnect();
  for (const v of latest.views) {
    if (
      images.get(v.id)?.expires <= performance.now() ||
      (!fresh(v) && images.has(v.id))
    ) {
      clearFrame(v.id);
      failed.add(v.id);
      paint(v);
    }
    if (fresh(v)) preview(v.id);
  }
}, 200);
poll();
function page(log) {
  $("monitor").setAttribute("aria-pressed", !log);
  $("events").setAttribute("aria-pressed", log);
  $("grid").hidden = log;
  $("log").hidden = !log;
}
$("monitor").onclick = () => page(false);
$("events").onclick = $("all").onclick = () => page(true);
async function command(action) {
  if (!latest || controlling) return;
  controlling = true;
  ++version;
  $("pause").disabled = $("exercise").disabled = true;
  if (action === "pause") reset("Pausing inputs…");
  try {
    const r = await api("/control/" + action, "POST");
    if (!r.ok) throw Error();
  } catch {
    disconnect();
  } finally {
    controlling = false;
    poll();
  }
}
$("pause").onclick = () => command(latest.paused ? "resume" : "pause");
$("exercise").onclick = () => {
  $("test").returnValue = "";
  $("test").showModal();
};
$("test").onclose = () => {
  if ($("test").returnValue === "run") command($("device").value);
};
$("export").onclick = async () => {
  try {
    const r = await api("/report");
    if (!r.ok) throw Error();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(await r.blob());
    a.download = "camera-report.json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 3000);
  } catch {
    disconnect();
  }
};
