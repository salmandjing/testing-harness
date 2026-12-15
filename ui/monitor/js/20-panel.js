// The instrument panel: the status word and its sentence, three readings with their targets
// and tapes, six lamps. The engine computed every number (monitor.json); the page lays them out
// and counts nothing.

// The status's sentence as every place shows it: what it is judged from first, when the engine
// names it (its basis), then why.
function monSaid(s) {
  const why = s && typeof s.why === "string" ? s.why : "";
  const basis = s && typeof s.basis === "string" ? s.basis : "";
  return basis && why ? basis + " " + why : basis || why;
}

// A snapshot counted twice: the engine's second count (separate code over the kept calls), drawn
// as it is. All agree: one quiet line under the panel. Any differ: a banner above the panel that
// cannot be missed, and the same below it. A snapshot that carries no second count says nothing.
function monRecount(m) {
  const r = m && m.recount;
  return r && typeof r === "object" && !Array.isArray(r) ? r : null;
}
function monRecountBanner(m) {
  const r = monRecount(m);
  return r && monList(r.differs).length ? monRecountAlarm(r, "mon-recount-top") : null;
}
function monRecountLine(m) {
  const r = monRecount(m);
  if (!r) return null;
  if (monList(r.differs).length) return monRecountAlarm(r, "mon-recount-below");
  if (!monNum(r.agreed)) return null;
  const n = r.agreed;
  return h("p", { class: "mon-recount muted small" }, "Counted twice: " + monPlural(n, "number") + " on this page "
    + (n === 1 ? "was" : "were") + " recounted from the kept calls by separate code, and " + (n === 1 ? "agrees" : "agree") + "." + monNotCounted(r));
}
function monRecountAlarm(r, place) {
  const rows = monList(r.differs);
  return h("div", { class: "mon-recount-alarm " + place, role: place === "mon-recount-top" ? "alert" : null },
    h("p", null, "The second count differs on " + monPlural(rows.length, "number") + ". Do not rely on " + (rows.length === 1 ? "it" : "them") + " until this is fixed:"),
    h("ul", { class: "mon-recount-list" }, rows.map((d) => h("li", null, String(d.where || "a number") + ": the page says "
      + monRecountValue(d.page) + ", the second count " + monRecountValue(d.recount)))));
}
// What the second count does not count, in its words: the lamps read from the org, then the rest.
function monNotCounted(r) {
  const all = (Array.isArray(r.notCounted) ? r.notCounted : []).filter((x) => typeof x === "string" && x);
  const lamp = /^the (.+) lamp$/;
  const lamps = all.map((x) => lamp.exec(x)).filter(Boolean).map((x) => x[1]);
  const rest = all.filter((x) => !lamp.test(x));
  const and = (xs) => (xs.length < 2 ? xs.join("") : xs.slice(0, -1).join(", ") + " and " + xs[xs.length - 1]);
  return (lamps.length ? " Not recounted: the " + and(lamps) + (lamps.length === 1 ? " lamp, which is" : " lamps, which are") + " read from Genesys Cloud." : "")
    + (rest.length ? " Not in the second count: " + rest.join("; ") + "." : "");
}
// A value as the second count gave it, as text: a number, words, a list or named counts.
function monRecountValue(v) {
  if (v === null || v === undefined) return "none";
  if (Array.isArray(v)) return v.length ? "[" + v.map(monRecountValue).join(", ") + "]" : "none";
  if (typeof v === "object") return Object.keys(v).map((k) => k + " " + monRecountValue(v[k])).join(", ") || "none";
  return String(v);
}

// The lane in words: Production, or Test (a test org's number). Anything else as it is written.
function monLaneWords(m) {
  const lane = String((m && m.lane) || "").toLowerCase();
  if (lane === "production") return "Production";
  if (lane === "test" || lane === "test-line") return "Test";
  return cap(String((m && m.lane) || ""));
}

// The panel's top line: the lane, then what the readings judge (the window's own words).
function monLane(m) {
  const win = m.window && typeof m.window === "object" ? m.window : {};
  const label = typeof win.label === "string" ? win.label : "";
  return [monLaneWords(m), label].filter(Boolean).join(" · ");
}

