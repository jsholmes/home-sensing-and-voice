"use strict";
// Draws decisions already made in Python. Nothing here judges freshness.
const data = JSON.parse(document.getElementById("data").textContent);
const { room, scenes } = data;
const $ = (id) => document.getElementById(id);
const seconds = (ms) => (ms / 1000).toFixed(2) + " s";
const known = (tick) => tick.status === "points" || tick.status === "empty";
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
let scene = scenes[0];
let at = 0;
let timer = 0;
let announced = "";

function add(parent, name, attributes = {}, text = "") {
  const node = document.createElementNS("http://www.w3.org/2000/svg", name);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  node.textContent = text;
  parent.append(node);
  return node;
}

function frameAt(tick) {
  return tick.frame === null ? null : scene.frames[tick.frame];
}

function describe(tick) {
  const frame = frameAt(tick);
  const limit = data.stale_after_ms / 1000;
  if (tick.status === "missing")
    return ["Unknown: no frame received", "There is no observation to show. This does not mean the room is empty."];
  if (tick.status === "stale")
    return ["Unknown: last frame is stale", `The last accepted frame is more than ${limit} s old. ${
      frame.points.length ? "Hollow points show what it held, not what is there now." : "It had no points, but that says nothing about now."}`];
  if (tick.status === "empty")
    return ["Fresh frame, no points", "The stream is working and reported no points. A still target can go undetected, so the room may not be empty."];
  return [`Fresh frame, ${plural(frame.points.length, "point")}`, "These points are current. They do not say who or what returned them."];
}

// Draw at one SVG unit per CSS pixel so labels stay readable at any width.
function plot(svg, depth, height, yName, body) {
  const width = svg.clientWidth;
  if (!width) return;
  const left = 38, right = 12, top = 10, bottom = 40;
  const scale = (width - left - right) / 6;
  const X = (x) => left + (x + 3) * scale;
  const Y = (y) => top + (height - y) * scale;
  const total = top + height * scale + bottom;
  svg.setAttribute("viewBox", `0 0 ${width} ${total}`);
  svg.style.height = total + "px";
  svg.replaceChildren();
  const tick = scene.ticks[at];
  add(svg, "rect", { class: "field", x: X(-3), y: Y(height), width: 6 * scale, height: height * scale });
  if (!known(tick)) {
    const clip = add(add(svg, "defs"), "clipPath", { id: svg.id + "-clip" });
    add(clip, "rect", { x: X(-3), y: Y(height), width: 6 * scale, height: height * scale });
    const lines = add(svg, "g", { "clip-path": `url(#${svg.id}-clip)` });
    const h = height * scale;
    for (let x = X(-3) - h; x < X(3); x += 14)
      add(lines, "line", { class: "hatch", x1: x, y1: Y(0), x2: x + h, y2: Y(height) });
  }
  for (let m = -3; m <= 3; m++) {
    add(svg, "line", { class: "grid", x1: X(m), x2: X(m), y1: Y(0), y2: Y(height) });
    add(svg, "text", { x: X(m), y: Y(0) + 16, "text-anchor": "middle" }, String(m).replace("-", "−"));
  }
  for (let m = 0; m <= height; m++) {
    add(svg, "line", { class: "grid", x1: X(-3), x2: X(3), y1: Y(m), y2: Y(m) });
    add(svg, "text", { x: left - 7, y: Y(m) + 4, "text-anchor": "end" }, m);
  }
  add(svg, "text", { x: X(0), y: total - 6, "text-anchor": "middle" }, "x, left to right (metres)");
  const middle = Y(height / 2);
  add(svg, "text", { x: 11, y: middle, "text-anchor": "middle", transform: `rotate(-90 11 ${middle})` }, yName);
  body(X, Y, scale);

  const frame = frameAt(tick);
  for (const p of frame ? frame.points : [])
    add(svg, "circle", { class: known(tick) ? "point" : "point old", cx: X(p.x), cy: Y(p[depth]), r: 4.5 });
  svg.setAttribute("aria-label", `${depth === "y" ? "View from above, x and y in metres." : "View from the sensor, x and height in metres."} ${describe(tick)[0]}.`);
}

