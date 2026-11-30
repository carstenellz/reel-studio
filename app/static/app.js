// Reel Studio front end: settings, live preview, uploads, the reels list, vlogs, carousels.
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
let S = {};            // settings (mirrors the server)
let jobs = [];
let presets = [];
const LOOK_CSS = { none: "none", natural: "contrast(1.05) saturate(1.12)", warm: "sepia(.18) saturate(1.2) contrast(1.05)",
  bright: "brightness(1.1) contrast(.96) saturate(1.05)", golden: "sepia(.32) saturate(1.35) brightness(1.03)",
  moody: "contrast(1.15) saturate(.78) brightness(.9) hue-rotate(-8deg)" };
const POS = { upper: 20, middle: 50, lower: 68 };
const VIDEO_RE = /\.(mov|mp4|m4v|avi|mkv|webm|mts|hevc)$/i;
const AUDIO_RE = /\.(m4a|mp3|wav|aac|aif|aiff|caf|ogg|flac)$/i;

function toast(msg) { const t = $("#toast"); t.textContent = msg; t.classList.add("show"); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("show"), 3200); }
function errText(err) {
  try { const j = JSON.parse(err.message); if (j.error) return j.error; } catch (_) {}
  return "That didn't work. Try again, or restart Reel Studio.";
}
async function api(path, opts = {}) {
  const headers = { "X-Reel-Studio": "1" };
  if (opts.body && typeof opts.body === "string") headers["Content-Type"] = "application/json";
  const r = await fetch(path, { ...opts, headers });
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}
function fmt(s) { s = Math.max(0, Math.round(s || 0)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; }
function esc(s) { return String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }
function inkFor(hex) { const n = parseInt((hex || "#FFE14D").slice(1), 16); const r = n >> 16, g = (n >> 8) & 255, b = n & 255;
  return (0.299 * r + 0.587 * g + 0.114 * b) > 150 ? "#21172F" : "#FFFFFF"; }
function upload(url, fd, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.upload.onprogress = (e) => { if (e.lengthComputable && onProgress) onProgress(e.loaded / e.total); };
    xhr.onload = () => (xhr.status === 200 ? resolve(JSON.parse(xhr.responseText)) : reject(new Error(xhr.responseText || "{}")));
    xhr.onerror = () => reject(new Error(JSON.stringify({ error: "Import failed. Is Reel Studio still running?" })));
    xhr.open("POST", url); xhr.setRequestHeader("X-Reel-Studio", "1"); xhr.send(fd);
  });
}

