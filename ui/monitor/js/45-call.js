// An opened call: how it ended (the loudest thing), what that means in one sentence, when it
// started and how long it ran, then its timeline, one row a turn, then where to see more and its
// ids (the quietest). Everything is said in plain words; Genesys Cloud's own code for each thing
// is the word's title, and one switch per call shows every code inline for whoever wants them.
// The CSV keeps the codes as they are. No row holds a word the caller or the AVA said.

// What an ask action's result means, in plain words (Genesys Cloud's list of results).
const MON_TURN_WORDS = {
  SuccessCollection: "Caller spoke, AVA replied",
  SuccessConfirmationYes: "Caller confirmed",
  SuccessConfirmationNo: "Caller said no to a confirmation",
  SkippedCollection: "Question skipped",
  PartialCollection: "Caller heard in part, AVA replied",
  GuardrailsViolation: "Stopped by a guardrail",
  NoMatchCollection: "Caller not understood",
  NoMatchConfirmation: "Confirmation not understood",
  AgentRequestedByUser: "Caller asked for a person",
  ConfirmationRequired: "Asked the caller to confirm",
  Error: "Error on this turn",
  ExpressionError: "Error on this turn",
  NoInputCollection: "No input from the caller",
  NoInputConfirmation: "No input to a confirmation",
  DisambiguationRequired: "Asked the caller to choose",
  SuccessDisambiguation: "Caller chose an option",
  SuccessDisambiguationNone: "Caller chose none of the options",
  NoMatchDisambiguation: "Choice not understood",
  NoInputDisambiguation: "No input to a choice",
};
// A tool call's status, in plain words.
const MON_TOOL_WORDS = { Success: "ok", Failure: "failed", Timeout: "timed out", Unknown: "result unknown" };

// A code this page has no words for yet, spaced into words: "SomeNewCode" reads "Some new code".
function monPlainCode(code) {
  const spaced = String(code).replace(/([a-z0-9])([A-Z])/g, "$1 $2").toLowerCase();
  return cap(spaced);
}

// One of Genesys Cloud's codes, kept out of the way: not shown until the call's switch is on.
function monCode(text, title) {
  return h("span", { class: "mon-code", hidden: true, title: title || null }, text);
}

// The AVA and version a turn was answered by: "orders · v2.1", or the Navigator.
function monTurnWho(t, legacy) {
  if (t.navigator === true) return "Navigator";
  const said = [t.ava, typeof t.version === "string" && t.version ? "v" + t.version : null].filter(Boolean).join(" · ");
  return said || (legacy ? "" : "an AVA not in the project");
}

function monCallOpen(c, m, live) {
  const kept = Array.isArray(c.timeline);
  const steps = monList(c.timeline);
  const legacy = c.botResult == null && steps.length > 0 && steps.every((t) => t.guardrails == null && t.result == null && t.end == null);
  const box = h("div", { class: "mon-co" }, monCallTop(c, kept && !legacy), monCallNotes(c, m, legacy),
    kept ? monTimeline(c, steps, m, legacy) : h("p", { class: "mon-qnote" }, "The turns of this call were not kept. Its transcript is in Genesys Cloud."),
    monCallFoot(c, m, live));
  const codes = box.querySelector(".mon-tl-codes");
  if (codes && !box.querySelector(".mon-code")) codes.remove();
  return box;
}

// The call's head: how it ended and what that means, then when it started, how long it ran,
// the AVA and version that answered and the source, each said once.
function monCallTop(c, coded) {
  const e = monEndWords(c);
  const result = typeof c.botResult === "string" && c.botResult ? c.botResult : null;
  const versions = Array.isArray(c.versions) ? c.versions.filter((x) => typeof x === "string" && x) : [];
  const fact = (k, v) => (v ? h("div", null, h("dt", null, k), h("dd", null, v)) : null);
  return h("div", { class: "mon-co-top" },
    h("p", { class: "mon-co-end" }, monEndMark(c, result ? "Genesys Cloud's bot result: " + result : null),
      result ? monCode(result, "Genesys Cloud's bot result") : coded ? monCode("bot result not recorded") : null),
    h("p", { class: "mon-co-why" }, e.why),
    h("dl", { class: "mon-co-facts" },
      fact("Started", h("span", { class: "num" }, monWhenSec(c.at))),
      fact("Length", monNum(c.durationMs) ? h("span", { class: "num" }, monLength(c.durationMs)) : null),
      fact("AVA", c.ava || versions.length ? [typeof c.ava === "string" ? c.ava : "", versions.map((v) => h("span", { class: "mon-ver" }, "v" + v))] : null),
      fact("Source", monSourceWords(c.source))));
}

