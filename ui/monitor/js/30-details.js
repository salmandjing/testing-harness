// The folded rows under the panel: each row's summary line reads on its own, and opens to its
// detail. Conversations, Faults, Over time (or Contained by day), By version, By AVA, Response
// time, Value, Alerts, Snapshots.

function monDetails(m, live) {
  const d = m.details && typeof m.details === "object" ? m.details : {};
  const r = m.readings;
  const f = r.faults || {};
  const o = r.outcome || {};
  const rt = r.response || {};
  const bySource = monList(d.response && d.response.sources);
  const slowest = monList(d.slowest);
  const history = monList(m.history);
  const calls = monList(d.calls);
  const a = monAnalytics(m);
  const p90Min = monNum(d.response && d.response.p90MinTurns) ? d.response.p90MinTurns : 20;
  return h("div", { class: "mon-details" },
    monFold("Conversations", monCallsSaid(calls, m), monPlural(calls.length, "call") + " listed", false, monCallsBody(calls, m, live)),
    monFaultsFold(f, d),
    a ? monOverTime(m, d, a)
      : monFold("Contained by day", monCount(o.count) + " of " + monCount(o.of) + (o.of === 1 ? " call" : " calls") + " contained",
        monNum(o.value) && o.rate !== null ? o.value + "%" : "", false, monContainedBody(monList(d.contained), d.cutOff, d.cutOffSince, m.window)),
    monByVersion(a), monByAva(a),
    monFold("Response time", rt.unavailable ? String(rt.unavailable) : monRespSaid(bySource, rt),
      monNum(rt.slowestMs) ? "slowest " + monDur(rt.slowestMs) + (monWhere2(rt.source) ? " " + monWhere2(rt.source) : "") : "", false,
      [monTurnTimes(a, rt), monSlowestBody(slowest, bySource, live, p90Min)]),
    monValueFold(m),
    monAlertsFold(m),
    monFold("Snapshots", history.length ? history.length + " before this one" : "This is the first",
      "latest " + monWhen(m.takenAt), false, monHistoryBody(m, history)));
}

function monFold(k, said, right, open, body) {
  return h("details", { class: "mon-det", open: open || null },
    h("summary", null, h("span", { class: "mon-chev", "aria-hidden": "true" }), h("span", { class: "mon-k" }, k),
      h("span", { class: "mon-s" }, said), h("span", { class: "mon-r num" }, right)),
    h("div", { class: "mon-body" }, body));
}

// A table that scrolls inside its own box, so a wide one never makes the page scroll sideways.
function monTable(heads, rows) {
  return h("div", { class: "tablewrap" }, h("table", { class: "mon-table" },
    h("thead", null, h("tr", null, heads.map(([t, right]) => h("th", { class: right ? "r" : null, scope: "col" }, t)))),
    h("tbody", null, rows)));
}

// The Faults row. Its line names the first thing that happened and how many more are listed;
// its right side is the tile's own count: the calls with a fault of those whose metrics were
// read. The list below can be longer than that count: one call may fail twice, and a guardrail
// that fired is listed but is not a fault.
function monFaultsFold(f, d) {
  const events = monList(d.faults);
  const simulated = monNum(f.simulated) && f.simulated > 0;
  const unread = monNum(f.exitsUnread) && f.exitsUnread > 0 ? f.exitsUnread : 0;
  const noCall = f.of === 0 && !simulated;
  const first = events[0] ? cap(String(events[0].detail || events[0].kind || "")) : "";
  const said = (noCall ? "No call to judge" : events.length ? first + (events.length > 1 ? " and " + (events.length - 1) + " more" : "")
    : f.of === 0 ? "Simulated, not read from Genesys Cloud" : "Nothing failed")
    + (unread ? "; error exits not read for " + unread : "");
  const right = noCall ? "" : f.of === 0 ? "simulated" : monCount(f.calls) + " of " + monCount(f.of) + (f.of === 1 ? " call" : " calls");
  return monFold("Faults", said, right, events.length > 0, monFaultsBody(events, monList(d.tools), f, d.toolsNote));
}