// ---------- tabs
function setTab(tab) {
  $("#main").dataset.tab = tab;
  $$("#tabs button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === tab)));
  try { localStorage.setItem("rs-tab", tab); } catch (_) {}
  if (tab === "carousel") loadCarousels();
}
$("#tabs").addEventListener("click", (e) => { const b = e.target.closest("[data-tab]"); if (b) setTab(b.dataset.tab); });

// ---------- settings binding
let saveTimer;
function save() { renderPresets(); clearTimeout(saveTimer); saveTimer = setTimeout(() => api("/api/settings", { method: "POST", body: JSON.stringify(S) }).catch(() => {}), 350); renderPreview(); }
function bindSeg(id, key, num = false) {
  $("#" + id).addEventListener("click", (e) => {
    const b = e.target.closest("button[data-v]"); if (!b) return;
    S[key] = num ? Number(b.dataset.v) : b.dataset.v; syncSeg(id, key); save();
  });
}
function syncSeg(id, key) { $$("#" + id + " button[data-v]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === String(S[key])))); }
function bindCheck(id, key) { const el = $("#" + id); el.addEventListener("change", () => { S[key] = el.checked; save(); }); }
function bindText(id, key) { const el = $("#" + id); el.addEventListener("input", () => { S[key] = el.value; save(); }); }

function syncAll() {
  [["styles", "caption_style"], ["position", "caption_position"], ["capsize", "caption_size"], ["emphasis", "emphasis"],
   ["cut", "cut"], ["frame", "frame"], ["looks", "look"], ["quality", "quality"], ["swatches", "accent"],
   ["hookStyle", "hook_style"], ["maxLength", "max_length"]].forEach(([id, k]) => syncSeg(id, k));
  $("#font").value = S.caption_font; $("#language").value = S.language || "en"; $("#hookFont").value = S.hook_font || "Instrument Serif";
  $("#face").checked = !!S.face_follow; $("#faceRow").hidden = S.frame === "blur";
  $("#fillers").checked = !!S.remove_fillers; $("#retakes").checked = !!S.remove_retakes; $("#zoom").checked = !!S.zoom;
  $("#denoise").checked = !!S.denoise; $("#sounds").checked = !!S.sounds; $("#breaths").checked = S.remove_breaths !== false;
  $("#hookInput").value = S.hook_text || ""; $("#customWords").value = S.custom_words || ""; $("#handleInput").value = S.handle || "";
  $("#hookFontRow").hidden = S.hook_style !== "behind";
  $("#langHint").hidden = (S.language || "en") === "en";
  $("#customColor").value = S.accent; $("#musicVol").value = S.music_volume;
  $("#musicName").textContent = S.music_name || ""; $("#musicRemove").hidden = !S.music_name; $("#musicVolRow").hidden = !S.music_name;
  $("#musicBtn").textContent = S.music_name ? "Change music" : "Add background music";
  const f = (S.output_dir || "").split("/").filter(Boolean); $("#folderName").textContent = f.slice(-2).join("/") || "Movies/Reel Studio";
  renderWatch(); renderPresets(); renderPreview();
}

// ---------- live phone preview
const SAMPLE = ["Here's", "the", "secret", "nobody", "tells", "you", "about", "growing", "on", "Instagram."];
const SAMPLE_EMOJI = { secret: "🤫", growing: "📈" }, SAMPLE_STRONG = new Set(["secret", "nobody", "growing"]);
let tick = 0;
function chunksFor(style) { const n = style === "pop" ? 3 : style === "boxed" ? 4 : 7; const out = []; for (let i = 0; i < SAMPLE.length; i += n) out.push(SAMPLE.slice(i, i + n)); return out; }
function renderPreview() {
  document.documentElement.style.setProperty("--accent", S.accent || "#FFE14D");
  document.documentElement.style.setProperty("--accent-ink", inkFor(S.accent));
  $("#footage").style.filter = $("#head").style.filter = LOOK_CSS[S.look] || "none";
  const hook = (S.hook_text || "").trim(), style = S.hook_style || "behind";
  $("#hook").hidden = !hook; $("#hookText").textContent = hook;
  $("#hook").className = "hook " + style;
  $("#hookText").style.fontFamily = style === "behind" ? `"${S.hook_font || "Instrument Serif"}", serif` : `"${S.caption_font || "Montserrat"}"`;
  $("#hook").style.top = style === "behind" ? "17%" : S.caption_position === "upper" ? "38%" : "13.5%";
  $("#head").hidden = !(hook && style === "behind");
  const hd = (S.handle || "").trim();
  $("#handle").hidden = !hd; $("#handle").textContent = hd && !hd.startsWith("@") && !hd.includes(" ") ? "@" + hd : hd;
  drawCaption();
}
function drawCaption() {
  const cap = $("#cap"), style = S.caption_style || "pop";
  cap.className = "cap " + style;
  cap.style.top = (POS[S.caption_position] || 68) + "%";
  cap.style.fontFamily = `"${S.caption_font || "Montserrat"}"`;
  cap.style.zoom = { s: 0.84, m: 1, l: 1.18 }[S.caption_size] || 1;
  if (style === "none") { cap.innerHTML = ""; return; }
  const chunks = chunksFor(style);
  const total = chunks.reduce((a, c) => a + c.length, 0);
  const pos = tick % total; let acc = 0, ci = 0, ai = 0;
  for (let i = 0; i < chunks.length; i++) { if (pos < acc + chunks[i].length) { ci = i; ai = pos - acc; break; } acc += chunks[i].length; }
  const mode = S.emphasis || "words";
  const emphIdx = mode === "off" ? -1 : chunks[ci].findIndex((w) => SAMPLE_STRONG.has(w.toLowerCase().replace(/[^a-z]/g, "")));
  const emoji = mode === "emoji" && emphIdx >= 0 ? SAMPLE_EMOJI[chunks[ci][emphIdx].toLowerCase().replace(/[^a-z]/g, "")] || "" : "";
  const words = chunks[ci].map((w, i) => {
    const t = style === "pop" ? w.replace(/[.,]$/, "") : w;
    const cls = (i === ai ? "on" : i < ai ? "past" : "") + (i === emphIdx ? " emph" : "");
    return `<span class="${cls}">${esc(t)}</span>`;
  }).join(" ");
  cap.innerHTML = (emoji ? `<span class="emoji">${emoji}</span>` : "") + (style === "boxed" ? `<span class="box">${words}</span>` : words);
  if (style === "pop" && ai === 0) { cap.classList.remove("anim"); void cap.offsetWidth; cap.classList.add("anim"); }
  const zoomed = !!S.zoom && ci % 2 === 1;
  $("#footage").classList.toggle("zoom", zoomed); $("#head").classList.toggle("zoom", zoomed);
}
setInterval(() => { tick++; drawCaption(); }, 420);

// ---------- reels: uploads
// Drag to reorder (pointer based, so it works the same with a mouse or a trackpad). axis "y" or "x".
function makeSortable(box, itemSel, axis, onDrop) {
  box.addEventListener("pointerdown", (e) => {
    const item = e.target.closest(itemSel);
    if (!item || e.button !== 0 || e.target.closest("button, input, a, select")) return;
    const start = axis === "x" ? e.clientX : e.clientY;
    let dragging = false;
    const before = [...box.querySelectorAll(itemSel)].map((x) => x.dataset.id).join();
    const move = (ev) => {
      const pos = axis === "x" ? ev.clientX : ev.clientY;
      if (!dragging) {
        if (Math.abs(pos - start) < 5) return;
        dragging = true; item.classList.add("dragging"); box.classList.add("sorting");
        try { item.setPointerCapture(e.pointerId); } catch (_) {}
      }
      ev.preventDefault();
      for (const other of box.querySelectorAll(itemSel)) {
        if (other === item) continue;
        const r = other.getBoundingClientRect();
        const lo = axis === "x" ? r.left : r.top, size = axis === "x" ? r.width : r.height;
        if (pos > lo && pos < lo + size) {
          box.insertBefore(item, pos < lo + size / 2 ? other : other.nextElementSibling);
          break;
        }
      }
    };
    const up = () => {
      window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up);
      if (!dragging) return;
      item.classList.remove("dragging"); box.classList.remove("sorting");
      // swallow the click that follows a drag
      const stop = (ev) => { ev.stopPropagation(); ev.preventDefault(); };
      item.addEventListener("click", stop, { capture: true, once: true }); setTimeout(() => item.removeEventListener("click", stop, true), 50);
      const after = [...box.querySelectorAll(itemSel)].map((x) => x.dataset.id);
      if (after.join() !== before) onDrop(after);
    };
    window.addEventListener("pointermove", move); window.addEventListener("pointerup", up);
  });
}
window.makeSortable = makeSortable;

const naturalSort = (a, b) => a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: "base" });

// Several clips at once: one reel each, or joined into one?
function askHowToUseClips(files) {
  let list = [...files].sort(naturalSort);
  const render = () => {
    $("#sheet").innerHTML = `<h2>You added ${list.length} clips</h2>
      <p class="hint">Join them into one reel (in this order), or edit each one into its own reel. You can still reorder or leave clips out later in the editor.</p>
      <ol class="clip-order" id="clipOrder" aria-label="Clip order. Drag to reorder.">${list.map((f, i) => `
        <li data-id="${i}"><span class="grip" aria-hidden="true"></span><span class="n">${i + 1}</span>
          <span class="nm">${esc(f.name)}</span><span class="sz">${(f.size / 1e6).toFixed(f.size > 1e8 ? 0 : 1)} MB</span>
          <button class="ghost tiny" data-mv="-1" ${i === 0 ? "disabled" : ""} aria-label="Move ${esc(f.name)} earlier">↑</button>
          <button class="ghost tiny" data-mv="1" ${i === list.length - 1 ? "disabled" : ""} aria-label="Move ${esc(f.name)} later">↓</button></li>`).join("")}</ol>
      <label class="combine-name">Name <input type="text" id="combineName" maxlength="60" placeholder="${esc(list[0].name.replace(/\.[^.]+$/, ""))} + ${list.length - 1} more"></label>
      <div class="foot"><button class="btn small light" data-close>Cancel</button><span class="spacer"></span>
        <button class="btn small light" id="clipsSeparate">Make ${list.length} separate reels</button>
        <button class="btn small" id="clipsCombine">Combine into one reel</button></div>`;
    const box = $("#clipOrder");
    makeSortable(box, "li", "y", (ids) => { const name = $("#combineName").value; list = ids.map((i) => list[Number(i)]); render(); $("#combineName").value = name; });
    box.addEventListener("click", (e) => {
      const b = e.target.closest("[data-mv]"); if (!b) return;
      const i = Number(b.closest("li").dataset.id), j = i + Number(b.dataset.mv);
      const name = $("#combineName").value;
      [list[i], list[j]] = [list[j], list[i]]; render(); $("#combineName").value = name;
      $(`#clipOrder li[data-id="${j}"] [data-mv="${b.dataset.mv}"]`)?.focus();
    });
    $("#clipsSeparate").addEventListener("click", () => { closeModals(); uploadSeparately(list); });
    $("#clipsCombine").addEventListener("click", () => { const name = $("#combineName").value.trim(); closeModals(); uploadCombined(list, name); });
  };
  render();
  $("#sheetModal").classList.add("open");
  $("#clipsCombine").focus();
}

