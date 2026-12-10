// The analytics over every kept call of the lane: the KPI strip and its window switch, Over
// time, By version, By AVA, the turn times and Value. The engine computed
// every number, each share with its n (a count under 20 calls, a rate from 20, "nothing read"
// of nothing); the page only chooses which of its rows show and draws them. A chart is inline
// SVG drawn to its row's width (again when the row opens or the window is resized), named in
// words (role="img") and followed by the table of the same rows. The snapshot is a file a person
// may have edited, so every read here tolerates odd data and says nothing rather than "NaN".

function monAnalytics(m) {
  const a = m && m.analytics;
  return a && typeof a === "object" && !Array.isArray(a) ? a : null;
}

// A share as the engine said it ({count, of, rate, said}); anything else is no share.
function monShare(s) {
  return s && typeof s === "object" && monNum(s.count) && monNum(s.of) && typeof s.said === "string" ? s : null;
}

// How a call ended, keyed as the engine's counts are, in the order a day's stack is drawn:
// the calls the AVA held, from the most it did to the least, then the rest. [key, words, head]
function monEndings() {
  return [["finished", "finished with the AVA", "Finished"], ["other", "contained, ended another way", "Contained otherwise"],
    ["hungUpAfter", "hung up after speaking", "Hung up after"],
    ["hungUpBefore", "hung up before speaking", "Hung up before"], ["hungUpPartial", "hung up, turns not all read", "Hung up, turns not all read"],
    ["silent", "went silent", "Went silent"], ["botDisconnected", "disconnected by the bot flow", "Disconnected by the bot flow"],
    ["recognitionFailed", "recognition failed", "Recognition failed"], ["guardrail", "ended by a guardrail", "Ended by a guardrail"],
    ["transferred", "transferred", "Transferred"],
    ["errors", "error", "Error"], ["unread", "not recorded", "Not recorded"]];
}

function monSimChip(a) {
  return a && monNum(a.simulated) && a.simulated > 0 ? monSource("simulated") : null;
}

// [the button's words, the equal span before the window]
function monWinWords(k) {
  return k === "24h" ? ["24 hours", "the 24 hours before"] : k === "7d" ? ["7 days", "the 7 days before"] : ["All kept", null];
}

// The window the strip and the Value row show, one choice for both: the one last chosen for this
// project (remembered in this browser), else the widest window with a call.
function monPick(m) {
  const memo = monPick.memo || (monPick.memo = new WeakMap());
  if (memo.has(m)) return memo.get(m);
  const a = monAnalytics(m);
  const wins = a ? monList(a.windows).filter((w) => ["24h", "7d", "all"].includes(w.key) && w.kpis && typeof w.kpis === "object") : [];
  const key = "ava-monitor-window:" + (PAGE.project.id || "");
  const widest = [...wins].reverse().find((w) => monNum(w.kpis.calls) && w.kpis.calls > 0) || wins[wins.length - 1] || null;
  let now = wins.find((w) => w.key === stored(key)) || widest;
  const heard = [];
  const pick = { wins, get: () => now, on: (fn) => heard.push(fn), set: (k) => {
    const w = wins.find((x) => x.key === k);
    if (!w) return;
    now = w;
    store(key, k);
    heard.forEach((fn) => fn(w));
  } };
  memo.set(m, pick);
  return pick;
}

// The KPI strip, between the panel and the folded rows: seven readings over the chosen window.
function monKpis(m) {
  const pick = monPick(m);
  if (!pick.wins.length) return null;
  const head = h("h3", { class: "mon-kcap", id: "mon-kpis-h" });
  const span = h("p", { class: "mon-kspan", "aria-live": "polite" });
  const body = h("div", { class: "mon-kbody" });
  const seg = h("div", { class: "segctl mon-kwin no-print", role: "group", "aria-label": "The window the readings cover" },
    pick.wins.map((w) => h("button", { type: "button", "data-win": w.key, "aria-pressed": "false", on: { click: () => pick.set(w.key) } }, monWinWords(w.key)[0])));
  const draw = (w) => {
    head.textContent = cap(typeof w.label === "string" && w.label ? w.label : "the window");
    span.textContent = monSpanLine(w);
    body.replaceChildren(monKpiTiles(w));
    seg.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.win === w.key)));
  };
  draw(pick.get());
  pick.on(draw);
  return h("section", { class: "mon-kpis", "aria-labelledby": "mon-kpis-h" },
    h("div", { class: "mon-khead" }, h("div", { class: "mon-ktitle" }, head, monSimChip(monAnalytics(m)), span), seg), body);
}

