// Timeline editor: live preview of the original clip (cut parts are skipped), tap words to cut,
// drag across words to cut a run, double-click to fix spelling, drag the ends to trim, then render once.
(function () {
  let E = null;          // editor state
  let raf = 0, planTimer = 0;

  const CHUNK = { pop: 3, boxed: 4, clean: 7, none: 0 };
  // one color per clip, so it's always clear which video a word or a moment came from
  const CLIP_COLORS = ["#7C5CFF", "#F2742B", "#14A06B", "#2E7CF6", "#E0457B", "#B88A00", "#0098A6", "#8C5A3C"];
  const clipColor = (id) => CLIP_COLORS[(parseInt(String(id).replace(/\D/g, ""), 10) || 0) % CLIP_COLORS.length];

  function el(html) { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; }

  window.openEditor = async function (job) {
    let data;
    try { data = await api(`/api/jobs/${job.id}/editor`); } catch (err) { toast(errText(err)); return; }
    const music = await api("/api/music/list").catch(() => []);
    E = {
      job, words: data.words, why: data.why, segs: data.segs, D: data.source_duration, duration: data.duration,
      over: data.over_target, maxLen: data.max_length, dirty: false, history: [],
      edits: { drop: new Set(data.edits.drop || []), keep: new Set(data.edits.keep || []), trim: data.edits.trim || null },
      fixed: Object.assign({}, data.fixed || {}), settings: Object.assign({}, data.settings), music,
      pending: null, drag: null, lastClick: -1,
      parts: data.parts || null, arranged: data.arranged || 0, busy: false,
    };
    build();
  };

  function snapshot() {
    return { drop: [...E.edits.drop], keep: [...E.edits.keep], trim: E.edits.trim ? [...E.edits.trim] : null,
             fixed: Object.assign({}, E.fixed), why: [...E.why] };
  }
  function pushHistory() { E.history.push(snapshot()); if (E.history.length > 80) E.history.shift(); E.dirty = true; $("#edUndo").disabled = false; }

  function build() {
    const s = E.settings;
    const musicOpts = [`<option value="">No music</option>`].concat(E.music.map((m) =>
      `<option value="${esc(m.path)}" ${m.path === s.music_path ? "selected" : ""}>${esc(m.name)}</option>`)).join("");
    const root = el(`<div class="ed" role="dialog" aria-modal="true" aria-labelledby="edTitle">
      <div class="ed-top">
        <h2 id="edTitle">${esc(E.job.name)}</h2>
        <span class="ed-len" id="edLen"></span>
        <span class="spacer"></span>
        <button class="ghost" id="edUndo" disabled title="Undo (⌘Z)">Undo</button>
        <button class="ghost" id="edReset" title="Go back to the automatic edit">Reset</button>
        <button class="ghost" id="edClose">Cancel</button>
        <button class="btn" id="edRender">Render</button>
      </div>
      <div class="ed-main">
        <div class="ed-left">
          <div class="ed-phone">
            <video id="edVideo" playsinline preload="auto" src="/source/${E.job.id}?v=${E.arranged}"></video>
            <div class="ed-busy" id="edBusy" hidden><div class="spin" aria-hidden="true"></div><span>Rearranging clips…</span></div>
            <div class="hook" id="edHook" hidden><b></b></div>
            <div class="cap" id="edCap"></div>
            ${window.SAFE_ZONE_HTML || ""}
          </div>
          <div class="ed-play"><button class="btn small" id="edPlay">Play</button><span id="edTime">0:00</span></div>
          <button class="safe-toggle" data-safe-toggle aria-pressed="${document.body.classList.contains("show-safe")}">${document.body.classList.contains("show-safe") ? "Hide" : "Show"} what Instagram covers</button>
          <audio id="edMusic" preload="auto" loop></audio>
        </div>
        <div class="ed-right">
          ${E.parts ? `<p class="hint clips-hint">Each color is a different clip. Drag the clips along the bottom to change their order, or press × to leave one out.</p>` : ""}
          <p class="hint">Tap a word to cut it, and tap again to bring it back. Drag across words to cut a whole run. Double-click a word to fix its spelling. Faded words were cut for you (ums, retakes); tap one to keep it.</p>
          <div class="ed-words" id="edWords" tabindex="0" aria-label="Transcript"></div>
          <div class="ed-quick">
            <label>Captions <span class="seg" id="edCapStyle"><button data-v="pop">Pop</button><button data-v="clean">Clean</button><button data-v="boxed">Boxed</button><button data-v="none">None</button></span></label>
            <label>Font <select id="edFont">${["Montserrat", "Anton", "Archivo Black", "DM Sans", "Playfair Display", "Instrument Serif"].map((f) => `<option ${f === s.caption_font ? "selected" : ""}>${f}</option>`).join("")}</select></label>
            <label>Music <select id="edMusicSel">${musicOpts}</select></label>
            <label>Hook <input type="text" id="edHookText" maxlength="120" placeholder="Hook title (optional)" value="${esc(s.hook_text || "")}"></label>
          </div>
        </div>
      </div>
      <div class="ed-tl">
        ${E.parts ? `<div class="ed-clips-row"><div class="ed-clips" id="edClips" role="list" aria-label="Clips in order. Drag to reorder, or focus one and use the arrow keys."></div><div class="ed-off" id="edOff"></div></div>` : ""}
        <div class="ed-track" id="edTrack" aria-label="Timeline. Drag the yellow handles to trim the start and end."></div>
        <div class="ed-tl-labels"><span id="edTlStart">0:00</span><span>Drag the yellow handles to trim the start and end. Click to jump.</span><span id="edTlEnd"></span></div>
      </div>
    </div>`);
    document.body.appendChild(root);
    document.body.style.overflow = "hidden";
    const v = $("#edVideo");
    v.style.filter = LOOK_CSS[s.look] || "none";
    v.addEventListener("loadedmetadata", () => { if (!E.D) E.D = v.duration; seekTo(firstKept()); renderTimeline(); });
    v.addEventListener("pause", () => { $("#edPlay").textContent = "Play"; $("#edMusic").pause(); });
    v.addEventListener("play", () => { $("#edPlay").textContent = "Pause"; syncMusic(true); loop(); });
    v.addEventListener("timeupdate", () => { if (v.paused) frame(); });
    $("#edPlay").addEventListener("click", togglePlay);
    $("#edUndo").addEventListener("click", undo);
    $("#edReset").addEventListener("click", reset);
    $("#edClose").addEventListener("click", close);
    $("#edRender").addEventListener("click", render);
    $("#edCapStyle").addEventListener("click", (e) => { const b = e.target.closest("button[data-v]"); if (!b) return; E.settings.caption_style = b.dataset.v; E.dirty = true; syncQuick(); frame(); });
    $("#edFont").addEventListener("change", (e) => { E.settings.caption_font = e.target.value; E.dirty = true; frame(); });
    $("#edMusicSel").addEventListener("change", (e) => { E.settings.music_path = e.target.value; E.dirty = true; setMusic(); });
    $("#edHookText").addEventListener("input", (e) => { E.settings.hook_text = e.target.value; E.dirty = true; frame(); });
    const words = $("#edWords");
    words.addEventListener("pointerdown", onDown);
    words.addEventListener("pointerover", onOver);
    document.addEventListener("pointerup", onUp);
    words.addEventListener("dblclick", onDbl);
    words.addEventListener("click", (e) => { const h = e.target.closest("[data-seek]"); if (h) seekTo(Number(h.dataset.seek) + 0.01); });
    document.addEventListener("keydown", onKey, true);
    const track = $("#edTrack");
    track.addEventListener("pointerdown", onTrackDown);
    if (E.parts) {
      const clips = $("#edClips");
      makeSortable(clips, ".clip", "x", (ids) => arrange(ids, offIds()));
      clips.addEventListener("click", onClipClick);
      clips.addEventListener("keydown", onClipKey);
      $("#edOff").addEventListener("click", onClipClick);
      renderClips();
    }
    syncQuick(); setMusic(); renderWords(); renderTimeline(); updateLen(); frame();
    $("#edPlay").focus();
  }

  function syncQuick() { $$("#edCapStyle button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === E.settings.caption_style))); }
  function setMusic() {
    const a = $("#edMusic"), p = E.settings.music_path;
    if (!p) { a.removeAttribute("src"); a.pause(); return; }
    a.src = "/music-file?name=" + encodeURIComponent(p.split("/").pop());
    a.volume = Math.min(1, (E.settings.music_volume || 0.12) * 2.2);
    if (!$("#edVideo").paused) syncMusic(true);
  }
  function syncMusic(play) { const a = $("#edMusic"); if (!a.getAttribute("src")) return; a.currentTime = (editedTime($("#edVideo").currentTime) % (a.duration || 1e9)) || 0; if (play) a.play().catch(() => {}); }

  // ---------- words
  function cls(i) {
    const y = E.why[i];
    return "w" + (y === "you" ? " you" : y === "trim" ? " trim" : y ? " auto" : "") + ((i in E.fixed || String(i) in E.fixed) ? " fixed" : "");
  }
  function label(y) { return { filler: "Cut automatically: filler word. Tap to keep it.", retake: "Cut automatically: an earlier take you redid. Tap to keep it.", you: "You cut this. Tap to bring it back.", trim: "Outside the trim handles." }[y] || "Tap to cut"; }
  function wordSpans(a, b) {
    const parts = [];
    let prevEnd = null;
    for (let i = a; i < b; i++) {
      const [t, s, e] = E.words[i];
      if (prevEnd !== null && s - prevEnd > 0.9) parts.push(`<br>`);  // long pause -> new line, easier to scan
      parts.push(`<span class="${cls(i)}" data-i="${i}" title="${label(E.why[i])}">${esc(E.fixed[i] || t)}</span>`);
      prevEnd = e;
    }
    return parts.join(" ");
  }
  function onClips() { return (E.parts || []).filter((p) => !p.off); }
  function offIds() { return (E.parts || []).filter((p) => p.off).map((p) => p.id); }
  function renderWords() {
    if (!E.parts) { $("#edWords").innerHTML = wordSpans(0, E.words.length); return; }
    $("#edWords").innerHTML = onClips().map((p, k) => `
      <div class="clip-words" style="--c:${clipColor(p.id)}" data-clip="${p.id}">
        <button class="clip-head" data-seek="${p.start}" title="Jump to this clip">${k + 1} · ${esc(p.name)} <span>${fmt(p.end - p.start)}</span></button>
        <div>${p.words[1] > p.words[0] ? wordSpans(p.words[0], p.words[1]) : `<span class="nospeech">No speech in this clip</span>`}</div>
      </div>`).join("");
  }
  function refreshWord(i) { const s = $(`#edWords [data-i="${i}"]`); if (s) { s.className = cls(i); s.title = label(E.why[i]); s.textContent = E.fixed[i] || E.words[i][0]; } }

  function applyMode(i, mode) {
    const y = E.why[i];
    if (mode === "cut" && !y) { E.edits.drop.add(i); E.edits.keep.delete(i); E.why[i] = "you"; }
    else if (mode === "restore" && y === "you") { E.edits.drop.delete(i); E.why[i] = ""; }
    else if (mode === "restore" && (y === "filler" || y === "retake")) { E.edits.keep.add(i); E.why[i] = ""; }
    refreshWord(i);
  }
  function modeFor(i) { const y = E.why[i]; return y === "trim" ? null : y ? "restore" : "cut"; }

  function onDown(e) {
    const w = e.target.closest(".w"); if (!w || e.button !== 0) return;
    const i = Number(w.dataset.i);
    const mode = modeFor(i);
    if (!mode) { toast("This word is outside the trim handles. Drag the handles to bring it back."); return; }
    E.drag = { anchor: i, mode, last: i, moved: false, before: snapshot() };
  }
  function onOver(e) {
    if (!E || !E.drag) return;
    const w = e.target.closest(".w"); if (!w) return;
    const i = Number(w.dataset.i);
    if (i === E.drag.last) return;
    E.drag.moved = true; E.drag.last = i;
    $$("#edWords .sel").forEach((x) => x.classList.remove("sel"));
    const [a, b] = [Math.min(E.drag.anchor, i), Math.max(E.drag.anchor, i)];
    for (let k = a; k <= b; k++) $(`#edWords [data-i="${k}"]`)?.classList.add("sel");
  }
  function onUp(e) {
    if (!E || !E.drag) return;
    const d = E.drag; E.drag = null;
    $$("#edWords .sel").forEach((x) => x.classList.remove("sel"));
    if (d.moved) {
      E.history.push(d.before); E.dirty = true; $("#edUndo").disabled = false;
      const [a, b] = [Math.min(d.anchor, d.last), Math.max(d.anchor, d.last)];
      for (let k = a; k <= b; k++) applyMode(k, d.mode);
      afterEdit();
      return;
    }
    // plain tap: wait a moment in case it's a double-click (spelling fix)
    clearTimeout(E.pending);
    E.pending = setTimeout(() => {
      if (e.shiftKey && E.lastClick >= 0) {
        pushHistory();
        const [a, b] = [Math.min(E.lastClick, d.anchor), Math.max(E.lastClick, d.anchor)];
        for (let k = a; k <= b; k++) applyMode(k, d.mode);
      } else { pushHistory(); applyMode(d.anchor, d.mode); }
      E.lastClick = d.anchor;
      afterEdit();
    }, 230);
  }
  function onDbl(e) {
    const w = e.target.closest(".w"); if (!w) return;
    clearTimeout(E.pending);
    const i = Number(w.dataset.i);
    const input = el(`<input type="text" value="${esc(E.fixed[i] || E.words[i][0])}" aria-label="Fix spelling">`);
    w.replaceWith(input); input.focus(); input.select();
    let done = false;
    const finish = (ok) => {
      if (done) return; done = true;
      const val = input.value.trim();
      if (ok && val && val !== (E.fixed[i] || E.words[i][0])) {
        pushHistory();
        if (val === E.words[i][0]) delete E.fixed[i]; else E.fixed[i] = val;
      }
      const span = el(`<span class="${cls(i)}" data-i="${i}" title="${label(E.why[i])}">${esc(E.fixed[i] || E.words[i][0])}</span>`);
      input.replaceWith(span);
      if (ok) requestPlan();
    };
    input.addEventListener("keydown", (ev) => { ev.stopPropagation(); if (ev.key === "Enter") finish(true); if (ev.key === "Escape") finish(false); });
    input.addEventListener("blur", () => finish(true));
  }

  function afterEdit() { updateTimelineFromLocal(); frame(); requestPlan(); }

  // ---------- plan (the server's view of what plays, incl. retakes and the length target)
  function requestPlan() {
    clearTimeout(planTimer);
    planTimer = setTimeout(async () => {
      if (!E) return;
      const body = { edits: { drop: [...E.edits.drop], keep: [...E.edits.keep], trim: E.edits.trim }, fixed: E.fixed, settings: E.settings };
      try {
        const p = await api(`/api/jobs/${E.job.id}/plan`, { method: "POST", body: JSON.stringify(body) });
        if (!E) return;
        E.why = p.why; E.segs = p.segs; E.duration = p.duration; E.over = p.over_target; E.maxLen = p.max_length;
        E.why.forEach((_, i) => refreshWord(i));
        renderTimeline(); updateLen(); frame();
      } catch (err) { /* keep the local guess */ }
    }, 220);
  }
  function updateTimelineFromLocal() {
    // quick local estimate until the server answers: kept words padded a little
    const segs = [];
    E.words.forEach(([, s, e], i) => {
      if (E.why[i]) return;
      const a = Math.max(0, s - 0.1), b = e + 0.15;
      if (segs.length && a - segs[segs.length - 1][1] < 0.3) segs[segs.length - 1][1] = b; else segs.push([a, b]);
    });
    if (segs.length) { E.segs = segs; E.duration = segs.reduce((t, [a, b]) => t + b - a, 0); }
    renderTimeline(); updateLen();
  }
  function updateLen() {
    const box = $("#edLen"); if (!box) return;
    const over = E.maxLen && E.duration > E.maxLen + 0.5;
    box.className = "ed-len" + (over ? " over" : "");
    box.innerHTML = `<b>${fmt(E.duration)}</b> long` + (E.maxLen ? (over ? `, ${Math.round(E.duration - E.maxLen)}s over your ${fmt(E.maxLen)} limit` : `, under your ${fmt(E.maxLen)} limit`) : "");
  }

  // ---------- preview playback
  function firstKept() { return E.segs.length ? E.segs[0][0] : 0; }
  function segAt(t) { return E.segs.findIndex(([a, b]) => t >= a - 0.001 && t < b); }
  function editedTime(t) {
    let acc = 0;
    for (const [a, b] of E.segs) { if (t >= b) acc += b - a; else { if (t > a) acc += t - a; break; } }
    return acc;
  }
  function seekTo(t) {
    const v = $("#edVideo"); if (!v) return;
    const i = segAt(t);
    if (i < 0) { const next = E.segs.find(([a]) => a > t); t = next ? next[0] : firstKept(); }
    v.currentTime = Math.max(0, t);
    frame();
  }
  function togglePlay() {
    const v = $("#edVideo");
    if (v.paused) { if (segAt(v.currentTime) < 0) seekTo(v.currentTime); v.play().catch(() => {}); } else v.pause();
  }
  function loop() {
    cancelAnimationFrame(raf);
    const step = () => {
      if (!E) return;
      const v = $("#edVideo");
      if (v.paused) return;
      const t = v.currentTime;
      const i = segAt(t);
      if (i < 0) {
        const next = E.segs.find(([a]) => a > t - 0.001);
        if (next) v.currentTime = next[0]; else { v.pause(); v.currentTime = firstKept(); }
      } else if (t >= E.segs[i][1] - 0.035) {
        const next = E.segs[i + 1];
        if (next) v.currentTime = next[0]; else { v.pause(); v.currentTime = firstKept(); }
      }
      frame();
      raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
  }
  function frame() {
    if (!E) return;
    const v = $("#edVideo"); const t = v.currentTime || 0;
    $("#edTime").textContent = `${fmt(editedTime(t))} / ${fmt(E.duration)}`;
    const ph = $("#edTrack .ph"); if (ph && E.D) ph.style.left = (t / E.D * 100) + "%";
    // highlight the word being said
    const now = E.words.findIndex(([, s, e]) => t >= s - 0.02 && t < e + 0.05);
    $$("#edWords .now").forEach((x) => x.classList.remove("now"));
    if (now >= 0 && !E.why[now]) $(`#edWords [data-i="${now}"]`)?.classList.add("now");
    drawCap(t);
    if (E.parts) {
      const cur = onClips().find((p) => t >= p.start - 0.001 && t < p.end);
      $$("#edClips .clip").forEach((c) => c.classList.toggle("playing", !!cur && c.dataset.id === cur.id));
    }
    const hook = (E.settings.hook_text || "").trim(), hs = E.settings.hook_style || "behind";
    const hk = $("#edHook");
    hk.hidden = !(hook && editedTime(t) < 3);
    hk.className = "hook " + hs; hk.style.top = hs === "behind" ? "17%" : E.settings.caption_position === "upper" ? "38%" : "13.5%";
    hk.querySelector("b").textContent = hook;
    hk.querySelector("b").style.fontFamily = hs === "behind" ? `"${E.settings.hook_font || "Instrument Serif"}", serif` : `"${E.settings.caption_font}"`;
  }
  function drawCap(t) {
    const cap = $("#edCap"); const style = E.settings.caption_style || "pop";
    cap.className = "cap " + style;
    cap.style.top = (POS[E.settings.caption_position] || 68) + "%";
    cap.style.fontFamily = `"${E.settings.caption_font || "Montserrat"}"`;
    cap.style.zoom = ({ s: 0.84, m: 1, l: 1.18 }[E.settings.caption_size] || 1) * 0.9;
    const n = CHUNK[style];
    if (!n) { cap.innerHTML = ""; return; }
    const kept = E.words.map((w, i) => i).filter((i) => !E.why[i]);
    let k = -1;
    for (let j = 0; j < kept.length; j++) { if (E.words[kept[j]][1] <= t + 0.02) k = j; else break; }
    if (k < 0) { cap.innerHTML = ""; return; }
    const start = Math.floor(k / n) * n, group = kept.slice(start, start + n);
    const last = E.words[group[group.length - 1]];
    const nextStart = kept[start + n] !== undefined ? E.words[kept[start + n]][1] : Infinity;
    if (t > Math.min(last[2] + 0.6, nextStart)) { cap.innerHTML = ""; return; }
    const html = group.map((i) => {
      let w = E.fixed[i] || E.words[i][0];
      if (style === "pop") w = w.replace(/[.,;:]$/, "");
      const c = i === kept[k] ? "on" : (kept.indexOf(i) < k ? "past" : "");
      return `<span class="${c}">${esc(w)}</span>`;
    }).join(" ");
    cap.innerHTML = style === "boxed" ? `<span class="box">${html}</span>` : html;
  }

  // ---------- timeline
  function renderTimeline() {
    const tr = $("#edTrack"); if (!tr || !E.D) return;
    const D = E.D, pct = (x) => (Math.max(0, Math.min(D, x)) / D * 100) + "%";
    if (!tr.querySelector(".segs")) {
      // build once; later calls only move things, so a drag in progress is never interrupted
      tr.innerHTML = `<div class="segs"></div><div class="dim d0" style="left:0"></div><div class="dim d1" style="right:0"></div><div class="ph"></div>
        <div class="handle-t" data-h="0" role="slider" tabindex="0" aria-label="Trim start" aria-valuemin="0"></div>
        <div class="handle-t" data-h="1" role="slider" tabindex="0" aria-label="Trim end" aria-valuemin="0"></div>`;
    }
    const [ta, tb] = E.edits.trim || [0, D];
    const bands = E.parts ? onClips().map((p, k) => `<div class="band" style="left:${pct(p.start)};width:${(p.end - p.start) / D * 100}%;--c:${clipColor(p.id)}">${k ? "<i></i>" : ""}</div>`).join("") : "";
    const colorAt = (t) => { if (!E.parts) return ""; const p = onClips().find((q) => t >= q.start - 0.001 && t < q.end); return p ? `background:${clipColor(p.id)};` : ""; };
    tr.querySelector(".segs").innerHTML = bands + E.segs.map(([a, b]) => `<div class="seg" style="${colorAt((a + b) / 2)}left:${pct(a)};width:${(b - a) / D * 100}%"></div>`).join("");
    tr.querySelector(".d0").style.width = pct(ta);
    tr.querySelector(".d1").style.left = pct(tb);
    tr.querySelector(".ph").style.left = pct($("#edVideo").currentTime || 0);
    for (const [k, t] of [[0, ta], [1, tb]]) {
      const h = tr.querySelector(`.handle-t[data-h="${k}"]`);
      h.style.left = pct(t);
      h.setAttribute("aria-valuemax", D.toFixed(1)); h.setAttribute("aria-valuenow", t.toFixed(1));
      h.setAttribute("aria-valuetext", fmt(t));
    }
    $("#edTlStart").textContent = fmt(ta); $("#edTlEnd").textContent = fmt(tb);
  }
  function onTrackDown(e) {
    const tr = $("#edTrack"), r = tr.getBoundingClientRect();
    const toT = (x) => Math.max(0, Math.min(E.D, (x - r.left) / r.width * E.D));
    const h = e.target.closest(".handle-t");
    if (!h) { seekTo(toT(e.clientX)); return; }
    e.preventDefault();
    const which = Number(h.dataset.h);
    const before = snapshot();
    let moved = false;
    h.setPointerCapture(e.pointerId);
    const move = (ev) => {
      moved = true;
      const t = toT(ev.clientX);
      const [a, b] = E.edits.trim || [0, E.D];
      E.edits.trim = which === 0 ? [Math.min(t, b - 1), b] : [a, Math.max(t, a + 1)];
      applyTrimLocally(); renderTimeline();
      $("#edVideo").currentTime = which === 0 ? E.edits.trim[0] : Math.max(0, E.edits.trim[1] - 0.5);
    };
    const up = () => {
      h.removeEventListener("pointermove", move); h.removeEventListener("pointerup", up);
      if (moved) { E.history.push(before); E.dirty = true; $("#edUndo").disabled = false; requestPlan(); }
    };
    h.addEventListener("pointermove", move); h.addEventListener("pointerup", up);
  }
  function applyTrimLocally() {
    const [a, b] = E.edits.trim || [0, E.D];
    E.words.forEach(([, s, e], i) => {
      const out = e <= a + 0.02 || s >= b - 0.02;
      if (out && E.why[i] !== "trim") { E.why[i] = "trim"; refreshWord(i); }
      else if (!out && E.why[i] === "trim") { E.why[i] = E.edits.drop.has(i) ? "you" : ""; refreshWord(i); }
    });
    updateTimelineFromLocal();
  }

  // ---------- clips (reels joined from several videos)
  function renderClips() {
    const box = $("#edClips"); if (!box) return;
    const on = onClips(), total = on.reduce((t, p) => t + (p.end - p.start), 0) || 1;
    box.innerHTML = on.map((p, k) => `
      <div class="clip" role="listitem" tabindex="0" data-id="${p.id}" style="--c:${clipColor(p.id)};flex-grow:${((p.end - p.start) / total).toFixed(4)}"
           aria-label="Clip ${k + 1}: ${esc(p.name)}, ${fmt(p.end - p.start)}. Arrow keys move it.">
        <span class="film" style="background-image:url('/api/jobs/${E.job.id}/parts/${p.id}/thumb')"></span>
        <span class="txt"><b>${k + 1}</b> ${esc(p.name)}<small>${fmt(p.end - p.start)}</small></span>
        ${on.length > 1 ? `<button class="x" data-off="${p.id}" aria-label="Leave ${esc(p.name)} out" title="Leave this clip out">×</button>` : ""}
      </div>`).join("");
    const off = (E.parts || []).filter((p) => p.off);
    $("#edOff").innerHTML = off.length ? `<span>Left out</span>` + off.map((p) => `
      <button class="off-clip" data-on="${p.id}" style="--c:${clipColor(p.id)}" title="Put ${esc(p.name)} back at the end">+ ${esc(p.name)}</button>`).join("") : "";
  }
  function currentOrder() { return (E.parts || []).map((p) => p.id); }
  function onClipClick(e) {
    if (E.busy) return;
    const offB = e.target.closest("[data-off]"), onB = e.target.closest("[data-on]");
    if (offB) {
      const id = offB.dataset.off;
      arrange(currentOrder(), [...offIds(), id]);
      toast("Clip left out. Press + under the timeline to bring it back.");
    } else if (onB) {
      // back in, at the end of the clips that are on
      const id = onB.dataset.on, ord = currentOrder().filter((x) => x !== id);
      const lastOn = ord.map((x) => E.parts.find((p) => p.id === x)).filter((p) => !p.off).pop();
      ord.splice(lastOn ? ord.indexOf(lastOn.id) + 1 : 0, 0, id);
      arrange(ord, offIds().filter((x) => x !== id));
    } else {
      const c = e.target.closest(".clip"); if (!c) return;
      const p = E.parts.find((q) => q.id === c.dataset.id); if (p) seekTo(p.start + 0.01);
    }
  }
  function onClipKey(e) {
    const c = e.target.closest(".clip"); if (!c || E.busy) return;
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault(); e.stopPropagation();
    const ids = onClips().map((p) => p.id), i = ids.indexOf(c.dataset.id), j = i + (e.key === "ArrowLeft" ? -1 : 1);
    if (j < 0 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    arrange(ids, offIds()).then(() => $(`#edClips .clip[data-id="${c.dataset.id}"]`)?.focus());
  }
  async function arrange(order, off, record = true) {
    // the server keeps each clip's cuts and spelling fixes with that clip, so nothing is lost
    const full = [...order, ...currentOrder().filter((id) => !order.includes(id))];
    const prev = { order: currentOrder(), off: offIds() };
    E.busy = true; $("#edBusy").hidden = false; $(".ed").classList.add("arranging");
    const v = $("#edVideo"); v.pause();
    const body = { order: full, off, edits: { drop: [...E.edits.drop], keep: [...E.edits.keep], trim: E.edits.trim }, fixed: E.fixed, settings: E.settings };
    try {
      const d = await api(`/api/jobs/${E.job.id}/arrange`, { method: "POST", body: JSON.stringify(body) });
      if (!E) return;
      if (record) { E.history.push({ arrange: prev }); $("#edUndo").disabled = false; }
      E.dirty = true; E.arrangedHere = true;
      Object.assign(E, { words: d.words, why: d.why, segs: d.segs, D: d.source_duration, duration: d.duration, over: d.over_target,
        maxLen: d.max_length, parts: d.parts, arranged: d.arranged, fixed: Object.assign({}, d.fixed || {}),
        edits: { drop: new Set(d.edits.drop || []), keep: new Set(d.edits.keep || []), trim: d.edits.trim || null } });
      v.src = `/source/${E.job.id}?v=${E.arranged}`;
      renderWords(); renderClips(); renderTimeline(); updateLen(); frame();
    } catch (err) { toast(errText(err)); renderClips(); }
    finally { if (E) { E.busy = false; $("#edBusy").hidden = true; $(".ed")?.classList.remove("arranging"); } }
  }

  // ---------- keys, undo, reset, render, close
  function onKey(e) {
    if (!E) return;
    const typing = e.target.matches("input, select, textarea");
    if (e.key === "Escape" && !typing) { e.preventDefault(); e.stopPropagation(); close(); }
    else if (e.key === " " && !typing && !e.target.matches("button")) { e.preventDefault(); togglePlay(); }
    else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "z" && !typing) { e.preventDefault(); undo(); }
    else if (e.target.matches(".handle-t") && (e.key === "ArrowLeft" || e.key === "ArrowRight")) {
      e.preventDefault();
      const which = Number(e.target.dataset.h), step = e.shiftKey ? 1 : 0.2, dir = e.key === "ArrowLeft" ? -1 : 1;
      pushHistory();
      const [a, b] = E.edits.trim || [0, E.D];
      E.edits.trim = which === 0 ? [Math.max(0, Math.min(b - 1, a + dir * step)), b] : [a, Math.min(E.D, Math.max(a + 1, b + dir * step))];
      applyTrimLocally(); renderTimeline(); requestPlan();
      $(`#edTrack .handle-t[data-h="${which}"]`)?.focus();
    }
  }
  function undo() {
    const s = E.history.pop(); if (!s) return;
    if (s.arrange) { $("#edUndo").disabled = !E.history.length; arrange(s.arrange.order, s.arrange.off, false); return; }
    E.edits.drop = new Set(s.drop); E.edits.keep = new Set(s.keep); E.edits.trim = s.trim; E.fixed = s.fixed; E.why = s.why;
    $("#edUndo").disabled = !E.history.length;
    renderWords(); updateTimelineFromLocal(); requestPlan();
  }
  function reset() {
    pushHistory();
    E.edits = { drop: new Set(), keep: new Set(), trim: null }; E.fixed = {};
    renderWords(); requestPlan();
  }
  async function render() {
    const body = { edits: { drop: [...E.edits.drop], keep: [...E.edits.keep], trim: E.edits.trim }, fixed: E.fixed, settings: E.settings };
    const b = $("#edRender"); b.disabled = true; b.textContent = "Starting…";
    try {
      await api(`/api/jobs/${E.job.id}/render-edits`, { method: "POST", body: JSON.stringify(body) });
      E.dirty = false; close(); toast("Rendering your edit…"); poll();
    } catch (err) { b.disabled = false; b.textContent = "Render"; toast(errText(err)); }
  }
  function close() {
    if (!E) return;
    if (E.dirty && !confirm(E.arrangedHere ? "Close the editor without rendering? Your finished reel won't change until you render." : "Close the editor without rendering? Your changes here won't be kept.")) return;
    cancelAnimationFrame(raf); clearTimeout(planTimer);
    const v = $("#edVideo"); if (v) { v.pause(); v.removeAttribute("src"); v.load(); }
    $("#edMusic")?.pause();
    document.removeEventListener("keydown", onKey, true);
    document.removeEventListener("pointerup", onUp);
    $(".ed")?.remove();
    document.body.style.overflow = "";
    E = null;
  }
})();
