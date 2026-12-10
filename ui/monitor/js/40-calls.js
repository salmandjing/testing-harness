// The Conversations row: every call the engine listed, filtered by how it ended, sorted, found
// by id and saved as CSV (ids and numbers only), and each call opened to its timeline. The
// engine made every row, number and code; the page only chooses which rows show, in what order.
// The page shows no words a caller or the AVA said: the engine keeps none.

// The tools a call used, "Order lookup ×2" when the call's one tool was called more than once.
function monCallTools(c) {
  const names = Array.isArray(c.tools) ? c.tools.filter((t) => typeof t === "string") : [];
  const used = {};
  if (names.length === 1 && monNum(c.toolCalls)) used[names[0]] = c.toolCalls;
  return names.map((t) => (used[t] > 1 ? t + " ×" + used[t] : t)).join(", ");
}

function monVersions(c) {
  const v = Array.isArray(c.versions) ? c.versions.filter((x) => typeof x === "string" && x) : [];
  return v.length ? "version" + (v.length === 1 ? " " : "s ") + v.join(", ") : null;
}

function monCallsBody(calls, m, live) {
  if (!calls.length) return h("p", { class: "muted small" }, "No call is kept for this lane yet.");
  return monCallList(calls, m, live);
}

// An opened call: its timeline when the engine drew one; else its ids alone.
function monCallHistory(c, m, live) {
  if (Array.isArray(c.timeline)) return monCallOpen(c, m, live);
  return [h("p", { class: "muted small" }, "The turns of this call were not kept. Its transcript is in Genesys Cloud."),
    monCallActs(c, m, live)];
}

// How a call ended, in the engine's words: its kinds, or the ending of an older snapshot.
function monCallDetail(c) {
  return typeof c.detail === "string" && c.detail ? c.detail : String(c.ending || "unknown");
}

// The chip a call falls under: every hang-up is Hung up (the row says which, in the engine's
// words).
function monCallGroup(c) {
  const d = monCallDetail(c);
  if (d === "finished with the AVA") return "finished";
  if (["hung up before speaking", "hung up after speaking", "hung up, turns not all read", "hung up"].includes(d)) return "hungup";
  if (d === "transferred" || d === "error") return d;
  if (d === "ended by a guardrail") return "guardrail";
  if (["recognition failed", "disconnected by the bot flow", "went silent", "dropped"].includes(d)) return "dropped";
  return d === "not recorded" ? "unread" : "other";
}

// The chips in order. Guardrail, Dropped (recognition failed, disconnected by the bot flow, went
// silent) and Other (contained another way) show only when a call is one.
function monEndGroups() {
  return [["all", "All"], ["finished", "Finished"], ["hungup", "Hung up"], ["transferred", "Transferred"],
    ["error", "Error"], ["guardrail", "Guardrail"], ["dropped", "Dropped"], ["unread", "Not recorded"], ["other", "Other"]];
}

function monCallSorts() {
  return [["newest", "Newest first"], ["longest", "Longest call"], ["turns", "Most caller turns"], ["slowest", "Slowest caller turn"]];
}

// The row's line: the calls the readings judge (the engine's count, window.judgedCalls) by how
// each ended, the most common first, and how many more are kept (window.calls less those). When
// the list holds only some of the judged calls, the split says it is of those listed.
function monCallsSaid(calls, m) {
  const w = m.window && typeof m.window === "object" ? m.window : {};
  const listed = calls.filter((c) => c.judged !== false);
  const judged = monNum(w.judgedCalls) ? w.judgedCalls : listed.length;
  const more = monNum(w.calls) ? Math.max(0, w.calls - judged) : calls.length - listed.length;
  const by = new Map();
  listed.forEach((c) => { const e = monCallDetail(c); by.set(e, (by.get(e) || 0) + 1); });
  const parts = [...by].sort((a, b) => b[1] - a[1]).map(([e, n]) => n + " " + (e === "error" && n > 1 ? "errors" : e));
  const kept = more ? "; " + more + " more kept" : "";
  if (!judged) return "No call to judge in this window" + kept + ".";
  const split = !parts.length ? "" : listed.length < judged ? "; of the " + listed.length + " listed, " + parts.join(", ") : ": " + parts.join(", ");
  return judged + (judged === 1 ? " call" : " calls") + (more ? " in the readings" : "") + split + kept;
}