function monFaultsBody(events, tools, f, toolsNote) {
  const parts = [];
  const notRead = f.of === 0;
  const simulated = monNum(f.simulated) && f.simulated > 0;
  const unread = monNum(f.exitsUnread) && f.exitsUnread > 0 ? f.exitsUnread : 0;
  const unreadSaid = unread ? " Error exits and guardrails were not read for " + monPlural(unread, "call") + "." : "";
  if (notRead && simulated) {
    parts.push(h("p", { class: "muted small" }, "A simulator answered these calls, so tool failures, error exits and guardrails were not read from Genesys Cloud: nothing is said of them."));
  } else if (notRead) {
    parts.push(h("p", { class: "muted small" }, "No call to judge in this window, so nothing is said of faults."));
  } else if (events.length) {
    parts.push(h("p", { class: "muted small" }, "Each tool failure, error exit and guardrail, one line each. The count above is calls with a failed tool or an error exit: a guardrail that fired is listed here and is not counted as a fault." + unreadSaid));
    parts.push(monTable([["When"], ["Where"], ["Source"], ["What happened"], ["Session"]], events.map((e) => h("tr", null,
      h("td", { class: "num" }, monWhen(e.at)), h("td", null, monWhere(e)), h("td", null, monSource(e.source)),
      h("td", null, h("span", { class: "strong" }, cap(String(e.kind || ""))), " " + (e.detail || "")),
      h("td", null, h("span", { class: "mono" }, e.sessionId || ""))))));
  } else {
    parts.push(h("p", { class: "muted small" }, "No tool failed on a call, and no call whose metrics were read ended in an error or fired a guardrail." + unreadSaid));
  }
  if (tools.length) {
    parts.push(monTable([["Tool"], ["Source"], ["Calls", true], ["Latency", true], ["Failed or timed out", true]], tools.map((t) => h("tr", null,
      h("td", null, String(t.tool || "")), h("td", null, monSource(t.source)), h("td", { class: "r num" }, monCount(t.calls)),
      h("td", { class: "r num" }, monToolLatency(t)),
      h("td", { class: "r num" + (t.failed ? " fail-ink" : "") }, monCount(t.failed))))));
    if (typeof toolsNote === "string" && toolsNote) parts.push(h("p", { class: "muted small" }, toolsNote));
  }
  return parts;
}

// A tool's latency on one source: the timed calls' n, the true median and the slowest, and a
// nearest-rank p90 when the engine gave one (from 20 timed calls).
function monToolLatency(t) {
  if (!monNum(t.timed) || !t.timed || !monNum(t.medianMs)) return "";
  const p90 = monNum(t.p90Ms) ? ", p90 " + monDur(t.p90Ms) + " (nearest rank)" : "";
  return "n " + t.timed + ", median " + monDur(t.medianMs) + ", slowest " + monDur(t.slowestMs) + p90;
}

// The calls by day (days in UTC, as the engine counts them), every column the engine gave so a
// day's row adds up: contained (the hang-ups inside it named apart), then each way a call was
// not contained, then the calls whose ending was not recorded.
function monContainedBody(days, cutOff, since, w) {
  if (!days.length) return h("p", { class: "muted small" }, "No call was kept for this lane yet.");
  const has = (k) => days.some((r) => monNum(r[k]));
  const cols = [["calls", "Calls"], ["contained", "Contained"], ["hungUp", "Of them hung up"], ["transferred", "Transferred"], ["errors", "Error"],
    ...(has("guardrail") ? [["guardrail", "Ended by a guardrail"]] : []), ...(has("dropped") ? [["dropped", "Dropped"]] : []), ["unread", "Not recorded"]];
  const rows = days.map((r) => h("tr", null, h("td", null, String(r.day || "")),
    cols.map(([k]) => h("td", { class: "r num" }, monCount(r[k])))));
  return [monTable([["Day (UTC)"], ...cols.map(([, t]) => [t, true])], rows), monContainedNotes(cutOff, since, w)];
}

