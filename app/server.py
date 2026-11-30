"""Reel Studio local app server. Runs on 127.0.0.1 only; the UI opens in the browser."""
from __future__ import annotations

import difflib
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
import webbrowser

from flask import Flask, abort, jsonify, request, send_file, send_from_directory

import carousel
import engine
import updater
from captions import Word

HERE = os.path.dirname(os.path.abspath(__file__))
try:
    with open(os.path.join(HERE, "VERSION")) as _f:
        VERSION = _f.read().strip()
except OSError:
    VERSION = "dev"
HOME = engine.HOME
UPLOADS = os.path.join(HOME, "uploads")
MUSIC = os.path.join(HOME, "music")
SETTINGS_FILE = os.path.join(HOME, "settings.json")
JOBS_FILE = os.path.join(HOME, "jobs.json")
PRESETS_FILE = os.path.join(HOME, "presets.json")
CAROUSELS_FILE = os.path.join(HOME, "carousels.json")
VIDEO_EXTS = {".mov", ".mp4", ".m4v", ".avi", ".mkv", ".webm", ".mts", ".hevc"}
KEEP_SOURCES_DAYS = 14   # originals are kept this long so reels can still be re-edited
MAX_HISTORY = 60
for d in (HOME, UPLOADS, MUSIC):
    os.makedirs(d, exist_ok=True)

DEFAULT_OUT = os.path.join(os.path.expanduser("~"), "Movies", "Reel Studio")

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = None

jobs: dict[str, dict] = {}
order: list[str] = []
q: "queue.Queue[str]" = queue.Queue()
lock = threading.Lock()
last_ping = time.time()
STARTED = time.time()


# ---------------------------------------------------------------- settings

APP_KEYS = {"output_dir": DEFAULT_OUT, "music_name": "", "tour_done": False, "watch_dir": "", "watch_on": False}
# what a saved style remembers
STYLE_KEYS = ("caption_style", "caption_font", "accent", "caption_position", "caption_size", "emphasis", "cut",
              "remove_fillers", "remove_breaths", "remove_retakes", "zoom", "denoise", "frame", "face_follow", "look",
              "quality", "music_path", "music_name", "music_volume", "sounds", "hook_style", "hook_font", "max_length")
# kept when the person resets their style
PERSONAL_KEYS = ("output_dir", "music_path", "music_name", "music_volume", "handle", "custom_words",
                 "language", "tour_done", "watch_dir", "watch_on")


def load_settings():
    s = dict(engine.DEFAULTS)
    s.update(APP_KEYS)
    try:
        with open(SETTINGS_FILE) as f:
            s.update(json.load(f))
    except Exception:
        pass
    if s.get("music_path") and not os.path.exists(s["music_path"]):
        s["music_path"], s["music_name"] = "", ""
    return s


def save_settings(s):
    keep = {k: s[k] for k in list(engine.DEFAULTS) + list(APP_KEYS) if k in s}
    with open(SETTINGS_FILE, "w") as f:
        json.dump(keep, f, indent=2)


def clean_settings(raw):
    s = load_settings()
    for k, v in (raw or {}).items():
        if k in s:
            s[k] = v
    if s["cut"] not in engine.CUT_PRESETS:
        s["cut"] = "tight"
    if s["caption_style"] not in ("pop", "clean", "boxed", "none"):
        s["caption_style"] = "pop"
    if s["look"] not in engine.LOOKS:
        s["look"] = "natural"
    if not re.fullmatch(r"#?[0-9a-fA-F]{6}", str(s.get("accent", ""))):
        s["accent"] = "#FFE14D"
    s["hook_text"] = str(s.get("hook_text") or "")[:120]
    s["custom_words"] = str(s.get("custom_words") or "")[:400]
    s["handle"] = str(s.get("handle") or "").strip()[:40]
    s["tour_done"] = bool(s.get("tour_done"))
    mp = s.get("music_path") or ""
    if mp and (os.path.dirname(os.path.abspath(mp)) != os.path.abspath(MUSIC) or not os.path.exists(mp)):
        s["music_path"], s["music_name"] = "", ""
    elif mp:
        s["music_name"] = os.path.basename(mp)
    if s.get("emphasis") not in ("off", "words", "emoji"):
        s["emphasis"] = "words"
    for k in ("face_follow", "watch_on", "zoom", "denoise", "remove_fillers", "remove_breaths", "remove_retakes", "sounds"):
        s[k] = bool(s.get(k))
    if s.get("hook_style") not in ("behind", "box", "bold"):
        s["hook_style"] = "behind"
    if s.get("hook_font") not in ("Instrument Serif", "Instrument Serif Italic", "Playfair Display"):
        s["hook_font"] = "Instrument Serif"
    if s.get("caption_font") not in engine.cap.FONTS:
        s["caption_font"] = "Montserrat"
    try:
        s["max_length"] = max(0, min(600, int(float(s.get("max_length") or 0))))
    except (TypeError, ValueError):
        s["max_length"] = 60
    if s.get("caption_size") not in ("s", "m", "l"):
        s["caption_size"] = "m"
    try:
        s["music_volume"] = max(0.0, min(1.0, float(s.get("music_volume"))))
    except (TypeError, ValueError):
        s["music_volume"] = 0.12
    return s


# ---------------------------------------------------------------- jobs

def public(job):
    j = {k: job.get(k) for k in ("id", "name", "status", "stage", "progress", "error", "created",
                                  "finished", "elapsed")}
    r = job.get("result") or {}
    if r:
        j["result"] = {
            "duration": round(r.get("duration", 0), 1),
            "source_duration": round(r.get("source_duration", 0), 1),
            "cuts": r.get("cuts", 0),
            "file": os.path.basename(r.get("output", "")),
            "has_srt": bool(r.get("srt")),
            "has_cover": bool(r.get("cover")),
            "covers": len(all_covers(job)), "made_covers": len(r.get("covers") or []),
            "hdr": bool(r.get("hdr")),
            "over_target": bool(r.get("over_target")),
            "tightened": r.get("tightened"),
            "retakes": r.get("retakes", 0),
            "fillers": r.get("fillers", 0),
            "shots": r.get("shots", 0),
            "behind": bool(r.get("behind")),
        }
    j["kind"] = job.get("kind", "reel")
    j["has_words"] = bool(job.get("words"))
    j["transcript"] = display_transcript(job)
    j["edited"] = bool(job.get("edits") or job.get("fixed") or job.get("edited_text"))
    j["can_edit"] = sources_exist(job)
    j["auto"] = job.get("owned") is False
    j["max_length"] = (job.get("settings") or {}).get("max_length", 0)
    j["clips_count"] = len(job.get("parts") or [])
    j["post_caption"] = job.get("post_caption") or ""
    return j


def sources_exist(job):
    if job.get("parts"):
        # the joined file can always be rebuilt from the evened-out clips (or the originals, before that)
        return all((p_.get("norm") and os.path.exists(p_["norm"])) or (p_.get("src") and os.path.exists(p_["src"]))
                   for p_ in parts_on(job))
    srcs = [job.get("src")] + list(job.get("clips") or [])
    return all(p and os.path.exists(p) for p in srcs)


SAVED_FIELDS = ("id", "kind", "name", "src", "clips", "owned", "watch", "settings", "status", "stage", "progress",
                "error", "created", "finished", "elapsed", "result", "words", "edited_text", "edits", "fixed",
                "parts", "canvas", "src_duration", "arranged", "my_covers", "overlays", "post_caption")


def save_jobs():
    """Keep the reels list across restarts."""
    try:
        with lock:
            data = [{k: jobs[i].get(k) for k in SAVED_FIELDS} for i in order[:MAX_HISTORY] if i in jobs]
        tmp = JOBS_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, JOBS_FILE)
    except Exception as e:
        log(f"couldn't save history: {e!r}")


def load_jobs():
    try:
        with open(JOBS_FILE) as f:
            data = json.load(f)
    except Exception:
        return
    for j in data:
        r = j.get("result") or {}
        if j.get("status") == "done" and not (r.get("output") and os.path.exists(r["output"])):
            continue  # the reel was deleted from the folder; drop it from the list
        if j.get("status") in ("queued", "working"):
            j.update(status="error", stage="Interrupted",
                     error="Reel Studio was closed before this finished. Click Try again.")
        j["cancel"] = threading.Event()
        jobs[j["id"]] = j
        order.append(j["id"])


def job_words(job):
    """The transcript with any spelling fixes from the editor applied."""
    fixed = {int(k): v for k, v in (job.get("fixed") or {}).items()}
    return [Word((" " + fixed[i]) if i in fixed else w[0], w[1], w[2]) for i, w in enumerate(job.get("words") or [])]


def display_transcript(job):
    """What's said in the finished reel (cut words left out). Cached: the list is polled every second."""
    if job.get("edited_text") is not None and not job.get("edits"):
        return job["edited_text"]
    if not job.get("words"):
        return ""
    st = job.get("settings") or {}
    key = json.dumps([len(job["words"]), st.get("remove_fillers"), st.get("remove_retakes", True),
                      job.get("edits"), job.get("fixed")], sort_keys=True, default=str)
    cached = job.get("_disp")
    if cached and cached[0] == key:
        return cached[1]
    ws = job_words(job)
    why = engine.drop_mask(ws, engine.settings_with_defaults(st), job.get("edits"))
    text = " ".join(w.text.strip() for w, y in zip(ws, why) if not y)
    job["_disp"] = (key, text)
    return text