// The list with its tools: chips by ending, a box that finds a call by id, a sort and the CSV
// of the rows that show. The chosen chip and sort are kept per project, in this browser.
function monCallList(calls, m, live) {
  const key = (k) => "ava-monitor-calls-" + k + ":" + (PAGE.project.id || "");
  const items = calls.map((c, i) => ({ c, i, group: monCallGroup(c), el: monCallRow(c, m, live),
    hay: [c.conversationId, c.sessionId].filter((x) => typeof x === "string").join(" ").toLowerCase() }));
  const groups = monEndGroups().filter(([g]) => !["guardrail", "dropped", "other"].includes(g) || items.some((x) => x.group === g));
  const kept = stored(key("end"));
  const view = { group: groups.some(([g]) => g === kept) ? kept : "all" };
  const list = h("div", { class: "mon-calls mon-cl-list" });
  const count = h("p", { class: "mon-cl-count", "aria-live": "polite" });
  const none = h("p", { class: "muted small mon-cl-none", hidden: true }, "No call matches: choose All or clear the search.");
  const find = h("input", { type: "search", class: "lg-find mon-cl-find", placeholder: "Find by conversation or session id",
    "aria-label": "Find a call by its conversation or session id" });
  const sort = monCallSortPick(stored(key("sort")));
  const order = () => monCallOrder(items, sort.value);
  const apply = () => {
    const q = find.value.trim().toLowerCase();
    let shown = 0;
    order().forEach((x) => {
      list.append(x.el);
      x.el.hidden = !((view.group === "all" || x.group === view.group) && (!q || x.hay.includes(q)));
      if (!x.el.hidden) shown += 1;
    });
    count.textContent = shown + " of " + items.length + (items.length === 1 ? " call" : " calls") + " shown";
    none.hidden = shown > 0;
  };
  const chips = monCallChips(groups, items, view, () => { store(key("end"), view.group); apply(); });
  find.addEventListener("input", apply);
  sort.addEventListener("change", () => { store(key("sort"), sort.value); apply(); });
  const csv = button("Download CSV", "btn mon-cl-csv", () => saveFile(monCsvName(m),
    monCallsCsv(order().filter((x) => !x.el.hidden).map((x) => x.c)), "text/csv"), ICON.download);
  apply();
  return h("div", { class: "mon-cl" }, h("div", { class: "mon-cl-bar no-print" }, chips, h("div", { class: "mon-cl-more" }, find, sort, csv)),
    count, monCallHeads(), list, none, monCallsLeft(m, calls.length));
}

// One chip per ending with its count of listed calls, pressed when chosen (aria-pressed).
function monCallChips(groups, items, view, picked) {
  const box = h("div", { class: "mon-cl-ends", role: "group", "aria-label": "Show the calls by how they ended" });
  groups.forEach(([g, label]) => {
    const n = g === "all" ? items.length : items.filter((x) => x.group === g).length;
    box.append(h("button", { type: "button", class: "mon-cl-chip", "data-end": g, "aria-pressed": String(view.group === g),
      on: { click: () => {
        view.group = g;
        box.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.end === g)));
        picked();
      } } }, g === "all" ? null : h("span", { class: "mon-end-cue mon-end-" + g, "aria-hidden": "true" }),
      label + " ", h("span", { class: "num mon-cl-n" }, String(n))));
  });
  return box;
}

function monCallSortPick(kept) {
  const sorts = monCallSorts();
  const pick = h("select", { class: "lg-pick mon-cl-sort", "aria-label": "Sort the calls" }, sorts.map(([v, t]) => h("option", { value: v }, t)));
  pick.value = sorts.some(([v]) => v === kept) ? kept : "newest";
  return pick;
}

// The rows in the chosen order: the engine's (newest first), or by one of its numbers, the
// largest first, a row without it last, ties in the engine's order.
function monCallOrder(items, how) {
  const field = { longest: "durationMs", turns: "turns", slowest: "longestMs" }[how];
  if (!field) return items.slice();
  const v = (x) => monNum(x.c[field]) ? x.c[field] : -Infinity;
  return items.slice().sort((a, b) => (v(b) - v(a)) || a.i - b.i);
}

// The column heads, for the eye only: each cell carries its own words for a screen reader.
function monCallHeads() {
  return h("div", { class: "mon-cl-head", "aria-hidden": "true" },
    ["", "When", "AVA and version", "Source", "How it ended", "Length", "Caller turns", "Tools", "Longest caller turn", ""].map((t) => h("span", null, t)));
}