// "27 Nov 20:22 to 5 Dec 07:50 · 23 calls": the window's span in the viewer's zone and its calls.
function monSpan(w) {
  const at = (t) => typeof t === "string" && t && !Number.isNaN(new Date(t).getTime()) ? monWhen(t) : "";
  const span = at(w.from) && at(w.to) ? at(w.from) + " to " + at(w.to) : "";
  return [span, monNum(w.kpis.calls) ? monPlural(w.kpis.calls, "call") : ""].filter(Boolean).join(" · ");
}

// The strip's line: the span, and once when the span before was not wholly read (the engine's
// `partial`: no change is given then, so none is shown).
function monSpanLine(w) {
  const before = monWinWords(w.key)[1];
  const unread = before && monPartialBefore(w) ? before + " were not wholly read, so no change is shown" : "";
  return [monSpan(w), unread].filter(Boolean).join(" · ");
}

// Whether the span before the window was not wholly read (the engine's `previous.partial`).
function monPartialBefore(w) {
  return !!(w.previous && typeof w.previous === "object" && w.previous.partial === true);
}

function monKpiTiles(w) {
  const k = w.kpis;
  if (!monNum(k.calls) || k.calls === 0) {
    const before = monBefore(w, (p) => monNum(p.calls) ? (p.calls ? monPlural(p.calls, "call") : "no call either") : null);
    return h("p", { class: "mon-knone" }, (w.key === "all" ? "No call kept yet." : "No call in " + (w.label || "this window") + ".") + (before ? " " + before + "." : ""));
  }
  const unread = monNum(k.unread) && k.unread > 0 ? monPlural(k.unread, "ending") + " not recorded" : "every ending read";
  return h("dl", { class: "mon-ktiles" },
    monKt("Calls", [String(k.calls)], unread, monBefore(w, (p) => monNum(p.calls) ? (p.calls ? monPlural(p.calls, "call") : "no call") : null)),
    monShareKt(w, "finished", "Finished with the AVA", "call"),
    monShareKt(w, "hungUpBefore", "Hung up before speaking", "call"),
    monShareKt(w, "transferred", "Transferred", "call"),
    monMedianKt(w, "handle", "Handle time"),
    monMedianKt(w, "turns", "Turns a call"),
    monShareKt(w, "toolSuccess", "Tool success", "tool call"));
}

// One tile: a spaced capital label, the value (or the engine's words for nothing read), its n,
// a quiet line (other sources' figures), and the span before.
function monKt(label, value, of, change, nil, quiet) {
  return h("div", { class: "mon-kt" }, h("dt", null, label),
    h("dd", { class: "mon-kv" + (value == null ? " mon-knil" : "") }, value == null ? (nil || "nothing read") : value),
    of ? h("dd", { class: "mon-kof" }, of) : null,
    quiet ? h("dd", { class: "mon-kq" }, quiet) : null,
    change ? h("dd", { class: "mon-kc" }, change) : null);
}

// A share's tile: the rate with its count from 20, the count "of N" under 20. A share of calls
// is over the calls whose ending was read (kpis.read), which is fewer than the window's calls
// when some endings were not recorded: the tile then says so beside its n, so "of 18 calls" is
// never read against a Calls tile that says 20.
function monShareKt(w, key, label, noun) {
  const s = monShare(w.kpis[key]);
  const change = monShareChange(w, key);
  if (!s || !s.of) return monKt(label, null, null, change, s ? s.said : null);
  const rated = monNum(s.rate);
  const fewer = noun === "call" && monNum(w.kpis.calls) && s.of < w.kpis.calls ? " with an ending read" : "";
  return monKt(label, rated ? [String(s.rate), h("small", null, "%")] : [String(s.count)],
    (rated ? s.count + " of " : "of ") + monPlural(s.of, noun) + fewer, change);
}

