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
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 6v6l4 2",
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
const key = location.hash.slice(1) || "demo";
if (location.hash) history.replaceState(null, "", "/");
const api = (path, method = "GET") =>
  fetch(path, {
    method,
    headers: { "X-Bench": key },
    cache: "no-store",
    signal: AbortSignal.timeout(2500),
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
  offline: "Offline",
  paused: "Paused",
  connecting: "Connecting",
};
const actions = {
  online: "connected",
  offline: "lost signal",
  paused: "paused",
  connecting: "restarting",
};
const images = new Map(),
  pending = new Map();
let latest = null,
  selected = null,
  connected = false,
  heartbeat = 0;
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
 <div class="metrics"></div></div></article>`,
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
      detail(latest.views.find((row) => row.id === selected));
      $("focus").showModal();
    };
  }
}
function detail(v) {
  const img = $("enlarged").querySelector("img");
  if (images.has(v.id)) img.src = images.get(v.id);
  else img.removeAttribute("src");
  $("enlarged").querySelector("span").textContent = states[v.state];
  $("details").textContent =
    states[v.state] +
    " · " +
    v.frames +
    " frames · Frame age " +
    (v.age_ms ?? "—") +
    " ms · Preview processing " +
    (v.preview_ms ?? "—") +
    " ms · " +
    v.outages +
    " outages · " +
    v.outage_s +
    " s offline · Startup " +
    (v.startup_ms ?? "—") +
    " ms · Last recovery " +
    (v.recovery_ms ?? "—") +
    " ms";
}
$("focus").querySelector("button").onclick = () => $("focus").close();
$("focus").onclose = () => {
  selected = null;
  $("enlarged").replaceChildren();
};
function clearFrame(id) {
  pending.delete(id);
  $("card-" + id)
    .querySelector("img")
    .removeAttribute("src");
  if (selected === id)
    $("enlarged").querySelector("img").removeAttribute("src");
  if (images.has(id)) URL.revokeObjectURL(images.get(id));
  images.delete(id);
}
async function preview(v) {
  if (pending.has(v.id)) return;
  const marker = {};
  pending.set(v.id, marker);
  try {
    const response = await api("/frame/" + v.id);
    if (response.status !== 200) throw Error();
    const blob = await response.blob();
    if (pending.get(v.id) !== marker) return;
    const url = URL.createObjectURL(blob);
    const old = images.get(v.id);
    images.set(v.id, url);
    $("card-" + v.id).querySelector("img").src = url;
    if (selected === v.id) $("enlarged").querySelector("img").src = url;
    if (old) URL.revokeObjectURL(old);
  } catch {
    if (pending.get(v.id) === marker) {
      clearFrame(v.id);
      $("card-" + v.id).querySelector(".screen span").textContent =
        "Preview unavailable";
    }
  } finally {
    if (pending.get(v.id) === marker) pending.delete(v.id);
  }
}
function trace(v, t) {
  const ctx = $("trace-" + v.id).getContext("2d");
  ctx.clearRect(0, 0, 600, 30);
  for (let i = 0; i < 60; i++) {
    const tick = t - 59 + i;
    const state = v.history.findLast(([at]) => at <= tick)?.[1];
    ctx.fillStyle =
      state === "online"
        ? "#1b9e80"
        : state === "offline"
          ? "#e3684e"
          : "#dce3ed";
    ctx.fillRect(i * 10, 0, 7, 30);
  }
}
function render(s) {
  if (!latest) build(s.views);
  latest = s;
  connected = true;
  heartbeat = performance.now();
  const demo = s.mode === "synthetic",
    test = s.recovery_test;
  const online = s.views.filter((v) => v.state === "online").length;
  const counts = new Set(s.views.map((v) => v.name)).size;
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
  $("online").textContent = online + " / " + s.views.length;
  for (const id of ["outages", "retries"])
    $(id).textContent = s.views.reduce((n, v) => n + v[id], 0);
  $("pause").disabled = $("export").disabled = false;
  $("pause").innerHTML = s.paused
    ? icon("resume") + "Resume"
    : icon("pause") + "Pause";
  $("exercise").hidden = !demo;
  $("exercise").disabled =
    test.status === "running" || online !== s.views.length;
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
    const card = $("card-" + v.id);
    const badge = card.querySelector(".state");
    badge.className = "state " + v.state;
    badge.textContent = states[v.state];
    card.querySelector(".screen span").textContent =
      v.state === "offline"
        ? "Signal lost · Retrying…"
        : v.state === "online"
          ? "Loading preview…"
          : states[v.state];
    card.querySelector(".metrics").innerHTML =
      '<span title="Source dimensions">' +
      icon("screen") +
      (v.width ? v.width + "×" + v.height : "—") +
      "</span><span>" +
      icon("activity") +
      (v.fps ?? "—") +
      ' fps</span><span title="95th percentile packet decode time">' +
      icon("clock") +
      (v.decode_p95_ms ?? "—") +
      " ms decode</span>";
    if (v.state !== "online") clearFrame(v.id);
    else if (!document.hidden) preview(v);
    if (v.id === selected) detail(v);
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
function disconnect() {
  connected = false;
  for (const v of latest?.views || []) {
    clearFrame(v.id);
    const c = $("card-" + v.id);
    c.querySelector(".screen span").textContent = "Status unknown";
    c.querySelector(".state").textContent = "Unknown";
    c.querySelector(".state").className = "state";
    c.querySelector(".metrics").textContent = "—";
  }
  $("focus").close();
  $("test").close();
  $("summary").textContent = "Session unavailable";
  $("online").textContent = "—";
  $("pause").disabled = $("export").disabled = $("exercise").disabled = true;
  notice(
    "No connection. Check the local process and reopen the link printed at startup.",
    true,
  );
}
let version = 0;
async function poll() {
  const attempt = ++version;
  try {
    const r = await api("/status");
    if (!r.ok) throw Error();
    const s = await r.json();
    if (attempt === version) render(s);
  } catch {
    if (attempt === version) disconnect();
  }
}
setInterval(() => {
  if (connected && performance.now() - heartbeat > 2600) disconnect();
}, 500);
setInterval(poll, 800);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    for (const v of latest?.views || []) clearFrame(v.id);
  } else poll();
});
setInterval(() => {
  if (connected && !document.hidden)
    for (const v of latest.views) if (v.state === "online") preview(v);
}, 210);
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
  try {
    if (action === "pause") {
      connected = false;
      ++version;
      for (const v of latest.views) clearFrame(v.id);
    }
    const r = await api("/control/" + action, "POST");
    if (!r.ok) throw Error();
    await poll();
  } catch {
    disconnect();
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