// What the by-day rows need said beside them: which calls the panel judges, and the callers a
// line with no queue cut off.
function monContainedNotes(cutOff, since, w) {
  const judged = w && typeof w.judged === "string" && w.judged
    ? h("p", { class: "muted small" }, "Every kept call by day; the panel above judges " + w.judged + ".") : null;
  const cut = monNum(cutOff) && cutOff > 0
    ? h("p", { class: "mon-cut" }, "The line has no queue: " + cutOff + (cutOff === 1 ? " transferred caller was" : " transferred callers were") + " cut off"
      + (typeof since === "string" && since ? " since " + since : "") + ".")
    : null;
  return [judged, cut];
}

// One line for the Response time row: each source on its own, never pooled.
function monRespSaid(sources, rt) {
  if (!sources.length) return monNum(rt.valueMs) ? (rt.basis === "slowest" ? "slowest " : "p90 ") + monDur(rt.valueMs) : "No turn was timed";
  return sources.map((x) => cap(monWhere2(x.source) || "a source") + ": median " + monDur(x.medianMs) + ", slowest " + monDur(x.slowestMs) + ", n " + monCount(x.turns)).join(" · ");
}

// Where a source's turns were played, in words.
function monWhere2(s) {
  return s === "voice" ? "on a call" : s === "chat" ? "in a chat" : s === "simulated" ? "in the simulator" : s === "text" ? "in a text session" : "";
}

// The source tag: Voice call, Chat or Simulated. Anything else, or nothing, draws no chip.
function monSourceWords(s) {
  return s === "voice" ? "Voice call" : s === "chat" ? "Chat (Messenger)" : s === "simulated" ? "Simulated" : s === "text" ? "Text session" : null;
}
function monSource(s) {
  const words = monSourceWords(s);
  return words ? h("span", { class: "mon-src mon-src-" + s }, words) : null;
}

// Where something happened: the AVA and the turn's number in its call, counted from 0 as the
// call's timeline counts (turn 0 is the greeting).
function monWhere(e) {
  return [e.ava, monNum(e.turn) ? "turn " + e.turn : null].filter(Boolean).join(" · ");
}

// Each source's reading on its own clock, then each source's slowest turns. The sources are
// never pooled: their clocks differ.
function monSlowestBody(slowest, sources, live, p90Min) {
  const parts = [];
  if (sources.length) {
    parts.push(monTable([["Source"], ["Clock"], ["AVAs"], ["n", true], ["Median", true], ["p90", true], ["Slowest", true], ["Over their limit", true]], sources.map((x) => h("tr", null,
      h("td", null, monSource(x.source)), h("td", null, String(x.clockWords || "")),
      h("td", null, Array.isArray(x.avas) ? x.avas.filter((a) => typeof a === "string").join(", ") : ""), h("td", { class: "r num mon-nw" }, monCount(x.turns)),
      h("td", { class: "r num mon-nw" }, monDur(x.medianMs)),
      h("td", { class: "r num mon-nw" }, monNum(x.turns) && x.turns >= p90Min ? monDur(x.p90Ms) : "under " + p90Min + " turns"),
      h("td", { class: "r num mon-nw" }, monDur(x.slowestMs)),
      h("td", { class: "r num mon-nw" }, monNum(x.slow) ? x.slow + " of " + monCount(x.turns) : "")))));
    parts.push(h("p", { class: "muted small" }, "These are the calls the panel judges. The median is the true median; the p90 is nearest rank, shown from " + p90Min + " turns. Caller turns only: a greeting is not counted."));
  }
  if (!slowest.length) return parts.concat(h("p", { class: "muted small" }, "No turn was timed."));
  parts.push(h("h4", { class: "mon-sub" }, "The slowest turns"));
  parts.push(monTable([["When"], ["Where"], ["Source"], ["Total", true], ["In tools", true], ["Its call"]], slowest.map((s) => h("tr", null,
    h("td", { class: "num" }, monWhen(s.at)), h("td", null, monWhere(s)), h("td", null, monSource(s.source)),
    h("td", { class: "r num" }, monDur(s.ms)), h("td", { class: "r num" }, monNum(s.toolMs) && Array.isArray(s.tools) && s.tools.length ? monDur(s.toolMs) : ""),
    h("td", null, monSlowCall(s, live))))));
  parts.push(h("p", { class: "muted small" }, "In tools is given only when each tool the turn called was called once in its call, so the time is that call's. Find a call in Conversations above by its id."));
  return parts;
}

