// The page itself: what page.py put into it, the header, the Monitor, the voice tests' files,
// the footer, and the reload when a newer page was written.

const SCROLL_KEY = "ava-monitor-scroll";
const STAMP_KEY = "ava-monitor-stamp";
const RELOAD_EVERY_MS = 5000;
// A voice test's report, by its path from the project folder: the only thing ever set as a link
// to a file; anything else is shown as text.
const REPORT_PATH = /^voice\/reports\/[A-Za-z0-9._%-]+\.html$/;
const PAGE = readPage();

// What page.py inlined: the project (id, brand, orgs, AVAs), the snapshot or why there is none,
// a running watch's heartbeat, why the snapshot is behind, the voice tests' report files.
function readPage() {
  let held = null;
  try { held = JSON.parse(document.getElementById("monitor-data").textContent); } catch (e) { held = null; }
  const data = held && typeof held === "object" && !Array.isArray(held) ? held : {};
  const project = data.project && typeof data.project === "object" ? data.project : {};
  return {
    made: held !== null && typeof data.project === "object" && data.project !== null,
    project: { id: typeof project.id === "string" ? project.id : "", brand: typeof project.brand === "string" ? project.brand : "",
      orgs: project.orgs && typeof project.orgs === "object" ? project.orgs : {} },
    monitor: snapshotOf(data.monitor),
    unreadable: data.monitorUnreadable === true,
    watch: data.watch,
    behind: (Array.isArray(data.behind) ? data.behind : []).filter((x) => typeof x === "string" && x),
    reports: monList(data.voiceReports),
    generatedAt: typeof data.generatedAt === "string" ? data.generatedAt : "",
  };
}

// A snapshot this page can draw: its status and readings are there. Anything else is none.
function snapshotOf(m) {
  const ok = m && typeof m === "object" && !Array.isArray(m) && m.version === 1
    && m.status && typeof m.status === "object" && m.readings && typeof m.readings === "object";
  return ok ? m : null;
}

// The org the snapshot read, by the name the project gives it; before any snapshot, the
// project's orgs.
function orgWords() {
  const orgs = PAGE.project.orgs;
  const named = (key) => {
    const o = orgs[key] && typeof orgs[key] === "object" ? orgs[key] : {};
    return typeof o.name === "string" && o.name ? o.name : key;
  };
  const m = PAGE.monitor;
  if (m && typeof m.org === "string" && m.org) return named(m.org);
  return Object.keys(orgs).map(named).join(", ");
}

function appBar() {
  const ico = h("span", { class: "ico", "aria-hidden": "true" });
  ico.insertAdjacentHTML("afterbegin", ICON.monitor);
  return h("header", { class: "appbar" }, h("div", { class: "wrap" },
    h("div", { class: "mark" }, ico, h("span", null, "AVA Monitor")),
    h("div", { class: "right" }, themeButton(), button("Print", "btn no-print", printPage, ICON.print))));
}

function headerEl() {
  const m = PAGE.monitor;
  const items = [["Project", PAGE.project.id], ["Org", orgWords()], ["Lane", m ? monLaneWords(m) : ""],
    ["Snapshot", m ? fmtWhen(m.takenAt) : "none yet"]].filter(([, v]) => v);
  return h("section", { class: "head", "aria-label": "The project" }, h("div", { class: "wrap" },
    h("div", { class: "docline" }, items.map(([k, v]) => h("span", null, h("span", { class: "muted" }, k + " "), h("strong", null, v)))),
    h("div", { class: "doctitle" }, h("h1", null, PAGE.project.brand || PAGE.project.id || "AVA Monitor"), h("p", null, "AVA Monitor"))));
}

// Before any snapshot: how to take the first one. A monitor.json that is there but is not a
// snapshot says so, never "none yet".
function firstSnapshot() {
  const how = [h("code", null, monCommand("monitor")), " reads your org's calls and writes this page again. ",
    h("code", null, monCommand("view")), " opens it with a Refresh button."];
  if (PAGE.unreadable) {
    return h("div", { class: "mon-first", role: "status" }, h("h2", null, "The snapshot could not be read"),
      h("p", null, "The project's monitor.json is not a snapshot this page can draw. Take a new one: ", how));
  }
  return h("div", { class: "mon-first", role: "status" }, h("h2", null, "No snapshot yet"),
    h("p", null, "Take the first one: ", how),
    h("p", { class: "muted small" }, "A snapshot shows how the AVA handles its calls: how many it contained, how long callers waited for an answer, and what failed."));
}

function monitorPanel() {
  const m = PAGE.monitor;
  if (!m) return [firstSnapshot()];
  // one live region for the page: the copy buttons say there what they did
  const live = h("p", { class: "mon-vh", role: "status" });
  const zone = zoneName();
  return [h("p", { class: "muted small mon-zone" }, "Times in your time zone" + (zone ? " (" + zone + ")" : "") + "; days are in UTC."),
    PAGE.behind.length ? h("div", { class: "mon-behind", role: "status" }, PAGE.behind.join(" ")) : null,
    monRecountBanner(m),
    monHud(m),
    h("p", { class: "mon-advisory muted small" }, "Targets are advisory: they are this tool's defaults, not commitments."),
    monRecountLine(m), monKpis(m), monDetails(m, live),
    h("p", { class: "mon-foot" }, "This page shows numbers, ids and Genesys Cloud's codes, never what a caller or the AVA said: a call's transcript is in Genesys Cloud."),
    live];
}