function drawPlots() {
  const [near, far] = room.zone_y;
  const [sx, sy] = room.still;
  plot($("plan"), "y", 6, "y, away from sensor (metres)", (X, Y, scale) => {
    const svg = $("plan");
    add(svg, "line", { class: "wall", x1: X(-3), x2: X(-room.door_x), y1: Y(room.wall_y), y2: Y(room.wall_y) });
    add(svg, "line", { class: "wall", x1: X(room.door_x), x2: X(3), y1: Y(room.wall_y), y2: Y(room.wall_y) });
    add(svg, "text", { x: X(-2.9), y: Y(room.wall_y) - 7 }, "Wall");
    add(svg, "rect", { class: "zone", x: X(-room.zone_x), y: Y(far), width: 2 * room.zone_x * scale, height: (far - near) * scale });
    if (scene.walker) {
      const [[x1, y1], [x2, y2]] = room.walk;
      add(svg, "line", { class: "scripted", x1: X(x1), y1: Y(y1), x2: X(x2), y2: Y(y2) });
      add(svg, "text", { x: X(x2) + 8, y: Y(y2) + 4 }, "Scripted walk");
    }
    add(svg, "circle", { class: "scripted", cx: X(sx), cy: Y(sy), r: 0.3 * scale });
    add(svg, "text", { x: X(sx), y: Y(sy - 0.3) + 15, "text-anchor": "middle" }, "Still target");
    add(svg, "path", { class: "sensor", d: `M${X(0) - 8} ${Y(0)}h16l-8 -12z` });
    add(svg, "text", { x: X(0) + 13, y: Y(0) - 5 }, "Sensor");
  });
  plot($("front"), "z", 3, "z, height (metres)", (X, Y, scale) => {
    const svg = $("front");
    add(svg, "rect", { class: "door", x: X(-room.door_x), y: Y(room.door_z), width: 2 * room.door_x * scale, height: room.door_z * scale });
    add(svg, "text", { x: X(0), y: Y(room.door_z) - 6, "text-anchor": "middle" }, "Doorway");
    add(svg, "rect", { class: "scripted", x: X(sx - 0.3), y: Y(1.35), width: 0.6 * scale, height: 1.35 * scale });
    add(svg, "text", { x: X(sx), y: Y(1.35) - 6, "text-anchor": "middle" }, "Still target");
  });
}

function draw() {
  const tick = scene.ticks[at];
  const frame = frameAt(tick);
  const last = scene.ticks.length - 1;
  const [headline, detail] = describe(tick);
  $("status").dataset.status = tick.status;
  $("headline").textContent = headline;
  $("detail").textContent = detail;
  const badge = { points: "Current", empty: "Current, no points", stale: "Unknown, not current", missing: "Unknown, no frame" }[tick.status];
  for (const node of document.querySelectorAll(".badge")) {
    node.textContent = badge;
    node.classList.toggle("unknown", !known(tick));
  }
  const facts = [
    ["Frame age", tick.age_ms === null ? "None yet" : seconds(tick.age_ms)],
    ["Doorway zone", { on: "Points inside", off: "No points inside", unavailable: "Unknown" }[tick.zone]],
    ["Session", frame ? frame.session : "None yet"],
    ["Sequence", frame ? frame.seq : "None yet"],
    ["Skipped numbers", tick.skipped],
    ["Late, discarded", tick.late],
    ["Invalid, rejected", tick.rejected],
    ["Restarts", tick.restarts],
  ];
  $("facts").replaceChildren(...facts.map(([name, value]) => {
    const group = document.createElement("div");
    const dt = document.createElement("dt");
    const dd = document.createElement("dd");
    dt.textContent = name;
    dd.textContent = value;
    group.append(dt, dd);
    return group;
  }));

  $("table-note").textContent = !frame ? "No frame received." : known(tick)
    ? `${plural(frame.points.length, "current point")}.`
    : `${plural(frame.points.length, "last known point")}, ${seconds(tick.age_ms)} old. Not current.`;
  $("rows").replaceChildren(...(frame ? frame.points : []).map((p, i) => {
    const row = document.createElement("tr");
    for (const value of [i + 1, p.x.toFixed(2), p.y.toFixed(2), p.z.toFixed(2)]) row.insertCell().textContent = value;
    return row;
  }));

  const clock = seconds(at * data.tick_ms);
  $("clock").textContent = clock;
  $("time").value = at;
  $("time").setAttribute("aria-valuetext", `${clock}. ${headline}`);
  $("prev").disabled = at === 0;
  $("next").disabled = at === last;
  $("change").disabled = nextChange() < 0;
  $("play").textContent = timer ? "Pause" : at === last ? "Replay" : "Play";
  // Speak only when the meaning changes, not on every frame during playback.
  const message = `${scene.name}. ${tick.status === "points" ? "Fresh frame with points" : headline}`;
  if (message !== announced) $("live").textContent = announced = message;
  drawPlots();
}