function monHud(m) {
  const r = m.readings;
  const s = m.status;
  const word = monWord(s.word);
  const how = typeof m.milestone === "string" && m.milestone ? " · " + m.milestone : "";
  return h("div", { class: "mon-hud" },
    h("div", { class: "mon-top" },
      h("span", { class: "mon-cap mon-live" }, h("i", null), monLane(m)),
      monAlertChip(m),
      h("span", { class: "mon-cap mon-when" }, "Snapshot " + monWhen(m.takenAt) + how),
      monRefresh()),
    monFresh(m),
    monNotes(m),
    h("div", { class: "mon-status" },
      h("span", { class: "mon-word" + (word ? " mon-" + word.toLowerCase() : "") }, word || String(s.word || "Unknown")),
      h("span", { class: "mon-why" }, monSaid(s)),
      typeof s.next === "string" && s.next ? h("span", { class: "mon-next" }, s.next) : null),
    h("div", { class: "mon-inst" }, monOutcome(r.outcome || {}), monResponse(r.response || {}), monFaults(r.faults || {}, monList(m.lamps))));
}

// Refresh. Served by the project's local server (`view` starts it), the button asks it for a
// snapshot with the token the server put into this page, then the page reloads and says when.
// Opened from its file there is no server, so no button: the line says how to take a snapshot.
// The switch, off by default and remembered, asks every 5 minutes while this page shows and is
// served.
function monToken() {
  if (location.protocol !== "http:") return "";
  const meta = document.querySelector('meta[name="monitor-token"]');
  return (meta && meta.getAttribute("content")) || "";
}

function monCommand(verb) { return "uv run th " + (PAGE.project.id || "<ID>") + " " + verb; }

function monRefresh() {
  const token = monToken();
  const said = h("span", { class: "mon-said", role: "status", "aria-live": "polite" });
  if (!token) {
    return h("span", { class: "mon-refreshes mon-nofresh" },
      h("span", { class: "mon-said" }, "For a Refresh button open this page with ", h("code", null, monCommand("view"))));
  }
  const button = h("button", { type: "button", class: "mon-refresh" }, "Refresh");
  let updated = null;
  try {
    updated = sessionStorage.getItem("monitor-updated");
    sessionStorage.removeItem("monitor-updated");
  } catch (e) { /* storage blocked: the page still works */ }
  if (updated) said.textContent = "Updated " + clockOf(updated);
  const ask = () => monAsk(token, button, said);
  button.addEventListener("click", ask);
  return h("span", { class: "mon-refreshes no-print" }, button, monAuto(ask), said);
}

// One ask at a time: the server says what stopped it (busy, too soon, the org unread) in words
// the page shows as they are.
function monAsk(token, button, said) {
  if (button.getAttribute("aria-disabled") === "true") return;
  button.setAttribute("aria-disabled", "true");
  said.textContent = "Refreshing…";
  const stopped = (why) => { button.removeAttribute("aria-disabled"); said.textContent = why; };
  fetch("/refresh", { method: "POST", headers: { "X-Monitor-Token": token }, cache: "no-store" })
    .then((res) => res.json())
    .then((answer) => {
      if (!answer || answer.ok !== true) {
        stopped(answer && typeof answer.error === "string" ? answer.error : "The refresh stopped.");
        return;
      }
      try {
        sessionStorage.setItem("monitor-updated", String(answer.at || ""));
        sessionStorage.setItem(SCROLL_KEY, String(window.scrollY));
      } catch (e) { /* not kept: the page still reloads */ }
      location.reload();
    })
    .catch(() => stopped("The page's server did not answer: run " + monCommand("view") + " to start it again."));
}

function monAutoKey() { return "ava-monitor-auto:" + (PAGE.project.id || ""); }
function monAutoEveryMs() { return 5 * 60 * 1000; }
// The timed refresh is on: the page is served (it has a token) and the switch is on.
function monAutoOn() { return !!monToken() && stored(monAutoKey()) === "on"; }

