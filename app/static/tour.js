// First-run walkthrough for Reel Studio.
// Shows on launch until "Don't show this again" is ticked; the Tour button replays it any time.
(function () {
  const STEPS = [
    { title: "Welcome to Reel Studio",
      body: "Drop in a raw talking-to-camera clip and you get back a finished vertical reel: retakes, pauses and “um”s cut, captions, zooms, sounds, color and clean audio. Everything happens on this Mac.<br><br>This quick tour shows you around. It takes about a minute." },
    { target: "#tabs", title: "Three things you can make",
      body: "<b>Reels</b> edits talking-to-camera clips. <b>Vlog</b> takes a voiceover plus a handful of clips and cuts them together to what you're saying. <b>Carousel</b> turns your words and photos into branded slides." },
    { target: "#drop", tab: "reels", title: "Start by adding clips",
      body: "Drag videos from Finder or Photos onto this box, or click <b>Choose videos</b> (shortcut: ⌘O). Add several at once and you can make one reel from each, or join them into one." },
    { target: ".stage .phone", tab: "reels", title: "Live preview",
      body: "This phone shows how your captions, hook title, @handle and color look will sit on the video. It updates as you change settings." },
    { target: "#presets", tab: "reels", title: "Saved styles",
      body: "Once you like a setup, click <b>Save current style</b> and name it, like “Nail tips” or “Story time”. Switch between your styles with one click." },
    { target: "#fs-captions", tab: "reels", title: "Captions and hook",
      body: "Pick a caption style, font, highlight color, position and size. <b>Emphasis</b> makes numbers and strong words pop, and can add a matching emoji.<br><br>The <b>hook title</b> is the big headline over the first three seconds. <b>Behind your head</b> tucks it behind you, the signature look." },
    { target: "#fs-editing", tab: "reels", title: "Editing",
      body: "<b>Keep under</b> sets your length goal (1 minute by default). Retakes, false starts, “um”s and long pauses come out automatically, and your voice always stays at normal speed.<br><br>Sound effects, punch-in zooms and face-follow for wide clips are here too." },
    { target: "#fs-extras", tab: "reels", title: "Extras",
      body: "Background music that gets quieter while you speak, your @handle, and names the captions should spell right.<br><br>The <b>auto-edit folder</b> edits any clip you drop into it, so you can film a batch at bedtime and wake up to finished reels." },
    { target: "#reels", tab: "reels", title: "Your finished reels",
      body: "Edited reels show up here and save to your Movies folder, each with 5 cover options.<ul><li><b>Add to Photos</b> sends it to your iPhone through iCloud Photos.</li><li><b>Edit</b> opens the timeline: a live preview where you tap words to cut, drag to trim, add moving text and stickers, swap fonts or music, then render once.</li><li><b>Covers</b> shows five cover options, and lets you pick any frame or upload your own.</li></ul>" },
    { target: "#helpBtn", title: "That's it",
      body: "Change where everything saves with <b>Save to</b>. The <b>Help</b> menu brings this tour back, and if something ever goes wrong it can make a problem report to send.<br><br>Go ahead and drop in your first clip." },
  ];

  const css = `
  .tour { position: fixed; inset: 0; z-index: 50; }
  .tour-hole { position: fixed; border-radius: 18px; box-shadow: 0 0 0 9999px rgba(33,23,47,.62);
    outline: 3px solid var(--accent); outline-offset: 4px; transition: all .28s ease; pointer-events: none; }
  .tour-hole.none { width: 0 !important; height: 0 !important; left: 50% !important; top: 40% !important; outline: none; }
  .tour-card { position: fixed; width: 360px; max-width: calc(100vw - 32px); background: var(--panel); color: var(--ink);
    border-radius: 20px; padding: 22px 22px 16px; box-shadow: 0 24px 60px -20px rgba(0,0,0,.5); transition: top .28s ease, left .28s ease; }
  .tour-card h2 { font-family: Montserrat; font-weight: 900; font-size: 21px; letter-spacing: -.02em; line-height: 1.15; margin: 0 0 8px; }
  .tour-card .tbody { color: #4b4060; font-size: 15px; }
  .tour-card ul { margin: 8px 0 0; padding-left: 18px; } .tour-card li { margin: 4px 0; }
  .tour-card .tnav { display: flex; align-items: center; gap: 8px; margin-top: 18px; }
  .tour-card .tcount { color: var(--muted); font-size: 13px; margin-right: auto; }
  .tour-card .dots { display: flex; gap: 5px; margin-right: auto; }
  .tour-card .dots i { width: 7px; height: 7px; border-radius: 50%; background: var(--line); }
  .tour-card .dots i.on { background: var(--ink); }
  .tour-card .tfoot { display: flex; align-items: center; justify-content: space-between; gap: 8px;
    border-top: 1px solid var(--line); margin-top: 14px; padding-top: 12px; font-size: 14px; color: var(--muted); }
  .tour-card .tfoot label { display: flex; align-items: center; gap: 8px; cursor: pointer; }
  .tour-card .tfoot input { width: 17px; height: 17px; accent-color: var(--ink); }
  .tour-card .skip { white-space: nowrap; background: none; border: 0; color: var(--muted); padding: 4px; text-decoration: underline; }
  @media (max-width: 700px) { .tour-card { left: 16px !important; right: 16px; top: auto !important; bottom: 16px; width: auto; } }
  @media (prefers-reduced-motion: reduce) { .tour-hole, .tour-card { transition: none; } }`;

  let root, hole, card, i = 0, dontShow = false, lastFocus = null;

  function el(html) { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; }

  function build() {
    if (!document.getElementById("tour-css")) {
      const st = document.createElement("style"); st.id = "tour-css"; st.textContent = css; document.head.appendChild(st);
    }
    root = el(`<div class="tour"><div class="tour-hole none"></div>
      <div class="tour-card" role="dialog" aria-modal="true" aria-labelledby="tour-title" tabindex="-1"></div></div>`);
    hole = root.querySelector(".tour-hole"); card = root.querySelector(".tour-card");
    document.body.appendChild(root);
    root.addEventListener("click", (e) => {
      const a = e.target.closest("[data-t]"); if (!a) return;
      ({ next: () => go(i + 1), back: () => go(i - 1), done: close, skip: close })[a.dataset.t]();
    });
    root.addEventListener("change", (e) => { if (e.target.id === "tour-dont") dontShow = e.target.checked; });
    document.addEventListener("keydown", onKey, true);
    window.addEventListener("resize", place); window.addEventListener("scroll", place, true);
  }

  function onKey(e) {
    if (!root) return;
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
    else if (e.key === "ArrowRight" && i < STEPS.length - 1) { e.preventDefault(); go(i + 1); }
    else if (e.key === "ArrowLeft" && i > 0) { e.preventDefault(); go(i - 1); }
    else if (e.key === "Tab") { // keep focus inside the card
      const f = [...card.querySelectorAll("button, input")]; if (!f.length) return;
      const first = f[0], last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    }
  }

  function render() {
    const s = STEPS[i], last = i === STEPS.length - 1;
    card.innerHTML = `
      <h2 id="tour-title">${s.title}</h2>
      <div class="tbody">${s.body}</div>
      <div class="tnav">
        <div class="dots" aria-label="Step ${i + 1} of ${STEPS.length}">${STEPS.map((_, k) => `<i class="${k === i ? "on" : ""}"></i>`).join("")}</div>
        ${i > 0 ? `<button class="btn small light" data-t="back">Back</button>` : `<button class="skip" data-t="skip">Skip tour</button>`}
        <button class="btn small" data-t="${last ? "done" : "next"}">${last ? "Start editing" : i === 0 ? "Show me around" : "Next"}</button>
      </div>
      <div class="tfoot"><label><input type="checkbox" id="tour-dont" ${dontShow ? "checked" : ""}>Don't show this again</label>
        ${i > 0 && !last ? `<button class="skip" data-t="skip">Skip tour</button>` : ""}</div>`;
    card.querySelector(`[data-t="${last ? "done" : "next"}"]`).focus({ preventScroll: true });
  }

  function go(n) {
    i = Math.max(0, Math.min(STEPS.length - 1, n));
    if (STEPS[i].tab && typeof setTab === "function" && document.getElementById("main").dataset.tab !== STEPS[i].tab) setTab(STEPS[i].tab);
    render();
    const t = STEPS[i].target && document.querySelector(STEPS[i].target);
    if (t) t.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    place(); setTimeout(place, 350);
  }

  function place() {
    if (!root) return;
    const s = STEPS[i], t = s.target && document.querySelector(s.target);
    const vw = innerWidth, vh = innerHeight, cw = Math.min(360, vw - 32), ch = card.offsetHeight, pad = 10, gap = 18;
    if (!t) {
      hole.classList.add("none");
      card.style.left = (vw - cw) / 2 + "px"; card.style.top = Math.max(16, (vh - ch) / 2) + "px";
      return;
    }
    hole.classList.remove("none");
    const r = t.getBoundingClientRect();
    const top = Math.max(8, r.top - pad), bottom = Math.min(vh - 8, r.bottom + pad);
    Object.assign(hole.style, { left: r.left - pad + "px", top: top + "px", width: r.width + pad * 2 + "px", height: Math.max(0, bottom - top) + "px" });
    let x, y;
    if (vw - r.right - gap >= cw + 16) { x = r.right + gap; y = r.top; }                 // right of it
    else if (r.left - gap >= cw + 16) { x = r.left - gap - cw; y = r.top; }              // left of it
    else if (vh - r.bottom - gap >= ch + 16) { x = r.left; y = r.bottom + gap; }         // below
    else if (r.top - gap >= ch + 16) { x = r.left; y = r.top - gap - ch; }               // above
    else { x = (vw - cw) / 2; y = vh - ch - 16; }                                         // overlap, pinned to bottom
    card.style.left = Math.max(16, Math.min(vw - cw - 16, x)) + "px";
    card.style.top = Math.max(16, Math.min(vh - ch - 16, y)) + "px";
  }

  function close() {
    if (!root) return;
    document.removeEventListener("keydown", onKey, true);
    window.removeEventListener("resize", place); window.removeEventListener("scroll", place, true);
    root.remove(); root = null;
    if (typeof S !== "undefined" && S.tour_done !== dontShow) { S.tour_done = dontShow; save(); }
    window.scrollTo({ top: 0, behavior: "smooth" });
    (lastFocus || document.body).focus?.();
  }

  window.startTour = function () {
    if (root) return;
    lastFocus = document.activeElement;
    dontShow = typeof S !== "undefined" && !!S.tour_done;
    i = 0; build(); go(0);
  };
})();
