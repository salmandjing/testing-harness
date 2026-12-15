// The customer report (customer_page.py inlines this inside one closure): it reads the payload
// customer_copy built by its allow list and draws it as text, never as markup. A summary first,
// then each AVA's voice calls (and its text messages when the report has them); conclusions stay
// open, the evidence (what was said) is a fold that opens when a reader jumps to it, and every
// fold opens for a print and for the PDF (#print).

const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const THEME_KEY = "th-customer-theme";
const ICON = {
  sun: '<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="3" fill="none" stroke="currentColor" stroke-width="1.3"/><path d="M8 1.5v1.5M8 13v1.5M1.5 8H3M13 8h1.5M3.4 3.4l1.1 1.1M11.5 11.5l1.1 1.1M3.4 12.6l1.1-1.1M11.5 4.5l1.1-1.1" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/></svg>',
  moon: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M13.5 9.8A5.8 5.8 0 0 1 6.2 2.5a5.8 5.8 0 1 0 7.3 7.3z" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/></svg>',
  print: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4.5 6V2.5h7V6M4.5 11.5H3A1.5 1.5 0 0 1 1.5 10V7.5A1.5 1.5 0 0 1 3 6h10a1.5 1.5 0 0 1 1.5 1.5V10a1.5 1.5 0 0 1-1.5 1.5h-1.5M4.5 9.5h7v4h-7z" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/></svg>',
};
const WORDS = { pass: "Pass", fail: "Fail", incomplete: "Incomplete", "not run": "Not run", "not judged": "Not judged", none: "Not run", watch: "To watch" };

const app = document.getElementById("app");
let data = null;
try {
  data = JSON.parse(document.getElementById("customer-data").textContent);
} catch (err) {
  data = null;
}
if (data && data.report && typeof data.report === "object") draw(data.report);
else document.body.dataset.rendered = "empty";

function h(tag, props, ...kids) {
  const node = document.createElement(tag);
  Object.keys(props || {}).forEach((k) => {
    const v = props[k];
    if (v == null || v === false) return;
    if (k === "class") node.className = v;
    else if (k === "on") Object.keys(v).forEach((ev) => node.addEventListener(ev, v[ev]));
    else node.setAttribute(k, v === true ? "" : String(v));
  });
  kids.forEach((kid) => add(node, kid));
  return node;
}

function add(node, kid) {
  if (kid == null || kid === false || kid === "") return;
  if (Array.isArray(kid)) { kid.forEach((k) => add(node, k)); return; }
  node.appendChild(kid instanceof Node ? kid : document.createTextNode(String(kid)));
}

function list(v) { return Array.isArray(v) ? v : []; }
function obj(v) { return v && typeof v === "object" && !Array.isArray(v) ? v : null; }

function fullDate(day) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(day || ""));
  return m ? Number(m[3]) + " " + MON[Number(m[2]) - 1] + " " + m[1] : String(day || "");
}

function stored(key) { try { return localStorage.getItem(key); } catch (err) { return null; } }
function store(key, value) { try { localStorage.setItem(key, value); } catch (err) { /* private window */ } }

function button(label, cls, onClick, icon) {
  const b = h("button", { class: cls, type: "button", on: { click: onClick } });
  if (icon) b.insertAdjacentHTML("afterbegin", icon);
  b.append(label);
  return b;
}

function themeButton() {
  const sys = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  let theme = stored(THEME_KEY) === "dark" || stored(THEME_KEY) === "light" ? stored(THEME_KEY) : sys;
  const btn = h("button", { class: "btn icon no-print", type: "button" });
  const paint = () => {
    const label = theme === "dark" ? "Switch to light mode" : "Switch to dark mode";
    btn.setAttribute("aria-label", label);
    btn.title = label;
    btn.replaceChildren();
    btn.insertAdjacentHTML("afterbegin", ICON[theme === "dark" ? "sun" : "moon"]);
  };
  btn.addEventListener("click", () => {
    theme = theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = theme;
    store(THEME_KEY, theme);
    paint();
  });
  paint();
  return btn;
}

// A result in a word, with its colour's dot.
function result(status) {
  const word = String(status || "not run").replace(/_/g, " ");
  return h("span", { class: "cr-st " + word.replace(/ /g, "-") }, WORDS[word] || word[0].toUpperCase() + word.slice(1));
}