function monAuto(ask) {
  const key = monAutoKey();
  const every = monAutoEveryMs();
  const loaded = Date.now();
  const box = h("input", { type: "checkbox" });
  box.checked = stored(key) === "on";
  const last = () => {
    try { return Number(sessionStorage.getItem("monitor-auto-at")) || loaded; } catch (e) { return loaded; }
  };
  const mark = () => {
    try { sessionStorage.setItem("monitor-auto-at", String(Date.now())); } catch (e) { /* ignore */ }
  };
  box.addEventListener("change", () => {
    store(key, box.checked ? "on" : "off");
    if (box.checked) mark();
  });
  setInterval(() => {
    if (!box.checked || document.visibilityState !== "visible") return;
    if (Date.now() - last() < every) return;
    mark();
    ask();
  }, 15000);
  return h("label", { class: "mon-auto" }, box, "Refresh every 5 minutes");
}

// How current the snapshot is, above the readings: a running watch, as its heartbeat says (the
// engine's, given to the page when it was made), then the snapshot's age once it is older than
// what keeps it current allows. Both are looked at again every 30 seconds while the page stays
// open, so a watch that stopped, or a timed refresh whose server is gone, says so without a
// reload.
function monFresh(m) {
  const box = h("div", { class: "mon-fresh", "aria-live": "polite" });
  let said = null;
  const fill = () => {
    const lines = [monWatcher(), monAge(m)].filter(Boolean);
    const now = lines.map((x) => x.className + "|" + x.textContent).join("\n");
    if (now === said) return;
    said = now;
    box.replaceChildren(...lines);
  };
  fill();
  setInterval(fill, 30000);
  return box;
}

// The heartbeat of a running watch, or null (none, or stopped).
function monBeat() {
  const b = PAGE.watch;
  return b && typeof b === "object" && !Array.isArray(b) && monNum(b.every) ? b : null;
}

// What the watch is doing: late once this page's clock passes the time its next round was due
// (it has stopped or is stuck: a closed laptop, a closed terminal), failing when its latest
// rounds took no snapshot (why, in the engine's words), else how often.
function monWatcher() {
  const b = monBeat();
  if (!b) return null;
  const every = "every " + b.every + " min";
  const due = new Date(String(b.dueBy || "")).getTime();
  if (!Number.isNaN(due) && Date.now() > due) {
    return h("p", { class: "mon-watcher mon-watcher-warn" }, "The watch has not run since "
      + monWhen(b.lastAttempt || b.startedAt) + ", though it takes a snapshot " + every + ": it has stopped or is stuck.");
  }
  const failed = monNum(b.failedInRow) ? b.failedInRow : 0;
  if (failed > 0) {
    const rounds = failed === 1 ? "The watch's last round" : "The watch's last " + failed + " rounds";
    const why = typeof b.lastError === "string" && b.lastError ? ": " + b.lastError : "";
    return h("p", { class: "mon-watcher mon-watcher-warn" }, rounds + " took no snapshot (the latest at " + monWhen(b.lastAttempt) + why + ").");
  }
  return h("p", { class: "mon-watcher" }, "A watch (monitor --watch) takes a snapshot " + every + ".");
}

// The snapshot's age, drawn by the page from its own takenAt, not a reading: said once it is
// older than a day, or than two rounds of what keeps it current (a running watch's, the
// engine's lateAfterMs; the timed refresh's, while it is on).
function monAge(m) {
  const taken = new Date(String(m.takenAt || "")).getTime();
  if (Number.isNaN(taken)) return null;
  const old = Date.now() - taken;
  if (old <= monAgeAllowed()) return null;
  return h("p", { class: "mon-age" }, "This snapshot is " + monAgeWords(old) + " old: calls since then are not on it.");
}
function monAgeAllowed() {
  const limits = [24 * 3600000];
  const b = monBeat();
  if (b && monNum(b.lateAfterMs) && b.lateAfterMs > 0) limits.push(b.lateAfterMs);
  if (monAutoOn()) limits.push(2 * monAutoEveryMs());
  return Math.min(...limits);
}
// "47 minutes" under two hours, "30 hours" under two days, else "8 days".
function monAgeWords(ms) {
  const minutes = Math.floor(ms / 60000);
  if (minutes < 120) return minutes + (minutes === 1 ? " minute" : " minutes");
  const hours = Math.floor(ms / 3600000);
  return hours < 48 ? hours + " hours" : Math.floor(hours / 24) + " days";
}