// What a reader needs to know about this call's numbers, as quiet notes.
function monCallNotes(c, m, legacy) {
  const w = m.window && typeof m.window === "object" && typeof m.window.judged === "string" ? m.window.judged : "";
  const n = monNum(c.unknownCodes) && c.unknownCodes > 0 ? c.unknownCodes : 0;
  const note = (t) => h("p", { class: "mon-qnote" }, t);
  return [
    c.judged === false ? note("Not counted in the readings above" + (w ? ": they cover " + w : "") + ".") : null,
    c.partial === true ? note("Read in part: the first turns of this call were over before it was read, so the timeline starts after the call did.") : null,
    n ? note("Genesys Cloud sent " + monPlural(n, "code") + " for this call that this page does not recognise yet. "
      + (n === 1 ? "It is" : "They are") + " treated as not recorded.") : null,
    legacy ? note("This call was kept before the page recorded Genesys Cloud's detail for each turn. Each turn's time is shown; what happened on it, the tools' types, guardrails and where the session ended were not recorded.") : null];
}

// One row a turn, in order, then the call's end. Each turn's time is a bar on the call's one
// scale (at least the tool limit, so a slow turn stands out), a caller turn's limit marked on
// it. The AVA and version are in the call's head; a row names them only where they change.
function monTimeline(c, steps, m, legacy) {
  if (!steps.length) return h("p", { class: "mon-qnote" }, "No turn was kept for this call.");
  const r = m.readings && m.readings.response && typeof m.readings.response === "object" ? m.readings.response : {};
  const limits = { plain: monNum(r.targetMs) ? r.targetMs : 3000, tool: monNum(r.toolTargetMs) ? r.toolTargetMs : 6000 };
  const scale = Math.max(limits.tool, ...steps.map((t) => (monNum(t.ms) ? t.ms : 0)));
  const whos = steps.map((t) => monTurnWho(t, legacy));
  const versions = Array.isArray(c.versions) ? c.versions.filter((x) => typeof x === "string" && x) : [];
  const head = [c.ava, versions.length === 1 ? "v" + versions[0] : null].filter(Boolean).join(" · ");
  const named = new Set(whos).size > 1 || (whos[0] !== "" && whos[0] !== head);
  const rows = [];
  steps.forEach((t, i) => {
    if (named && whos[i] && (i === 0 || whos[i] !== whos[i - 1])) {
      rows.push(h("li", { class: "mon-tl-switch" }, h("span", { class: "mon-tl-at" }), h("span", null, "Answering from here: ", h("span", { class: "strong" }, whos[i]))));
    }
    rows.push(monTurn(t, scale, limits, legacy));
  });
  return h("div", { class: "mon-tl-box" },
    h("div", { class: "mon-tl-head" }, h("p", { class: "mon-co-cap" }, "Turn by turn"), monTimelineKey(scale, limits), monCodesSwitch()),
    h("ol", { class: "mon-tl" }, rows, monCallEnd(c)));
}

// The compact key: what a bar is and what the mark on it is.
function monTimelineKey(scale, limits) {
  return h("p", { class: "mon-tl-key" },
    h("span", null, h("span", { class: "mon-tl-kbar", "aria-hidden": "true" }), "Time of each turn, 0 to " + monDur(scale)),
    h("span", null, h("span", { class: "mon-tl-klim", "aria-hidden": "true" }), "Limit: " + monDur(limits.plain) + ", or " + monDur(limits.tool) + " with a tool"));
}