function nextChange() {
  const ticks = scene.ticks;
  return ticks.findIndex((t, i) => i > at && (t.status !== ticks[i - 1].status || t.restarts !== ticks[i - 1].restarts));
}

function stop() {
  clearInterval(timer);
  timer = 0;
}

function go(index) {
  stop();
  at = Math.max(0, Math.min(scene.ticks.length - 1, index));
  draw();
}

function choose(next, index) {
  scene = next;
  $("scene-" + scene.key).checked = true;
  $("note").textContent = scene.note;
  $("time").max = scene.ticks.length - 1;
  $("rehearsal").textContent = {
    found: "Points entered the doorway zone near the invented camera crossing, so the doorway scorer counts it as supported.",
    lost: "Radar coverage was broken near the invented camera crossing. The doorway scorer calls this lost, not a miss.",
    none: "This scene has no invented camera crossing to check.",
  }[scene.rehearsal];
  const kind = (t) => (known(t) ? t.status : "unknown");
  const span = scene.ticks.length - 1;
  const strip = [];
  for (let start = 0, i = 1; i <= scene.ticks.length; i++) {
    if (i < scene.ticks.length && kind(scene.ticks[i]) === kind(scene.ticks[start])) continue;
    const seg = document.createElement("i");
    seg.className = "seg " + kind(scene.ticks[start]);
    seg.style.left = (start / span) * 100 + "%";
    seg.style.width = ((Math.min(i, span) - start) / span) * 100 + "%";
    strip.push(seg);
    start = i;
  }
  $("strip").replaceChildren(...strip);
  go(index);
}

for (const item of scenes) {
  const label = document.createElement("label");
  const input = document.createElement("input");
  input.type = "radio";
  input.name = "scene";
  input.id = "scene-" + item.key;
  input.addEventListener("change", () => choose(item, at));
  label.append(input, item.name);
  $("scenes").append(label);
}
$("play").addEventListener("click", () => {
  if (timer) return go(at);
  if (at === scene.ticks.length - 1) at = 0;
  timer = setInterval(() => {
    at += 1;
    if (at === scene.ticks.length - 1) stop();
    draw();
  }, data.tick_ms);
  draw();
});
$("prev").addEventListener("click", () => go(at - 1));
$("next").addEventListener("click", () => go(at + 1));
$("change").addEventListener("click", () => go(nextChange()));
$("time").addEventListener("input", (event) => go(Number(event.target.value)));
new ResizeObserver(drawPlots).observe($("plan"));

// Open at a moment with #scene@seconds, such as #empty@12
function fromHash() {
  const [key, time] = location.hash.slice(1).split("@");
  const index = Math.round((Number(time || 8) * 1000) / data.tick_ms);
  choose(scenes.find((s) => s.key === key) || scenes[0], Number.isFinite(index) ? index : 0);
}
window.addEventListener("hashchange", fromHash);
fromHash();