def apply_edits(orig, edited_text):
    """Align an edited transcript back onto timed words (deleted words get cut from the video)."""
    a = [w[0].strip() for w in orig]
    b = edited_text.split()
    sm = difflib.SequenceMatcher(a=[x.lower().strip(".,!?") for x in a],
                                 b=[x.lower().strip(".,!?") for x in b], autojunk=False)
    out = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                o = orig[i1 + k]
                out.append(Word(" " + b[j1 + k], o[1], o[2]))
        elif tag == "replace":
            s, e = orig[i1][1], orig[i2 - 1][2]
            n = j2 - j1
            for k in range(n):
                out.append(Word(" " + b[j1 + k], s + (e - s) * k / n, s + (e - s) * (k + 1) / n))
        elif tag == "insert":
            if out:
                last = out[-1]
                out[-1] = Word(last.text + " " + " ".join(b[j1:j2]), last.s, last.e)
        # delete: dropped -> those moments get cut
    return out


def replace_previous(old, new):
    """A re-render replaces that clip's earlier files instead of piling up copies."""
    if not old:
        return new
    old_covers, new_covers = old.get("covers") or [], new.get("covers") or []
    for k, op in enumerate(old_covers):
        if k < len(new_covers) and os.path.exists(op) and os.path.dirname(op) == os.path.dirname(new_covers[k]):
            try:
                os.remove(op)
                os.replace(new_covers[k], op)
                new_covers[k] = op
            except OSError:
                pass
        elif os.path.exists(op):
            _rm(op)
    if new_covers:
        new["covers"], new["cover"] = new_covers, new_covers[0]
    for key in ("output", "srt", "transcript"):
        op, np_ = old.get(key), new.get(key)
        if op and os.path.exists(op) and os.path.dirname(op) == os.path.dirname(np_ or ""):
            try:
                os.remove(op)
                if np_:
                    os.replace(np_, op)
                    new[key] = op
            except OSError:
                pass
        elif op and os.path.exists(op) and not np_:
            _rm(op)
    return new


def worker():
    while True:
        jid = q.get()
        job = jobs.get(jid)
        if not job or job["status"] != "queued":
            continue  # cancelled, removed, or a duplicate queue entry
        job["status"], job["stage"], job["progress"] = "working", "Starting", 0.0
        started = time.time()

        def prog(label, frac):
            job["stage"], job["progress"] = label, round(frac, 4)

        try:
            s = job["settings"]
            words_override = None
            if job.get("words") is not None:
                if job.get("edited_text") is not None and not job.get("edits"):
                    words_override = apply_edits(job["words"], job["edited_text"])
                else:
                    words_override = job_words(job)

            def keep_words(ws):
                job["words"] = [[w.text, w.s, w.e] for w in ws]
                if job.get("parts"):
                    split_words_into_parts(job, job["words"])

            if job.get("parts"):
                prepare_combined(job, prog)
                outer = prog

                def prog(label, frac, outer=outer):  # the edit itself fills the rest of the bar
                    outer(label, 0.2 + 0.8 * frac)

            out_dir = s.get("output_dir") or DEFAULT_OUT
            if job.get("kind") == "vlog":
                res = engine.process_vlog(job["src"], job.get("clips") or [], out_dir, s, progress=prog,
                                          cancel=job["cancel"], words_override=words_override, name=job["name"],
                                          on_words=keep_words, edits=job.get("edits"))
            else:
                res = engine.process(job["src"], out_dir, s, progress=prog,
                                     cancel=job["cancel"], words_override=words_override, name=job["name"],
                                     on_words=keep_words, edits=job.get("edits"), overlays=job.get("overlays"))
            res = replace_previous(job.get("result"), res)
            job["result"] = res
            job["status"], job["stage"], job["progress"] = "done", "Done", 1.0
            notify("Your reel is ready", job["name"])
        except engine.Cancelled:
            job["status"], job["stage"] = "cancelled", "Cancelled"
        except Exception as e:  # noqa
            job["status"], job["stage"] = "error", "Something went wrong"
            msg = str(e)
            if msg.startswith("ffmpeg failed"):
                msg = "The video couldn't be processed. If it keeps happening, try exporting the clip again from Photos.\n\n" + msg
            if "faster_whisper" in msg or "huggingface" in msg.lower() or "connection" in msg.lower():
                msg = ("Couldn't load the speech model. Check your internet connection the first time you "
                       "edit (it downloads once), then try again.\n\n" + msg)
            job["error"] = msg[-1500:]
            log(f"job {jid} failed: {e!r}")
        finally:
            job["finished"] = time.time()
            job["elapsed"] = round(job["finished"] - started, 1)
            finish_watched(job)
            save_jobs()