// A slow turn's call: its link into Genesys Cloud (only an https://apps. link, in a new tab)
// and its id to copy, the conversation's when the engine gave one, else the session's.
function monSlowCall(s, live) {
  const link = typeof s.link === "string" && s.link.startsWith("https://apps.") ? s.link : null;
  const conv = typeof s.conversationId === "string" && s.conversationId ? s.conversationId : null;
  const id = conv || (typeof s.sessionId === "string" ? s.sessionId : "");
  if (!id && !link) return h("span", { class: "muted small" }, "no id kept");
  return h("span", { class: "mon-slowcall" },
    link ? h("a", { class: "mon-copy mon-tl-open", href: link, target: "_blank", rel: "noopener noreferrer" }, "Open in Genesys Cloud",
      h("span", { class: "mon-vh" }, " (opens in a new tab)")) : null,
    id ? monCopy("Copy id", id, conv ? "Copied the conversation id." : "Copied the session id.", live,
      "Copy the " + (conv ? "conversation" : "session") + " id of the call at " + clockOf(s.at), id) : null);
}

// The Snapshots row: one line per earlier snapshot, then this one, as the engine's headline
// keeps each. Contained is the judged percent (from 20 calls) with its count, or the count
// alone; the last column the calls with a fault, of the calls read where that is known (the
// headline of an earlier snapshot keeps the count only). A row taken under other counting rules
// says so: its numbers do not compare.
function monHistoryBody(m, history) {
  const r = m.readings;
  const said = r.response || {};
  const out = r.outcome || {};
  const rules = monNum(m.rules) ? m.rules : 1;
  const rows = [...history, { takenAt: m.takenAt, milestone: m.milestone, status: m.status.word, rules: rules,
    outcome: { value: out.rate === null ? null : out.value, count: out.count, of: out.of },
    responseMs: monNum(said.valueMs) ? said.valueMs : said.p90Ms, basis: said.basis || "p90", source: said.source,
    faults: (r.faults || {}).calls, faultsOf: (r.faults || {}).of, current: true }];
  const anyEarlier = rows.some((x) => !x.current && (monNum(x.rules) ? x.rules : 1) !== rules);
  return [monTable([["Snapshot"], ["Status"], ["Contained", true], ["Response", true], ["Calls with a fault", true]], rows.map((x) => {
    const earlier = !x.current && (monNum(x.rules) ? x.rules : 1) !== rules;
    const value = monNum(x.responseMs) ? x.responseMs : null;
    const resp = value != null ? monDur(value) + (x.basis === "slowest" ? " slowest" : " p90") + (monWhere2(x.source) ? ", " + monWhere2(x.source) : "") : "";
    const o = x.outcome && typeof x.outcome === "object" ? x.outcome : {};
    const contained = monNum(o.of) && o.of > 0 ? (monNum(o.value) ? o.value + "% (" + monCount(o.count) + " of " + o.of + ")" : monCount(o.count) + " of " + o.of)
      : monNum(o.value) ? o.value + "%" : "";
    const faults = monNum(x.faults) ? (monNum(x.faultsOf) ? (x.faultsOf > 0 ? x.faults + " of " + x.faultsOf : "none read") : String(x.faults)) : "";
    return h("tr", { class: x.current ? "mon-cur" : null },
      h("td", null, h("span", { class: "strong" }, monWhen(x.takenAt)), typeof x.milestone === "string" && x.milestone ? h("span", { class: "muted small" }, " " + x.milestone) : null,
        x.current ? h("span", { class: "muted small" }, " (this one)") : null,
        earlier ? h("span", { class: "muted small" }, " earlier counting rules") : null),
      h("td", null, typeof x.status === "string" ? x.status : ""), h("td", { class: "r num" }, contained),
      h("td", { class: "r num" }, resp), h("td", { class: "r num" }, faults));
  })), h("p", { class: "muted small" }, "Each row is that snapshot's own window, so rows show a trend, not a sum. Contained is a count under 20 calls and a rate from 20; Response is the p90 from 20 timed turns, else the slowest turn."
    + (anyEarlier ? " A row marked earlier counting rules was taken under another version of the counting rules, so its status and numbers do not compare with this one's." : ""))];
}