function monCallsLeft(m, listed) {
  const d = m.details && typeof m.details === "object" ? m.details : {};
  const left = monNum(d.callsLeft) && d.callsLeft > 0 ? d.callsLeft : 0;
  if (!left) return null;
  return h("p", { class: "muted small mon-cl-left" }, left + (left === 1 ? " older call is" : " older calls are")
    + " kept but not listed: the list holds the newest " + listed + ".");
}

// One call on one line: when, the AVA and version, the source, how it ended (shape, colour and
// words), its length, caller turns, tools, longest caller turn, and its marks. A call the panel
// does not judge (it started outside the judged window) is listed and says so.
function monCallRow(c, m, live) {
  const group = monCallGroup(c);
  const tools = monCallTools(c);
  const label = (t) => h("span", { class: "mon-cl-l" }, t);
  const versions = Array.isArray(c.versions) ? c.versions.filter((x) => typeof x === "string" && x) : [];
  // The opened body (the timeline and its actions) is built the first time the call opens, on
  // the click that opens it or the open itself, so a list of 500 calls stays light; it is kept
  // once built. A call you opened prints open; one the print opened for itself does not (the
  // print styles), and needs no body.
  const body = h("div", { class: "mon-callbody" });
  const fill = () => { if (!body.firstChild) add(body, monCallHistory(c, m, live)); };
  const toggled = (e) => {
    const row = e.currentTarget;
    if (row.open) fill();
    row.classList.toggle("mon-cl-picked", row.open);
  };
  return h("details", { on: { toggle: toggled }, class: "mon-call mon-cl-row" + (c.judged === false ? " mon-cl-outside" : ""),
    "data-session": typeof c.sessionId === "string" ? c.sessionId : null, "data-source": typeof c.source === "string" ? c.source : null },
    h("summary", { on: { click: fill } }, h("span", { class: "mon-chev", "aria-hidden": "true" }),
      h("span", { class: "num mon-cl-when" }, monWhen(c.at)),
      h("span", { class: "mon-cl-who", title: [c.ava, monVersions(c)].filter(Boolean).join(" · ") || null }, c.ava || "",
        versions.length ? [" ", h("span", { class: "mon-cl-ver" }, label(versions.length === 1 ? "version " : "versions "), versions.join(", "))] : null),
      h("span", { class: "mon-cl-src" }, monSource(c.source)),
      h("span", { class: "mon-cl-end" }, h("span", { class: "mon-end mon-end-" + group }, monCallDetail(c))),
      h("span", { class: "num mon-cl-len" }, monNum(c.durationMs) ? [monLength(c.durationMs), label(" long")] : null),
      h("span", { class: "num mon-cl-turns" }, monCount(c.turns), label(c.turns === 1 ? " caller turn" : " caller turns")),
      h("span", { class: "mon-cl-used", title: tools || null }, tools ? [label("tools "), tools] : null),
      h("span", { class: "num mon-cl-long" }, monNum(c.longestMs) ? [label("longest caller turn "), monDur(c.longestMs)] : null,
        monList(c.timeline).some((t) => t.slow === true) ? h("span", { class: "mon-cl-slow" }, " slow") : null),
      h("span", { class: "mon-cl-marks" }, c.partial === true ? h("span", { class: "mon-muted" }, "read in part") : null,
        c.judged === false ? h("span", { class: "mon-cl-out" }, "not in the readings above") : null)),
    body);
}

// A call's length: "34.9 s", or "3 min 5 s" from a minute (the tab's one duration rule).
function monLength(ms) {
  return monNum(ms) ? monDur(ms) : "";
}

// A turn's place in its call, from the call's start: "+1:05".
function monClock(ms) {
  if (!monNum(ms)) return "";
  const s = Math.max(0, Math.floor(ms / 1000));
  return "+" + Math.floor(s / 60) + ":" + pad(s % 60);
}

// A call's start to the second, in the viewer's zone: "27 Nov 14:24:59".
function monWhenSec(iso) {
  const d = new Date(String(iso || ""));
  if (Number.isNaN(d.getTime())) return String(iso || "");
  return dayOf(iso) + " " + pad(d.getHours()) + ":" + pad(d.getMinutes()) + ":" + pad(d.getSeconds());
}

