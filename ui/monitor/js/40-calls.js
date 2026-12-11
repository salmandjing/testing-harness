// The Conversations row: every call the engine listed, filtered by how it ended, sorted, found
// by id and saved as CSV (ids and numbers only), and each call opened to its timeline (the next
// part). The engine made every row, number and code; the page only chooses which rows show, in
// what order, and says each ending in one set of words. The page shows no words a caller or the
// AVA said: the engine keeps none.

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

// The one set of words for how a call ended. Each group is a chip (`chip`), a row's and an opened
// call's words (`label`), its noun after a count in the row's line (`count`), and one plain
// sentence (`why`). A group the engine splits into kinds names the kind after the label, as the
// reason: "Dropped · recognition failed".
const MON_ENDS = {
  finished: { chip: "Finished", label: "Finished with the AVA", count: "finished with the AVA", why: "The AVA handled the call to its end, with no transfer." },
  hungup: { chip: "Hung up", label: "Hung up", count: "hung up", why: "The caller hung up." },
  transferred: { chip: "Transferred", label: "Transferred", count: "transferred", why: "The call was transferred away from the AVA." },
  error: { chip: "Error", label: "Error", count: "error", why: "The call ended in an error reported by Genesys Cloud." },
  guardrail: { chip: "Guardrail", label: "Ended by a guardrail", count: "ended by a guardrail", why: "A guardrail ended the call." },
  dropped: { chip: "Dropped", label: "Dropped", count: "dropped", why: "The bot flow gave up on the caller." },
  unread: { chip: "Not recorded", label: "Not recorded", count: "not recorded", why: "How this call ended was not read from Genesys Cloud, so it is not known." },
  other: { chip: "Other", label: "Other", count: "ended another way", why: "The call ended in a way this page has no name for." },
};
// The engine's kinds inside a group: the reason beside the group's label, and its sentence.
const MON_END_KINDS = {
  "hung up before speaking": ["before speaking", "The caller hung up before saying anything."],
  "hung up after speaking": ["after speaking", "The caller hung up after speaking with the AVA."],
  "hung up, turns not all read": ["turns not all read", "The caller hung up. Not every turn of this call was read, so it is not known whether the caller spoke."],
  "recognition failed": ["recognition failed", "The bot flow gave up on the caller: the AVA could not understand the caller after several tries."],
  "disconnected by the bot flow": ["disconnected by the bot flow", "The bot flow gave up on the caller and disconnected the call itself."],
  "went silent": ["went silent", "The bot flow gave up on the caller: the call went silent and the session expired."],
  "contained, ended another way": ["contained, ended another way", "The AVA kept the call to its end, and it ended in a way this page has no name for."],
};

// How one call ended, in the page's one set of words: its group, the group's label, the
// engine's kind as the reason (null when the label says it all) and the sentence that explains it.
function monEndWords(c) {
  const d = monCallDetail(c);
  const group = monCallGroup(c);
  const said = MON_ENDS[group];
  const kind = Object.prototype.hasOwnProperty.call(MON_END_KINDS, d) ? MON_END_KINDS[d] : null;
  const reason = kind ? kind[0] : group === "other" && d !== "other" ? d : null;
  return { group, label: said.label, reason, why: kind ? kind[1] : said.why };
}

// The ending as it is drawn everywhere: its mark (shape and colour), the label, then the reason.
// `title` is Genesys Cloud's own code for it, there for whoever hovers.
function monEndMark(c, title) {
  const e = monEndWords(c);
  return h("span", { class: "mon-end mon-end-" + e.group, title: title || null }, e.label,
    e.reason ? h("span", { class: "mon-end-why" }, " · " + e.reason) : null);
}

// The chips in order. Guardrail, Dropped (recognition failed, disconnected by the bot flow, went
// silent) and Other (contained another way) show only when a call is one.
function monEndGroups() {
  return [["all", "All"], ...["finished", "hungup", "transferred", "error", "guardrail", "dropped", "unread", "other"].map((g) => [g, MON_ENDS[g].chip])];
}