// The voice tests' report files, when the project has any: each a file of its own, opened in a
// new tab.
function voiceSection() {
  const rows = PAGE.reports.filter((r) => typeof r.href === "string" && REPORT_PATH.test(r.href) && typeof r.name === "string");
  if (!rows.length) return null;
  return h("section", { class: "vr", "aria-labelledby": "vr-h" }, h("h2", { id: "vr-h" }, "Voice tests"),
    h("ul", { class: "vr-list" }, rows.map((r) => h("li", null,
      h("a", { href: r.href, target: "_blank", rel: "noopener" }, r.name, h("span", { class: "mon-vh" }, " (opens in a new tab)")),
      h("span", { class: "muted small num" }, [typeof r.modifiedAt === "string" ? "written " + monWhen(r.modifiedAt) : "", sizeWords(r.bytes)].filter(Boolean).join(" · "))))),
    h("p", { class: "muted small" }, "Each report is one file with the test's result and its recordings inside."));
}

function sizeWords(bytes) {
  if (!monNum(bytes)) return "";
  return bytes < 1024 * 1024 ? Math.max(1, Math.round(bytes / 1024)) + " KB" : (bytes / (1024 * 1024)).toFixed(1) + " MB";
}

function footerEl() {
  return h("footer", null, h("div", { class: "wrap" },
    h("span", null, h("strong", null, PAGE.project.id || "AVA Monitor"), PAGE.project.id ? " · AVA Monitor" : ""),
    h("span", null, "Not an official Genesys product. Numbers are read from your org's own Genesys Cloud APIs and are advisory."),
    PAGE.generatedAt ? h("span", { class: "num" }, "Page made " + fmtWhen(PAGE.generatedAt)) : h("span", null)));
}

// Every folded row prints open, each chart drawn first (a chart draws when its row opens). The
// calls in the list are left as they are, so a call's timeline prints only when you opened that
// call: the toggle sent here would otherwise open and fill every call in the list.
function printPage() {
  const shut = [...document.querySelectorAll("details:not([open]):not(.mon-call)")];
  shut.forEach((d) => { d.open = true; d.dispatchEvent(new Event("toggle")); });
  window.addEventListener("afterprint", () => shut.forEach((d) => { d.open = false; }), { once: true });
  window.print();
}

// Every snapshot writes the page again, and a stamp beside it. The open page loads the stamp
// every few seconds and reloads itself when the stamp is newer, keeping its scroll. A script
// element works from a file, where fetch does not, and from the project's local server.
function watchStamp() {
  try {
    const kept = sessionStorage.getItem(SCROLL_KEY);
    if (kept) { sessionStorage.removeItem(SCROLL_KEY); window.scrollTo(0, Number(kept) || 0); }
  } catch (e) { /* storage blocked: the page still works */ }
  if (!PAGE.generatedAt || (location.protocol !== "file:" && location.protocol !== "http:")) return;
  setInterval(() => {
    if (document.visibilityState !== "visible") return;
    const probe = document.createElement("script");
    probe.src = "monitor-stamp.js?t=" + Date.now();
    probe.onload = () => {
      probe.remove();
      const stamp = window.__monitorStamp;
      if (typeof stamp !== "string" || stamp <= PAGE.generatedAt) return;
      // once for each stamp: a copy of the page kept beside a newer one never reloads in a loop
      try {
        if (sessionStorage.getItem(STAMP_KEY) === stamp) return;
        sessionStorage.setItem(STAMP_KEY, stamp);
        sessionStorage.setItem(SCROLL_KEY, String(window.scrollY));
      } catch (e) { return; }
      location.reload();
    };
    probe.onerror = () => probe.remove();
    document.head.append(probe);
  }, RELOAD_EVERY_MS);
}

function boot() {
  const app = document.getElementById("app");
  if (!PAGE.made) {
    app.append(h("div", { class: "empty" }, h("h1", null, "No page data"),
      h("p", { class: "muted" }, "This file is the page's template. Make the page with uv run th <ID> view.")));
    document.body.dataset.rendered = "empty";
    return;
  }
  document.title = (PAGE.project.brand || PAGE.project.id || "Project") + " | AVA Monitor";
  let panel;
  try {
    panel = monitorPanel();
  } catch (err) {
    console.error("the Monitor could not be drawn", err);
    panel = [h("div", { class: "mon-first", role: "alert" }, h("h2", null, "The snapshot could not be drawn"),
      h("p", null, "Take a new one: ", h("code", null, monCommand("monitor")), "."))];
    document.body.dataset.failed = "true";
  }
  add(app, [appBar(), headerEl(),
    h("div", { class: "wrap layout" }, h("main", { id: "main" },
      h("section", { class: "panel", id: "panel-monitor", "aria-label": "Monitor" }, panel), voiceSection())),
    footerEl()]);
  liquidLens();
  watchStamp();
  document.body.dataset.rendered = "ok";
}

boot();
