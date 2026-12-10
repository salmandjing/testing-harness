// The page's small helpers: building elements, times, durations and what is kept in the browser.
// Every part of the script is a function declaration inside one closure (page.py joins the parts
// in name order), so a part may call a function a later part declares.

const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const THEME_KEY = "ava-monitor-theme";
const ICON = {
  sun: '<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="3" fill="none" stroke="currentColor" stroke-width="1.3"/><path d="M8 1.5v1.5M8 13v1.5M1.5 8H3M13 8h1.5M3.4 3.4l1.1 1.1M11.5 11.5l1.1 1.1M3.4 12.6l1.1-1.1M11.5 4.5l1.1-1.1" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/></svg>',
  moon: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M13.5 9.8A5.8 5.8 0 0 1 6.2 2.5a5.8 5.8 0 1 0 7.3 7.3z" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/></svg>',
  print: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4.5 6V2.5h7V6M4.5 11.5H3A1.5 1.5 0 0 1 1.5 10V7.5A1.5 1.5 0 0 1 3 6h10a1.5 1.5 0 0 1 1.5 1.5V10a1.5 1.5 0 0 1-1.5 1.5h-1.5M4.5 9.5h7v4h-7z" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/></svg>',
  download: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2v8m0 0L5 7m3 3l3-3M3 12.5h10" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  monitor: '<svg viewBox="0 0 16 16" aria-hidden="true"><polyline points="1,9 4,9 6,4 9,13 11,7 12.5,9 15,9" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>',
};

function h(tag, props, ...kids) {
  const node = document.createElement(tag);
  if (props) {
    Object.keys(props).forEach((k) => {
      const v = props[k];
      if (v == null || v === false) return;
      if (k === "class") node.className = v;
      else if (k === "style") Object.keys(v).forEach((s) => node.style.setProperty(s, v[s]));
      else if (k === "on") Object.keys(v).forEach((ev) => node.addEventListener(ev, v[ev]));
      else node.setAttribute(k, v === true ? "" : String(v));
    });
  }
  kids.forEach((kid) => add(node, kid));
  return node;
}

// add, not append: append writes a null as the text "null".
function add(node, kid) {
  if (kid == null || kid === false || kid === "") return;
  if (Array.isArray(kid)) { kid.forEach((k) => add(node, k)); return; }
  node.appendChild(kid instanceof Node ? kid : document.createTextNode(String(kid)));
}

// An SVG element (h() makes HTML ones); numbers are written to a tenth of a pixel.
function svgEl(tag, attrs, ...kids) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  Object.keys(attrs || {}).forEach((k) => {
    const v = attrs[k];
    if (v != null) node.setAttribute(k, typeof v === "number" ? String(Math.round(v * 10) / 10) : String(v));
  });
  kids.forEach((kid) => { if (kid != null && kid !== "") node.append(kid instanceof Node ? kid : document.createTextNode(String(kid))); });
  return node;
}

// The icons are this file's own constants, never data: the one place markup is set from a string.
function button(label, cls, onClick, icon) {
  const b = h("button", { class: cls, type: "button", on: { click: onClick } });
  if (icon) b.insertAdjacentHTML("afterbegin", icon);
  b.append(label);
  return b;
}

function saveFile(name, text, type) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = h("a", { href: url, download: name });
  document.body.append(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(url); a.remove(); }, 0);
}

function stored(key) {
  try { return localStorage.getItem(key); } catch (e) { return null; }
}

function store(key, value) {
  try { localStorage.setItem(key, value); } catch (e) { /* not kept: storage is off */ }
}

function cap(t) {
  const str = t == null ? "" : String(t);
  return str.charAt(0).toUpperCase() + str.slice(1);
}

function pad(n) { return String(n).padStart(2, "0"); }

// The viewer's time zone's short name at `d` ("EST"), or "" where the browser gives none.
function zoneName(d) {
  try {
    const part = new Intl.DateTimeFormat("en-US", { timeZoneName: "short" }).formatToParts(d || new Date())
      .find((x) => x.type === "timeZoneName");
    return part ? part.value : "";
  } catch (e) { return ""; }
}

// The day of a time in the viewer's time zone, "22 Nov"; text that is no time as it is.
function dayOf(v) {
  const d = new Date(String(v || ""));
  if (Number.isNaN(d.getTime())) return String(v || "");
  return d.getDate() + " " + MON[d.getMonth()];
}