// The change against the equal span before, in the engine's points when both spans have a rate,
// else what the span before said; the window of every kept call has none before it.
function monShareChange(w, key) {
  const before = monWinWords(w.key)[1];
  if (!before || !w.previous || typeof w.previous !== "object" || monPartialBefore(w)) return null;
  const pt = w.changes && typeof w.changes === "object" && monNum(w.changes[key]) ? w.changes[key] : null;
  if (pt !== null) return pt === 0 ? "Same as " + before : (pt > 0 ? "▲ " : "▼ ") + Math.abs(pt) + " pt against " + before;
  return monBefore(w, (p) => monShare(p[key]) ? p[key].said : null);
}

function monBefore(w, said) {
  const before = monWinWords(w.key)[1];
  if (monPartialBefore(w)) return null; // the strip's line says it once (monSpan)
  const p = before && w.previous && w.previous.kpis && typeof w.previous.kpis === "object" ? w.previous.kpis : null;
  const words = p ? said(p) : null;
  return words ? cap(before) + ": " + words : null;
}

// Handle time and turns a call: the engine's true median for its one source (a call first,
// then a chat), named with its n; the other sources' figures on a quiet
// line, never pooled; and the span before's, its source named when it is another.
function monMedianKt(w, key, label) {
  const of = (x) => x && typeof x === "object" ? x : {};
  const said = (x) => key === "handle" ? (monNum(x.medianMs) ? monDur(x.medianMs) : null) : (monNum(x.median) ? String(x.median) : null);
  const v = of(w.kpis[key]);
  const shown = said(v);
  const where = monWhere2(v.source);
  const parts = key === "handle" && shown != null ? monDurParts(v.medianMs) : null;
  const value = shown == null ? null : parts && parts[1] ? [parts[0], h("small", null, " " + parts[1])] : [shown];
  const quiet = monList(v.others).map((x) => [x, said(x)]).filter(([, s]) => s != null)
    .map(([x, s]) => cap(monWhere2(x.source) || "another source") + ": median " + s + (monNum(x.n) ? ", n " + x.n : "")).join(" · ");
  const change = monBefore(w, (p) => {
    const x = of(p[key]);
    const s = said(x);
    const other = x.source && x.source !== v.source && monWhere2(x.source) ? " " + monWhere2(x.source) : "";
    return s == null ? "nothing read" : "median " + s + other + (monNum(x.n) ? ", n " + x.n : "");
  });
  return monKt(label, value, shown == null ? null : "median" + (where ? " " + where : "") + (monNum(v.n) ? ", n " + v.n : ""), change, null, quiet);
}

// Over time: every kept call by day, stacked by how it ended, with the day each version first
// answered; its table; which calls the panel judges; then why the AVA did not finish.
function monOverTime(m, d, a) {
  const rows = monList(a.byDay).filter((r) => typeof r.day === "string" && typeof r.said === "string" && monNum(r.calls));
  const all = monList(a.windows).find((w) => w.key === "all");
  const calls = all && all.kpis && monNum(all.kpis.calls) ? monPlural(all.kpis.calls, "call") + " on " : "";
  const said = rows.length ? calls + monPlural(rows.length, "day") + ", " + rows[0].said + (rows.length > 1 ? " to " + rows[rows.length - 1].said : "") : "No call kept yet";
  const notes = monContainedNotes(d.cutOff, d.cutOffSince, m.window);
  const undated = monNum(a.undated) && a.undated > 0 ? h("p", { class: "muted small" }, monPlural(a.undated, "kept call") + (a.undated === 1 ? " has" : " have") + " no start time, or one after this snapshot, so " + (a.undated === 1 ? "it is" : "they are") + " on no day.") : null;
  const multi = new Set(monList(a.byVersion).map((v) => v.ava)).size > 1;
  return monFold("Over time", said, rows.length ? "days in UTC" : "", false, [
    monSimChip(a) ? h("p", { class: "mon-lede" }, monSimChip(a)) : null,
    rows.length ? [monDayChart(rows, multi), monDayTable(rows, multi)] : h("p", { class: "muted small" }, "No call was kept for this lane yet."),
    monSilentUnkept(all), undated, notes, monWhyNot(a)]);
}