// What the window did not read or judge, in the engine's words and counts: its own notes (the
// ones the status does not already say), then a gap Genesys Cloud no longer held, calls read in
// part, kept calls with no start or from before the lane began, calls that reached no AVA of the
// project.
function monNotes(m) {
  const w = m.window;
  if (!w || typeof w !== "object") return null;
  const many = (n, one, more) => n + " " + (n === 1 ? one : more);
  const count = (v) => monNum(v) && v > 0 ? v : 0;
  const why = m.status && typeof m.status.why === "string" ? m.status.why : "";
  const lines = (Array.isArray(w.notes) ? w.notes : []).filter((t) => typeof t === "string" && t && !why.includes(t));
  const gaps = monList(w.gaps).filter((g) => typeof g.from === "string" && typeof g.to === "string");
  if (gaps.length) lines.push(gaps.map((g) => "Calls from " + monWhen(g.from) + " to " + monWhen(g.to)).join("; ") + " were not read; Genesys Cloud keeps 10 days.");
  if (count(w.partial)) lines.push(many(w.partial, "call was", "calls were") + " read in part: " + (w.partial === 1 ? "its" : "their") + " first turns fell before a read.");
  if (count(w.undated)) lines.push(many(w.undated, "kept call has", "kept calls have") + " no start time, or one after this snapshot, and " + (w.undated === 1 ? "is" : "are") + " not judged.");
  if (count(w.before)) lines.push(many(w.before, "kept call started", "kept calls started") + " before the lane began and " + (w.before === 1 ? "is" : "are") + " not judged.");
  if (count(w.noAva)) lines.push(many(w.noAva, "call reached", "calls reached") + " no AVA of the project.");
  // this tool's own test calls and texts (monitor_own): left out of every reading
  const own = m.ownLeftOut && typeof m.ownLeftOut === "object" ? m.ownLeftOut : {};
  const gone = [count(own.calls) ? many(own.calls, "call", "calls") : "",
    count(own.texts) ? many(own.texts, "text conversation", "text conversations") : ""].filter(Boolean);
  if (gone.length) lines.push("This tool's own test traffic is left out: " + gone.join(" and ") + ".");
  return lines.length ? lines.map((t) => h("p", { class: "mon-note" }, t)) : null;
}

function monMeter(label, target, big, unit, change, body, ctx, warn) {
  return h("div", { class: "mon-meter" },
    h("div", { class: "mon-row" }, h("span", { class: "mon-cap" }, label), h("span", { class: "mon-cap" }, target)),
    h("div", { class: "mon-val num" + (warn ? " mon-warnv" : "") }, big, unit ? h("small", null, unit) : null),
    change ? h("div", { class: "mon-delta" }, change) : null,
    body,
    ctx ? h("div", { class: "mon-ctx" }, ctx) : null);
}

// A bullet graph (Stephen Few): one blue at three strengths for the bands, the target a tick,
// the value a pointer.
function monTape(lo, hi, bands, target, value, ticks, label) {
  const pct = (v) => Math.max(0, Math.min(100, (v - lo) / (hi - lo) * 100));
  let start = lo;
  const segs = bands.map(([upper, alpha]) => {
    const w = Math.max(0, pct(upper) - pct(start));
    start = upper;
    return h("span", { style: { width: w + "%", background: "rgba(177,202,218," + alpha + ")" } });
  });
  return h("div", { class: "mon-tape", role: "img", "aria-label": label },
    h("div", { class: "mon-bands" }, segs),
    h("div", { class: "mon-target", style: { left: pct(target) + "%" } }),
    monNum(value) ? h("div", { class: "mon-ptr", style: { left: pct(value) + "%" } }) : null,
    h("div", { class: "mon-ticks" }, ticks.map((t) => h("span", null, t))));
}

function monSince(since) {
  if (!since || typeof since !== "object") return "";
  return "the snapshot of " + monWhen(since.at);
}

// A reading's change against the snapshot before, the engine's (given only when both read the
// same lane and org under the same counting rules); the page works none out. Said "against",
// not "since": each snapshot judges its own window (in Production its own last 24 hours), so the
// change compares two windows and is not what happened between the two snapshots.
function monChange(change, since, fmt) {
  if (!monNum(change) || !since || typeof since !== "object") return null;
  if (change === 0) return "Same as " + monSince(since);
  return (change > 0 ? "▲ " : "▼ ") + fmt(Math.abs(change)) + " against " + monSince(since);
}