function uploadCombined(files, name) {
  const fd = new FormData();
  files.forEach((f) => fd.append("clips", f));
  fd.append("settings", JSON.stringify(S));
  if (name) fd.append("name", name);
  const tmp = { id: "upload-" + Date.now(), name: name || `${files.length} clips`, status: "uploading", stage: "Importing", progress: 0 };
  jobs.unshift(tmp); renderJobs();
  upload("/api/combined", fd, (p) => { tmp.progress = p; renderJobs(); })
    .then(() => toast(`Joining ${files.length} clips into one reel…`))
    .catch((err) => toast(errText(err)))
    .finally(() => { jobs = jobs.filter((j) => j !== tmp); poll(); });
}

function uploadClips(files) {
  files = [...files].filter((f) => f.type.startsWith("video/") || VIDEO_RE.test(f.name));
  if (!files.length) { toast("Those don't look like video files."); return; }
  if (files.length > 1) { askHowToUseClips(files); return; }
  uploadSeparately(files);
}
function uploadSeparately(files) {
  const fd = new FormData();
  files.forEach((f) => fd.append("files", f));
  fd.append("settings", JSON.stringify(S));
  const label = files.length === 1 ? files[0].name : `${files.length} clips`;
  const tmp = { id: "upload-" + Date.now(), name: label, status: "uploading", stage: "Importing", progress: 0 };
  jobs.unshift(tmp); renderJobs();
  upload("/api/jobs", fd, (p) => { tmp.progress = p; renderJobs(); })
    .then(() => { toast(files.length > 1 ? "Clips added. Editing one at a time." : "Editing your clip…"); })
    .catch((err) => toast(errText(err)))
    .finally(() => { jobs = jobs.filter((j) => j !== tmp); poll(); });
}
const drop = $("#drop");
let dragDepth = 0;
document.addEventListener("dragenter", (e) => { e.preventDefault(); dragDepth++; if ($("#main").dataset.tab === "reels") drop.classList.add("over"); });
document.addEventListener("dragover", (e) => e.preventDefault());
document.addEventListener("dragleave", () => { if (--dragDepth <= 0) { dragDepth = 0; drop.classList.remove("over"); } });
document.addEventListener("drop", (e) => {
  e.preventDefault(); dragDepth = 0; drop.classList.remove("over");
  if (!e.dataTransfer.files.length || document.querySelector(".tour, .ed")) return;
  const tab = $("#main").dataset.tab;
  if (tab === "vlog") vlogAddFiles(e.dataTransfer.files);
  else if (tab === "carousel") carAddPhotos(e.dataTransfer.files);
  else uploadClips(e.dataTransfer.files);
});
$("#fileInput").addEventListener("change", (e) => { uploadClips(e.target.files); e.target.value = ""; });

// ---------- vlog builder
let vVoice = null, vClips = [];
function renderVlog() {
  $("#voiceName").textContent = vVoice ? vVoice.name : "Audio or video, e.g. a voice memo";
  $("#voiceBtn").textContent = vVoice ? "Change" : "Choose voiceover";
  $("#vStep1").classList.toggle("done", !!vVoice); $("#vStep2").classList.toggle("done", vClips.length > 0);
  $("#clipList").innerHTML = vClips.map((f, i) => `<li><b>${i + 1}</b><span title="${esc(f.name)}">${esc(f.name)}</span>
    <button class="iconbtn" data-v="up" data-i="${i}" ${i === 0 ? "disabled" : ""} aria-label="Move ${esc(f.name)} up">↑</button>
    <button class="iconbtn" data-v="down" data-i="${i}" ${i === vClips.length - 1 ? "disabled" : ""} aria-label="Move ${esc(f.name)} down">↓</button>
    <button class="iconbtn" data-v="x" data-i="${i}" aria-label="Remove ${esc(f.name)}">×</button></li>`).join("");
  $("#clipsHint").hidden = vClips.length > 0;
  $("#makeVlog").disabled = !(vVoice && vClips.length);
}
function vlogAddFiles(files) {
  for (const f of files) {
    const isAudio = f.type.startsWith("audio/") || AUDIO_RE.test(f.name);
    const isVideo = f.type.startsWith("video/") || VIDEO_RE.test(f.name);
    if (isAudio) vVoice = f;
    else if (isVideo) vClips.push(f);
  }
  renderVlog();
}
$("#voiceBtn").addEventListener("click", () => $("#voiceInput").click());
$("#clipsBtn").addEventListener("click", () => $("#clipsInput").click());
$("#voiceInput").addEventListener("change", (e) => { if (e.target.files[0]) vVoice = e.target.files[0]; e.target.value = ""; renderVlog(); });
$("#clipsInput").addEventListener("change", (e) => { vClips.push(...e.target.files); e.target.value = ""; renderVlog(); });
$("#clipList").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-v]"); if (!b) return;
  const i = Number(b.dataset.i);
  if (b.dataset.v === "x") vClips.splice(i, 1);
  if (b.dataset.v === "up" && i > 0) [vClips[i - 1], vClips[i]] = [vClips[i], vClips[i - 1]];
  if (b.dataset.v === "down" && i < vClips.length - 1) [vClips[i + 1], vClips[i]] = [vClips[i], vClips[i + 1]];
  renderVlog();
});
$("#makeVlog").addEventListener("click", () => {
  if (!vVoice || !vClips.length) return;
  const fd = new FormData();
  fd.append("voice", vVoice); vClips.forEach((c) => fd.append("clips", c));
  fd.append("settings", JSON.stringify(S)); fd.append("name", $("#vlogName").value);
  const tmp = { id: "upload-" + Date.now(), name: $("#vlogName").value || vVoice.name, status: "uploading", stage: "Importing", progress: 0 };
  jobs.unshift(tmp); renderJobs();
  $("#makeVlog").disabled = true;
  upload("/api/vlogs", fd, (p) => { tmp.progress = p; renderJobs(); })
    .then(() => { toast("Making your vlog…"); vVoice = null; vClips = []; $("#vlogName").value = ""; renderVlog(); })
    .catch((err) => { toast(errText(err)); renderVlog(); })
    .finally(() => { jobs = jobs.filter((j) => j !== tmp); poll(); });
});

