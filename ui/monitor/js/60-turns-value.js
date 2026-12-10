// The caller turns in half seconds, with and without a tool, the two limits marked, its source and n.
function monTurnTimes(a, rt) {
  const t = a && a.turnTimes && typeof a.turnTimes === "object" ? a.turnTimes : null;
  if (!t) return null;
  const buckets = monList(t.buckets).filter((b) => monNum(b.fromMs) && monNum(b.noTool) && monNum(b.withTool));
  const lim = [monNum(rt.targetMs) ? rt.targetMs : 3000, monNum(rt.toolTargetMs) ? rt.toolTargetMs : 6000];
  const over = monShare(t.over);
  const head = h("h4", { class: "mon-sub" }, "How long the AVA took to answer");
  // the simulator's chip once: the source's own chip says it when the turns are simulated
  const chip = t.source === "simulated" ? null : monSimChip(a);
  if (!monNum(t.n) || t.n === 0 || buckets.length < 2) return [head, h("p", { class: "mon-lede" }, monSimChip(a), "No caller turn was timed on this lane's kept calls.")];
  const limits = monDur(lim[0]) + ", or " + monDur(lim[1]) + " when the turn called a tool";
  const where = monWhere2(t.source) ? " " + monWhere2(t.source) : "";
  const lede = h("p", { class: "mon-lede" }, chip, monSource(t.source),
    "Every kept call's caller turns" + where + ", in half seconds, n " + t.n + (over ? ": " + over.said + " over their limit (" + limits + ")." : "."));
  const box = h("div", { class: "mon-chartbox", role: "img", "aria-label": "Caller turns" + where + " by how long the AVA took to answer, in half-second buckets from 0 to "
    + monDur(monLastBucket(buckets)) + ", then one for longer turns, n " + t.n + ". The limits are marked at " + limits + (over ? "; " + over.said + " were over theirs" : "") + ". The table beside lists each half second that had a turn." });
  const legend = h("ul", { class: "mon-legend" }, h("li", null, h("span", { class: "mon-sw mon-c-noTool", "aria-hidden": "true" }), "no tool called"),
    h("li", null, h("span", { class: "mon-sw mon-c-withTool", "aria-hidden": "true" }), "a tool called"));
  const row = h("div", { class: "mon-chartrow" }, box, h("div", { class: "mon-turns" }, legend, monTurnTable(buckets)));
  monSized(row, box, (w) => monTurnSvg(buckets, Math.min(w, 46 + buckets.length * 32), lim));
  return [head, lede, row];
}

// Where the last bucket starts: it holds the turns over that (a turn of exactly 10 s is in the
// bucket before), as the engine bucketed.
function monLastBucket(buckets) { return buckets[buckets.length - 1].fromMs; }

function monBucketWords(b) {
  const s = (ms) => (ms / 1000).toFixed(1);
  return monNum(b.toMs) ? s(b.fromMs) + " to " + s(b.toMs) + " s" : "over " + s(b.fromMs) + " s";
}

function monTurnTable(buckets) {
  const had = buckets.filter((b) => b.noTool > 0 || b.withTool > 0);
  return monTable([["Turn took"], ["No tool", true], ["A tool", true]], had.map((b) => h("tr", null,
    h("td", { class: "num" }, monBucketWords(b)), h("td", { class: "r num" }, String(b.noTool)), h("td", { class: "r num" }, String(b.withTool)))));
}

function monTurnSvg(buckets, width, lim) {
  const H = 196, top = 30, bottom = 24, left = 36, right = 6;
  const plotH = H - top - bottom;
  const slot = (width - left - right) / buckets.length;
  const bar = Math.max(2, Math.min(24, slot - 2));
  const ticks = monTicks(Math.max(1, ...buckets.map((b) => b.noTool + b.withTool)));
  const y = (v) => top + plotH - (v / ticks[ticks.length - 1]) * plotH;
  const svg = monChartSvg(width, H);
  monAxis(svg, ticks, y, left, width - right);
  buckets.forEach((b, i) => {
    const parts = [["noTool", b.noTool], ["withTool", b.withTool]].filter(([, n]) => n > 0);
    svg.append(monColumn(parts, monBucketWords(b) + ": " + b.noTool + " with no tool, " + b.withTool + " with a tool", left + slot * (i + 0.5), bar, slot, y, top, plotH));
  });
  const every = slot * 2 >= 30 ? 1000 : 2000;
  buckets.forEach((b, i) => {
    if (b.fromMs % every) return;
    svg.append(svgEl("text", { class: "mon-tick", x: left + slot * i, y: H - 7, "text-anchor": i ? "middle" : "start" }, b.fromMs / 1000 + (i === buckets.length - 1 ? " s" : "")));
  });
  lim.forEach((ms, j) => {
    const i = buckets.findIndex((b) => b.fromMs === ms);
    if (i < 0) return;
    const x = Math.round(left + slot * i) + 0.5;
    const words = monDur(ms) + (j && width >= 420 ? " with a tool" : "");
    svg.append(svgEl("line", { class: "mon-limit", x1: x, x2: x, y1: top - 12, y2: top + plotH }),
      svgEl("text", { class: "mon-ink", x: x + 4, y: top - 4 }, words));
  });
  return svg;
}