function monCallSorts() {
  return [["newest", "Newest first"], ["longest", "Longest call"], ["turns", "Most caller turns"], ["slowest", "Slowest caller turn"]];
}

// The row's line: the calls the readings judge (the engine's count, window.judgedCalls) by how
// each ended (the chips' groups, in the chips' words), the most common first, and how many more
// are kept (window.calls less those). When the list holds only some of the judged calls, the
// split says it is of those listed.
function monCallsSaid(calls, m) {
  const w = m.window && typeof m.window === "object" ? m.window : {};
  const listed = calls.filter((c) => c.judged !== false);
  const judged = monNum(w.judgedCalls) ? w.judgedCalls : listed.length;
  const more = monNum(w.calls) ? Math.max(0, w.calls - judged) : calls.length - listed.length;
  const by = new Map();
  listed.forEach((c) => { const g = monCallGroup(c); by.set(g, (by.get(g) || 0) + 1); });
  const parts = [...by].sort((a, b) => b[1] - a[1]).map(([g, n]) => n + " " + (g === "error" && n > 1 ? "errors" : MON_ENDS[g].count));
  const kept = more ? "; " + more + " more kept" : "";
  if (!judged) return "No call to judge in this window" + kept + ".";
  const split = !parts.length ? "" : listed.length < judged ? "; of the " + listed.length + " listed, " + parts.join(", ") : ": " + parts.join(", ");
  return judged + (judged === 1 ? " call" : " calls") + (more ? " in the readings" : "") + split + kept;
}

// The list with its tools: chips by ending, a box that finds a call by id, a sort and the CSV
// of the rows that show. The chosen chip and sort are kept per project, in this browser.
function monCallList(calls, m, live) {
  const key = (k) => "ava-monitor-calls-" + k + ":" + (PAGE.project.id || "");
  // The source is said once when every listed call has the same one; a column only when they differ.
  const sources = [...new Set(calls.map((c) => (typeof c.source === "string" ? c.source : "")))];
  const mixed = sources.length > 1;
  const oneSource = mixed ? null : monSourceWords(sources[0]);
  const items = calls.map((c, i) => ({ c, i, group: monCallGroup(c), el: monCallRow(c, m, live, mixed),
    hay: [c.conversationId, c.sessionId].filter((x) => typeof x === "string").join(" ").toLowerCase() }));
  const groups = monEndGroups().filter(([g]) => !["guardrail", "dropped", "other"].includes(g) || items.some((x) => x.group === g));
  const kept = stored(key("end"));
  const view = { group: groups.some(([g]) => g === kept) ? kept : "all" };
  const list = h("div", { class: "mon-calls mon-cl-list" });
  const count = h("span", { "aria-live": "polite" });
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
  return h("div", { class: "mon-cl" + (mixed ? " mon-cl-srcs" : "") },
    h("div", { class: "mon-cl-bar no-print" }, chips, h("div", { class: "mon-cl-more" }, find, sort, csv)),
    h("p", { class: "mon-cl-count" }, count, oneSource ? h("span", { class: "mon-cl-onesrc" }, "All from one source: " + oneSource) : null),
    monCallHeads(mixed), list, none, monCallsLeft(m, calls.length));
}