// ---------- reels list
const started = new Map();
function eta(j) {
  const now = Date.now(), st = started.get(j.id);
  if (!st || st.finished !== j.finished) { started.set(j.id, { t: now, p: j.progress, finished: j.finished }); return ""; }
  const dp = j.progress - st.p, dt = (now - st.t) / 1000;
  if (dp < 0.05 || dt < 6) return "";
  const left = (1 - j.progress) * dt / dp;
  return left < 50 ? ", less than a minute left" : `, about ${Math.round(left / 60)} min left`;
}
function plural(n, one, many) { return `${n} ${n === 1 ? one : many}`; }
function doneMeta(j) {
  const r = j.result;
  const bits = [`${fmt(r.source_duration)} → ${fmt(r.duration)}.`];
  const cut = [];
  if (r.retakes) cut.push(plural(r.retakes, "retake word", "retake words"));
  if (r.fillers) cut.push(plural(r.fillers, "um", "ums"));
  if (j.kind === "vlog" && r.shots) bits.push(`${r.shots} shots.`);
  else if (cut.length) bits.push(`Cut ${cut.join(" and ")}.`);
  if (j.elapsed) bits.push(`Took ${fmt(j.elapsed)}.`);
  if (r.hdr) bits.push("HDR colors converted.");
  if (!j.can_edit) bits.push("Original cleared, so it can't be re-edited.");
  return bits.join(" ");
}
function jobHTML(j) {
  const active = ["queued", "working", "uploading"].includes(j.status);
  let meta = j.stage || "", warn = "";
  if (j.status === "working") meta = `${j.stage}… ${Math.round(j.progress * 100)}%${eta(j)}`;
  if (j.status === "uploading") meta = `Importing… ${Math.round(j.progress * 100)}%`;
  if (j.status === "done" && j.result) {
    meta = doneMeta(j);
    if (j.result.over_target && j.max_length) warn = `Still longer than ${fmt(j.max_length)}. Open the editor and tap words to cut more.`;
  }
  const v = j.finished || 0;
  const thumb = j.status === "done" ? (j.result && j.result.has_cover
      ? `<button class="play" data-play="${j.id}?v=${v}" aria-label="Play ${esc(j.name)}"><img src="/media/${j.id}?kind=cover&v=${v}" alt=""></button>`
      : `<button class="play" data-play="${j.id}?v=${v}" aria-label="Play ${esc(j.name)}">▶</button>`)
    : `<span>${active ? "…" : ""}</span>`;
  let actions = "";
  if (j.status === "done") {
    const canEditor = j.kind !== "vlog" && (j.has_words || j.clips_count) && j.can_edit;
    actions = `
      <button class="btn small" data-act="photos" title="Adds the reel to the Photos app; with iCloud Photos it shows up on your iPhone">Add to Photos</button>
      ${canEditor ? `<button class="btn small light" data-act="editor" title="Timeline with a live preview: tap words to cut, drag to trim">Edit</button>` : ""}
      ${j.result && j.result.covers > 1 ? `<button class="btn small light" data-act="covers">Covers</button>` : ""}
      ${j.post_caption ? `<button class="btn small light" data-act="caption" title="${esc(j.post_caption.slice(0, 200))}">Copy caption</button>` : ""}
      <details class="more"><summary class="btn small light" aria-label="More actions for ${esc(j.name)}">More</summary><div class="menu">
        <a href="/media/${j.id}?download=1&v=${v}">Download video</a>
        <button data-act="reveal">Show in Finder</button>
        ${j.has_words ? `<button data-act="copy">Copy what I said</button>` : ""}
        ${j.can_edit ? `<button data-act="rerender">Re-render with the style selected now</button>` : ""}
        <button data-act="remove" class="danger">Remove from list</button>
      </div></details>`;
  } else if (j.status === "queued" || j.status === "working") actions = `<button class="ghost" data-act="cancel">Cancel</button>`;
  else if (j.status === "error" || j.status === "cancelled") actions = `${j.can_edit ? `<button class="btn small light" data-act="rerender">Try again</button>` : ""}${j.status === "error" ? `<button class="ghost" data-act="report" title="Save a problem report to send">Report</button>` : ""}<button class="ghost" data-act="remove">Remove</button>`;
  const tags = (j.kind === "vlog" ? `<span class="tag">vlog</span>` : "") + (j.clips_count ? `<span class="tag" title="Joined from ${j.clips_count} clips">${j.clips_count} clips</span>` : "") + (j.auto ? `<span class="tag" title="Picked up from your auto-edit folder">auto</span>` : "");
  return `<article class="job" data-id="${j.id}">
    <div class="thumb">${thumb}</div>
    <div><h3>${esc(j.name)}${tags}</h3><div class="meta">${esc(meta)}</div>
      ${warn ? `<div class="warn">${esc(warn)}</div>` : ""}
      ${active ? `<div class="bar"><i style="width:${Math.max(2, j.progress * 100)}%"></i></div>` : ""}
      ${j.status === "error" ? `<div class="err">${esc(j.error)}</div>` : ""}</div>
    <div class="actions">${actions}</div></article>`;
}
let lastSig = "";
const rowSig = new Map();
function renderJobs() {
  const sig = JSON.stringify(jobs);
  if (sig === lastSig) return; lastSig = sig;
  const box = $("#jobs");
  if (!jobs.length) { box.innerHTML = `<p class="empty">Nothing yet. Drop a clip above and your edited reel shows up here.</p>`; rowSig.clear(); updateTitle(); return; }
  box.querySelector(".empty")?.remove();
  const keep = new Set(jobs.map((j) => j.id));
  $$(".job", box).forEach((el) => { if (!keep.has(el.dataset.id)) { el.remove(); rowSig.delete(el.dataset.id); } });
  let prev = null;
  for (const j of jobs) {
    const s = JSON.stringify(j);
    let el = box.querySelector(`.job[data-id="${CSS.escape(j.id)}"]`);
    // don't swap a row out from under an open menu
    if (!el || (rowSig.get(j.id) !== s && !el.querySelector("details[open]"))) {
      const t = document.createElement("template"); t.innerHTML = jobHTML(j).trim();
      const fresh = t.content.firstElementChild;
      if (el) el.replaceWith(fresh); el = fresh;
      rowSig.set(j.id, s);
    }
    const want = prev ? prev.nextElementSibling : box.firstElementChild;
    if (want !== el) box.insertBefore(el, want);
    prev = el;
  }
  updateTitle();
}
function updateTitle() {
  const w = jobs.find((j) => j.status === "working");
  const waiting = jobs.filter((j) => j.status === "queued").length;
  document.title = w ? `${Math.round(w.progress * 100)}% editing${waiting ? ` (+${waiting})` : ""} · Reel Studio` : "Reel Studio";
}
document.addEventListener("click", (e) => { $$("details.more[open]").forEach((d) => { if (!d.contains(e.target)) d.removeAttribute("open"); }); });
$("#jobs").addEventListener("click", async (e) => {
  const v = e.target.closest("[data-play]");
  if (v) { const m = $("#modalVideo"); m.src = `/media/${v.dataset.play}`; $("#modal").classList.add("open"); m.play().catch(() => {}); return; }
  const b = e.target.closest("[data-act]"); if (!b) return;
  const id = b.closest(".job").dataset.id, act = b.dataset.act;
  b.closest("details")?.removeAttribute("open");
  const j = jobs.find((x) => x.id === id);
  try {
    if (act === "reveal") await api(`/api/jobs/${id}/reveal`, { method: "POST" });
    if (act === "photos") {
      b.disabled = true; b.textContent = "Adding…";
      try { await api(`/api/jobs/${id}/photos`, { method: "POST" }); b.textContent = "In Photos ✓"; toast("Added to Photos. With iCloud Photos on, it'll show up on your iPhone shortly."); }
      catch (err) { b.disabled = false; b.textContent = "Add to Photos"; toast(errText(err)); }
      return;
    }
    if (act === "copy") { await navigator.clipboard.writeText(j.transcript); toast("Copied. Paste it into your caption."); return; }
    if (act === "covers") return openCovers(j);
    if (act === "editor") return window.openEditor && openEditor(j);
    if (act === "report") return sendReport();
    if (act === "caption") { navigator.clipboard.writeText(j.post_caption || "").then(() => toast("Caption copied. Paste it into Instagram."), () => toast("Couldn't copy. Select the text in the caption file instead.")); return; }
    if (act === "cancel") await api(`/api/jobs/${id}/cancel`, { method: "POST" });
    if (act === "remove") await api(`/api/jobs/${id}`, { method: "DELETE" });
    if (act === "rerender") { await api(`/api/jobs/${id}/rerender`, { method: "POST", body: JSON.stringify({ settings: S }) }); toast("Re-editing with your current style…"); }
    poll();
  } catch (err) { toast(errText(err)); }
});
function closeModals() {
  $("#modalVideo").pause(); $("#modal").classList.remove("open"); $("#sheetModal").classList.remove("open");
}
$("#modal").addEventListener("click", (e) => { if (e.target.id === "modal") closeModals(); });
$("#sheetModal").addEventListener("click", (e) => { if (e.target.id === "sheetModal" || e.target.closest("[data-close]")) closeModals(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !document.querySelector(".ed")) closeModals(); });