// Alerts: the rules the engine judged at this snapshot and its latest firings, drawn in the
// engine's words; the chip on the panel's top line counts the rules firing, in the worst
// severity's colour. Advisory: no alert changes the status word.
function monAlerts(m) {
  const a = m && m.alerts;
  return a && typeof a === "object" && !Array.isArray(a) ? a : null;
}
function monAlertFiring(a) { return monList(a.rules).filter((r) => r.state === "firing"); }
function monAlertSev(s) { return s === "act" ? "act" : "watch"; }
function monAlertChip(m) {
  const a = monAlerts(m);
  const on = a ? monAlertFiring(a) : [];
  if (!on.length) return null;
  const act = on.some((r) => r.severity === "act");
  return h("span", { class: "mon-cap mon-alert-chip" + (act ? " mon-alert-act" : ""), title: on.map((r) => String(r.name || "")).join("; ") },
    on.length + (on.length === 1 ? " alert" : " alerts"));
}
function monAlertState(r) {
  const words = { firing: "Firing", ok: "OK", "too few calls": "Too few calls", "not read": "Not read" };
  const on = r.state === "firing";
  return h("span", { class: "mon-alert-state" + (on ? " mon-alert-on mon-alert-" + monAlertSev(r.severity) : "") },
    (words[r.state] || "Not read") + (on ? " (" + monAlertSev(r.severity) + ")" : ""));
}
function monAlertsFold(m) {
  const a = monAlerts(m);
  if (!a) return null;
  const rules = monList(a.rules);
  const fired = monList(a.fired);
  const on = monAlertFiring(a).length;
  const said = !rules.length ? "No rule is set" : on ? on + (on === 1 ? " rule is firing" : " rules are firing") : "No rule is firing";
  return monFold("Alerts", said, fired.length ? "latest " + monWhen(fired[0].at) : "", false, monAlertsBody(a, rules, fired));
}
function monAlertsBody(a, rules, fired) {
  const text = (v) => (typeof v === "string" ? v : "");
  const rows = rules.map((r) => h("tr", null,
    h("td", null, h("span", { class: "strong" }, text(r.name)), " ", h("span", { class: "muted small" }, text(r.id))),
    h("td", { "data-label": "Condition" }, text(r.condition)), h("td", { "data-label": "Window" }, text(r.windowWords)),
    h("td", { "data-label": "Reads now" }, text(r.said)), h("td", { "data-label": "State" }, monAlertState(r))));
  const firings = fired.map((f) => h("tr", null,
    h("td", null, monWhen(f.at)),
    h("td", null, h("span", { class: "mon-alert-state mon-alert-on mon-alert-" + monAlertSev(f.severity) }, text(f.name)), " ",
      h("span", { class: "muted small" }, monAlertSev(f.severity))),
    h("td", { "data-label": "Read" }, text(f.said)),
    h("td", { "data-label": "Rule" }, text(f.condition) + (text(f.windowWords) ? " over " + f.windowWords : "")),
    h("td", { class: "r num", "data-label": "Calls" }, monNum(f.calls) ? String(f.calls) : "")));
  return h("div", { class: "mon-alerts" },
    typeof a.error === "string" && a.error ? h("p", { class: "mon-cut" }, "No rule was judged: " + a.error) : null,
    rules.length ? monTable([["Rule"], ["Condition"], ["Window"], ["Reads now"], ["State"]], rows)
      : h("p", { class: "muted small" }, "No alert rule is set for this project. Add one with ", h("code", null, monCommand('alerts --add "contained < 70" --window 24h')), "."),
    h("p", { class: "muted small" }, "Each rule is judged at a snapshot, over its own window. Built in: the status getting worse (Healthy to Watch, or anything to Act) is an alert too. ",
      h("code", null, monCommand("monitor --watch 15")), " takes a snapshot every 15 minutes and tells you as an alert fires."),
    fired.length ? monTable([["When"], ["Alert"], ["Read"], ["Rule"], ["Calls", true]], firings)
      : h("p", { class: "muted small" }, "No alert has fired yet."));
}