// Went silent is told by Genesys Cloud's bot result or its category, which a call that kept
// neither lacks: the engine counted those apart, said here once.
function monSilentUnkept(all) {
  const s = all && all.kpis && all.kpis.silent && typeof all.kpis.silent === "object" ? all.kpis.silent : null;
  if (!s || !monNum(s.notRecorded) || s.notRecorded <= 0 || typeof s.said !== "string") return null;
  return h("p", { class: "muted small" }, "Went silent: " + s.said + (s.notRecorded === 1 ? " call" : " calls")
    + " that kept neither Genesys Cloud's bot result nor its category, either of which tells it.");
}

function monShownEndings(rows) {
  return monEndings().filter(([k]) => rows.some((r) => monNum(r[k]) && r[k] > 0));
}

// "version 1.0", or with two AVAs answering "orders 3.1, deliveries 3.1"; `bare` drops the
// word version (a table's column names it).
function monVersionWords(list, multi, bare) {
  const one = (v) => (multi ? String(v.ava || "") + " " : "") + (typeof v.version === "string" && v.version ? v.version : multi ? "version not recorded" : "not recorded");
  const named = monList(list).map(one);
  return (multi || bare ? "" : named.length === 1 ? "version " : "versions ") + named.join(", ");
}

function monDayChart(rows, multi) {
  const shown = monShownEndings(rows);
  const fresh = rows.filter((r) => monList(r.newVersions).length);
  const per = rows.length <= 8 ? rows.map((r) => r.calls + " on " + r.said).join(", ") : monPlural(rows.length, "day") + " from " + rows[0].said + " to " + rows[rows.length - 1].said;
  const marks = fresh.map((r) => cap(monVersionWords(r.newVersions, multi)) + " first answered on " + r.said + ".").join(" ");
  const box = h("div", { class: "mon-chartbox", role: "img",
    "aria-label": "Calls by day (UTC), each day's calls stacked by how they ended: " + per + ". " + (marks ? marks + " " : "") + "The table below lists each day." });
  const legend = h("ul", { class: "mon-legend" }, shown.map(([k, words]) => h("li", null, h("span", { class: "mon-sw mon-c-" + k, "aria-hidden": "true" }), words)),
    fresh.length ? h("li", null, h("span", { class: "mon-sw mon-vkey", "aria-hidden": "true" }), "a version's first day") : null);
  const row = h("div", { class: "mon-chartrow" }, box, legend);
  monSized(row, box, (w) => monDaySvg(rows, shown, monDayWidth(w, rows.length), multi));
  return row;
}

// The plot sized to its days: each day a slot of up to 160 px (its bar up to monDayBarMax), so
// a few days spread over the row instead of sitting in a corner, never wider than the row; the
// legend sits beside it when it fits there, else wraps below it (the row's flex). Function
// locals, not consts: the panel is built before this part of the script runs.
function monDayWidth(row, days) {
  const slotMax = 160, axis = 42, least = 280;
  return Math.min(row, Math.max(least, axis + days * slotMax));
}
function monDayBarMax() { return 56; }

function monDayTable(rows, multi) {
  const shown = monShownEndings(rows);
  const fresh = rows.some((r) => monList(r.newVersions).length);
  const said = (s) => monShare(s) ? s.said : "";
  return monTable([["Day (UTC)"], ["Calls", true], ...shown.map(([k, , head]) => [[h("span", { class: "mon-sw mon-c-" + k, "aria-hidden": "true" }), head], true]),
    ["Contained", true], ["Faults", true], ...(fresh ? [["Version first answered"]] : [])],
  rows.map((r) => h("tr", null, h("td", { class: "mon-nw" }, r.said), h("td", { class: "r num" }, String(r.calls)),
    shown.map(([k]) => h("td", { class: "r num" }, k === "silent" && monNum(r.silentNotRecorded) && r.silentNotRecorded > 0
      ? monCount(r[k]) + ", " + r.silentNotRecorded + " not recorded" : monCount(r[k]))),
    h("td", { class: "r num" }, said(r.contained)), h("td", { class: "r num" }, said(r.faults)),
    fresh ? h("td", null, monVersionWords(r.newVersions, multi, true)) : null)));
}