// ---------- cover options
function openCovers(j) {
  const render = (j) => {
    const v = (j.finished || 0) + "-" + j.result.covers, n = j.result.covers, made = j.result.made_covers ?? n;
    const canFrame = j.kind !== "vlog" && j.can_edit;
    $("#sheet").innerHTML = `<h2>Cover options</h2>
      <p class="hint">Pick one, or make your own below. On Instagram: Edit cover, then “Add from camera roll”.</p>
      <div class="covers">${Array.from({ length: n }, (_, i) => `<figure>
        <img src="/media/${j.id}?kind=cover&i=${i}&v=${v}" alt="Cover option ${i + 1}" loading="lazy">
        <figcaption>${i < made ? `Option ${i + 1}` : `Yours`}<span>
          ${i >= made ? `<button class="ghost tiny" data-delcover="${i}" aria-label="Remove this cover">Remove</button>` : ""}
          <a class="btn small light" href="/media/${j.id}?kind=cover&i=${i}&download=1&v=${v}">Download</a></span></figcaption></figure>`).join("")}</div>
      <div class="cover-make">
        <h3>Make your own</h3>
        <label class="cover-style">Title <select id="coverStyle">
          <option value="plain">No title</option><option value="behind">Behind your head</option>
          <option value="box">Box</option><option value="bold">Bold</option></select></label>
        ${canFrame ? `<div class="frame-pick">
          <video id="coverVideo" src="/source/${j.id}" preload="metadata" muted playsinline controls></video>
          <div><p>Scrub to the moment you want, then:</p><button class="btn small" id="useFrame">Use this frame</button></div></div>` : ""}
        <label class="btn small light upload-cover">Upload a photo<input type="file" id="coverFile" accept="image/*" hidden></label>
      </div>
      <div class="foot"><button class="btn small light" data-close>Close</button><button class="btn small" id="coversToPhotos">Add all to Photos</button></div>`;
    const sel = $("#coverStyle"); try { sel.value = localStorage.getItem("rs-cover-style") || "plain"; } catch (_) {}
    sel.addEventListener("change", () => { try { localStorage.setItem("rs-cover-style", sel.value); } catch (_) {} });
    const done = (nj) => { const k = jobs.findIndex((x) => x.id === nj.id); if (k >= 0) jobs[k] = nj; render(nj); toast("Cover added."); };
    $("#useFrame")?.addEventListener("click", async (e) => {
      const b = e.target; b.disabled = true; b.textContent = "Making…";
      try { done(await api(`/api/jobs/${j.id}/covers/frame`, { method: "POST", body: JSON.stringify({ t: $("#coverVideo").currentTime, style: sel.value }) })); }
      catch (err) { toast(errText(err)); b.disabled = false; b.textContent = "Use this frame"; }
    });
    $("#coverFile").addEventListener("change", async (e) => {
      const f = e.target.files[0]; if (!f) return;
      const fd = new FormData(); fd.append("photo", f); fd.append("style", sel.value);
      try { done(await upload(`/api/jobs/${j.id}/covers/upload`, fd, () => {})); } catch (err) { toast(errText(err)); }
    });
    $("#sheet").querySelectorAll("[data-delcover]").forEach((b) => b.addEventListener("click", async () => {
      try { const nj = await api(`/api/jobs/${j.id}/covers/${b.dataset.delcover}`, { method: "DELETE" }); const k = jobs.findIndex((x) => x.id === nj.id); if (k >= 0) jobs[k] = nj; render(nj); }
      catch (err) { toast(errText(err)); }
    }));
    $("#coversToPhotos").addEventListener("click", async (e) => {
      const b = e.target; b.disabled = true; b.textContent = "Adding…";
      try { await api(`/api/jobs/${j.id}/photos?what=covers`, { method: "POST" }); b.textContent = "In Photos ✓"; }
      catch (err) { b.disabled = false; b.textContent = "Add all to Photos"; toast(errText(err)); }
    });
  };
  render(j);
  $("#sheetModal").classList.add("open");
}