// The rows that show, as CSV: ids, numbers and Genesys Cloud's codes only, never words. Times
// are UTC; the length is seconds to a tenth, rounded half up as the page rounds.
function monCallsCsv(rows) {
  const head = ["conversation id", "session id", "start (UTC)", "AVA", "version", "channel", "length (s)", "caller turns",
    "tool calls", "how it ended", "detail", "Genesys bot result", "longest caller turn (ms)", "in the readings"];
  const text = (v) => typeof v === "string" ? v : "";
  const num = (v) => monNum(v) ? String(v) : "";
  const lines = rows.map((c) => {
    const at = new Date(String(c.at || ""));
    const versions = Array.isArray(c.versions) ? c.versions.filter((x) => typeof x === "string") : [];
    return [text(c.conversationId), text(c.sessionId), Number.isNaN(at.getTime()) ? "" : at.toISOString(), text(c.ava),
      versions.join(" "), text(c.channel), monNum(c.durationMs) ? (Math.floor((c.durationMs + 50) / 100) / 10).toFixed(1) : "",
      num(c.turns), num(c.toolCalls), text(c.ending), text(c.detail), text(c.botResult),
      monNum(c.longestMs) ? String(Math.round(c.longestMs)) : "", c.judged === false ? "no" : "yes"];
  });
  return [head, ...lines].map((r) => r.map(monCsvCell).join(",")).join("\r\n") + "\r\n";
}