// Draws a chart to its row's width once the row has one (a folded row has none until it opens),
// and again when that width changes: at once when its fold opens, else when the observer says.
function monSized(row, box, draw) {
  let drawn = -1;
  const paint = () => {
    const w = Math.floor(row.clientWidth);
    if (w <= 0 || w === drawn) return;
    drawn = w;
    box.replaceChildren(draw(w));
  };
  if (typeof ResizeObserver === "function") new ResizeObserver(paint).observe(row);
  document.addEventListener("toggle", (e) => { if (e.target instanceof Node && e.target.contains(row)) paint(); }, true);
  setTimeout(paint, 0);
}

// Clean axis steps (1, 2, 5 and their tens) with at most four above zero.
function monTicks(max) {
  const steps = [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 2500, 5000, 10000, 20000, 50000];
  const step = steps.find((s) => Math.ceil(max / s) <= 4) || Math.pow(10, Math.ceil(Math.log10(max)));
  const out = [];
  for (let v = 0; v <= Math.ceil(max / step) * step; v += step) out.push(v);
  return out;
}

function monChartSvg(width, height) {
  return svgEl("svg", { class: "mon-chart", width: width, height: height, viewBox: "0 0 " + width + " " + height, "aria-hidden": "true", focusable: "false" });
}

// Hairline gridlines at each tick, the baseline a step stronger, the counts at the left.
function monAxis(svg, ticks, y, x0, x1) {
  ticks.forEach((t, i) => {
    const at = Math.round(y(t)) + 0.5;
    svg.append(svgEl("line", { class: i ? "mon-grid" : "mon-base", x1: x0, x2: x1, y1: at, y2: at }),
      svgEl("text", { class: "mon-tick", x: x0 - 8, y: y(t) + 4, "text-anchor": "end" }, String(t)));
  });
}

// One stacked part: square at the baseline, a 2px surface gap under every part above the first,
// the top part's data end rounded 4px.
function monBar(cls, x, top, w, tall, round, gap) {
  const hh = Math.max(1, tall - (gap ? 2 : 0));
  if (!round) return svgEl("rect", { class: cls, x: x, y: top, width: w, height: hh });
  const r = Math.min(4, w / 2, hh);
  const p = (v) => Math.round(v * 10) / 10;
  const b = p(top + hh);
  return svgEl("path", { class: cls, d: "M" + p(x) + "," + b + "V" + p(top + r) + "Q" + p(x) + "," + p(top) + " " + p(x + r) + "," + p(top)
    + "H" + p(x + w - r) + "Q" + p(x + w) + "," + p(top) + " " + p(x + w) + "," + p(top + r) + "V" + b + "Z" });
}

// A column of stacked parts ([key, count] from the bottom up), its hover words and a hit area as wide as its slot.
function monColumn(parts, title, cx, bar, slot, y, top, plotH) {
  const g = svgEl("g", { class: "mon-col" }, svgEl("title", null, title),
    svgEl("rect", { class: "mon-hit", x: cx - slot / 2, y: top, width: slot, height: plotH }));
  let at = 0;
  parts.forEach(([k, n], i) => {
    const low = y(at);
    at += n;
    g.append(monBar("mon-mark-bar mon-c-" + k, cx - bar / 2, y(at), bar, low - y(at), i === parts.length - 1, i > 0));
  });
  return g;
}

function monDaySvg(rows, shown, width, multi) {
  const H = 214, top = 36, bottom = 24, left = 36, right = 6;
  const plotH = H - top - bottom;
  const slot = (width - left - right) / rows.length;
  const bar = Math.max(2, Math.min(monDayBarMax(), slot * 0.6));
  const ticks = monTicks(Math.max(1, ...rows.map((r) => r.calls)));
  const y = (v) => top + plotH - (v / ticks[ticks.length - 1]) * plotH;
  const svg = monChartSvg(width, H);
  monAxis(svg, ticks, y, left, width - right);
  rows.forEach((r, i) => {
    const cx = left + slot * (i + 0.5);
    const parts = shown.filter(([k]) => monNum(r[k]) && r[k] > 0).map(([k]) => [k, r[k]]);
    const title = r.said + ": " + monPlural(r.calls, "call") + (parts.length ? "; " + parts.map(([k, n]) => n + " " + shown.find((s) => s[0] === k)[1]).join(", ") : "");
    svg.append(monColumn(parts, title, cx, bar, slot, y, top, plotH));
    if (slot >= 22) svg.append(svgEl("text", { class: "mon-ink mon-tick", x: cx, y: y(r.calls) - 6, "text-anchor": "middle" }, String(r.calls)));
  });
  const every = Math.max(1, Math.ceil(54 / slot));
  rows.forEach((r, i) => {
    if ((rows.length - 1 - i) % every) return;
    svg.append(svgEl("text", { class: "mon-tick", x: left + slot * (i + 0.5), y: H - 7, "text-anchor": "middle" }, r.said.split(" ").slice(0, 2).join(" ")));
  });
  monVersionMarks(svg, rows, left, slot, width, multi);
  return svg;
}

