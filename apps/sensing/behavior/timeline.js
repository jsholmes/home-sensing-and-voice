"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const { step, rows, intervals } = JSON.parse($("data").textContent);

  // All replay data enters the page through textContent.
  function el(tag, props = {}, ...children) {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children);
    return node;
  }
  const words = (value) => {
    const text = String(value).replace(/[_-]+/g, " ").trim();
    return text.charAt(0).toUpperCase() + text.slice(1);
  };
  const time = (total) => {
    const pad = (n) => String(n).padStart(2, "0");
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor(total / 60) % 60;
    return (hours ? hours + ":" : "") + pad(minutes) + ":" + pad(total % 60);
  };
  const span = (a, b) => time(a) + "–" + time(b);

  if (!rows.length) {
    $("summary").textContent = "This replay contains no rows.";
    document.querySelector("main").hidden = true;
    return;
  }

  const first = rows[0].t;
  const last = Math.max(
    rows[rows.length - 1].t + step,
    ...intervals.map((i) => i.end),
  );
  const percent = (t) =>
    (100 * (Math.min(last, Math.max(first, t)) - first)) / (last - first);
  const place = (node, start, end) => {
    node.style.left = percent(start) + "%";
    node.style.width = percent(end) - percent(start) + "%";
    return node;
  };

  // Labels and fills. Unknown is always striped, never a solid state.
  const TRACKS = [
    ["sleep", "Sleep", { awake: "awake", asleep: "asleep" }],
    ["feed", "Feeding", { active: "feeding", none: "none" }],
    ["method", "Method", { bottle: "one", breast: "two", uncertain: "three" }],
    ["support", "Support", { held: "one", crib: "two", transfer: "three" }],
    [
      "visibility",
      "Visibility",
      { clear: "one", partial: "two", hidden: "three", empty: "none" },
    ],
    ["health", "Input health", { ok: "one", degraded: "three", offline: "gap" }],
  ];
  const label = (key, value) =>
    key === "feed" && value === "none"
      ? "None seen"
      : key === "feed" && value === "active"
        ? "Apparent feed"
        : key === "health" && value === "ok"
          ? "OK"
          : words(value);

  const landmarks = document.querySelectorAll(".landmarks button");
  let selected = 0;
  let linked = null;
  let corrections = [];
  let nextId = 1;
  const values = {};

  function runs(match) {
    const out = [];
    rows.forEach((row) => {
      const value = match(row);
      const run = out[out.length - 1];
      if (run && run.value === value && run.end === row.t)
        run.end = row.t + step;
      else out.push({ value, start: row.t, end: row.t + step });
    });
    return out;
  }
  function segment(start, end, className, text) {
    return place(
      el("div", { className: "seg " + className }, el("span", { textContent: text })),
      start,
      end,
    );
  }
  function track(key, name, main) {
    const value = (values[key] = el("b"));
    const lane = el("div", { className: "lane" });
    const node = el(
      "div",
      { className: "track" + (main ? " main" : "") },
      el("div", { className: "name" }, el("span", { textContent: name }), value),
      lane,
    );
    node.dataset.track = key;
    return { node, lane };
  }

  function rail(axis) {
    const node = el("div", { className: "rail" });
    const bound = ([a, b]) => {
      const open = a === null ? " open-start" : b === null ? " open-end" : "";
      const node = el("i", { className: "bound" + open });
      if (!open) return place(node, a, b);
      node.style.left = percent(a ?? b) + "%";
      return node;
    };
    for (const item of intervals.filter((i) => i.axis === axis)) {
      const confirm = el("i", { className: "confirm" });
      confirm.style.left = percent(item.confirmed) + "%";
      node.append(
        place(el("i", { className: "run" }), item.start, item.end),
        bound(item.onset),
        bound(item.offset),
        confirm,
      );
    }
    return node;
  }

  const host = $("tracks");
  for (const [key, name, fills] of TRACKS) {
    const main = key === "sleep" || key === "feed";
    const { node, lane } = track(key, name, main);
    for (const run of runs((row) => row[key]))
      lane.append(
        segment(run.start, run.end, fills[run.value] || "gap", label(key, run.value)),
      );
    if (main) node.append(rail(key));
    host.append(node);
  }
  const evidence = track("linked", "Linked evidence");
  evidence.lane.classList.add("empty");
  host.append(evidence.node);
  host.append(
    el("p", {
      className: "split",
      textContent: "Your corrections, separate from the estimates above",
    }),
  );
  const reviewLanes = {};
  for (const [key, name] of [["sleep", "Sleep review"], ["feed", "Feeding review"]]) {
    const { node, lane } = track("review-" + key, name);
    lane.classList.add("empty");
    reviewLanes[key] = lane;
    host.append(node);
  }
  const axis = el("div", { className: "axis" });
  host.append(axis);

  function layout() {
    const width = $("scrub").clientWidth;
    const minimum = ((last - first) * 72) / Math.max(width, 1);
    const nice = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600];
    const gap =
      nice.find((n) => n >= minimum) || Math.ceil(minimum / 3600) * 3600;
    axis.replaceChildren();
    for (let t = first; t <= last; t += gap) {
      if (t !== first && ((last - t) / (last - first)) * width < 24) break;
      const tick = el("span", { textContent: time(t) });
      tick.style.left = percent(t) + "%";
      axis.append(tick);
    }
    // Omit a label rather than clip it. The selected value is always shown.
    for (const seg of host.querySelectorAll(".seg")) {
      const text = seg.firstChild;
      text.hidden = false;
      text.hidden = text.offsetWidth + text.offsetLeft > seg.clientWidth;
    }
    flag();
  }
  function flag() {
    const width = $("scrub").clientWidth;
    const at = (percent(rows[selected].t + step / 2) / 100) * width;
    $("band").style.setProperty(
      "--shift",
      at < 34 ? "-6px" : at > width - 34 ? "calc(-100% + 6px)" : "-50%",
    );
  }

  const linkKey = (link) => link && JSON.stringify([link.source, link.text]);
  const has = (row, link) =>
    link.source === "reason"
      ? row.reasons.includes(link.text)
      : row.views.some(
          (v) => v.view === link.source && v.cues.includes(link.text),
        );
  function setLink(link) {
    linked = linkKey(linked) === linkKey(link) ? null : link;
    evidence.lane.replaceChildren();
    if (linked)
      for (const run of runs((row) => has(row, linked)))
        if (run.value) evidence.lane.append(segment(run.start, run.end, "match", ""));
    for (const button of document.querySelectorAll(".cues button"))
      button.setAttribute(
        "aria-pressed",
        String(button.dataset.link === linkKey(linked)),
      );
    showLinked();
    const count = linked ? rows.filter((row) => has(row, linked)).length : 0;
    $("live").textContent = linked
      ? words(linked.text) + " appears in " + count + " of " + rows.length + " rows"
      : "Evidence link cleared";
  }
  function showLinked() {
    values.linked.textContent = linked
      ? (linked.source === "reason" ? "" : "View " + linked.source + ": ") +
        words(linked.text)
      : "None selected";
  }
  function cueButtons(source, items) {
    if (!items.length)
      return [el("p", { className: "absent", textContent: "None recorded" })];
    return items.map((text) => {
      const link = { source, text };
      const button = el("button", { type: "button", textContent: words(text) });
      button.dataset.link = linkKey(link);
      button.setAttribute(
        "aria-pressed",
        String(button.dataset.link === linkKey(linked)),
      );
      button.addEventListener("click", () => setLink(link));
      return button;
    });
  }

  const correctionAt = (key, t) =>
    corrections.find((c) => c.axis === key && c.start <= t && t < c.end);
  function showReviewValues() {
    for (const key of ["sleep", "feed"]) {
      const found = correctionAt(key, rows[selected].t);
      values["review-" + key].textContent = found
        ? label(key, found.value)
        : "No correction";
    }
  }

  function select(index, announce) {
    selected = Math.min(rows.length - 1, Math.max(0, index));
    const row = rows[selected];
    for (const button of landmarks) {
      if (Number(button.dataset.at) === row.t) button.setAttribute("aria-current", "time");
      else button.removeAttribute("aria-current");
    }
    const range = span(row.t, row.t + step);
    place($("band"), row.t, row.t + step);
    $("band").dataset.time = time(row.t);
    flag();
    $("when").textContent = $("clock").textContent = range;
    const state = TRACKS.map(([key, name]) => {
      const text = (values[key].textContent = label(key, row[key]));
      const missing = row[key] === "unknown" || row[key] === "offline";
      return el(
        "div",
        {},
        el("dt", { textContent: name }),
        el("dd", { textContent: text, className: missing ? "missing" : "" }),
      );
    });
    $("state").replaceChildren(...state);

    const notes = intervals
      .filter((i) => i.start <= row.t && row.t < i.end)
      .map((i) => {
        const name = i.axis === "sleep" ? "Asleep" : "Apparent feed";
        return row.t < i.confirmed
          ? name + " was backdated here after the rule was met at " + time(i.confirmed) + "."
          : name + " met the replay rule at " + time(i.confirmed) + ".";
      });
    if (!notes.length) notes.push("No estimated interval covers this time.");
    $("context").replaceChildren(
      ...notes.map((text) => el("p", { textContent: text })),
    );
    $("reasons").replaceChildren(...cueButtons("reason", row.reasons));
    $("views").replaceChildren(
      ...["A", "B"].map((name) =>
        el(
          "div",
          {},
          el("h3", { textContent: "Simulated view " + name }),
          el(
            "div",
            { className: "cues" },
            ...cueButtons(
              name,
              row.views.filter((v) => v.view === name).flatMap((v) => v.cues),
            ),
          ),
        ),
      ),
    );
    showReviewValues();

    const description =
      range +
      ". Sleep: " + label("sleep", row.sleep) +
      ". Feeding: " + label("feed", row.feed);
    $("scrub").setAttribute("aria-valuenow", row.t);
    $("scrub").setAttribute("aria-valuetext", description);
    if (announce) $("live").textContent = description;
    $("prev").disabled = selected === 0;
    $("next").disabled = selected === rows.length - 1;
    $("prev-change").disabled = change(-1) < 0;
    $("next-change").disabled = change(1) < 0;
  }

  // Selection advances by row, so times missing from the replay stay visible gaps.
  function nearest(t) {
    let best = 0;
    rows.forEach((row, i) => {
      if (Math.abs(row.t + step / 2 - t) < Math.abs(rows[best].t + step / 2 - t))
        best = i;
    });
    return best;
  }
  function change(direction) {
    for (let i = selected + direction; i >= 0 && i < rows.length; i += direction)
      if (
        i > 0 &&
        (TRACKS.some(([key]) => rows[i][key] !== rows[i - 1][key]))
      )
        return i;
    return direction < 0 && selected > 0 ? 0 : -1;
  }

  const scrub = $("scrub");
  scrub.setAttribute("aria-valuemin", first);
  scrub.setAttribute("aria-valuemax", rows[rows.length - 1].t);
  const pointerRow = (event) => {
    const box = scrub.getBoundingClientRect();
    const share = (event.clientX - box.left) / box.width;
    return nearest(first + share * (last - first));
  };
  let dragging = false;
  scrub.addEventListener("pointerdown", (event) => {
    if (event.button) return;
    dragging = true;
    scrub.setPointerCapture(event.pointerId);
    $("ghost").hidden = true;
    select(pointerRow(event));
  });
  scrub.addEventListener("pointermove", (event) => {
    const index = pointerRow(event);
    if (dragging) return select(index);
    if (event.pointerType === "touch") return;
    const row = rows[index];
    const at = percent(row.t + step / 2);
    $("ghost").hidden = false;
    $("ghost").style.left = at + "%";
    $("ghost").classList.toggle("flip", at > 60);
    $("ghost").firstElementChild.textContent =
      time(row.t) + " " + label("sleep", row.sleep) + ", " +
      label("feed", row.feed).toLowerCase();
  });
  for (const name of ["pointerup", "pointercancel"])
    scrub.addEventListener(name, () => (dragging = false));
  scrub.addEventListener("pointerleave", () => ($("ghost").hidden = true));
  scrub.addEventListener("keydown", (event) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const target = {
      ArrowLeft: selected - 1,
      ArrowDown: selected - 1,
      ArrowRight: selected + 1,
      ArrowUp: selected + 1,
      PageDown: selected - 6,
      PageUp: selected + 6,
      Home: 0,
      End: rows.length - 1,
    }[event.key];
    if (target === undefined) return;
    event.preventDefault();
    select(target);
  });
  $("prev").addEventListener("click", () => select(selected - 1, true));
  $("next").addEventListener("click", () => select(selected + 1, true));
  $("prev-change").addEventListener("click", () => select(change(-1), true));
  $("next-change").addEventListener("click", () => select(change(1), true));

  const bounds = ([a, b]) =>
    a === null
      ? "By " + time(b) + ", earliest time unknown"
      : b === null
        ? "After " + time(a) + ", latest time unknown"
        : a === b
          ? time(a)
          : time(a) + " to " + time(b);
  for (const item of intervals) {
    const name = item.axis === "sleep" ? "Asleep" : "Apparent feed";
    const jump = el(
      "button",
      { type: "button", className: item.axis },
      el("span", { textContent: name }),
      el("span", { className: "time", textContent: span(item.start, item.end) }),
    );
    jump.addEventListener("click", () => {
      select(nearest(item.start + step / 2), true);
      $("plot").scrollIntoView({ block: "nearest" });
    });
    const methods = [...new Set(rows.filter((r) => r.t >= item.start && r.t < item.end)
      .map((r) => label("method", r.method)))];
    const facts = [
      ...(item.axis === "feed" ? [["Method", methods.join(" / ")]] : []),
      ["Possible start", bounds(item.onset)],
      ["Possible end", bounds(item.offset)],
      ["Rule met at", time(item.confirmed)],
    ].flatMap(([k, v]) => [
      el("dt", { textContent: k }),
      el("dd", { textContent: v }),
    ]);
    $("intervals").append(el("li", {}, jump, el("dl", {}, ...facts)));
  }
  if (!intervals.length)
    $("intervals").append(
      el("li", { textContent: "No interval met the confirmation rule." }),
    );

  function readings() {
    const options = $("axis").value === "sleep"
      ? ["awake", "asleep", "unknown"]
      : ["active", "none", "unknown"];
    $("reading").replaceChildren(
      ...options.map((value) =>
        el("option", { value, textContent: label($("axis").value, value) }),
      ),
    );
  }
  const option = (t) => el("option", { value: t, textContent: time(t) });
  $("from").append(...rows.map((row) => option(row.t)));
  $("to").append(...rows.map((row) => option(row.t + step)));
  $("axis").addEventListener("change", readings);
  $("set-from").addEventListener("click", () => {
    $("from").value = rows[selected].t;
    $("message").textContent = "Start set to " + time(rows[selected].t) + ".";
  });
  $("set-to").addEventListener("click", () => {
    $("to").value = rows[selected].t + step;
    $("message").textContent = "End set to " + time(rows[selected].t + step) + ".";
  });
  $("add").addEventListener("click", () => {
    const item = {
      id: nextId,
      axis: $("axis").value,
      value: $("reading").value,
      start: Number($("from").value),
      end: Number($("to").value),
    };
    if (item.end <= item.start) {
      $("message").textContent = "Choose an end time after the start time.";
      return;
    }
    if (
      corrections.some(
        (c) => c.axis === item.axis && c.start < item.end && item.start < c.end,
      )
    ) {
      $("message").textContent =
        "This overlaps another correction on the same track. Remove that one or change the times.";
      return;
    }
    nextId += 1;
    corrections.push(item);
    corrections.sort((a, b) => a.start - b.start);
    $("message").textContent = "Correction added. The estimate is unchanged.";
    showCorrections();
  });
  function showCorrections() {
    for (const key of ["sleep", "feed"])
      reviewLanes[key].replaceChildren(
        ...corrections
          .filter((c) => c.axis === key)
          .map((c) => segment(c.start, c.end, "review-mark", label(key, c.value))),
      );
    $("corrections").replaceChildren(
      ...corrections.map((c) => {
        const name = (c.axis === "sleep" ? "Sleep: " : "Feeding: ") + label(c.axis, c.value);
        const remove = el("button", { type: "button", textContent: "Remove" });
        remove.setAttribute("aria-label", "Remove " + name + ", " + span(c.start, c.end));
        remove.addEventListener("click", () => {
          corrections = corrections.filter((other) => other.id !== c.id);
          $("message").textContent = "Correction removed.";
          showCorrections();
          $("add").focus();
        });
        return el(
          "li",
          {},
          el(
            "div",
            {},
            name,
            el("span", { className: "time", textContent: span(c.start, c.end) }),
          ),
          remove,
        );
      }),
    );
    showReviewValues();
    layout();
  }

  const columns = ["Time", ...TRACKS.map((t) => t[1]), "Reasons", "View A", "View B"];
  document.querySelector("thead").append(
    el("tr", {}, ...columns.map((c) => el("th", { scope: "col", textContent: c }))),
  );
  document.querySelector("tbody").append(
    ...rows.map((row) => {
      const cues = (name) =>
        row.views.filter((v) => v.view === name).flatMap((v) => v.cues);
      const cells = [
        ...TRACKS.map(([key]) => label(key, row[key])),
        ...[row.reasons, cues("A"), cues("B")].map((c) => c.map(words).join(", ")),
      ];
      return el(
        "tr",
        {},
        el("th", { scope: "row", textContent: span(row.t, row.t + step) }),
        ...cells.map((c) => el("td", { textContent: c })),
      );
    }),
  );

  const unknown = (key) =>
    time(rows.filter((row) => row[key] === "unknown").length * step);
  $("summary").textContent =
    time(last - first) + " of replay. Sleep is unknown for " + unknown("sleep") +
    " and feeding for " + unknown("feed") + ".";
  readings();
  showLinked();
  const jump = (button) => nearest(Number(button.dataset.at) + step / 2);
  for (const button of landmarks) {
    button.onclick = () => {
      select(jump(button), true);
      scrub.focus({ preventScroll: true });
      document.querySelector(".stage").scrollIntoView({ block: "nearest" });
    };
  }
  const start = document.querySelector(".landmarks [data-start]");
  select(start ? jump(start) : intervals.length ? nearest(intervals[0].start + step / 2) : 0);
  $("from").value = rows[selected].t;
  $("to").value = rows[selected].t + step;
  new ResizeObserver(layout).observe(scrub);
  layout();
})();