function when(x) {
  return [x.on ? fullDate(x.on) : "", x.version ? (x.on ? ", " : "") + "version " + x.version : ""].join("");
}

function draw(R) {
  const avas = list(R.avas).map((a, i) => ({ ...a, anchor: "ava-" + (i + 1) }));
  document.title = (R.customer ? R.customer + ": " : "") + "test results";
  add(app, [
    h("header", { class: "appbar" }, h("div", { class: "wrap" }, h("div", { class: "mark" }, h("span", null, "AVA Testing Harness")),
      h("div", { class: "right" }, themeButton(), button("Save as PDF", "btn no-print", () => window.print(), ICON.print)))),
    h("div", { class: "cr-head" }, h("div", { class: "wrap" },
      h("p", { class: "cr-kicker" }, "Test results"),
      h("h1", null, R.customer || "Test results"),
      h("p", { class: "cr-lede" }, "How each AVA was tested against the test scenarios agreed for it: a summary first, " +
        "then each voice call" + (avas.some((a) => obj(a.sms)) ? " and text conversation" : "") +
        ", with why each result was given. Made " + fullDate(data.madeOn) + "."))),
    h("div", { class: "wrap" }, h("main", { id: "main" }, h("div", { class: "cr-grid" }, contents(avas),
      h("article", null, glance(avas), avas.map(avaPart))))),
    h("footer", { class: "cr-foot" }, h("div", { class: "wrap" },
      h("span", null, "Not an official Genesys product. Made with the AVA Testing Harness from the tests' own records."))),
  ]);
  window.addEventListener("beforeprint", openEvidence);
  if (location.hash === "#print") openEvidence();
  else reveal(location.hash);
  window.addEventListener("hashchange", () => reveal(location.hash));
  foldContents();
  followContents();
  document.body.dataset.rendered = "ok";
}

// The contents, beside the report on a wide screen and folded above it on a narrow one.
function contents(avas) {
  const link = (id, said, kids) => h("li", null, h("a", { href: "#" + id, "data-to": id }, said), kids && kids.length ? h("ol", null, kids) : null);
  const parts = (a) => [["voice", "Voice calls", a.voice], ["sms", "Text messages", a.sms]]
    .filter(([, , shown]) => obj(shown)).map(([key, said]) => link(a.anchor + "-" + key, said));
  return h("nav", { class: "cr-nav", "aria-label": "On this page" }, h("details", { class: "cr-nav-fold" },
    h("summary", { class: "cr-nav-head" }, "On this page"),
    h("ol", null, link("glance", "At a glance"), avas.map((a) => link(a.anchor, a.name || "AVA", parts(a))))));
}

function foldContents() {
  const fold = document.querySelector(".cr-nav-fold");
  if (!fold) return;
  const wide = window.matchMedia("(min-width:1100px)");
  const sync = () => { fold.open = wide.matches || location.hash === "#print"; };
  sync();
  if (wide.addEventListener) wide.addEventListener("change", sync);
}

function followContents() {
  if (!("IntersectionObserver" in window)) return;
  const links = [...document.querySelectorAll(".cr-nav a[data-to]")];
  const watch = new IntersectionObserver((seen) => {
    seen.filter((e) => e.isIntersecting).forEach((e) => {
      links.forEach((l) => l.setAttribute("aria-current", l.dataset.to === e.target.id ? "true" : "false"));
    });
  }, { rootMargin: "-10px 0px -70% 0px" });
  links.forEach((l) => { const el = document.getElementById(l.dataset.to); if (el) watch.observe(el); });
}

function evidence(said, body) {
  return h("details", { class: "cr-ev" }, h("summary", null, said), body);
}

function openEvidence() {
  document.querySelectorAll("details.cr-ev, details.cr-nav-fold").forEach((d) => { d.open = true; });
}

// Jumped to one scenario: its evidence opens.
function reveal(hash) {
  const el = hash && hash.length > 1 ? document.getElementById(decodeURIComponent(hash.slice(1))) : null;
  if (el && el.dataset.item === "true") el.querySelectorAll("details.cr-ev").forEach((d) => { d.open = true; });
}