// Value: the estimate for the strip's window, from the two cost figures recorded for the
// project. The engine said each case: an estimate, a loss in plain words, too few calls
// (from 20), figures that cannot be used, figures not recorded; the page draws the one it gave.
function monValueFold(m) {
  const a = monAnalytics(m);
  const pick = monPick(m);
  if (!a || !pick.wins.length) return null;
  const said = h("span", null);
  const right = h("span", null);
  const body = h("div", null);
  const draw = (w) => {
    const v = w.value && typeof w.value === "object" ? w.value : {};
    const worked = typeof v.saved === "string" && typeof v.formula === "string";
    const cur = typeof v.currency === "string" && v.currency ? " " + v.currency : "";
    said.textContent = monValueSaid(w, v, cur, worked);
    right.textContent = (worked || v.tooFew) && monNum(v.calls) ? monPlural(v.calls, "call") : "";
    const shown = worked ? monValueBody(w, v, cur) : v.tooFew ? monValueFew(w, v, cur) : Array.isArray(v.unusable) ? monValueRefused(v) : monValueMissing(v);
    body.replaceChildren(...[monSimChip(a) ? h("p", { class: "mon-lede" }, monSimChip(a)) : null, ...shown].filter(Boolean));
  };
  draw(pick.get());
  pick.on(draw);
  return monFold("Value", said, right, false, body);
}

// The row's line: what was saved, or that the AVA's calls cost more (the sign is the engine's,
// the words in full are its formula's), or why no estimate was made. The line itself says what
// the figure rests on (its calls and the two costs someone recorded), so it is never read, or
// copied, without it.
function monValueSaid(w, v, cur, worked) {
  const basis = monNum(v.calls) ? " from " + monPlural(v.calls, "call") + " and the two costs recorded" : "";
  const over = " over " + (w.label || "the window") + ", an estimate" + basis;
  if (worked) return v.saved.startsWith("-") ? "The AVA's calls cost more than they saved" + over : "Saved " + v.saved + cur + over;
  return "Not estimated: " + (typeof v.said === "string" && v.said ? v.said : monMissingWords(v.missing));
}

function monMissingWords(missing) {
  const words = { costPerPersonCall: "a person's call", costPerAvaCall: "an AVA's call" };
  const named = (Array.isArray(missing) ? missing : []).map((k) => words[k]).filter(Boolean);
  if (!named.length) return "the cost figures are not recorded";
  return "the cost of " + named.join(" and of ") + (named.length > 1 ? " are" : " is") + " not recorded";
}

// The two figures as recorded, the window and its calls.
function monValueFigures(w, v, cur, calls) {
  return h("dl", { class: "kv mon-vfig" },
    h("dt", null, "A person's call"), h("dd", null, String(v.personCost || "") + cur),
    h("dt", null, "An AVA's call"), h("dd", null, String(v.avaCost || "") + cur),
    h("dt", null, "Window"), h("dd", null, cap(w.label || "the window") + (monSpan(w) ? ", " + monSpan(w) : "")),
    calls ? [h("dt", null, "Its calls"), h("dd", null, calls)] : null);
}

function monValueBody(w, v, cur) {
  const calls = monPlural(monNum(v.calls) ? v.calls : 0, "call") + ", " + (monNum(v.finished) ? v.finished : 0) + " finished with the AVA";
  return [h("p", { class: "mon-formula" }, v.formula), monValueFigures(w, v, cur, calls),
    h("p", { class: "muted small" }, "An estimate: only the calls the AVA finished count as saved, since a hang-up saved nothing that can be shown. The window is the one chosen above the rows.",
      cur ? null : [" No currency is recorded, so none is said: ", h("code", null, monCommand("facts --currency <code>")), " records one."])];
}

// Too few calls: the engine's words with its count, and the figures it would use.
function monValueFew(w, v, cur) {
  const of = v.tooFew && monNum(v.tooFew.of) ? v.tooFew.of : null;
  return [h("p", { class: "mon-lede" }, cap(String(v.said || "too few calls for an estimate")) + (of ? ": an estimate is made from " + of + " calls in the chosen window, as every rate here is." : ".")),
    monValueFigures(w, v, cur, null)];
}

// Figures the estimate cannot use (a file edited by hand): never repeated, only how to record them again.
function monValueRefused(v) {
  return [h("p", { class: "mon-lede" }, cap(String(v.said || "the cost figures cannot be used")) + "."),
    typeof v.how === "string" && v.how ? h("p", { class: "muted small" }, "Record them again with ", h("code", null, monCommand(v.how)), ", then take a new snapshot.") : null];
}

function monValueMissing(v) {
  return [h("p", { class: "mon-lede" }, "The estimate needs two figures recorded for the project: what a call costs when a person handles it, and what a call the AVA answers costs."),
    typeof v.how === "string" && v.how ? h("p", { class: "muted small" }, "Record " + (Array.isArray(v.missing) && v.missing.length === 1 ? "it" : "them") + " with ", h("code", null, monCommand(v.how)), ", then take a new snapshot.") : null];
}