// A small mark over the day a version first answered, named when its words fit beside it.
function monVersionMarks(svg, rows, left, slot, width, multi) {
  const marks = rows.map((r, i) => [r, left + slot * (i + 0.5)]).filter(([r]) => monList(r.newVersions).length);
  let free = 0;
  marks.forEach(([r, cx], j) => {
    svg.append(svgEl("path", { class: "mon-vmark", d: "M" + Math.round(cx - 5) + ",4H" + Math.round(cx + 5) + "L" + Math.round(cx) + ",11Z" }));
    const words = monVersionWords(r.newVersions, multi);
    const wide = words.length * 6.3;
    // the words go right of the mark, else left of it, never over another mark or words
    const room = (a, b) => a >= Math.max(free, 0, j ? marks[j - 1][1] + 7 : 0) && b <= Math.min(width, j < marks.length - 1 ? marks[j + 1][1] - 7 : width);
    const right = room(cx + 9, cx + 9 + wide);
    if (!right && !room(cx - 9 - wide, cx - 9)) return;
    free = (right ? cx + 9 + wide : cx - 9) + 10;
    svg.append(svgEl("text", { class: "mon-ink", x: right ? cx + 9 : cx - 9, y: 12, "text-anchor": right ? "start" : "end" }, words));
  });
}

// Why the AVA did not finish: the engine's whyNot, each ending a bar as long as its share of the
// calls whose ending was read, in that ending's colour.
function monWhyNot(a) {
  const w = a.whyNot && typeof a.whyNot === "object" ? a.whyNot : null;
  if (!w || !monNum(w.read)) return null;
  const keyOf = new Map(monEndings().map(([k, words]) => [words, k]));
  const rows = monList(w.details).filter((x) => typeof x.detail === "string" && monNum(x.count) && x.count > 0);
  const lede = w.read === 0 ? "No call's ending was read." : !rows.length ? "The AVA finished every call whose ending was read (" + w.read + ")."
    : "Of " + monPlural(w.read, "call") + " whose ending was read, the ones the AVA did not finish, by how they ended:";
  const unread = monNum(w.unread) && w.unread > 0 ? " " + monPlural(w.unread, "call") + (w.unread === 1 ? " is" : " are") + " left out: " + (w.unread === 1 ? "its" : "their") + " ending was not recorded." : "";
  return [h("h4", { class: "mon-sub" }, "Why the AVA did not finish"), h("p", { class: "mon-lede" }, lede + unread),
    rows.length && w.read > 0 ? h("ol", { class: "mon-why" }, rows.map((x) => h("li", null, h("span", { class: "mon-whyl" }, x.detail),
      h("span", { class: "mon-whytrack", "aria-hidden": "true" }, h("span", { class: "mon-whybar mon-c-" + (keyOf.get(x.detail) || "unread"), style: { width: Math.min(100, x.count / w.read * 100) + "%" } })),
      h("span", { class: "mon-whyn" }, x.count + " of " + w.read)))) : null];
}

// A row's response time on the one source the Response reading's rule chose: the true median,
// a p90 from 20 turns else the slowest, and n.
function monRowResp(r) {
  if (!r || typeof r !== "object" || !monNum(r.turns) || r.turns === 0) return "no turn timed";
  return "median " + monDur(r.medianMs) + ", " + (monNum(r.p90Ms) ? "p90 " + monDur(r.p90Ms) : "slowest " + monDur(r.slowestMs)) + ", n " + r.turns;
}