function upHead(said) {
  return h("div", { class: "cr-sub" }, h("h3", null, said), h("a", { class: "cr-up no-print", href: "#glance" }, "Back to the summary"));
}

// The summary: for each AVA, one row per kind of test, then what to look at first.
function glance(avas) {
  const to = (a, x) => "#" + a.anchor + "-" + (x.part || "voice") + (x.index ? "-" + x.index : "");
  return h("section", { class: "cr-section", id: "glance", "aria-labelledby": "glance-h" }, h("h2", { id: "glance-h" }, "At a glance"),
    avas.map((a) => {
      const g = obj(a.glance) || {};
      const look = list(g.lookFirst);
      return [avas.length > 1 ? h("p", { class: "cr-ava-name" }, a.name || "AVA") : null,
        h("div", { class: "tablewrap" }, h("table", { class: "cr-t" },
          h("thead", null, h("tr", null, ["Test", "Result", "What it showed", "When"].map((t) => h("th", { scope: "col" }, t)))),
          h("tbody", null, list(g.rows).map((r) => h("tr", null,
            h("td", { class: "nw" }, h("a", { class: "cr-go", href: to(a, r) }, r.test || "")),
            h("td", { class: "nw" }, result(r.status)),
            h("td", { class: "cr-said" }, r.said || ""),
            h("td", { class: "nw cr-when" }, when(r))))))),
        look.length ? [h("div", { class: "cr-sub" }, h("h3", null, "To look at first")),
          h("ul", { class: "cr-look" }, look.map((x) => h("li", { class: x.status === "fail" || !x.status ? "fail" : "other" },
            result(x.status || "fail"),
            h("span", null, h("a", { class: "cr-go", href: to(a, x) }, x.test + ", " + (x.title || "")), ": ", x.why || "",
              x.opening ? h("span", { class: "cr-quote" }, "The scenario opens: “" + x.opening + "”") : null)))),
          g.more ? h("p", { class: "cr-note" }, g.more + " more below.") : null]
          : h("p", { class: "cr-note" }, "Nothing failed in the latest tests.")];
    }));
}

function avaPart(a) {
  const part = (key, body) => (body ? h("div", { id: a.anchor + "-" + key }, body) : null);
  return h("section", { class: "cr-section", id: a.anchor }, h("h2", null, a.name || "AVA"),
    part("voice", voicePart(a.voice, a.anchor)),
    part("sms", smsPart(a.sms, a.anchor)));
}

// How fast the AVA answered, from the recordings: the median answer, 9 in 10 of every answer in
// the round pooled, the median first words.
function fastWords(t) {
  if (!obj(t) || t.gap == null) return null;
  return "The AVA answered a median of " + t.gap + "\u00a0s after the caller stopped speaking" +
    (t.gap90 != null ? ", and 9 in 10 of its answers within " + t.gap90 + "\u00a0s" : "") +
    (t.firstWords != null ? ". Its first words came a median of " + t.firstWords + "\u00a0s after the call connected." : ".");
}

function firstReplyNote(f, noun, heard) {
  if (!obj(f) || typeof f.of !== "number") return null;
  const acted = f.acted || 0;
  if (acted >= f.of) return h("p", { class: "cr-note" }, "The AVA's first reply acted on the customer's " + heard + " in all " + f.of + " " + noun + ".");
  return h("p", { class: "cr-note" }, "The AVA's first reply acted on the customer's " + heard + " in " + acted + " of " + f.of + " " + noun +
    "; in the others it only greeted" + (f.askedAgain ? ", and the customer had to ask again" : "") + ".");
}

function voicePart(v, anchor) {
  if (!obj(v)) return null;
  return [upHead("Voice calls" + (v.on || v.version ? ", " + when(v) : "")),
    h("p", { class: "cr-note" }, "Real phone calls to the AVA: an AI caller plays each scenario in its own words. What the AVA " +
      "said, the tools it used and whether it transferred are checked against Genesys's record of the call; an AI judge listens " +
      "for the rest. " + (v.passed || 0) + " of " + (v.of || 0) + " scenarios passed" +
      (v.notRun ? ", " + v.notRun + " not run" : "") + "."),
    v.spanNote ? h("p", { class: "cr-note" }, v.spanNote) : null,
    fastWords(v.timing) ? h("p", { class: "cr-note" }, fastWords(v.timing)) : null,
    firstReplyNote(v.firstReply, "calls", "first words"),
    list(v.scenarios).map((s, i) => scenarioCard(s, anchor + "-voice-" + (i + 1)))];
}