// "19:54", a time's hour and minute in the viewer's time zone; text that is no time as it is.
function clockOf(v) {
  const d = new Date(String(v || ""));
  if (Number.isNaN(d.getTime())) return String(v || "");
  return pad(d.getHours()) + ":" + pad(d.getMinutes());
}

// A time standing alone, with its year and zone: "22 Nov 2026, 19:54 EST".
function fmtWhen(v) {
  if (!v) return "";
  const d = new Date(String(v));
  if (Number.isNaN(d.getTime())) return String(v);
  const zone = zoneName(d);
  return d.getDate() + " " + MON[d.getMonth()] + " " + d.getFullYear() + ", " + clockOf(v) + (zone ? " " + zone : "");
}

// The entries of a list that are objects; anything else is no list at all. The snapshot is a
// file a person may have edited, so every read on this page tolerates odd data.
function monList(v) {
  return Array.isArray(v) ? v.filter((x) => x && typeof x === "object") : [];
}

function monNum(v) { return typeof v === "number" && Number.isFinite(v); }
function monCount(v) { return monNum(v) ? String(v) : "?"; }
function monPlural(n, one, more) { return n + " " + (n === 1 ? one : (more || one + "s")); }

// A time with its day, in the viewer's zone: "19 Nov 23:20".
function monWhen(iso) {
  if (Number.isNaN(new Date(String(iso || "")).getTime())) return String(iso || "");
  return dayOf(iso) + " " + clockOf(iso);
}

// The page's one duration rule: under a second in ms ("28 ms"), under a minute seconds with one
// decimal ("1.4 s"), a minute or more minutes and whole seconds ("2 min 24 s"), an hour or more
// hours and whole minutes ("1 h 2 min"), each rounded half up on the decimal value (1,250 ms is
// "1.3 s"; toFixed would round the binary and read "1.2 s"). Every duration on the page goes
// through it, so one value reads the same everywhere.
function monDur(ms) {
  if (!monNum(ms)) return "?";
  const whole = Math.floor(ms + 0.5);
  if (whole < 1000) return whole + " ms";
  const tenths = Math.floor((ms + 50) / 100);
  if (tenths < 600) return (tenths / 10).toFixed(1) + " s";
  const s = Math.floor((ms + 500) / 1000);
  if (s < 3600) return Math.floor(s / 60) + " min " + (s % 60) + " s";
  const mins = Math.floor((ms + 30000) / 60000);
  return Math.floor(mins / 60) + " h " + (mins % 60) + " min";
}

// A duration as a number and its unit, for a tile's big figure: "2 min 24 s" stays whole.
function monDurParts(ms) {
  const said = monDur(ms);
  const unit = /^([0-9.]+) (m?s)$/.exec(said);
  return unit ? [unit[1], unit[2]] : [said, ""];
}

function monWord(w) { return w === "Healthy" || w === "Watch" || w === "Act" ? w : null; }
function monState(s) { return s === "lit" || s === "clear" || s === "unread" ? s : "unread"; }
function monStateWords(s) { return s === "lit" ? "needs a look" : s === "clear" ? "clear" : "not read"; }

// One click switches: the page starts in the system's mode, or the one last chosen.
function readTheme() {
  const t = stored(THEME_KEY);
  if (t === "light" || t === "dark") return t;
  return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function themeButton() {
  let theme = readTheme();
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

// The lens of the look's glass: only Chromium draws an SVG filter behind an element, so only
// there is the filter added (node by node, never from a string of markup) and named to the
// styles; elsewhere glass keeps its plain blur.
function liquidLens() {
  const chromium = (typeof window !== "undefined" && window.chrome)
    || (typeof navigator !== "undefined" && navigator.userAgentData);
  if (!chromium || typeof document.createElementNS !== "function") return;
  const filter = svgEl("filter", { id: "lq-lens", x: "0%", y: "0%", width: "100%", height: "100%",
    "color-interpolation-filters": "sRGB" },
    svgEl("feTurbulence", { type: "fractalNoise", baseFrequency: "0.011 0.018", numOctaves: "2", seed: "11", result: "noise" }),
    svgEl("feGaussianBlur", { in: "noise", stdDeviation: "3", result: "soft" }),
    svgEl("feDisplacementMap", { in: "SourceGraphic", in2: "soft", scale: "34", xChannelSelector: "R", yChannelSelector: "G" }));
  document.body.append(svgEl("svg", { width: "0", height: "0", "aria-hidden": "true", style: "position:absolute" }, filter));
  document.documentElement.classList.add("lens");
}