// One chip per ending with its count of listed calls, pressed when chosen (aria-pressed); what
// the ending means is its title. A chip no listed call falls under is drawn quieter.
function monCallChips(groups, items, view, picked) {
  const box = h("div", { class: "mon-cl-ends", role: "group", "aria-label": "Show the calls by how they ended" });
  groups.forEach(([g, label]) => {
    const n = g === "all" ? items.length : items.filter((x) => x.group === g).length;
    box.append(h("button", { type: "button", class: "mon-cl-chip" + (n ? "" : " mon-cl-zero"), "data-end": g, "aria-pressed": String(view.group === g),
      title: g === "all" ? null : MON_ENDS[g].why,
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

// The column heads, for the eye only: each cell carries its own words for a screen reader. Short,
// one line each; the longer name is the head's title.
function monCallHeads(mixed) {
  const heads = [["", ""], ["When", ""], ["AVA", "The AVA and its version"], mixed ? ["Source", ""] : null, ["How it ended", ""],
    ["Length", "How long the call lasted", "r"], ["Turns", "Caller turns", "r"], ["Longest turn", "The longest caller turn", "r"], ["Tools", "The tools the call used"]];
  return h("div", { class: "mon-cl-head", "aria-hidden": "true" },
    heads.filter(Boolean).map(([t, title, right]) => h("span", { class: right ? "mon-cl-r" : null, title: title || null }, t)));
}

function monCallsLeft(m, listed) {
  const d = m.details && typeof m.details === "object" ? m.details : {};
  const left = monNum(d.callsLeft) && d.callsLeft > 0 ? d.callsLeft : 0;
  if (!left) return null;
  return h("p", { class: "muted small mon-cl-left" }, left + (left === 1 ? " older call is" : " older calls are")
    + " kept but not listed: the list holds the newest " + listed + ".");
}

// One call on one line: when, the AVA (its name never broken: cut with an ellipsis, whole in its
// title) and version, the source when the listed calls have more than one, how it ended (shape,
// colour and words), its length, caller turns, longest caller turn, tools, and its marks on a
// line of their own. A call the panel does not judge (it started outside the judged window) is
// listed and says so.
function monCallRow(c, m, live, mixed) {
  const tools = monCallTools(c);
  const label = (t) => h("span", { class: "mon-cl-l" }, t);
  const versions = Array.isArray(c.versions) ? c.versions.filter((x) => typeof x === "string" && x) : [];
  const slow = monList(c.timeline).some((t) => t.slow === true);
  const marks = [c.partial === true ? h("span", null, "read in part") : null,
    c.judged === false ? h("span", null, "not in the readings above") : null].filter(Boolean);
  // The opened body (the timeline and its actions) is built the first time the call opens, on
  // the click that opens it or the open itself, so a list of 500 calls stays light; it is kept
  // once built. A call you opened prints open; the print opens no other.
  const body = h("div", { class: "mon-callbody" });
  const fill = () => { if (!body.firstChild) add(body, monCallOpen(c, m, live)); };
  const toggled = (e) => {
    const row = e.currentTarget;
    if (row.open) fill();
    row.classList.toggle("mon-cl-picked", row.open);
  };
  return h("details", { on: { toggle: toggled }, class: "mon-call mon-cl-row" + (c.judged === false ? " mon-cl-outside" : ""),
    "data-session": typeof c.sessionId === "string" ? c.sessionId : null, "data-source": typeof c.source === "string" ? c.source : null },
    h("summary", { on: { click: fill } }, h("span", { class: "mon-chev", "aria-hidden": "true" }),
      h("span", { class: "num mon-cl-when" }, monWhen(c.at)),
      h("span", { class: "mon-cl-who", title: [c.ava, monVersions(c)].filter(Boolean).join(" · ") || null },
        h("span", { class: "mon-cl-ava" }, c.ava || ""), versions.map((v) => h("span", { class: "mon-ver" }, "v" + v))),
      mixed ? h("span", { class: "mon-cl-src" }, monSource(c.source)) : null,
      h("span", { class: "mon-cl-end" }, monEndMark(c)),
      h("span", { class: "num mon-cl-len" }, monNum(c.durationMs) ? [monLength(c.durationMs), label(" long")] : null),
      h("span", { class: "num mon-cl-turns" }, monCount(c.turns), label(c.turns === 1 ? " caller turn" : " caller turns")),
      h("span", { class: "num mon-cl-long" + (slow ? " mon-cl-slowest" : "") }, monNum(c.longestMs) ? [label("longest caller turn "), monDur(c.longestMs)] : null,
        slow ? h("span", { class: "mon-cl-slow" }, " slow") : null),
      h("span", { class: "mon-cl-used", title: tools || null }, tools ? [label("tools "), tools] : null),
      marks.length ? h("span", { class: "mon-cl-marks" }, marks) : null),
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