function cardClass(status) {
  return "cr-card " + (status === "fail" ? "fail" : status === "pass" || status === "not run" ? "" : "other");
}

function scenarioCard(s, id) {
  const found = list(s.found);
  const calls = list(s.calls);
  return h("div", { class: cardClass(s.status), id, "data-item": "true" },
    h("div", { class: "cr-card-head" }, h("h4", null, s.title || "A test scenario"), result(s.status)),
    s.opening ? h("span", { class: "cr-quote" }, "“" + s.opening + "”") : null,
    found.length > 1 ? h("ul", { class: "cr-found" }, found.map((f) => h("li", null, f)))
      : s.why ? h("p", { class: "cr-why" }, s.why) : null,
    calls.length ? evidence(calls.length > 1 ? "Show what was said on its " + calls.length + " calls" : "Show what was said on the call",
      calls.map((c) => h("div", { class: "cr-call" }, calls.length > 1 ? h("p", { class: "cr-call-name" }, "Call " + c.attempt) : null,
        turns(c.turns, "Caller")))) : null);
}

function turns(held, caller) {
  return h("ul", { class: "cr-turns" }, list(held).map((t) => h("li", { class: "cr-turn " + (t.who === "ava" ? "ava" : "caller") },
    h("span", { class: "who" }, t.who === "ava" ? "AVA" : t.who === "tool" ? "Test tool (its opener)" : caller), h("span", { class: "said" }, t.said || ""))));
}

// The latest SMS test, when the report has one (the AVA's `sms` slot): each conversation failures
// first, its three results with why, and the texts of one that did not pass. A conversation that
// was not judged says why above its results: no result says it.
function smsPart(s, anchor) {
  if (!obj(s)) return null;
  return [upHead("Text messages" + (s.on || s.version ? ", " + when(s) : "")),
    h("p", { class: "cr-note" }, "Text conversations with the AVA: " + textedBy(s.texted) + ", and an AI judge " +
      "reads each conversation. " + (s.passed || 0) + " of " + (s.of || 0) + " conversations passed."),
    s.versionNote ? h("p", { class: "cr-note" }, s.versionNote) : null,
    s.spanNote ? h("p", { class: "cr-note" }, s.spanNote) : null,
    firstReplyNote(s.firstReply, "conversations", "first text"),
    list(s.conversations).map((c, i) => h("div", { class: cardClass(c.status), id: anchor + "-sms-" + (i + 1), "data-item": "true" },
      h("div", { class: "cr-card-head" }, h("h4", null, c.title || "A test scenario"), result(c.status)),
      c.opening ? h("span", { class: "cr-quote" }, "“" + c.opening + "”") : null,
      c.why && (!list(c.results).length || (c.status !== "fail" && c.status !== "pass")) ? h("p", { class: "cr-why" }, c.why) : null,
      list(c.results).length ? h("ul", { class: "cr-results" }, list(c.results).map((r) => h("li", null,
        h("strong", null, r.name || ""), result(r.verdict), h("span", null, r.why || "")))) : null,
      list(c.turns).length ? evidence("Show the texts", turns(textTurns(c.turns), "Customer")) : null))];
}

// Who wrote the customer's texts: the test set's own lines sent word for word, an AI customer in
// its own words, or some of each (a record from before says neither: an AI customer).
function textedBy(t) {
  const scripted = obj(t) ? t.scripted || 0 : 0, played = obj(t) ? t.played || 0 : 0;
  if (scripted && !played) return "each scenario's texts are sent word for word as the test set writes them";
  if (scripted && played) return scripted + " were texted word for word as the test set writes them, " + played +
    " by an AI customer in its own words";
  return "an AI customer texts each scenario in its own words";
}

function textTurns(held) {
  const out = [];
  list(held).forEach((t) => {
    if (t.caller) out.push({ who: t.opener === true ? "tool" : "caller", said: t.caller });
    if (t.ava) out.push({ who: "ava", said: t.ava });
  });
  return out;
}