// The Contained reading. From 20 calls the engine gives a percent; under it a count and no
// percent (its rate and value null), so the tile says "3" of 4 calls, never a percent of a
// handful, and no change in points. The line under it says what is inside the count (hang-ups
// count as contained), what is not contained, each by how it ended, and the calls left out of
// the count because their ending was not recorded.
function monOutcome(o) {
  const counted = monNum(o.count) && monNum(o.of) && o.of > 0 && (o.rate === null || !monNum(o.value));
  const value = monNum(o.value) && !counted ? o.value : null;
  const target = monNum(o.target) ? o.target : 100;
  const calls = (n) => n + (n === 1 ? " call" : " calls");
  const judged = counted && typeof o.judged === "string" && o.judged ? o.judged : "";
  const big = counted ? String(o.count) : value == null ? "n/a" : String(value);
  const unit = counted ? "of " + calls(o.of) : value == null ? "" : "%";
  const said = counted ? o.count + " of " + calls(o.of) + (judged ? "; " + judged : "") : (value == null ? "not read" : value + "%") + " against " + target + "%";
  return monMeter("Contained", "Target " + target + "%", big, unit,
    counted ? null : monChange(o.change, o.since, (v) => v + " pt"),
    monTape(0, 100, [[60, 0.10], [target, 0.2], [100, 0.34]], target, value, ["0", "25", "50", "75", "100"], "Contained " + said),
    monOutcomeLines(o, counted, judged),
    value != null && value < target);
}

function monOutcomeLines(o, counted, judged) {
  const n = (v) => monNum(v) && v > 0 ? v : 0;
  const lines = [];
  if (!counted) lines.push(monCount(o.count) + " of " + monCount(o.of) + (o.of === 1 ? " call" : " calls") + " contained");
  if (n(o.hungUp)) lines.push((counted ? "Of the " + monCount(o.count) + " contained, " : "of them ") + o.hungUp + " hung up");
  const first = lines.length ? cap(lines.join(", ")) + "." : "";
  const not = [[o.transferred, "transferred"], [o.errors, o.errors === 1 ? "error" : "errors"], [o.guardrailExits, "ended by a guardrail"], [o.dropped, "dropped"]]
    .filter(([v]) => n(v)).map(([v, words]) => v + " " + words);
  const second = not.length ? "Not contained: " + not.join(", ") + "." : "";
  const third = n(o.unread) ? monPlural(o.unread, "call") + " left out: " + (o.unread === 1 ? "its" : "their") + " ending was not recorded." : "";
  const fourth = judged ? cap(judged) + "." : "";
  const all = [first, second, third, fourth].filter(Boolean);
  return all.length ? all.map((t) => h("div", null, t)) : null;
}

// The response reading: one source on its own clock, named on the tile with n, the AVAs it
// covers and the one rule that judges it (the warning style follows the engine's onTarget, the
// status's own rule). Under 20 timed turns the big number is the slowest turn (a p90 of a
// handful is that turn); a p90 is nearest rank.
function monResponse(r) {
  const target = monNum(r.targetMs) ? r.targetMs : 3000;
  const tag = "Target " + monDur(target) + (monNum(r.toolTargetMs) ? ", " + monDur(r.toolTargetMs) + " with a tool" : "");
  if (r.unavailable) return monMeter("Response time", tag, "n/a", "", null, null, String(r.unavailable), false);
  const value = monNum(r.valueMs) ? r.valueMs : (monNum(r.p90Ms) ? r.p90Ms : null);
  const slowest = r.basis === "slowest";
  const label = "Response time, " + (slowest ? "slowest turn" : "p90");
  const bands = [[2000, 0.34], [target, 0.2], [6000, 0.10]];
  const ticks = ["0", "1.5", "3", "4.5", "6 s"];
  if (value == null) {
    return monMeter("Response time", tag, "n/a", "", null,
      monTape(0, 6000, bands, target, null, ticks, "Response time not read"), "not read", false);
  }
  const nums = "median " + monDur(r.medianMs) + ", n " + monCount(r.turns) + (slowest ? "" : ", p90 by " + (r.method || "nearest rank"));
  const beyond = value > 6000 ? h("div", null, "Beyond the gauge, which ends at 6 s.") : null;
  const ctx = [h("div", null, nums),
    typeof r.clockWords === "string" && r.clockWords ? h("div", null, r.clockWords) : null,
    beyond, monResponseCovers(r), monResponseOff(r),
    typeof r.rule === "string" && r.rule ? h("div", null, cap(r.rule) + ".") : null];
  return monMeter(label, tag, monDurParts(value)[0], monDurParts(value)[1],
    monChange(r.change, r.since, (v) => monDur(v)),
    monTape(0, 6000, bands, target, Math.min(value, 6000), ticks, label + " " + monDur(value)),
    ctx, r.onTarget === false);
}