// The call's one switch for Genesys Cloud's codes: off, the page says each thing in words; on,
// each code shows beside its words.
function monCodesSwitch() {
  const b = h("button", { type: "button", class: "mon-tl-codes no-print", "aria-pressed": "false" }, "Show Genesys Cloud codes");
  b.addEventListener("click", () => {
    const on = b.getAttribute("aria-pressed") !== "true";
    const box = b.closest(".mon-co");
    b.setAttribute("aria-pressed", String(on));
    box.classList.toggle("mon-co-coded", on);
    box.querySelectorAll(".mon-code").forEach((x) => { x.hidden = !on; });
  });
  return b;
}

function monTurn(t, scale, limits, legacy) {
  const ms = monNum(t.ms) ? t.ms : null;
  const tools = monList(t.tools);
  const limit = tools.length ? limits.tool : limits.plain;
  const pct = (v) => Math.min(100, v / scale * 100) + "%";
  const greeting = t.n === 0 && t.caller !== true && !(typeof t.result === "string" && t.result);
  return h("li", { class: "mon-tl-turn" + (t.caller === true ? " mon-tl-caller" : "") + (greeting ? " mon-tl-greet" : "") + (t.slow === true ? " mon-tl-slow" : "") },
    h("span", { class: "num mon-tl-at" }, monClock(t.offsetMs)),
    h("span", { class: "mon-tl-what" }, monTurnWords(t, legacy, greeting), monTurnMore(t, tools, limit)),
    h("span", { class: "mon-tl-bar", "aria-hidden": "true" }, ms != null ? h("span", { class: "mon-tl-fill", style: { width: pct(ms) } }) : null,
      t.caller === true ? h("span", { class: "mon-tl-lim", style: { left: pct(limit) } }) : null),
    h("span", { class: "num mon-tl-ms" }, ms != null ? monDur(ms) : "not timed"));
}

// What happened on a turn, in plain words: its ask-action result, the code as the words' title.
function monTurnWords(t, legacy, greeting) {
  const code = typeof t.result === "string" && t.result ? t.result : null;
  if (!code) return h("span", { class: "mon-tl-said" }, legacy ? "Result not recorded" : greeting ? "Greeting" : "No result recorded");
  const said = Object.prototype.hasOwnProperty.call(MON_TURN_WORDS, code) ? MON_TURN_WORDS[code] : monPlainCode(code);
  return h("span", { class: "mon-tl-pair" }, h("span", { class: "mon-tl-said", title: "Genesys Cloud's result: " + code }, said), monCode(code, "Genesys Cloud's result for the turn"));
}

// Each tool the turn called, then a slow turn, guardrails and the session's end on it, in words.
function monTurnMore(t, tools, limit) {
  const g = monNum(t.guardrails) && t.guardrails > 0 ? t.guardrails : 0;
  return [tools.map(monToolChip),
    t.slow === true ? h("span", { class: "mon-tl-flag" }, "Slow: over " + monDur(limit)) : null,
    g ? h("span", { class: "mon-tl-flag" }, g === 1 ? "A guardrail fired" : g + " guardrails fired") : null,
    monTurnEnd(t.end)];
}

// The AVA's session ending on a turn, in words: who or what ended it, where Genesys Cloud said.
function monTurnEnd(end) {
  const codes = end && typeof end === "object" ? [end.type, end.reason].filter((x) => typeof x === "string" && x) : [];
  if (!codes.length) return null;
  const did = end.type === "Disconnect" ? "disconnected" : "ended";
  const by = { TriggeredByFlow: "The flow " + did + " the session here", TriggeredByUser: "The caller " + did + " the session here",
    Guardrails: "A guardrail " + did + " the session here", AgentRequestedByUser: "Session " + did + " here: the caller asked for a person",
    Escalation: "Session " + did + " here for a transfer", Error: "Session " + did + " here on an error" };
  const said = Object.prototype.hasOwnProperty.call(by, end.reason) ? by[end.reason] : "Session " + did + " here";
  return h("span", { class: "mon-tl-pair" }, h("span", { class: "mon-tl-ended", title: "Genesys Cloud: " + codes.join(" · ") }, said), monCode(codes.join(" · "), "Genesys Cloud's session end: its type and reason"));
}