let pollTimer;
async function poll() {
  clearTimeout(pollTimer);
  try {
    const server = await api("/api/jobs");
    const uploading = jobs.filter((j) => j.status === "uploading");
    jobs = [...uploading, ...server];
    renderJobs();
  } catch (e) { /* server restarting */ }
  const busy = jobs.some((j) => ["queued", "working", "uploading"].includes(j.status));
  pollTimer = setTimeout(poll, busy ? 900 : 4000);
}

// ---------- controls
$("#styles").addEventListener("click", (e) => { const b = e.target.closest("button[data-v]"); if (!b) return; S.caption_style = b.dataset.v; syncSeg("styles", "caption_style"); save(); });
$("#swatches").addEventListener("click", (e) => { const b = e.target.closest("button[data-v]"); if (!b) return; S.accent = b.dataset.v; syncSeg("swatches", "accent"); $("#customColor").value = S.accent; save(); });
$("#customColor").addEventListener("input", (e) => { S.accent = e.target.value.toUpperCase(); syncSeg("swatches", "accent"); save(); });
$("#font").addEventListener("change", (e) => { S.caption_font = e.target.value; save(); });
$("#hookFont").addEventListener("change", (e) => { S.hook_font = e.target.value; save(); });
$("#language").addEventListener("change", (e) => { S.language = e.target.value; $("#langHint").hidden = S.language === "en"; save(); });
$("#musicVol").addEventListener("input", (e) => { S.music_volume = parseFloat(e.target.value); save(); });
[["position", "caption_position"], ["cut", "cut"], ["frame", "frame"], ["looks", "look"], ["quality", "quality"],
 ["capsize", "caption_size"], ["emphasis", "emphasis"], ["hookStyle", "hook_style"]].forEach(([id, k]) => bindSeg(id, k));
bindSeg("maxLength", "max_length", true);
$("#hookStyle").addEventListener("click", () => { $("#hookFontRow").hidden = S.hook_style !== "behind"; });
$("#frame").addEventListener("click", () => { $("#faceRow").hidden = S.frame === "blur"; });
bindCheck("face", "face_follow"); bindCheck("fillers", "remove_fillers"); bindCheck("retakes", "remove_retakes");
bindCheck("zoom", "zoom"); bindCheck("denoise", "denoise"); bindCheck("sounds", "sounds"); bindCheck("breaths", "remove_breaths");
bindText("hookInput", "hook_text"); bindText("customWords", "custom_words"); bindText("handleInput", "handle");
$("#musicBtn").addEventListener("click", () => $("#musicInput").click());
$("#musicInput").addEventListener("change", async (e) => {
  const f = e.target.files[0]; if (!f) return;
  const fd = new FormData(); fd.append("file", f);
  try { S = await api("/api/music", { method: "POST", body: fd }); syncAll(); toast("Music added."); }
  catch (err) { toast("Couldn't add that music file."); }
  e.target.value = "";
});
$("#musicRemove").addEventListener("click", async () => { S = await api("/api/music", { method: "DELETE" }); syncAll(); });
$("#resetBtn").addEventListener("click", async () => { S = await api("/api/settings/reset", { method: "POST" }); syncAll(); toast("Style reset to defaults."); });
$("#tourBtn").addEventListener("click", () => { $("#helpMenu").removeAttribute("open"); window.startTour && startTour(); });
$("#reportBtn").addEventListener("click", () => { $("#helpMenu").removeAttribute("open"); sendReport(); });
document.addEventListener("click", (e) => { if (!e.target.closest("#helpMenu")) $("#helpMenu").removeAttribute("open"); });

// ---------- problem report: logs + settings in one zip, to text to whoever looks after the app
async function sendReport() {
  toast("Making a problem report…");
  try {
    const r = await api("/api/report", { method: "POST" });
    $("#sheet").innerHTML = `<h2>Problem report saved</h2>
      <p>It's in your <b>${esc(r.folder)}</b> folder as <b>${esc(r.name)}</b>. Text or email it to whoever gave you Reel Studio, with a line about what went wrong.</p>
      <p class="hint">It has the app's logs, your settings and a list of your reels with any errors. It doesn't include your videos or anything you said in them.</p>
      <div class="foot"><span class="spacer"></span><button class="btn small" data-close>Done</button></div>`;
    $("#sheetModal").classList.add("open");
  } catch (err) { toast(errText(err)); }
}
window.sendReport = sendReport;

// ---------- Instagram safe zone overlay (shared by the main preview and the editor)
const SAFE_ZONE_HTML = `<div class="safezone" aria-hidden="true">
  <div class="sz sz-top"><span>Instagram's top bar</span></div>
  <div class="sz sz-right"><span>Buttons</span></div>
  <div class="sz sz-bottom"><span>Name, caption and sound</span></div></div>`;
window.SAFE_ZONE_HTML = SAFE_ZONE_HTML;
function setSafe(on) {
  document.body.classList.toggle("show-safe", on);
  $$("[data-safe-toggle]").forEach((b) => { b.setAttribute("aria-pressed", String(on)); b.textContent = on ? "Hide what Instagram covers" : "Show what Instagram covers"; });
  try { localStorage.setItem("rs-safe", on ? "1" : ""); } catch (_) {}
}
window.setSafe = setSafe;
document.addEventListener("click", (e) => { if (e.target.closest("[data-safe-toggle]")) setSafe(!document.body.classList.contains("show-safe")); });
$("#screen").insertAdjacentHTML("beforeend", SAFE_ZONE_HTML);
try { setSafe(localStorage.getItem("rs-safe") === "1"); } catch (_) { setSafe(false); }
document.addEventListener("keydown", (e) => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "o" && !document.querySelector(".tour, .ed")) {
    e.preventDefault();
    const tab = $("#main").dataset.tab;
    (tab === "vlog" ? $("#clipsInput") : tab === "carousel" ? $("#carPhotoInput") : $("#fileInput")).click();
  }
});
$("#openFolder").addEventListener("click", () => api("/api/open-output", { method: "POST" }));
$("#folderBtn").addEventListener("click", async () => { const r = await api("/api/choose-output", { method: "POST" }); if (r.ok) { S = r.settings; syncAll(); toast("Reels will save there from now on."); } });
$("#quitBtn").addEventListener("click", async () => {
  if (jobs.some((j) => ["queued", "working", "uploading"].includes(j.status)) && !confirm("Something is still being edited. Quit anyway?")) return;
  await api("/api/quit", { method: "POST" }).catch(() => {});
  document.body.innerHTML = `<main style="display:block;text-align:center;padding-top:20vh"><div class="brand" style="justify-content:center">Reel Studio closed</div><p style="color:var(--muted)">Open the app again whenever you have new clips.</p></main>`;
});