def notify(title, msg):
    if not engine.IS_MAC or any(j["status"] in ("queued", "working") for j in jobs.values()):
        return  # one notification when the whole batch is finished
    esc = lambda x: str(x).replace("\\", "").replace('"', "'")
    subprocess.Popen(["osascript", "-e", f'display notification "{esc(msg)}" with title "{esc(title)}" sound name "Glass"'],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def log(msg):
    try:
        with open(os.path.join(HOME, "server.log"), "a") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass


UPD = updater.Updater(HOME, HERE, VERSION, log=lambda m: log(m))


# ---------------------------------------------------------------- routes

@app.before_request
def guard():
    host = (request.host or "").split(":")[0]
    if host not in ("127.0.0.1", "localhost"):
        abort(403)
    if request.method in ("POST", "PUT", "DELETE") and request.headers.get("X-Reel-Studio") != "1":
        abort(403)


_INDEX = None


@app.get("/")
def index():
    # stamp the version onto script/style links so an update never runs with old cached files
    global _INDEX
    if _INDEX is None:
        with open(os.path.join(HERE, "static", "index.html"), encoding="utf-8") as f:
            _INDEX = re.sub(r'(/static/[\w.-]+\.(?:js|css))"', rf'\1?v={VERSION}"', f.read())
    r = app.response_class(_INDEX, mimetype="text/html")
    r.headers["Cache-Control"] = "no-store"
    return r


@app.get("/static/<path:p>")
def static_files(p):
    return send_from_directory(os.path.join(HERE, "static"), p)


@app.get("/fonts/<path:p>")
def fonts(p):
    return send_from_directory(os.path.join(HERE, "fonts"), p)


@app.get("/api/ping")
def ping():
    global last_ping
    last_ping = time.time()
    return jsonify(ok=True, app="reelstudio", version=VERSION, started=STARTED,
                   update=UPD.ready_version if UPD.state == "ready" else None)


@app.get("/api/status")
def status():
    try:
        ff_ok = bool(engine.ffmpeg())
    except Exception:
        ff_ok = False
    model_ready = os.path.isdir(MODELS_DIR_FOR(engine.model_name(load_settings().get("language"))))
    return jsonify(version=VERSION, ffmpeg=ff_ok, model_ready=model_ready, mac=engine.IS_MAC)


def MODELS_DIR_FOR(name):
    return os.path.join(engine.MODELS_DIR, f"models--Systran--faster-whisper-{name}")


@app.get("/api/settings")
def get_settings():
    return jsonify(load_settings())


@app.post("/api/settings")
def post_settings():
    s = clean_settings(request.get_json(force=True, silent=True) or {})
    prev = load_settings()
    changed = {k: [prev.get(k), s.get(k)] for k in STYLE_KEYS if prev.get(k) != s.get(k) and k != "music_path"}
    if changed:
        learn("settings", changed=changed)
    save_settings(s)
    return jsonify(s)


def load_presets():
    try:
        with open(PRESETS_FILE) as f:
            data = json.load(f)
        return [p for p in data if isinstance(p, dict) and p.get("name")]
    except Exception:
        return []


def write_presets(ps):
    with open(PRESETS_FILE, "w") as f:
        json.dump(ps, f, indent=2)


@app.get("/api/presets")
def get_presets():
    return jsonify(load_presets())


@app.post("/api/presets")
def save_preset():
    body = request.get_json(force=True, silent=True) or {}
    name = re.sub(r"\s+", " ", str(body.get("name") or "")).strip()[:30]
    if not name:
        return jsonify(error="Give the style a name."), 400
    cur = clean_settings(body.get("settings") or {})
    save_settings(cur)
    ps = [p for p in load_presets() if p["name"].lower() != name.lower()]
    ps.append({"name": name, "settings": {k: cur[k] for k in STYLE_KEYS if k in cur}})
    write_presets(ps[-20:])
    return jsonify(load_presets())


@app.post("/api/presets/apply")
def apply_preset():
    name = str((request.get_json(force=True, silent=True) or {}).get("name") or "")
    p = next((p for p in load_presets() if p["name"] == name), None) or abort(404)
    s = load_settings()
    s.update(p["settings"])
    s = clean_settings(s)
    save_settings(s)
    return jsonify(s)


@app.post("/api/presets/delete")
def delete_preset():
    name = str((request.get_json(force=True, silent=True) or {}).get("name") or "")
    write_presets([p for p in load_presets() if p["name"] != name])
    return jsonify(load_presets())


# --- watch folder (auto-edit)

@app.post("/api/watch/choose")
def choose_watch():
    if not engine.IS_MAC:
        return jsonify(ok=False)
    r = subprocess.run(["osascript", "-e",
                        'POSIX path of (choose folder with prompt "Pick a folder. New videos you put in it get edited automatically.")'],
                       capture_output=True, text=True)
    path = r.stdout.strip().rstrip("/")
    if r.returncode != 0 or not path:
        return jsonify(ok=False)
    s = load_settings()
    s["watch_dir"], s["watch_on"] = path, True
    save_settings(s)
    return jsonify(ok=True, settings=s)


@app.post("/api/watch/default")
def default_watch():
    path = os.path.join(load_settings().get("output_dir") or DEFAULT_OUT, "To Edit")
    os.makedirs(path, exist_ok=True)
    s = load_settings()
    s["watch_dir"], s["watch_on"] = path, True
    save_settings(s)
    if engine.IS_MAC:
        subprocess.Popen(["open", path])
    return jsonify(ok=True, settings=s)


@app.post("/api/watch/open")
def open_watch():
    d = load_settings().get("watch_dir")
    if d and os.path.isdir(d) and engine.IS_MAC:
        subprocess.Popen(["open", d])
    return jsonify(ok=True)


def watcher():
    """Edit new videos dropped into the watch folder; move originals to a Done subfolder afterwards."""
    seen = {}  # path -> (size, mtime, first_seen)
    while True:
        time.sleep(4)
        try:
            s = load_settings()
            d = s.get("watch_dir")
            if not (s.get("watch_on") and d and os.path.isdir(d)):
                seen.clear()
                continue
            busy = {os.path.abspath(j["src"]) for j in jobs.values() if j.get("src")}
            now = time.time()
            for f in sorted(os.listdir(d)):
                p = os.path.abspath(os.path.join(d, f))
                if (f.startswith(".") or not os.path.isfile(p) or p in busy
                        or os.path.splitext(f)[1].lower() not in VIDEO_EXTS):
                    continue
                st = os.stat(p)
                prev = seen.get(p)
                if not prev or prev[:2] != (st.st_size, st.st_mtime):
                    seen[p] = (st.st_size, st.st_mtime, now)  # new or still being copied in
                    continue
                if now - st.st_mtime < 3 or st.st_size == 0:
                    continue
                seen.pop(p, None)
                add_job(p, s, owned=False, watch=True)
                log(f"watch folder: queued {f}")
        except Exception as e:
            log(f"watcher error: {e!r}")


def finish_watched(job):
    """Move a watched original into <watch>/Done so it isn't picked up again (and can still be re-edited)."""
    src = job.get("src")
    if not (job.get("watch") and src and os.path.exists(src)):
        return
    done_dir = os.path.join(os.path.dirname(src), "Done")
    try:
        os.makedirs(done_dir, exist_ok=True)
        dest = engine.unique_path(os.path.join(done_dir, os.path.basename(src)))
        shutil.move(src, dest)
        job["src"], job["watch"] = dest, False
    except OSError as e:
        log(f"couldn't move watched file: {e!r}")


@app.post("/api/settings/reset")
def reset_settings():
    old = load_settings()
    s = dict(engine.DEFAULTS)
    s.update(APP_KEYS)
    for k in PERSONAL_KEYS:
        s[k] = old.get(k, s.get(k))
    save_settings(s)
    return jsonify(s)


@app.post("/api/jobs/<jid>/photos")
def add_to_photos(jid):
    """Import the reel into the Photos app so it syncs to the iPhone through iCloud Photos."""
    job = jobs.get(jid) or abort(404)
    r = job.get("result") or {}
    if request.args.get("what") == "covers":
        paths = [p_ for p_ in all_covers(job) if os.path.exists(p_)]
    else:
        paths = [r.get("output")] if r.get("output") and os.path.exists(r["output"]) else []
    if not paths:
        abort(404)
    learn("added_to_photos", reel=job["name"], what=request.args.get("what") or "video")
    return _import_to_photos(paths)


def _import_to_photos(paths):
    if not engine.IS_MAC:
        return jsonify(ok=False, error="Only available on a Mac."), 400
    script = ('on run argv\n'
              '  set fs to {}\n'
              '  repeat with p in argv\n'
              '    set end of fs to (POSIX file (p as text))\n'
              '  end repeat\n'
              '  tell application "Photos" to import fs skip check duplicates true\n'
              'end run')
    try:
        r = subprocess.run(["osascript", "-e", script, *paths], capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        return jsonify(ok=False, error="Photos took too long to respond. Try again."), 500
    if r.returncode != 0:
        err = r.stderr.strip()
        if "-1743" in err or "Not authorized" in err:
            msg = ("Reel Studio isn't allowed to use Photos yet. Turn it on in System Settings > "
                   "Privacy & Security > Automation, then try again.")
        else:
            msg = "Photos couldn't import the reel."
        log(f"photos import failed: {err}")
        return jsonify(ok=False, error=msg), 500
    return jsonify(ok=True)


@app.post("/api/music")
def upload_music():
    f = request.files.get("file")
    if not f:
        abort(400)
    name = os.path.basename(f.filename or "music.mp3")
    path = os.path.join(MUSIC, name)
    f.save(path)
    s = load_settings()
    s["music_path"], s["music_name"] = path, name
    save_settings(s)
    return jsonify(s)


@app.get("/api/music/list")
def list_music():
    out = []
    for f in sorted(os.listdir(MUSIC)):
        if not f.startswith("."):
            out.append({"name": f, "path": os.path.join(MUSIC, f)})
    return jsonify(out)


@app.get("/music-file")
def music_file():
    name = os.path.basename(request.args.get("name", ""))
    p_ = os.path.join(MUSIC, name)
    if not name or not os.path.exists(p_):
        abort(404)
    return send_file(p_, conditional=True)


@app.delete("/api/music")
def remove_music():
    s = load_settings()
    s["music_path"], s["music_name"] = "", ""
    save_settings(s)
    return jsonify(s)


@app.post("/api/jobs")
def create_jobs():
    raw = {}
    try:
        raw = json.loads(request.form.get("settings") or "{}")
    except Exception:
        pass
    s = clean_settings(raw)
    save_settings(s)
    made = []
    for f in request.files.getlist("files"):
        jid = uuid.uuid4().hex[:10]
        fname = os.path.basename(f.filename or "clip.mp4")
        dest = os.path.join(UPLOADS, f"{jid}_{fname}")
        f.save(dest)
        made.append(public(add_job(dest, s, jid=jid, name=os.path.splitext(fname)[0], save=False)))
    save_jobs()
    return jsonify(made)


def add_job(src, s, jid=None, name=None, owned=True, watch=False, save=True, kind="reel", clips=None):
    jid = jid or uuid.uuid4().hex[:10]
    job = dict(id=jid, kind=kind, name=name or os.path.splitext(os.path.basename(src))[0], src=src,
               clips=clips or [], settings=dict(s), status="queued", stage="Waiting in line", progress=0.0,
               created=time.time(), cancel=threading.Event(), owned=owned, watch=watch)
    with lock:
        jobs[jid] = job
        order.insert(0, jid)
    q.put(jid)
    if save:
        save_jobs()
    return job


@app.post("/api/vlogs")
def create_vlog():
    """A voiceover plus clips (in order) -> one vlog-style reel."""
    try:
        raw = json.loads(request.form.get("settings") or "{}")
    except Exception:
        raw = {}
    s = clean_settings(raw)
    save_settings(s)
    voice = request.files.get("voice")
    clips = request.files.getlist("clips")
    if not voice or not clips:
        return jsonify(error="Add a voiceover and at least one clip."), 400
    jid = uuid.uuid4().hex[:10]
    vname = os.path.basename(voice.filename or "voiceover.m4a")
    vpath = os.path.join(UPLOADS, f"{jid}_voice_{vname}")
    voice.save(vpath)
    cpaths = []
    for k, c in enumerate(clips):
        cp = os.path.join(UPLOADS, f"{jid}_clip{k:02d}_{os.path.basename(c.filename or 'clip.mp4')}")
        c.save(cp)
        cpaths.append(cp)
    name = (request.form.get("name") or "").strip()[:60] or os.path.splitext(vname)[0]
    job = add_job(vpath, s, jid=jid, name=name, kind="vlog", clips=cpaths)
    return jsonify(public(job))


# ---------------------------------------------------------------- combined reels (several clips -> one reel)
# A combined job keeps every clip as its own "part": a copy evened out to a shared size (norm), its own words
# (times local to the clip) and its own editor cuts. The joined source file and the job's word list are built
# from the parts that are switched on, in their current order, so clips can be reordered or left out at any time
# without transcribing again.

def job_files(job):
    files = [job.get("src")] + list(job.get("clips") or [])
    for p_ in job.get("parts") or []:
        files += [p_.get("src"), p_.get("norm"), p_.get("thumb")]
    return [f for f in files if f]


def parts_on(job):
    return [p_ for p_ in job.get("parts") or [] if not p_.get("off")]


def part_bounds(job):
    """[(part, start, end, first_word_index)] for the clips that are on, in order."""
    out, t, wi = [], 0.0, 0
    for p_ in parts_on(job):
        out.append((p_, t, t + p_["dur"], wi))
        t += p_["dur"]
        wi += len(p_.get("words") or [])
    return out


def split_words_into_parts(job, words):
    """After the first transcription of the joined clips: give each clip its own words."""
    bounds = part_bounds(job)
    for p_, a, b, _ in bounds:
        p_["words"], p_["edits"] = [], {"drop": [], "keep": [], "fixed": {}}
    for w in words:
        text, s, e = w
        for p_, a, b, _ in bounds:
            if s < b - 1e-6 or p_ is bounds[-1][0]:
                p_["words"].append([text, round(max(0.0, s - a), 3), round(min(p_["dur"], max(e - a, s - a + 0.01)), 3)])
                break


def split_edits_into_parts(job, edits, fixed):
    """Global editor cuts (word numbers) -> each clip's own list, so they survive reordering."""
    for p_, a, b, wi in part_bounds(job):
        n = len(p_.get("words") or [])
        rng = range(wi, wi + n)
        p_["edits"] = {
            "drop": [i - wi for i in edits.get("drop", []) if i in rng],
            "keep": [i - wi for i in edits.get("keep", []) if i in rng],
            "fixed": {str(int(k) - wi): v for k, v in (fixed or {}).items() if int(k) in rng},
        }


def rebuild_from_parts(job):
    """The job's word list and editor cuts, from its clips' (in the current order)."""
    words, drop, keep, fixed = [], [], [], {}
    for p_, a, b, wi in part_bounds(job):
        for text, s, e in p_.get("words") or []:
            words.append([text, round(s + a, 3), round(e + a, 3)])
        pe = p_.get("edits") or {}
        drop += [i + wi for i in pe.get("drop", [])]
        keep += [i + wi for i in pe.get("keep", [])]
        fixed.update({str(int(k) + wi): v for k, v in (pe.get("fixed") or {}).items()})
    job["words"] = words
    job["edits"] = {"drop": sorted(drop), "keep": sorted(keep)}
    job["fixed"] = fixed
    job["src_duration"] = round(sum(p_["dur"] for p_ in parts_on(job)), 3)
    job["_disp"] = None


def prepare_combined(job, prog):
    """Even out any clips not done yet, then join the ones that are on. prog(label, 0..1)."""
    parts = job["parts"]
    todo = [p_ for p_ in parts if not (p_.get("norm") and os.path.exists(p_["norm"]))]
    if todo:
        infos = []
        for k, p_ in enumerate(parts):
            if p_.get("info"):
                infos.append(p_["info"])
                continue
            try:
                info = engine.probe(p_["src"])
            except engine.EditError as e:
                raise engine.EditError(f"Clip {k + 1} ({p_['name']}): {e}") from None
            p_["info"] = {k_: info[k_] for k_ in ("duration", "width", "height", "has_audio", "hdr")}
            infos.append(p_["info"])
        if not job.get("canvas"):
            W, H, _ = engine.clip_layout(infos, job["settings"].get("frame", "crop"))
            job["canvas"] = [W, H]
        W, H = job["canvas"]
        total = sum(p_["info"]["duration"] for p_ in todo) or 1
        done = 0.0
        for p_ in todo:
            if not p_.get("src") or not os.path.exists(p_["src"]):
                raise engine.EditError(f"The clip {p_['name']} has been cleared. Drop the clips in again.")
            portrait_canvas = H >= W
            info = p_["info"]
            if (info["height"] >= info["width"]) == portrait_canvas:
                blur = abs((info["width"] / info["height"]) / (W / H) - 1) > 0.45
            elif portrait_canvas:
                blur = job["settings"].get("frame") == "blur"
            else:
                blur = True
            norm = os.path.join(UPLOADS, f"{job['id']}_{p_['id']}.mkv")
            d = info["duration"]
            p_["dur"] = engine.normalize_clip(
                p_["src"], info, W, H, blur, norm, job["cancel"],
                lambda f, base=done, d=d: prog(f"Joining your clips ({len(parts)})", 0.2 * min(1, (base + f * d) / total)))
            p_["norm"] = norm
            done += d
            if job.get("owned", True):
                _rm(p_["src"])  # the evened-out copy is all that's needed from here on
                p_["src"] = None
    on = parts_on(job)
    if not on:
        raise engine.EditError("All the clips are switched off. Turn at least one back on.")
    if not (job.get("src") and os.path.exists(job["src"])):
        prog("Joining your clips", 0.2)
        engine.concat_parts([p_["norm"] for p_ in on], job["src"], job["cancel"])
    job["src_duration"] = round(sum(p_["dur"] for p_ in on), 3)


@app.post("/api/combined")
def create_combined():
    """Several clips (in order) -> one reel."""
    try:
        raw = json.loads(request.form.get("settings") or "{}")
    except Exception:
        raw = {}
    s = clean_settings(raw)
    save_settings(s)
    files = request.files.getlist("clips")
    if len(files) < 2:
        return jsonify(error="Add at least two clips to combine."), 400
    if len(files) > 40:
        return jsonify(error="That's a lot of clips. Combine up to 40 at a time."), 400
    jid = uuid.uuid4().hex[:10]
    parts = []
    for k, f in enumerate(files):
        fname = os.path.basename(f.filename or f"clip{k + 1}.mp4")
        dest = os.path.join(UPLOADS, f"{jid}_p{k:02d}_{fname}")
        f.save(dest)
        parts.append(dict(id=f"p{k:02d}", name=os.path.splitext(fname)[0][:60], src=dest, norm=None, dur=0.0,
                          words=None, edits={"drop": [], "keep": [], "fixed": {}}))
    name = (request.form.get("name") or "").strip()[:60] or f"{parts[0]['name']} + {len(parts) - 1} more"
    job = add_job(os.path.join(UPLOADS, f"{jid}_joined.mp4"), s, jid=jid, name=name, kind="reel", save=False)
    job["parts"] = parts
    save_jobs()
    return jsonify(public(job))


def public_parts(job):
    out = []
    for p_, a, b, wi in part_bounds(job):
        out.append(dict(id=p_["id"], name=p_["name"], start=round(a, 3), end=round(b, 3), off=False,
                        words=[wi, wi + len(p_.get("words") or [])]))
    for p_ in job.get("parts") or []:
        if p_.get("off"):
            out.append(dict(id=p_["id"], name=p_["name"], dur=round(p_.get("dur", 0), 3), off=True))
    return out


@app.get("/api/jobs/<jid>/parts/<pid>/thumb")
def part_thumb(jid, pid):
    job = jobs.get(jid) or abort(404)
    p_ = next((x for x in job.get("parts") or [] if x["id"] == pid), None) or abort(404)
    th = p_.get("thumb")
    if not (th and os.path.exists(th)):
        if not (p_.get("norm") and os.path.exists(p_["norm"])):
            abort(404)
        th = os.path.join(UPLOADS, f"{jid}_{pid}.jpg")
        # a little filmstrip: six frames from across the clip
        d = max(0.5, p_.get("dur", 1))
        subprocess.run([engine.ffmpeg(), "-y", "-v", "error", "-i", p_["norm"], "-frames:v", "1",
                        "-vf", f"fps={6 / d:.5f},scale=-2:150,tile=6x1", "-q:v", "5", th], capture_output=True)
        if not os.path.exists(th):
            abort(404)
        p_["thumb"] = th
    r = send_file(th, mimetype="image/jpeg")
    r.headers["Cache-Control"] = "max-age=3600"
    return r


@app.post("/api/jobs/<jid>/arrange")
def arrange(jid):
    """Reorder clips, or switch some off, from the editor. Keeps every cut made so far."""
    job = jobs.get(jid) or abort(404)
    if not job.get("parts"):
        return jsonify(error="This reel was made from a single clip."), 400
    if job["status"] in ("queued", "working"):
        return jsonify(error="Wait for this reel to finish, then rearrange it."), 409
    body = request.get_json(force=True, silent=True) or {}
    ids = [p_["id"] for p_ in job["parts"]]
    order_ = [i for i in body.get("order") or [] if i in ids]
    if sorted(order_) != sorted(ids):
        return jsonify(error="That arrangement doesn't match this reel's clips."), 400
    off = {i for i in body.get("off") or [] if i in ids}
    if len(off) == len(ids):
        return jsonify(error="Keep at least one clip in the reel."), 400
    missing = [p_["name"] for p_ in job["parts"] if p_["id"] not in off and not (p_.get("norm") and os.path.exists(p_["norm"]))]
    if missing:
        return jsonify(error="Some of the clips have been cleared, so this reel can't be rearranged any more."), 409
    edits, fixed = _clean_edits(body)
    split_edits_into_parts(job, edits, fixed)
    by_id = {p_["id"]: p_ for p_ in job["parts"]}
    job["parts"] = [by_id[i] for i in order_]
    for p_ in job["parts"]:
        p_["off"] = p_["id"] in off
    rebuild_from_parts(job)
    try:
        engine.concat_parts([p_["norm"] for p_ in parts_on(job)], job["src"])
    except Exception as e:
        log(f"arrange {jid} failed: {e!r}")
        return jsonify(error="Couldn't rearrange the clips. Try again."), 500
    job["arranged"] = job.get("arranged", 0) + 1
    save_jobs()
    settings = dict(job.get("settings") or {})
    settings.update({k: v for k, v in (body.get("settings") or {}).items() if k in STYLE_KEYS + ("hook_text",)})
    return jsonify(_editor_state(job, clean_settings(settings)))


# ---------------------------------------------------------------- covers you pick or upload

def all_covers(job):
    r = job.get("result") or {}
    made = r.get("covers") or ([r["cover"]] if r.get("cover") else [])
    return [p_ for p_ in made if p_] + [c["path"] for c in job.get("my_covers") or [] if os.path.exists(c["path"])]


def _cover_title(job):
    s = job.get("settings") or {}
    t = (s.get("hook_text") or "").strip()
    if not t and job.get("words"):
        import fx
        t = fx.auto_title([w for w in job_words(job)])
    return t


def _save_my_cover(job, img, how):
    import fx
    s = engine.settings_with_defaults(job.get("settings") or {})
    style = ((request.get_json(silent=True) or {}).get("style") if request.is_json else None) or request.values.get("style", "plain")
    if style not in ("plain", "behind", "box", "bold"):
        style = "plain"
    cover = fx.styled_cover(fx.fit_vertical(img), _cover_title(job) if style != "plain" else "", style, s)
    out = (job.get("result") or {}).get("output")
    folder = os.path.dirname(out) if out and os.path.isdir(os.path.dirname(out)) else UPLOADS
    stem = os.path.splitext(os.path.basename(out))[0].replace(" - reel", "") if out else job["name"]
    path = engine.unique_path(os.path.join(folder, f"{stem} - my cover.jpg"))
    cover.save(path, quality=92)
    job.setdefault("my_covers", []).append(dict(path=path, how=how, style=style))
    save_jobs()
    return jsonify(public(job))


@app.post("/api/jobs/<jid>/covers/frame")
def cover_from_frame(jid):
    """A cover from any moment of the original video (t in seconds of the source)."""
    from PIL import Image
    job = jobs.get(jid) or abort(404)
    if job.get("status") != "done":
        return jsonify(error="Wait for this reel to finish first."), 409
    src = job.get("src")
    if job.get("kind") == "vlog" or not (src and os.path.exists(src)):
        return jsonify(error="The original video has been cleared, so pick a cover by uploading a photo instead."), 409
    try:
        t = max(0.0, float((request.get_json(silent=True) or {}).get("t", request.values.get("t", 0))))
    except ValueError:
        t = 0.0
    info = engine.probe(src)
    t = min(t, max(0.0, info["duration"] - 0.05))
    vf = ",".join(x for x in (engine.hdr_filter(info.get("hdr")), "format=rgb24") if x)
    r = subprocess.run([engine.ffmpeg(), "-v", "error", "-ss", f"{t:.3f}", "-i", src, "-frames:v", "1", "-vf", vf,
                        "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True)
    if r.returncode != 0 or not r.stdout:
        return jsonify(error="Couldn't grab that frame. Try a slightly different moment."), 500
    import io
    return _save_my_cover(job, Image.open(io.BytesIO(r.stdout)), "frame")


@app.post("/api/jobs/<jid>/covers/upload")
def cover_upload(jid):
    from PIL import Image, ImageOps
    job = jobs.get(jid) or abort(404)
    f = request.files.get("photo")
    if not f:
        return jsonify(error="Choose a photo first."), 400
    try:
        img = ImageOps.exif_transpose(Image.open(f.stream))
        img.load()
    except Exception:
        return jsonify(error="That doesn't look like a photo Reel Studio can open. Try a JPG or PNG."), 400
    return _save_my_cover(job, img, "upload")


@app.delete("/api/jobs/<jid>/covers/<int:i>")
def cover_delete(jid, i):
    """Remove one of the covers you added (the five made for you stay)."""
    job = jobs.get(jid) or abort(404)
    made = len(all_covers(job)) - len([c for c in job.get("my_covers") or [] if os.path.exists(c["path"])])
    mine = [c for c in job.get("my_covers") or [] if os.path.exists(c["path"])]
    k = i - made
    if not (0 <= k < len(mine)):
        return jsonify(error="Only covers you added can be removed."), 400
    _rm(mine[k]["path"])
    job["my_covers"] = [c for c in job.get("my_covers") or [] if c is not mine[k]]
    save_jobs()
    return jsonify(public(job))


# ---------------------------------------------------------------- learning (for the Claude plugin)
# Every choice made in the editor is noted in learning.jsonl on this Mac, so Claude (with the Reel Studio
# plugin, on the person's own Claude account) can learn how they like their reels. Nothing leaves the Mac
# unless Claude reads it.

LEARN_FILE = os.path.join(HOME, "learning.jsonl")
PROFILE_FILE = os.path.join(HOME, "style_profile.json")
LEARN_MAX_BYTES = 4_000_000


def learn(kind, **data):
    try:
        if os.path.exists(LEARN_FILE) and os.path.getsize(LEARN_FILE) > LEARN_MAX_BYTES:
            with open(LEARN_FILE, encoding="utf-8") as f:
                keep = f.readlines()[-3000:]
            with open(LEARN_FILE, "w", encoding="utf-8") as f:
                f.writelines(keep)
        with open(LEARN_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(t=time.strftime("%Y-%m-%dT%H:%M:%S"), kind=kind, **data), ensure_ascii=False) + "\n")
    except Exception as e:
        log(f"learning note failed: {e!r}")


def _ctx(words, i, n=4):
    """The words around word i, with it in [brackets]."""
    a, b = max(0, i - n), min(len(words), i + n + 1)
    return " ".join((f"[{words[k].text.strip()}]" if k == i else words[k].text.strip()) for k in range(a, b))


def learn_from_edit(job, before_settings, edits, fixed, overlays):
    """What someone changed in the editor, compared with what Reel Studio did by itself."""
    try:
        ws = job_words(job)
        auto = engine.drop_mask(ws, engine.settings_with_defaults(job.get("settings") or {}), None)
        kept_back = [dict(word=ws[i].text.strip(), auto_reason=auto[i], context=_ctx(ws, i))
                     for i in edits.get("keep", []) if i < len(ws) and auto[i]]
        cut_by_hand = [dict(word=ws[i].text.strip(), context=_ctx(ws, i))
                       for i in edits.get("drop", []) if i < len(ws) and not auto[i]]
        old = job.get("words") or []
        spelling = [dict(heard=old[int(k)][0].strip(), fixed_to=v) for k, v in (fixed or {}).items()
                    if int(k) < len(old) and old[int(k)][0].strip() != v.strip()]
        after = job.get("settings") or {}
        changed = {k: [before_settings.get(k), after.get(k)] for k in STYLE_KEYS + ("hook_text",)
                   if before_settings.get(k) != after.get(k)}
        D = job.get("src_duration") or (job.get("result") or {}).get("source_duration") or 0
        trim = edits.get("trim")
        ovl = [dict(kind=o["kind"], text=o.get("text"), emoji=o.get("emoji"), style=o.get("style"), color=o.get("color"),
                    anim=o["anim"], size=round(o["size"]), x=round(o["x"], 2), y=round(o["y"], 2), rot=round(o["rot"]),
                    shows_for=o["dur"]) for o in overlays or []]
        learn("editor", reel=job["name"], words_total=len(ws), kept_back=kept_back, cut_by_hand=cut_by_hand,
              spelling=spelling, settings_changed=changed, hook_text=after.get("hook_text") or "",
              trimmed_start=round(trim[0], 2) if trim else 0, trimmed_end=round(D - trim[1], 2) if trim and D else 0,
              overlays=ovl, clips=len(job.get("parts") or []) or None)
    except Exception as e:
        log(f"couldn't note editor changes: {e!r}")


@app.get("/api/learning")
def learning_log():
    """Recent learning notes, newest last. ?limit=200"""
    try:
        limit = max(1, min(2000, int(request.args.get("limit", 300))))
    except ValueError:
        limit = 300
    try:
        with open(LEARN_FILE, encoding="utf-8") as f:
            lines = f.readlines()[-limit:]
    except OSError:
        lines = []
    events = []
    for ln in lines:
        try:
            events.append(json.loads(ln))
        except ValueError:
            pass
    counts = {}
    for e in events:
        counts[e.get("kind")] = counts.get(e.get("kind"), 0) + 1
    return jsonify(events=events, counts=counts, total=len(events))


@app.get("/api/profile")
def get_profile():
    try:
        with open(PROFILE_FILE, encoding="utf-8") as f:
            p = json.load(f)
    except (OSError, ValueError):
        p = {}
    return jsonify(dict(notes=p.get("notes", ""), settings=p.get("settings", {}), updated=p.get("updated"),
                        history=p.get("history", [])[-10:], current_defaults={k: load_settings().get(k) for k in STYLE_KEYS}))


@app.post("/api/profile")
def save_profile():
    """Claude's write-up of someone's style (notes, in plain words) plus the settings it implies.
    The settings become Reel Studio's defaults straight away."""
    body = request.get_json(force=True, silent=True) or {}
    try:
        with open(PROFILE_FILE, encoding="utf-8") as f:
            p = json.load(f)
    except (OSError, ValueError):
        p = {}
    notes = str(body.get("notes", p.get("notes", "")))[:30000]
    wanted = {k: v for k, v in (body.get("settings") or {}).items()
              if k in STYLE_KEYS + ("custom_words",) and k not in ("music_path", "music_name")}
    s = load_settings()
    before = {k: s.get(k) for k in wanted}
    s.update(wanted)
    s = clean_settings(s)
    applied = {k: s.get(k) for k in wanted}
    if body.get("apply", True):
        save_settings(s)
    hist = p.get("history", [])
    hist.append(dict(t=time.strftime("%Y-%m-%dT%H:%M:%S"), why=str(body.get("why", ""))[:500],
                     changed={k: [before.get(k), applied[k]] for k in applied if before.get(k) != applied[k]}))
    p = dict(notes=notes, settings=dict(p.get("settings", {}), **applied), updated=time.strftime("%Y-%m-%dT%H:%M:%S"),
             history=hist[-50:])
    tmp = PROFILE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(p, f, indent=1, ensure_ascii=False)
    os.replace(tmp, PROFILE_FILE)
    learn("profile_saved", changed=hist[-1]["changed"])
    return jsonify(dict(ok=True, applied=applied, profile=p))


@app.post("/api/jobs/from-path")
def job_from_path():
    """Start a reel from a video file already on this Mac (used by the Claude plugin)."""
    body = request.get_json(force=True, silent=True) or {}
    paths = [os.path.expanduser(str(p_)) for p_ in (body.get("paths") or ([body["path"]] if body.get("path") else []))]
    if not paths:
        return jsonify(error="Give the path of a video on this Mac."), 400
    for p_ in paths:
        if not os.path.isfile(p_):
            return jsonify(error=f"Couldn't find {p_}."), 404
        if os.path.splitext(p_)[1].lower() not in VIDEO_EXTS:
            return jsonify(error=f"{os.path.basename(p_)} isn't a video Reel Studio can edit."), 400
    s = load_settings()
    s.update({k: v for k, v in (body.get("settings") or {}).items() if k in STYLE_KEYS + ("hook_text",)})
    if "hook_text" in body:
        s["hook_text"] = str(body.get("hook_text") or "")
    s = clean_settings(s)
    name = (str(body.get("name") or "").strip()[:60]) or None
    if len(paths) > 1:  # several clips -> one reel
        jid = uuid.uuid4().hex[:10]
        parts = [dict(id=f"p{k:02d}", name=os.path.splitext(os.path.basename(p_))[0][:60], src=p_, norm=None, dur=0.0,
                      words=None, edits={"drop": [], "keep": [], "fixed": {}}) for k, p_ in enumerate(paths)]
        job = add_job(os.path.join(UPLOADS, f"{jid}_joined.mp4"), s, jid=jid, kind="reel", save=False, owned=False,
                      name=name or f"{parts[0]['name']} + {len(parts) - 1} more")
        job["parts"] = parts
    else:
        job = add_job(paths[0], s, name=name, owned=False, save=False)
    if body.get("overlays"):
        job["overlays"] = clean_overlays(body.get("overlays"))
    save_jobs()
    return jsonify(public(job))


@app.get("/api/jobs/<jid>/detail")
def job_detail(jid):
    """Everything about one reel that helps Claude look at it: transcript with timings, what was cut and why,
    settings, overlays, files."""
    job = jobs.get(jid) or abort(404)
    out = dict(public(job), settings=job.get("settings"), overlays=job.get("overlays") or [],
               post_caption=job.get("post_caption"), edits=job.get("edits"))
    if job.get("words"):
        ws = job_words(job)
        plan = engine.drop_mask(ws, engine.settings_with_defaults(job.get("settings") or {}), job.get("edits"))
        out["words"] = [[w.text.strip(), round(w.s, 2), round(w.e, 2), plan[i]] for i, w in enumerate(ws)]
    r = job.get("result") or {}
    out["files"] = dict(video=r.get("output"), covers=all_covers(job), srt=r.get("srt"))
    return jsonify(out)


@app.get("/api/jobs/<jid>/frame")
def job_frame(jid):
    """A still from the finished reel (?t=seconds), or from the original clip (?source=1), as a JPEG."""
    job = jobs.get(jid) or abort(404)
    path = job.get("src") if request.args.get("source") else (job.get("result") or {}).get("output")
    if not path or not os.path.exists(path):
        abort(404)
    try:
        t = max(0.0, float(request.args.get("t", 0)))
    except ValueError:
        t = 0.0
    r = subprocess.run([engine.ffmpeg(), "-v", "error", "-ss", f"{t:.2f}", "-i", path, "-frames:v", "1", "-vf", "scale=-2:960",
                        "-q:v", "4", "-f", "image2pipe", "-vcodec", "mjpeg", "-"], capture_output=True)
    if r.returncode != 0 or not r.stdout:
        abort(404)
    return app.response_class(r.stdout, mimetype="image/jpeg")


@app.post("/api/jobs/<jid>/apply")
def job_apply(jid):
    """Change a finished reel (hook, text & stickers, style, cuts) and edit it again. Used by the Claude plugin."""
    job = jobs.get(jid) or abort(404)
    if job["status"] in ("queued", "working"):
        return jsonify(error="This reel is already being edited."), 409
    if not sources_exist(job):
        return jsonify(error="The original clip for this reel has been cleared."), 409
    body = request.get_json(force=True, silent=True) or {}
    settings = dict(job.get("settings") or {})
    settings.update({k: v for k, v in (body.get("settings") or {}).items() if k in STYLE_KEYS + ("hook_text",)})
    if "hook_text" in body:
        settings["hook_text"] = str(body.get("hook_text") or "")
    if "overlays" in body:
        job["overlays"] = clean_overlays(body.get("overlays"))
    if "edits" in body or "fixed" in body:
        edits, fixed = _clean_edits(dict(edits=body.get("edits") or job.get("edits") or {}, fixed=body.get("fixed", job.get("fixed") or {})))
        job.update(edits=edits, fixed=fixed)
    job.update(settings=clean_settings(settings), edited_text=None, status="queued", stage="Waiting in line",
               progress=0.0, error=None, cancel=threading.Event())
    q.put(jid)
    save_jobs()
    return jsonify(public(job))


@app.post("/api/jobs/<jid>/caption")
def job_caption(jid):
    """Save the Instagram caption for a reel (shown in the app with a Copy button, and saved next to the video)."""
    job = jobs.get(jid) or abort(404)
    text = str((request.get_json(force=True, silent=True) or {}).get("text") or "").strip()[:2200]
    job["post_caption"] = text
    out = (job.get("result") or {}).get("output")
    path = None
    if out and os.path.isdir(os.path.dirname(out)) and text:
        path = os.path.splitext(out)[0].replace(" - reel", "") + " - caption.txt"
        with open(path, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    save_jobs()
    return jsonify(dict(public(job), caption_file=path))


@app.get("/api/jobs")
def list_jobs():
    return jsonify([public(jobs[i]) for i in order if i in jobs])


@app.post("/api/jobs/<jid>/rerender")
def rerender(jid):
    job = jobs.get(jid) or abort(404)
    if job["status"] in ("queued", "working"):
        return jsonify(public(job))
    if not sources_exist(job):
        return jsonify(error="The original clip for this reel has been cleared. Drop it in again to re-edit."), 409
    body = request.get_json(force=True, silent=True) or {}
    s = clean_settings(body.get("settings") or {})
    save_settings(s)
    if "transcript" in body and job.get("words"):
        text = str(body["transcript"]).strip()
        if text != display_transcript(job):
            job["edited_text"] = text
    job.update(settings=s, status="queued", stage="Waiting in line", progress=0.0, error=None,
               cancel=threading.Event())
    q.put(jid)
    save_jobs()
    return jsonify(public(job))


def _editor_state(job, settings=None, edits=None, fixed=None):
    s = engine.settings_with_defaults(settings if settings is not None else job.get("settings"))
    edits = edits if edits is not None else (job.get("edits") or {})
    probe_job = dict(job, fixed=fixed if fixed is not None else job.get("fixed"))
    ws = job_words(probe_job)
    D = job.get("src_duration") or (job.get("result") or {}).get("source_duration") or (ws[-1].e + 0.5 if ws else 0)
    plan = engine.plan_edit(ws, D, s, edits)
    return dict(words=[[w.text.strip(), round(w.s, 3), round(w.e, 3)] for w in ws], why=plan["why"],
                segs=[[round(a, 3), round(b, 3)] for a, b in plan["segs"]], duration=round(plan["duration"], 2),
                source_duration=round(D, 2), over_target=plan["over_target"], tightened=plan["tightened"],
                max_length=s.get("max_length", 0), edits=edits, fixed=probe_job.get("fixed") or {},
                kind=job.get("kind", "reel"), settings={k: s.get(k) for k in STYLE_KEYS + ("hook_text",)},
                parts=public_parts(job) if job.get("parts") else None, arranged=job.get("arranged", 0),
                overlays=job.get("overlays") or [], accent=s.get("accent"))


def _clean_edits(body):
    e = body.get("edits") or {}
    out = {"drop": sorted({int(i) for i in e.get("drop", []) if str(i).lstrip("-").isdigit()}),
           "keep": sorted({int(i) for i in e.get("keep", []) if str(i).lstrip("-").isdigit()})}
    t = e.get("trim")
    if isinstance(t, (list, tuple)) and len(t) == 2:
        try:
            a, b = float(t[0]), float(t[1])
            if b > a:
                out["trim"] = [round(a, 3), round(b, 3)]
        except (TypeError, ValueError):
            pass
    fixed = {}
    for k, v in (body.get("fixed") or {}).items():
        if str(k).isdigit() and isinstance(v, str) and v.strip():
            fixed[str(int(k))] = v.strip()[:40]
    return out, fixed


@app.get("/api/jobs/<jid>/editor")
def editor_data(jid):
    job = jobs.get(jid) or abort(404)
    if not job.get("words") and not job.get("parts"):
        return jsonify(error="This reel doesn't have a transcript to edit yet."), 409
    if job.get("parts") and not (job.get("src") and os.path.exists(job["src"])):
        return jsonify(error="Wait for this reel to finish, then open the editor."), 409
    return jsonify(_editor_state(job))


@app.post("/api/jobs/<jid>/plan")
def editor_plan(jid):
    """Live preview: which parts of the original play, for the cuts being made in the editor."""
    job = jobs.get(jid) or abort(404)
    body = request.get_json(force=True, silent=True) or {}
    edits, fixed = _clean_edits(body)
    settings = dict(job.get("settings") or {})
    settings.update({k: v for k, v in (body.get("settings") or {}).items() if k in STYLE_KEYS + ("hook_text",)})
    return jsonify(_editor_state(job, clean_settings(settings), edits, fixed))


def clean_overlays(raw):
    """Text and stickers from the editor, checked and clamped."""
    out = []
    num = lambda v, lo, hi, d: max(lo, min(hi, float(v))) if isinstance(v, (int, float)) else d
    for o in (raw if isinstance(raw, list) else [])[:40]:
        if not isinstance(o, dict):
            continue
        kind = "sticker" if o.get("kind") == "sticker" else "text"
        c = dict(id=str(o.get("id") or uuid.uuid4().hex[:8])[:16], kind=kind,
                 x=num(o.get("x"), 0, 1, 0.5), y=num(o.get("y"), 0, 1, 0.4), size=num(o.get("size"), 24, 400, 84),
                 rot=num(o.get("rot"), -180, 180, 0), at=num(o.get("at"), 0, 36000, 0), dur=num(o.get("dur"), 0.3, 30, 2.5),
                 anim=o.get("anim") if o.get("anim") in engine.OVERLAY_ANIMS else "pop")
        if kind == "sticker":
            c["emoji"] = str(o.get("emoji") or "✨")[:8]
        else:
            c["text"] = " ".join(str(o.get("text") or "").split())[:80]
            if not c["text"]:
                continue
            c["style"] = o.get("style") if o.get("style") in engine.TEXT_STYLES else "pill"
            col = str(o.get("color") or "")
            c["color"] = col if re.fullmatch(r"#[0-9A-Fa-f]{6}", col) else "#FFE14D"
            c["font"] = o.get("font") if o.get("font") in ("Montserrat", "Anton", "Archivo Black", "DM Sans", "Playfair Display", "Instrument Serif") else "Montserrat"
        out.append(c)
    return out


@app.post("/api/jobs/<jid>/render-edits")
def render_edits(jid):
    job = jobs.get(jid) or abort(404)
    if job["status"] in ("queued", "working"):
        return jsonify(error="This reel is already being edited."), 409
    if not sources_exist(job):
        return jsonify(error="The original clip for this reel has been cleared. Drop it in again to re-edit."), 409
    body = request.get_json(force=True, silent=True) or {}
    edits, fixed = _clean_edits(body)
    before = dict(job.get("settings") or {})
    settings = dict(before)
    settings.update({k: v for k, v in (body.get("settings") or {}).items() if k in STYLE_KEYS + ("hook_text",)})
    if "overlays" in body:
        job["overlays"] = clean_overlays(body.get("overlays"))
    job.update(settings=clean_settings(settings))
    learn_from_edit(job, before, edits, fixed, job.get("overlays"))
    job.update(edits=edits, fixed=fixed, edited_text=None,
               status="queued", stage="Waiting in line", progress=0.0, error=None, cancel=threading.Event())
    q.put(jid)
    save_jobs()
    return jsonify(public(job))


@app.post("/api/jobs/<jid>/cancel")
def cancel(jid):
    job = jobs.get(jid) or abort(404)
    job["cancel"].set()
    if job["status"] == "queued":
        job["status"], job["stage"] = "cancelled", "Cancelled"
        save_jobs()
    return jsonify(public(job))


@app.delete("/api/jobs/<jid>")
def remove(jid):
    job = jobs.get(jid) or abort(404)
    job["cancel"].set()
    with lock:
        jobs.pop(jid, None)
        if jid in order:
            order.remove(jid)
    if job.get("owned", True):
        for p_ in job_files(job):
            threading.Timer(2.0, _rm, args=(p_,)).start()
    save_jobs()
    return jsonify(ok=True)


def _rm(p):
    if not p:
        return
    try:
        os.remove(p)
    except Exception:
        pass


@app.get("/source/<jid>")
def source_media(jid):
    """The original clip, for the editor's live preview."""
    job = jobs.get(jid) or abort(404)
    p_ = job.get("src")
    if not p_ or not os.path.exists(p_):
        abort(404)
    return send_file(p_, conditional=True)


@app.get("/media/<jid>")
def media(jid):
    job = jobs.get(jid) or abort(404)
    r = job.get("result") or abort(404)
    kind = request.args.get("kind", "video")
    covers = all_covers(job)
    try:
        ci = max(0, int(request.args.get("i", 0)))
    except ValueError:
        ci = 0
    path = {"video": r.get("output"), "srt": r.get("srt"),
            "cover": covers[ci] if ci < len(covers) else None}.get(kind)
    if not path or not os.path.exists(path):
        abort(404)
    if request.args.get("download"):
        made = len((r.get("covers") or []))
        learn("downloaded", reel=job["name"], what=kind, cover=(ci + 1 if kind == "cover" else None),
              cover_kind=("made" if ci < made else "own") if kind == "cover" else None)
    return send_file(path, conditional=True, as_attachment=bool(request.args.get("download")),
                     download_name=os.path.basename(path))


@app.post("/api/jobs/<jid>/reveal")
def reveal(jid):
    job = jobs.get(jid) or abort(404)
    out = (job.get("result") or {}).get("output")
    if out and engine.IS_MAC:
        subprocess.Popen(["open", "-R", out])
    return jsonify(ok=True)


@app.post("/api/open-output")
def open_output():
    d = load_settings().get("output_dir") or DEFAULT_OUT
    os.makedirs(d, exist_ok=True)
    if engine.IS_MAC:
        subprocess.Popen(["open", d])
    return jsonify(ok=True, path=d)


@app.post("/api/choose-output")
def choose_output():
    """Native folder picker via AppleScript."""
    if not engine.IS_MAC:
        return jsonify(ok=False)
    r = subprocess.run(["osascript", "-e",
                        'POSIX path of (choose folder with prompt "Where should Reel Studio save your reels?")'],
                       capture_output=True, text=True)
    path = r.stdout.strip()
    if r.returncode != 0 or not path:
        return jsonify(ok=False)
    s = load_settings()
    s["output_dir"] = path.rstrip("/")
    save_settings(s)
    return jsonify(ok=True, settings=s)


carousels: list = []


def load_carousels():
    global carousels
    try:
        with open(CAROUSELS_FILE) as f:
            carousels = [c for c in json.load(f) if all(os.path.exists(p_) for p_ in c.get("slides", []))]
    except Exception:
        carousels = []


def save_carousels():
    try:
        with open(CAROUSELS_FILE, "w") as f:
            json.dump(carousels[:30], f)
    except Exception as e:
        log(f"couldn't save carousels: {e!r}")


def public_carousel(c):
    return dict(id=c["id"], name=c["name"], count=len(c["slides"]), created=c["created"],
                folder=os.path.basename(c["folder"]))


@app.get("/api/carousels")
def list_carousels():
    return jsonify([public_carousel(c) for c in carousels])


@app.post("/api/carousels")
def create_carousel():
    try:
        spec = json.loads(request.form.get("spec") or "{}")
    except Exception:
        return jsonify(error="Couldn't read the carousel details."), 400
    s = load_settings()
    title = str(spec.get("title") or "").strip()[:140]
    body = str(spec.get("slides") or "")[:6000]
    if not title and not body.strip():
        return jsonify(error="Write a title or some slide text first."), 400
    spec = dict(title=title, slides=body, cta=str(spec.get("cta") or "")[:140],
                theme=spec.get("theme") if spec.get("theme") in ("light", "dark", "accent") else "light",
                title_font=spec.get("title_font") if spec.get("title_font") in engine.cap.FONTS else "Instrument Serif",
                accent=s.get("accent"), handle=s.get("handle"),
                photo_slots=[int(x) for x in (spec.get("photo_slots") or []) if str(x).isdigit()])
    cid = uuid.uuid4().hex[:10]
    tmpdir = os.path.join(HOME, "work", f"car-{cid}")
    os.makedirs(tmpdir, exist_ok=True)
    photos = []
    for k, f in enumerate(request.files.getlist("photos")):
        pp = os.path.join(tmpdir, f"photo{k:02d}{os.path.splitext(f.filename or '.jpg')[1][:6]}")
        f.save(pp)
        photos.append(pp)
    name = re.sub(r'[\\/:*?"<>|]+', "", title or "Carousel").strip().lstrip(". ")[:50] or "Carousel"
    folder = engine.unique_path(os.path.join(s.get("output_dir") or DEFAULT_OUT, "Carousels", name))
    try:
        paths, zpath = carousel.render(spec, photos, folder)
    except Exception as e:
        log(f"carousel failed: {e!r}")
        return jsonify(error="Couldn't make that carousel. If you added photos, try JPG or PNG files."), 500
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    c = dict(id=cid, name=title or "Carousel", slides=paths, zip=zpath, folder=folder, created=time.time(),
             spec={k: spec[k] for k in ("title", "slides", "cta", "theme", "title_font")})
    carousels.insert(0, c)
    save_carousels()
    return jsonify(public_carousel(c))


def _carousel(cid):
    return next((c for c in carousels if c["id"] == cid), None) or abort(404)


@app.get("/carousel/<cid>/<int:n>")
def carousel_slide(cid, n):
    c = _carousel(cid)
    if not 0 <= n < len(c["slides"]) or not os.path.exists(c["slides"][n]):
        abort(404)
    return send_file(c["slides"][n], conditional=True, as_attachment=bool(request.args.get("download")))


@app.get("/carousel/<cid>/zip")
def carousel_zip(cid):
    c = _carousel(cid)
    if not os.path.exists(c["zip"]):
        abort(404)
    return send_file(c["zip"], as_attachment=True, download_name=os.path.basename(c["zip"]))


@app.get("/api/carousels/<cid>")
def carousel_detail(cid):
    c = _carousel(cid)
    return jsonify(dict(public_carousel(c), spec=c.get("spec", {})))


@app.post("/api/carousels/<cid>/reveal")
def carousel_reveal(cid):
    c = _carousel(cid)
    if engine.IS_MAC and os.path.isdir(c["folder"]):
        subprocess.Popen(["open", c["folder"]])
    return jsonify(ok=True)


@app.post("/api/carousels/<cid>/photos")
def carousel_photos(cid):
    c = _carousel(cid)
    return _import_to_photos(c["slides"])


@app.delete("/api/carousels/<cid>")
def carousel_remove(cid):
    global carousels
    carousels = [c for c in carousels if c["id"] != cid]
    save_carousels()
    return jsonify(ok=True)


# ---------------------------------------------------------------- updates

def busy_jobs():
    return any(j["status"] in ("queued", "working") for j in jobs.values())


def restart_soon():
    log("restarting for update")
    threading.Timer(0.5, lambda: os._exit(75)).start()


@app.get("/api/update")
def update_status():
    return jsonify(UPD.status())


@app.post("/api/update/check")
def update_check():
    UPD.check_async()
    return jsonify(ok=True)


@app.post("/api/update/apply")
@app.post("/api/restart")
def update_apply():
    if not UPD.managed:
        return jsonify(error="Quit Reel Studio and open it again to finish updating."), 400
    if busy_jobs():
        return jsonify(error="Reel Studio will update once your reels finish.", busy=True), 409
    restart_soon()
    return jsonify(ok=True)


# ---------------------------------------------------------------- problem reports

REPORT_PACKAGES = ("faster-whisper", "ctranslate2", "av", "onnxruntime", "numpy", "opencv-python-headless",
                   "pillow", "flask", "imageio-ffmpeg", "tokenizers", "huggingface-hub")


def _tail(path, limit):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - limit))
            data = f.read()
        return (b"[...earlier lines left out...]\n" if size > limit else b"") + data
    except OSError:
        return b"(none)\n"


def report_info():
    import platform
    from importlib import metadata
    lines = [f"Reel Studio {VERSION}", f"Running from: {HERE}",
             f"Started via supervisor: {UPD.managed}",
             f"Made: {time.strftime('%Y-%m-%d %H:%M:%S %Z')}",
             f"macOS: {platform.mac_ver()[0] or platform.platform()}  chip: {platform.machine()}",
             f"Python: {sys.version.split()[0]} ({sys.executable})"]
    for name in REPORT_PACKAGES:
        try:
            lines.append(f"  {name} {metadata.version(name)}")
        except Exception:
            lines.append(f"  {name} (not installed)")
    try:
        ff = engine.ffmpeg()
        first = subprocess.run([ff, "-version"], capture_output=True, text=True, timeout=10).stdout.splitlines()[:1]
        lines.append(f"ffmpeg: {ff} {first[0] if first else ''}")
    except Exception as e:
        lines.append(f"ffmpeg: problem: {e!r}")
    try:
        st = shutil.disk_usage(HOME)
        lines.append(f"Free disk space: {st.free / 1e9:.1f} GB")
    except OSError:
        pass
    lines.append(f"Updates: {json.dumps(UPD.status())}")
    try:
        lines.append(f"Downloaded versions: {sorted(os.listdir(os.path.join(HOME, 'versions')))}")
    except OSError:
        pass
    return "\n".join(lines) + "\n"


def report_jobs():
    """What each reel was doing and any error, without transcripts or anything that was said."""
    out = []
    for jid in order:
        j = jobs.get(jid)
        if not j:
            continue
        r = dict(j.get("result") or {})
        for k in ("transcript", "words"):
            r.pop(k, None)
        out.append(dict(id=jid, name=j.get("name"), kind=j.get("kind"), status=j.get("status"), stage=j.get("stage"),
                        error=j.get("error"), created=j.get("created"), elapsed=j.get("elapsed"),
                        clips=len(j.get("parts") or j.get("clips") or []) or None,
                        settings={k: v for k, v in (j.get("settings") or {}).items() if k not in ("custom_words", "hook_text", "handle")},
                        result=r))
    return json.dumps(out, indent=1, default=str)


@app.post("/api/report")
def make_report():
    import zipfile
    folder = os.path.expanduser("~/Downloads")
    if not os.path.isdir(folder):
        folder = HOME
    name = f"Reel Studio report {time.strftime('%Y-%m-%d %H%M')}.zip"
    path = os.path.join(folder, name)
    try:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("about this Mac.txt", report_info())
            z.writestr("setup.log", _tail(os.path.join(HOME, "setup.log"), 300_000))
            z.writestr("app.log", _tail(os.path.join(HOME, "server.log"), 600_000))
            z.writestr("reels.json", report_jobs())
            s = load_settings()
            z.writestr("settings.json", json.dumps({k: v for k, v in s.items() if k not in ("custom_words",)}, indent=1))
    except OSError as e:
        log(f"report failed: {e!r}")
        return jsonify(error="Couldn't save the report. Check there's free space on your Mac."), 500
    log(f"problem report saved to {path}")
    if engine.IS_MAC:
        subprocess.Popen(["open", "-R", path])
    return jsonify(ok=True, path=path, name=name, folder=os.path.basename(folder))


@app.post("/api/quit")
def quit_app():
    threading.Timer(0.4, lambda: os._exit(0)).start()
    return jsonify(ok=True)


# ---------------------------------------------------------------- startup

def free_port():
    # reuse the last port when possible, so an open page reconnects after an update restart
    ports = list(range(5763, 5800))
    try:
        with open(os.path.join(HOME, "port")) as f:
            last = int(f.read().strip())
        if last in ports:
            ports.remove(last)
            ports.insert(0, last)
    except (OSError, ValueError):
        pass
    for port in ports:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError("No free port")


def watchdog():
    # quit by itself after a long idle period with the page closed and nothing running
    while True:
        time.sleep(60)
        busy = busy_jobs()
        idle_for = time.time() - last_ping
        if UPD.state == "ready" and UPD.managed and not busy and idle_for > 10 * 60:
            log("installing update while nobody is using the app")
            os._exit(75)
        if load_settings().get("watch_on"):
            busy = True  # keep running while the auto-edit folder is on
        if not busy and idle_for > 30 * 60:
            log("idle — shutting down")
            os._exit(0)


def cleanup_old_uploads():
    """Originals still in the reels list are kept for two weeks (so they can be re-edited); others go now."""
    referenced = set()
    for j in jobs.values():
        if j.get("owned", True):
            for p_ in job_files(j):
                referenced.add(os.path.abspath(p_))
    cutoff = time.time() - KEEP_SOURCES_DAYS * 86400
    for f in os.listdir(UPLOADS):
        p = os.path.abspath(os.path.join(UPLOADS, f))
        try:
            if p not in referenced or os.path.getmtime(p) < cutoff:
                os.remove(p)
        except Exception:
            pass
    shutil.rmtree(os.path.join(HOME, "work"), ignore_errors=True)


def main():
    load_jobs()
    load_carousels()
    cleanup_old_uploads()
    port = free_port()
    if os.environ.get("REELSTUDIO_NO_UPDATES") != "1":
        UPD.start(first_delay=float(os.environ.get("REELSTUDIO_UPDATE_DELAY", "20")))
    with open(os.path.join(HOME, "port"), "w") as f:
        f.write(str(port))
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=watchdog, daemon=True).start()
    threading.Thread(target=watcher, daemon=True).start()
    url = f"http://127.0.0.1:{port}/"
    log(f"Reel Studio {VERSION} on {url}")
    if "--open" in sys.argv:
        def opener():
            time.sleep(0.8)
            if engine.IS_MAC:
                subprocess.Popen(["open", url])
            else:
                webbrowser.open(url)
        threading.Thread(target=opener, daemon=True).start()
    import logging
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    app.run(host="127.0.0.1", port=port, threaded=True, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()