function monKpiTable(rows, heads, lead) {
  const said = (s) => monShare(s) ? s.said : "";
  return monTable([...heads, ["Calls", true], ["Finished", true], ["Contained", true], ["Transferred", true], ["Faults", true], ["Response", true]],
    rows.map((v) => h("tr", null, lead(v), h("td", { class: "r num" }, monCount(v.kpis.calls)),
      ["finished", "contained", "transferred", "faults"].map((k) => h("td", { class: "r num" }, said(v.kpis[k]))),
      h("td", { class: "r num" }, monRowResp(v.response)))));
}

function monRespNote(rows) {
  const src = rows.map((v) => v.response && v.response.source).find((s) => monWhere2(s));
  return h("p", { class: "muted small" }, "Each row is over every kept call. Shares are counts under 20 calls and rates from 20. Response is the caller turns "
    + (src ? monWhere2(src) + " " : "") + "of the row's calls: the true median, a p90 (nearest rank) from 20 turns, else the slowest.");
}

// The day of a time in UTC, "4 Dec", as the engine's days are counted; "" for no time.
function monUtcDay(iso) {
  const d = new Date(typeof iso === "string" ? iso : "");
  if (Number.isNaN(d.getTime())) return "";
  return d.getUTCDate() + " " + ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][d.getUTCMonth()];
}

// By version: one row per AVA and version, each AVA's newest first, as the engine ordered them.
function monByVersion(a) {
  const rows = a ? monList(a.byVersion).filter((v) => typeof v.ava === "string" && v.kpis && typeof v.kpis === "object") : [];
  if (!rows.length) return null;
  const name = (v) => v.ava + " " + (typeof v.version === "string" && v.version ? v.version : "version not recorded");
  const newest = rows.filter((v, i) => rows.findIndex((x) => x.ava === v.ava) === i).map(name);
  const said = rows.length === 1 ? "1 version answered: " + name(rows[0]) : monPlural(rows.length, "version") + " answered; the newest: " + newest.join(", ");
  const answered = (v) => [v.firstAt, v.lastAt].every((t) => monUtcDay(t))
    ? (monUtcDay(v.firstAt) === monUtcDay(v.lastAt) ? monUtcDay(v.firstAt) : monUtcDay(v.firstAt) + " to " + monUtcDay(v.lastAt)) : "";
  return monFold("By version", said, "newest first", false, [monSimChip(a) ? h("p", { class: "mon-lede" }, monSimChip(a)) : null,
    monKpiTable(rows, [["AVA"], ["Version"], ["Answered (UTC)"]], (v) => [h("td", null, v.ava), h("td", null, typeof v.version === "string" && v.version ? v.version : "not recorded"), h("td", null, answered(v))]),
    monSeveral(a, a.severalVersions, "AVA or version"), monRespNote(rows)]);
}

// By AVA: the same per AVA, only when the engine gave rows (more than one AVA answered).
function monByAva(a) {
  const rows = a ? monList(a.byAva).filter((v) => typeof v.ava === "string" && v.kpis && typeof v.kpis === "object") : [];
  if (!rows.length) return null;
  const said = monPlural(rows.length, "AVA") + " answered: " + rows.map((v) => v.ava + " " + monPlural(monNum(v.kpis.calls) ? v.kpis.calls : 0, "call")).join(", ");
  return monFold("By AVA", said, "", false, [monSimChip(a) ? h("p", { class: "mon-lede" }, monSimChip(a)) : null,
    monKpiTable(rows, [["AVA"]], (v) => h("td", null, v.ava)), monSeveral(a, a.severalAvas, "AVA"), monRespNote(rows)]);
}

// A call that reached more than one AVA (or version) is in each one's row (the engine's one
// attribution): said once, with the engine's count, so a reader
// never takes the rows' sum for the calls.
function monSeveral(a, n, what) {
  if (!monNum(n) || n <= 0) return null;
  const all = monList(a.windows).find((w) => w.key === "all");
  const calls = all && all.kpis && monNum(all.kpis.calls) ? " than the " + monPlural(all.kpis.calls, "call") : " than the calls";
  return h("p", { class: "muted small" }, monPlural(n, "call") + " reached more than one " + what + ", so " + (n === 1 ? "it is" : "they are")
    + " in each one's row: the rows add up to more" + calls + ".");
}