// "Look up delivery · 52 ms · ok": a fault in the one rule's words (failed, timed out), marked.
function monToolChip(x) {
  const fault = typeof x.fault === "string" && x.fault ? x.fault : null;
  const status = typeof x.status === "string" && x.status ? x.status : null;
  const said = fault || (status ? MON_TOOL_WORDS[status] || monPlainCode(status) : "result not recorded");
  const codes = [typeof x.type === "string" && x.type ? x.type : null, status].filter(Boolean);
  const sep = () => h("span", { class: "mon-tl-sep", "aria-hidden": "true" }, " · ");
  const parts = [h("span", { class: "mon-tl-tn" }, String(x.name || "a tool")), monNum(x.latencyMs) ? h("span", { class: "num" }, monDur(x.latencyMs)) : null,
    h("span", { class: "mon-tl-ts" }, said)].filter(Boolean);
  return h("span", { class: "mon-tl-pair" }, h("span", { class: "mon-tl-tool" + (fault ? " mon-tl-bad" : ""), title: codes.length ? "Genesys Cloud: " + codes.join(" · ") : null },
    h("span", { class: "mon-tl-tk" }, "Tool "), parts.map((p, i) => (i ? [sep(), p] : p))),
  codes.length ? monCode(codes.join(" · "), "Genesys Cloud's tool type and status") : null);
}

// The call's last row, set apart: when it ended and how, in the same words as its head.
function monCallEnd(c) {
  const result = typeof c.botResult === "string" && c.botResult ? c.botResult : null;
  return h("li", { class: "mon-tl-turn mon-tl-done" },
    h("span", { class: "num mon-tl-at" }, monClock(c.durationMs)),
    h("span", { class: "mon-tl-what" }, monEndMark(c, result ? "Genesys Cloud's bot result: " + result : null),
      result ? monCode(result, "Genesys Cloud's bot result") : null));
}

// Where to see more, then the ids, the quietest thing in the call: Open in Genesys Cloud (only
// an https://apps. link, in a new tab) and Copy id. A simulated call was never Genesys Cloud's:
// it says so, with no link.
function monCallFoot(c, m, live) {
  const simulated = c.source === "simulated";
  const link = !simulated && typeof c.link === "string" && c.link.startsWith("https://apps.") ? c.link : null;
  const conv = typeof c.conversationId === "string" && c.conversationId ? c.conversationId : null;
  const id = conv || (typeof c.sessionId === "string" ? c.sessionId : "");
  const region = typeof m.region === "string" && m.region ? m.region : "";
  const noLink = simulated ? "Simulated: Genesys Cloud never had this call."
    : region ? "No link into Genesys Cloud for this call (region " + region + ")." : "No link into Genesys Cloud: the org's region is not known.";
  const one = (label, v) => (typeof v === "string" && v ? h("span", null, label + " ", h("span", { class: "mono" }, v)) : null);
  return h("div", { class: "mon-co-foot" },
    h("div", { class: "mon-tl-acts" },
      link ? h("a", { class: "mon-copy mon-tl-open", href: link, target: "_blank", rel: "noopener noreferrer" }, "Open in Genesys Cloud",
        h("span", { class: "mon-vh" }, " (opens in a new tab)")) : h("span", { class: "mon-qnote" }, noLink),
      id ? monCopy("Copy id", id, conv ? "Copied the conversation id." : "Copied the session id.", live,
        "Copy the " + (conv ? "conversation" : "session") + " id of the call at " + clockOf(c.at), id) : null),
    h("p", { class: "mon-co-ids" }, one("Conversation", c.conversationId), one("Session", c.sessionId)),
    h("p", { class: "mon-qnote mon-tl-words" }, simulated ? "No words are kept: a simulator answered this call." : "No words are kept: the transcript is in Genesys Cloud."));
}