// Another source off target, said on the tile: a calm reading never hides it.
function monResponseOff(r) {
  const off = monList(r.offTarget).filter((o) => monWhere2(o.source) && monNum(o.slowestMs));
  if (!off.length) return null;
  return h("div", { class: "mon-off" }, cap(off.map((o) => monWhere2(o.source) + ": slowest " + monDur(o.slowestMs) + ", off target").join("; ")) + ", below.");
}

// The AVAs a reading covers, when the lane has more than one, and the ones it leaves to another
// source: nothing is left out without a word.
function monResponseCovers(r) {
  const read = Array.isArray(r.avas) ? r.avas.filter((a) => typeof a === "string") : [];
  const left = Array.isArray(r.left) ? r.left.filter((a) => typeof a === "string") : [];
  if (read.length + left.length < 2) return null;
  return h("div", null, "AVAs read: " + read.join(", ") + (left.length ? ". Not in this reading: " + left.join(", ") + " (see Response time below)." : "."));
}

// Calls with a fault (a failed tool or an error exit), among the calls whose metrics were read
// (`of`); the ones not read are named beside it. With no call read the tile says "n/a", never 0.
function monFaults(f, lamps) {
  const n = monNum(f.calls) ? f.calls : null;
  const of = monNum(f.of) ? f.of : null;
  const nothing = of === 0;
  const simulated = nothing && monNum(f.simulated) && f.simulated > 0;
  const noun = ["call", "calls"];
  const unread = [monNum(f.unread) && f.unread > 0 ? "Metrics not read for " + monPlural(f.unread, "call") + "." : null,
    monNum(f.exitsUnread) && f.exitsUnread > 0 ? "Error exits not read for " + monPlural(f.exitsUnread, "call") + ": none of theirs is counted." : null].filter(Boolean);
  return monMeter("Calls with a fault", "Target " + (monNum(f.target) ? f.target : 0), simulated ? "Simulated" : nothing || of == null ? "n/a" : n == null ? "?" : String(n),
    of != null && !nothing ? "of " + of + " " + noun[of === 1 ? 0 : 1] + " read" : "",
    monChange(f.change, f.since, (v) => v + " " + noun[v === 1 ? 0 : 1]),
    h("div", { class: "mon-lamps" }, lamps.map(monLamp)),
    unread.length ? unread.map((t) => h("div", null, t)) : null, n != null && n > 0 && !nothing);
}

// A lamp says its state in words as well as colour: lit, clear or unread. Its note says what
// it was read over ("not read for 2", each source's slow share). A number the engine marks a
// floor (`floor`: a guardrail listed without its turns) is drawn "at least", and the note says
// why; the page counts nothing.
function monLamp(l) {
  const state = monState(l.state);
  const why = typeof l.why === "string" ? l.why : "";
  const note = typeof l.note === "string" ? l.note : "";
  return h("div", { class: "mon-lamp mon-" + state, title: [why, note].filter(Boolean).join(". ") || null },
    h("div", { class: "mon-n num" }, l.floor === true ? h("small", null, "at least ") : null, l.value == null ? "?" : String(l.value),
      typeof l.valueWhere === "string" && l.valueWhere ? h("small", null, " " + l.valueWhere) : null),
    h("div", { class: "mon-l" }, String(l.label || ""), " ", h("span", { class: "mon-vh" }, monStateWords(state) + (state !== "unread" && why ? ". " + why : "") + (note ? ". " + note : ""))),
    state === "unread" && why ? h("div", { class: "mon-why-s" }, why) : null,
    note ? h("div", { class: "mon-why-s" }, note) : null);
}