// ---------- updates
let bootStarted = null, updating = false, updateDismissed = "";
const UPD = { current: "" };
function showUpdate(u) {
  $("#verBtn").textContent = u.current ? `v${u.current}` : "";
  $("#verBtn").classList.toggle("has-update", u.state === "ready");
  $("#verBtn").title = u.state === "ready" ? `Version ${u.ready} is ready to install` : "Check for updates";
  const show = u.state === "ready" && u.can_restart && updateDismissed !== u.ready && !updating;
  $("#updateBar").hidden = !show;
  if (show) {
    $("#updateTitle").textContent = `Reel Studio ${u.ready} is ready`;
    $("#updateNotes").textContent = u.notes || "";
  }
}
async function loadUpdate() { try { const u = await api("/api/update"); Object.assign(UPD, u); showUpdate(u); return u; } catch (_) { return null; } }
async function restartForUpdate() {
  if (jobs.some((j) => ["queued", "working", "uploading"].includes(j.status))) {
    toast("Reel Studio will update once your reels finish."); return;
  }
  try { await api("/api/update/apply", { method: "POST" }); }
  catch (err) { toast(errText(err)); return; }
  updating = true; $("#updateBar").hidden = true; $("#updating").classList.add("open");
  const t0 = Date.now();
  const wait = async () => {
    try {
      const r = await (await fetch("/api/ping", { cache: "no-store" })).json();
      if (r.started !== bootStarted) { location.reload(); return; }
    } catch (_) {}
    if (Date.now() - t0 > 90000) {
      $("#updatingTitle").textContent = "This is taking longer than usual";
      $("#updatingText").textContent = "Quit Reel Studio from the Dock if it's still open, then open it again.";
      return;
    }
    setTimeout(wait, 700);
  };
  setTimeout(wait, 1200);
}
$("#updateNow").addEventListener("click", restartForUpdate);
$("#updateLater").addEventListener("click", () => { updateDismissed = UPD.ready; $("#updateBar").hidden = true; toast("It'll install by itself next time Reel Studio starts."); });
$("#verBtn").addEventListener("click", async () => {
  if (UPD.state === "ready") { updateDismissed = ""; showUpdate(UPD); return; }
  toast("Checking for updates…");
  await api("/api/update/check", { method: "POST" }).catch(() => {});
  let u = null;
  for (let i = 0; i < 40; i++) {
    await new Promise((r) => setTimeout(r, 600));
    u = await loadUpdate();
    if (u && !["checking", "idle"].includes(u.state)) break;
  }
  if (!u) return;
  if (u.state === "current") toast(`You're on the newest version (${u.current}).`);
  else if (u.state === "downloading" || u.state === "installing") toast(`Downloading version ${u.latest}. It'll be ready in a minute.`);
  else if (u.state === "error") toast(u.error || "Couldn't check for updates.");
});
async function heartbeat() {
  try {
    const r = await (await fetch("/api/ping", { cache: "no-store" })).json();
    if (bootStarted === null) bootStarted = r.started;
    else if (r.started !== bootStarted && !updating) { location.reload(); return; }  // the app restarted (updated) in the background
    if ((r.update || null) !== (UPD.state === "ready" ? UPD.ready : null)) loadUpdate();
  } catch (_) {}
}
heartbeat(); loadUpdate();
setInterval(heartbeat, 20000);
setInterval(loadUpdate, 5 * 60 * 1000);

// ---------- saved styles
const STYLE_KEYS = ["caption_style", "caption_font", "accent", "caption_position", "caption_size", "emphasis", "cut",
  "remove_fillers", "remove_breaths", "remove_retakes", "zoom", "denoise", "frame", "face_follow", "look", "quality", "music_path",
  "music_name", "music_volume", "sounds", "hook_style", "hook_font", "max_length"];
function sameStyle(p) { return STYLE_KEYS.every((k) => !(k in p.settings) || JSON.stringify(p.settings[k]) === JSON.stringify(S[k])); }
function renderPresets() {
  const box = $("#presetChips"); if (!box) return;
  if (!presets.length) { box.innerHTML = `<span class="none">None yet. Set things up below, then save it as a style like “Nail tips”.</span>`; return; }
  box.innerHTML = presets.map((p) => `<span class="chip" aria-current="${sameStyle(p)}"><button data-apply="${esc(p.name)}" title="Use this style">${esc(p.name)}</button><button class="x" data-del="${esc(p.name)}" aria-label="Delete ${esc(p.name)}" title="Delete this style">×</button></span>`).join(" ");
}
$("#presets").addEventListener("click", async (e) => {
  const a = e.target.closest("[data-apply]"), d = e.target.closest("[data-del]");
  try {
    if (a) { S = await api("/api/presets/apply", { method: "POST", body: JSON.stringify({ name: a.dataset.apply }) }); syncAll(); toast(`Using “${a.dataset.apply}”.`); }
    if (d) { if (!confirm(`Delete the style “${d.dataset.del}”?`)) return; presets = await api("/api/presets/delete", { method: "POST", body: JSON.stringify({ name: d.dataset.del }) }); renderPresets(); }
  } catch (err) { toast(errText(err)); }
});
$("#savePreset").addEventListener("click", () => {
  const btn = $("#savePreset");
  const form = document.createElement("form");
  form.innerHTML = `<input type="text" maxlength="30" placeholder="Style name" aria-label="Style name" required><button class="btn small">Save</button><button type="button" class="ghost">Cancel</button>`;
  btn.replaceWith(form); form.querySelector("input").focus();
  const done = () => form.replaceWith(btn);
  form.querySelector(".ghost").addEventListener("click", done);
  form.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); done(); } });
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = form.querySelector("input").value.trim(); if (!name) return;
    try { presets = await api("/api/presets", { method: "POST", body: JSON.stringify({ name, settings: S }) }); toast(`Saved “${name}”.`); }
    catch (err) { toast(errText(err)); }
    done(); renderPresets();
  });
});

// ---------- auto-edit folder
function renderWatch() {
  const box = $("#watchBox"); if (!box) return;
  const name = (S.watch_dir || "").split("/").filter(Boolean).slice(-2).join("/");
  box.innerHTML = S.watch_on && S.watch_dir
    ? `<div><b>Auto-edit folder is on:</b> ${esc(name)}</div>
       <p class="hint">Videos you put in this folder get edited with the style that's selected when they arrive, then the originals move to its “Done” folder. Works while Reel Studio is open.</p>
       <div class="row"><button class="btn small light" data-w="open">Open folder</button><button class="btn small light" data-w="choose">Change</button><button class="ghost" data-w="off">Turn off</button></div>`
    : `<div><b>Auto-edit folder</b></div>
       <p class="hint">Film a batch, drop the clips in a folder at night, and wake up to finished reels.</p>
       <div class="row"><button class="btn small light" data-w="default">Set up a “To Edit” folder</button><button class="linkish" data-w="choose">or pick a folder</button></div>`;
}
$("#watchBox").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-w]"); if (!b) return;
  try {
    if (b.dataset.w === "open") return api("/api/watch/open", { method: "POST" });
    if (b.dataset.w === "off") { S.watch_on = false; save(); renderWatch(); toast("Auto-edit folder turned off."); return; }
    const r = await api(b.dataset.w === "default" ? "/api/watch/default" : "/api/watch/choose", { method: "POST" });
    if (r.ok) { S = r.settings; syncAll(); toast("Auto-edit is on. Drop clips into that folder."); }
  } catch (err) { toast(errText(err)); }
});

