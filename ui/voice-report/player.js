(() => {
  const clock = s => { s = Math.max(0, Math.floor(s || 0)); return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0"); };
  const Offline = window.OfflineAudioContext || window.webkitOfflineAudioContext;
  const el = (tag, cls) => { const e = document.createElement(tag); if (cls) e.className = cls; return e; };
  const decks = [];
  const lanes = (canvas, audio) => {
    if (!Offline) return;
    fetch(audio.src).then(r => r.arrayBuffer()).then(b => new Offline(1, 1, 44100).decodeAudioData(b)).then(buf => {
      const ratio = window.devicePixelRatio || 1, w = canvas.clientWidth, h = canvas.clientHeight;
      canvas.width = w * ratio; canvas.height = h * ratio;
      const g = canvas.getContext("2d"), look = getComputedStyle(canvas), n = buf.numberOfChannels, bars = Math.floor(w / 3);
      const said = canvas.closest("figure").querySelector("figcaption");
      if (n > 1 && said) said.append(". One lane for each side of the call");
      g.scale(ratio, ratio);
      for (let c = 0; c < n; c++) {
        const data = buf.getChannelData(c), step = Math.max(1, Math.floor(data.length / bars)), peaks = [];
        for (let i = 0; i < bars; i++) { let m = 0; for (let j = i * step; j < (i + 1) * step && j < data.length; j += 8) m = Math.max(m, Math.abs(data[j])); peaks.push(m); }
        const top = Math.max(...peaks, 0.001), lane = h / n, mid = lane * c + lane / 2;
        g.fillStyle = look.getPropertyValue(c ? "--lane-b" : "--lane-a");
        peaks.forEach((p, i) => { const tall = Math.max(1.5, (p / top) * (lane - 4)); g.fillRect(i * 3, mid - tall / 2, 2, tall); });
      }
    }).catch(() => {});
  };
  document.querySelectorAll("figure.recording").forEach(figure => {
    const audio = figure.querySelector("audio"); if (!audio) return;
    const deck = el("div", "deck"), play = el("button", "play"), track = el("div", "lanes"), canvas = el("canvas"), head = el("i"), time = el("span", "clock");
    play.type = "button"; play.setAttribute("aria-label", "Play " + (audio.getAttribute("aria-label") || "the recording"));
    track.tabIndex = 0; track.setAttribute("role", "slider"); track.setAttribute("aria-label", "Position in the recording");
    track.append(canvas, head); deck.append(play, track, time); figure.prepend(deck);
    audio.controls = false; audio.hidden = true; decks.push(audio);
    const show = () => {
      const d = audio.duration || 0, at = audio.currentTime;
      time.textContent = clock(at) + " / " + clock(d);
      head.style.transform = "translateX(" + (d ? (at / d) * track.clientWidth : -2) + "px)";
      track.setAttribute("aria-valuenow", Math.round(at)); track.setAttribute("aria-valuemax", Math.round(d));
      if (!audio.paused) requestAnimationFrame(show);
    };
    const seek = to => { if (audio.duration) { audio.currentTime = Math.min(Math.max(to, 0), audio.duration); show(); } };
    play.addEventListener("click", () => { if (audio.paused) { decks.forEach(a => a !== audio && a.pause()); audio.play(); } else audio.pause(); });
    track.addEventListener("click", e => { const box = track.getBoundingClientRect(); seek(((e.clientX - box.left) / box.width) * audio.duration); });
    track.addEventListener("keydown", e => { if (e.key === "ArrowRight") seek(audio.currentTime + 5); if (e.key === "ArrowLeft") seek(audio.currentTime - 5); });
    audio.addEventListener("play", () => { deck.classList.add("playing"); show(); });
    ["pause", "ended"].forEach(n => audio.addEventListener(n, () => { deck.classList.remove("playing"); show(); }));
    audio.addEventListener("loadedmetadata", show); show();
    if ("IntersectionObserver" in window) {
      const seen = new IntersectionObserver(found => { if (found.some(f => f.isIntersecting)) { seen.disconnect(); lanes(canvas, audio); } }, { rootMargin: "300px" });
      seen.observe(track);
    } else lanes(canvas, audio);
  });
})();
(() => {
  /* the How it works sheet: the header's button opens it; the close button, Esc and a click outside
     the sheet close it, and the browser gives focus back to the button */
  document.querySelectorAll("[data-open]").forEach(button => {
    const sheet = document.getElementById(button.dataset.open);
    if (!sheet || typeof sheet.showModal !== "function") { button.hidden = true; return; }
    button.addEventListener("click", () => sheet.showModal());
    sheet.querySelectorAll("[data-close]").forEach(close => close.addEventListener("click", () => sheet.close()));
    sheet.addEventListener("click", e => { if (e.target === sheet) sheet.close(); });
  });
})();
(() => {
  /* "Hear it from": play the call's recording from just before the moment a requirement failed */
  document.addEventListener("click", event => {
    const button = event.target.closest(".seek");
    if (!button) return;
    const figure = [...document.querySelectorAll("figure.recording")].find(f => f.dataset.slot === button.dataset.slot);
    const audio = figure && figure.querySelector("audio");
    if (!audio) return;
    const go = () => {
      document.querySelectorAll("audio").forEach(other => other !== audio && other.pause());
      audio.currentTime = Math.max(0, Number(button.dataset.at) - 1);
      audio.play();
    };
    if (audio.readyState >= 1) go(); else audio.addEventListener("loadedmetadata", go, { once: true });
    figure.scrollIntoView({ block: "nearest", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  });
  /* a link leads to a scenario: one that passed is a closed line, so open it */
  const open = () => { const target = location.hash && document.getElementById(decodeURIComponent(location.hash.slice(1))); if (target && target.tagName === "DETAILS") target.open = true; };
  window.addEventListener("hashchange", open); open();
})();