// One CSV cell: quoted when it holds a comma, a quote or a break; a leading formula sign is
// defused so a spreadsheet never runs a cell.
function monCsvCell(v) {
  const s = /^[=+\-@\t\r]/.test(v) ? "'" + v : v;
  return /[",\r\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
}

function monCsvName(m) {
  const id = PAGE.project.id || "project";
  return (id + "-" + (m.lane || "lane") + "-calls").replace(/[^A-Za-z0-9._-]+/g, "-") + ".csv";
}

// What happened in a call: its start, length and ending in words and Genesys's code, its ids,
// then its timeline, then where to see more. A call kept before the codes says what is missing.
function monCallOpen(c, m, live) {
  const steps = monList(c.timeline);
  const legacy = c.botResult == null && steps.length > 0 && steps.every((t) => t.guardrails == null && t.result == null && t.end == null);
  return h("div", { class: "mon-tl-call" }, monCallTop(c, m), monTimeline(c, steps, m, legacy),
    legacy ? h("p", { class: "muted small mon-tl-note" }, "Kept without Genesys Cloud's codes for each turn: the turns' results, the tools' types, guardrails and the turn the session ended on were not recorded. Each turn's time was.") : null,
    monCallActs(c, m, live),
    h("p", { class: "muted small mon-tl-words" }, c.source === "simulated" ? "No words: a simulator answered this call." : "No words are kept: the transcript is in Genesys Cloud."));
}

function monCallTop(c, m) {
  const w = m.window && typeof m.window === "object" && typeof m.window.judged === "string" ? m.window.judged : "";
  const code = typeof c.botResult === "string" && c.botResult
    ? h("span", { class: "mon-code", title: "Genesys Cloud's bot result" }, c.botResult) : h("span", { class: "muted small" }, "Genesys Cloud's code not recorded");
  const id = (label, v) => typeof v === "string" && v ? [label + " ", h("span", { class: "mono" }, v)] : null;
  const ids = [id("Conversation", c.conversationId), id("Session", c.sessionId)].filter(Boolean);
  return [h("p", { class: "mon-tl-top" },
    h("span", null, "Started ", h("span", { class: "num strong" }, monWhenSec(c.at))),
    monNum(c.durationMs) ? h("span", null, h("span", { class: "num strong" }, monLength(c.durationMs)), " long") : null,
    h("span", { class: "mon-tl-ended" }, h("span", { class: "mon-end mon-end-" + monCallGroup(c) }, cap(monCallDetail(c))), code)),
  h("p", { class: "small mon-tl-ids" }, ids.map((x, i) => (i ? [" · ", x] : x))),
  c.judged === false ? h("p", { class: "muted small mon-tl-note" }, "Not in the readings above" + (w ? ": the panel judges " + w : "") + ".") : null,
  c.partial === true ? h("p", { class: "muted small mon-tl-note" }, "Read in part: its first turns fell before a read, so the timeline starts after the call did.") : null,
  monNum(c.unknownCodes) && c.unknownCodes > 0 ? h("p", { class: "muted small mon-tl-note" }, monPlural(c.unknownCodes, "code") + " Genesys Cloud sent for this call "
    + (c.unknownCodes === 1 ? "was" : "were") + " not recognised: each is kept as not recorded.") : null];
}

// One line a turn, in order, then the call's end. Each turn's time is a bar on the call's one
// scale (at least the tool limit, so a slow turn stands out), a caller turn's limit marked on it.
function monTimeline(c, steps, m, legacy) {
  if (!steps.length) return h("p", { class: "muted small mon-tl-scale" }, "No turn was kept for this call.");
  const r = m.readings && m.readings.response && typeof m.readings.response === "object" ? m.readings.response : {};
  const limits = { plain: monNum(r.targetMs) ? r.targetMs : 3000, tool: monNum(r.toolTargetMs) ? r.toolTargetMs : 6000 };
  const scale = Math.max(limits.tool, ...steps.map((t) => (monNum(t.ms) ? t.ms : 0)));
  return [h("p", { class: "muted small mon-tl-scale" }, "Each turn in order, from the call's start. Bars share one scale, 0 to " + monDur(scale)
    + "; the mark on a caller turn is its limit, " + monDur(limits.plain) + " or " + monDur(limits.tool) + " when it called a tool."),
  h("ol", { class: "mon-tl" }, steps.map((t) => monTurn(t, scale, limits, legacy)), monCallEnd(c))];
}

function monTurn(t, scale, limits, legacy) {
  const ms = monNum(t.ms) ? t.ms : null;
  const tools = monList(t.tools);
  const limit = tools.length ? limits.tool : limits.plain;
  const pct = (v) => Math.min(100, v / scale * 100) + "%";
  const who = t.navigator === true ? "Navigator" : [t.ava, typeof t.version === "string" && t.version ? "version " + t.version : null].filter(Boolean).join(" · ");
  return h("li", { class: "mon-tl-turn" + (t.caller === true ? " mon-tl-caller" : "") + (t.slow === true ? " mon-tl-slow" : "") },
    h("span", { class: "num mon-tl-at" }, monClock(t.offsetMs)),
    h("span", { class: "mon-tl-who" }, who || (legacy ? "" : "an AVA not in the project")),
    h("span", { class: "mon-tl-bar", "aria-hidden": "true" }, ms != null ? h("span", { class: "mon-tl-fill", style: { width: pct(ms) } }) : null,
      t.caller === true ? h("span", { class: "mon-tl-lim", style: { left: pct(limit) } }) : null),
    h("span", { class: "num mon-tl-ms" }, ms != null ? monDur(ms) : "not timed"),
    h("span", { class: "mon-tl-what" }, monTurnWords(t, legacy), monTurnChips(t, tools, limit)));
}

// A turn's ask-action result in plain words where the code is known, the code kept beside it.
function monTurnWords(t, legacy) {
  const words = { SuccessCollection: "answered", NoInputCollection: "no input", NoMatchCollection: "no match",
    AgentRequestedByUser: "asked for a person", GuardrailsViolation: "a guardrail" };
  const code = typeof t.result === "string" && t.result ? t.result : null;
  if (!code) return h("span", null, legacy ? "result not recorded" : t.n === 0 && t.caller !== true ? "greeting" : "no result code");
  const said = Object.prototype.hasOwnProperty.call(words, code) ? words[code] + " " : null;
  return h("span", null, said, h("span", { class: "mon-code" }, code));
}

// Each tool the turn called, then a slow turn, guardrails and the session's end on it, in words.
function monTurnChips(t, tools, limit) {
  const g = monNum(t.guardrails) && t.guardrails > 0 ? t.guardrails : 0;
  const end = t.end && typeof t.end === "object" ? [t.end.type, t.end.reason].filter((x) => typeof x === "string" && x) : [];
  return [tools.map(monToolChip),
    t.slow === true ? h("span", { class: "mon-tl-chip mon-tl-warn" }, "slow: over " + monDur(limit)) : null,
    g ? h("span", { class: "mon-tl-chip mon-tl-warn" }, g === 1 ? "a guardrail fired" : g + " guardrails fired") : null,
    end.length ? h("span", { class: "mon-tl-chip" }, "the session ended here ", h("span", { class: "mon-tl-type" }, end.join(" · "))) : null];
}

// "Look up delivery · DataAction · ok · 52 ms": a fault in the one rule's words (failed, timed out).
function monToolChip(x) {
  const fault = typeof x.fault === "string" && x.fault ? x.fault : null;
  const said = fault || (x.status === "Success" ? "ok" : typeof x.status === "string" && x.status ? x.status : "result not recorded");
  const sep = () => h("span", { class: "mon-tl-sep", "aria-hidden": "true" }, " · ");
  const parts = [h("span", { class: "strong" }, String(x.name || "a tool")), typeof x.type === "string" && x.type ? h("span", { class: "mon-tl-type" }, x.type) : null,
    h("span", null, said), monNum(x.latencyMs) ? h("span", { class: "num" }, monDur(x.latencyMs)) : null].filter(Boolean);
  return h("span", { class: "mon-tl-chip mon-tl-tool" + (fault ? " mon-tl-bad" : "") }, parts.map((p, i) => (i ? [sep(), p] : p)));
}

// The call's last line: when it ended and how, Genesys Cloud's code beside. A call the bot
// flow's exit closed finished with the AVA, never "the AVA ended it": the caller may have ended
// the conversation first.
function monCallEnd(c) {
  const ends = { finished: "finished with the AVA", hungup: "the caller hung up", transferred: "transferred", error: "ended in an error", guardrail: "a guardrail ended the call" };
  const g = monCallGroup(c);
  const d = monCallDetail(c);
  const said = d === "went silent" ? "the session expired" : g === "dropped" ? "dropped: " + d : ends[g] || "the call ended";
  return h("li", { class: "mon-tl-turn mon-tl-done" },
    h("span", { class: "num mon-tl-at" }, monClock(c.durationMs)), h("span", { class: "mon-tl-who" }),
    h("span", { class: "mon-tl-bar", "aria-hidden": "true" }), h("span", { class: "mon-tl-ms" }),
    h("span", { class: "mon-tl-what" }, h("span", { class: "mon-end mon-end-" + g }, cap(said)),
      typeof c.botResult === "string" && c.botResult ? h("span", { class: "mon-code" }, c.botResult) : null));
}

// Open in Genesys Cloud (only an https://apps. link, in a new tab) and Copy id. A simulated call
// was never Genesys Cloud's: it says so, with no link.
function monCallActs(c, m, live) {
  const simulated = c.source === "simulated";
  const link = !simulated && typeof c.link === "string" && c.link.startsWith("https://apps.") ? c.link : null;
  const conv = typeof c.conversationId === "string" && c.conversationId ? c.conversationId : null;
  const id = conv || (typeof c.sessionId === "string" ? c.sessionId : "");
  const region = typeof m.region === "string" && m.region ? m.region : "";
  const noLink = simulated ? "Simulated: Genesys Cloud never had this call."
    : region ? "No link into Genesys Cloud for this call (region " + region + ")." : "No link into Genesys Cloud: the org's region is not known.";
  return h("div", { class: "mon-tl-acts" },
    link ? h("a", { class: "mon-copy mon-tl-open", href: link, target: "_blank", rel: "noopener noreferrer" }, "Open in Genesys Cloud",
      h("span", { class: "mon-vh" }, " (opens in a new tab)")) : h("span", { class: "muted small" }, noLink),
    id ? monCopy("Copy id", id, conv ? "Copied the conversation id." : "Copied the session id.", live,
      "Copy the " + (conv ? "conversation" : "session") + " id of the call at " + clockOf(c.at), id) : null);
}

// A copy button: it says what it did through the panel's live region; with no clipboard, or a
// refusal, the text shows beside it to copy by hand, and the live region says so.
function monCopy(label, text, done, live, aria, title) {
  const b = h("button", { class: "mon-copy", type: "button", title: title || null, "aria-label": aria || null }, label);
  const box = h("span", { class: "mon-copyrow" }, b);
  const say = (t) => { if (live) live.textContent = t; };
  let revert = null;
  const manual = () => {
    if (!box.querySelector("code")) box.append(h("code", { class: "mon-copytext" }, text));
    say("The browser did not allow copying: the text is shown to copy by hand.");
  };
  b.addEventListener("click", () => {
    const clip = navigator.clipboard;
    if (!clip || !clip.writeText) { manual(); return; }
    let asked;
    try { asked = clip.writeText(text); } catch (e) { manual(); return; }
    Promise.resolve(asked).then(() => {
      b.textContent = "Copied";
      say(done);
      clearTimeout(revert);
      revert = setTimeout(() => { b.textContent = label; say(""); }, 2000);
    }, manual);
  });
  return box;
}