// ---------- carousels
let carPhotos = [];   // {file, url, slot}
let carTheme = "light";
function carSlideCount() { return ($("#carSlides").value.trim() ? $("#carSlides").value.trim().split(/\n\s*\n/).filter((b) => b.trim()).length : 0); }
function renderCarPhotos() {
  const n = carSlideCount();
  const opts = (sel) => [`<option value="0" ${sel === 0 ? "selected" : ""}>Cover</option>`]
    .concat(Array.from({ length: n }, (_, i) => `<option value="${i + 1}" ${sel === i + 1 ? "selected" : ""}>Slide ${i + 2}</option>`)).join("");
  $("#carPhotos").innerHTML = carPhotos.map((p, i) => `<div class="photo"><img src="${p.url}" alt="">
    <select data-i="${i}" aria-label="Where photo ${i + 1} goes">${opts(p.slot)}</select>
    <button type="button" class="iconbtn" data-x="${i}" aria-label="Remove photo ${i + 1}">×</button></div>`).join("");
}
function carAddPhotos(files) {
  for (const f of files) {
    if (!f.type.startsWith("image/")) continue;
    const used = new Set(carPhotos.map((p) => p.slot));
    let slot = 0; while (used.has(slot) && slot <= carSlideCount()) slot++;
    carPhotos.push({ file: f, url: URL.createObjectURL(f), slot: Math.min(slot, carSlideCount()) });
  }
  renderCarPhotos();
}
$("#carPhotoBtn").addEventListener("click", () => $("#carPhotoInput").click());
$("#carPhotoInput").addEventListener("change", (e) => { carAddPhotos(e.target.files); e.target.value = ""; });
$("#carSlides").addEventListener("input", () => { clearTimeout(window._cs); window._cs = setTimeout(renderCarPhotos, 300); });
$("#carPhotos").addEventListener("change", (e) => { const s = e.target.closest("select"); if (s) carPhotos[Number(s.dataset.i)].slot = Number(s.value); });
$("#carPhotos").addEventListener("click", (e) => { const x = e.target.closest("[data-x]"); if (x) { URL.revokeObjectURL(carPhotos[Number(x.dataset.x)].url); carPhotos.splice(Number(x.dataset.x), 1); renderCarPhotos(); } });
$("#carTheme").addEventListener("click", (e) => { const b = e.target.closest("button[data-v]"); if (!b) return; carTheme = b.dataset.v; $$("#carTheme button").forEach((x) => x.setAttribute("aria-pressed", String(x === b))); });
$("#carForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const spec = { title: $("#carTitle").value, slides: $("#carSlides").value, cta: $("#carCta").value, theme: carTheme,
    title_font: $("#carFont").value, photo_slots: carPhotos.map((p) => p.slot) };
  if (!spec.title.trim() && !spec.slides.trim()) { toast("Write a title or some slide text first."); $("#carTitle").focus(); return; }
  const fd = new FormData(); fd.append("spec", JSON.stringify(spec)); carPhotos.forEach((p) => fd.append("photos", p.file));
  const b = $("#carMake"); b.disabled = true; b.textContent = "Making…";
  try { const c = await upload("/api/carousels", fd); showCarousel(c); loadCarousels(); toast(`Saved ${c.count} slides.`); }
  catch (err) { toast(errText(err)); }
  finally { b.disabled = false; b.textContent = "Make carousel"; }
});
function showCarousel(c) {
  const v = Math.round(c.created);
  $("#carView").innerHTML = `<div class="slides" tabindex="0" aria-label="Slides">${Array.from({ length: c.count }, (_, i) =>
      `<img src="/carousel/${c.id}/${i}?v=${v}" alt="Slide ${i + 1}">`).join("")}</div>
    <div class="row" style="margin-top:6px"><b style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(c.name)}</b>
      <button class="btn small" data-c="photos">Add to Photos</button>
      <a class="btn small light" href="/carousel/${c.id}/zip">Download all</a>
      <button class="btn small light" data-c="reveal">Show in Finder</button></div>`;
  $("#carView").dataset.id = c.id;
}
$("#carView").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-c]"); if (!b) return;
  const id = $("#carView").dataset.id;
  try {
    if (b.dataset.c === "reveal") await api(`/api/carousels/${id}/reveal`, { method: "POST" });
    if (b.dataset.c === "photos") { b.disabled = true; b.textContent = "Adding…"; await api(`/api/carousels/${id}/photos`, { method: "POST" }); b.textContent = "In Photos ✓"; }
  } catch (err) { b.disabled = false; b.textContent = "Add to Photos"; toast(errText(err)); }
});
async function loadCarousels() {
  try {
    const list = await api("/api/carousels");
    $("#carList").innerHTML = list.length ? `<h2>Recent carousels</h2>` + list.map((c) => `<div class="item">
      <img src="/carousel/${c.id}/0?v=${Math.round(c.created)}" alt=""><span>${esc(c.name)} <span class="hint">(${c.count} slides)</span></span>
      <button class="btn small light" data-open="${c.id}">Open</button><button class="iconbtn" data-del="${c.id}" aria-label="Remove ${esc(c.name)} from list">×</button></div>`).join("") : "";
    window._carousels = list;
  } catch (_) {}
}
$("#carList").addEventListener("click", async (e) => {
  const o = e.target.closest("[data-open]"), d = e.target.closest("[data-del]");
  if (o) showCarousel((window._carousels || []).find((c) => c.id === o.dataset.open));
  if (d) { await api(`/api/carousels/${d.dataset.del}`, { method: "DELETE" }).catch(() => {}); loadCarousels(); }
});

// ---------- start
(async function init() {
  S = await api("/api/settings");
  presets = await api("/api/presets").catch(() => []);
  let tab = "reels"; try { tab = localStorage.getItem("rs-tab") || "reels"; } catch (_) {}
  setTab(["reels", "vlog", "carousel"].includes(tab) ? tab : "reels");
  syncAll(); renderVlog(); poll(); fetch("/api/ping");
  if (!S.tour_done) setTimeout(() => window.startTour && startTour(), 400);
})();
