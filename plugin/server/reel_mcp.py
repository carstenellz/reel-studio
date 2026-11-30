#!/usr/bin/env python3
"""Reel Studio MCP server: lets Claude use the Reel Studio app running on this Mac.

Talks to the app's local server (127.0.0.1, address in ~/Library/Application Support/Reel Studio/port).
Standard library only, so it runs with any Python 3.8+ (normally Reel Studio's own).
"""
import base64
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

SUPPORT = os.environ.get("REELSTUDIO_HOME") or os.path.expanduser("~/Library/Application Support/Reel Studio")
NEEDS = (2, 5, 0)  # the app version that added what this plugin uses
PROTOCOL = "2025-06-18"


# ---------------------------------------------------------------- talking to the app

class AppError(Exception):
    pass


# the app is on this Mac: never send these requests through a proxy
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _port():
    try:
        with open(os.path.join(SUPPORT, "port")) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def _http(method, path, body=None, raw=False, timeout=60):
    port = _port()
    if not port:
        raise AppError("not running")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method,
                                 headers={"X-Reel-Studio": "1", "Content-Type": "application/json"})
    try:
        with _OPENER.open(req, timeout=timeout) as r:
            payload = r.read()
            return payload if raw else json.loads(payload or b"{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read() or b"{}").get("error")
        except ValueError:
            msg = None
        raise AppError(msg or f"Reel Studio answered {e.code} for {path}")
    except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
        raise AppError("not running") from e


def _vt(v):
    try:
        return tuple(int(x) for x in str(v).split("."))
    except ValueError:
        return ()


def ensure_app(start=True):
    """Make sure Reel Studio is open (opening it if needed) and new enough. Returns its /api/ping."""
    try:
        ping = _http("GET", "/api/ping", timeout=4)
    except AppError:
        ping = None
    if ping is None and start and sys.platform == "darwin":
        subprocess.run(["open", "-g", "-a", "Reel Studio"], capture_output=True)
        for _ in range(60):
            time.sleep(1)
            try:
                ping = _http("GET", "/api/ping", timeout=3)
                break
            except AppError:
                pass
    if ping is None:
        raise AppError("Reel Studio isn't running and couldn't be opened. Ask the person to open the Reel Studio app "
                       "(it lives in Applications), then try again.")
    if _vt(ping.get("version")) < NEEDS:
        raise AppError(f"Reel Studio {ping.get('version')} is too old for this plugin (needs "
                       f"{'.'.join(map(str, NEEDS))}+). Ask the person to click the version number at the top of "
                       "Reel Studio to update, then try again.")
    return ping


# ---------------------------------------------------------------- tools

def t_status(a):
    ping = ensure_app()
    jobs = _http("GET", "/api/jobs")
    learning = _http("GET", "/api/learning?limit=2000")
    prof = _http("GET", "/api/profile")
    settings = _http("GET", "/api/settings")
    return dict(app_version=ping.get("version"), reels=len(jobs), instagram_handle=settings.get("handle") or None,
                reels_done=sum(1 for j in jobs if j.get("status") == "done"),
                learning_notes=learning.get("total"), learning_by_kind=learning.get("counts"),
                has_style_profile=bool(prof.get("notes")), profile_updated=prof.get("updated"),
                app_url=f"http://127.0.0.1:{_port()}/")


def t_list_reels(a):
    ensure_app()
    jobs = _http("GET", "/api/jobs")[: int(a.get("limit") or 30)]
    out = []
    for j in jobs:
        r = j.get("result") or {}
        out.append(dict(id=j["id"], name=j.get("name"), kind=j.get("kind"), status=j.get("status"),
                        error=j.get("error"), length_seconds=r.get("duration"), from_seconds=r.get("source_duration"),
                        clips=j.get("clips_count") or None, has_caption=bool(j.get("post_caption")),
                        transcript_start=(j.get("transcript") or "")[:160]))
    return out


def t_get_reel(a):
    ensure_app()
    d = _http("GET", f"/api/jobs/{urllib.parse.quote(a['reel_id'])}/detail")
    words = d.pop("words", None)
    if words:
        # compact: "word@start" with the reason it was cut, if it was
        d["transcript_with_cuts"] = " ".join(f"{w}" + (f"<cut:{why}>" if why else "") for w, s, e, why in words)
        if a.get("timings"):
            d["word_timings"] = words
    return d


def t_view_reel(a):
    """Returns images."""
    ensure_app()
    jid = urllib.parse.quote(a["reel_id"])
    src = bool(a.get("from_original"))
    times = a.get("times")
    if not times:
        d = _http("GET", f"/api/jobs/{jid}/detail")
        length = (d.get("result") or {}).get("duration") or 10
        n = max(1, min(8, int(a.get("count") or 5)))
        times = [round(length * (k + 0.5) / n, 2) for k in range(n)]
    content = []
    for t in times[:10]:
        try:
            img = _http("GET", f"/api/jobs/{jid}/frame?t={float(t)}{'&source=1' if src else ''}", raw=True)
        except AppError as e:
            content.append(dict(type="text", text=f"{t}s: couldn't get a frame ({e})"))
            continue
        content.append(dict(type="text", text=f"{'Original' if src else 'Finished reel'} at {t}s:"))
        content.append(dict(type="image", data=base64.b64encode(img).decode(), mimeType="image/jpeg"))
    return content


def t_get_learning(a):
    ensure_app()
    return _http("GET", f"/api/learning?limit={int(a.get('limit') or 300)}")


def t_get_profile(a):
    ensure_app()
    return _http("GET", "/api/profile")


def t_save_profile(a):
    ensure_app()
    body = dict(notes=a.get("notes", ""), settings=a.get("settings") or {}, why=a.get("why", ""),
                apply=a.get("apply", True))
    return _http("POST", "/api/profile", body)


def t_make_reel(a):
    ensure_app()
    paths = a.get("paths") or ([a["path"]] if a.get("path") else [])
    body = dict(paths=paths, name=a.get("name"), settings=a.get("settings") or {}, overlays=a.get("overlays") or [])
    if a.get("hook_text") is not None:
        body["hook_text"] = a["hook_text"]
    j = _http("POST", "/api/jobs/from-path", body)
    return dict(reel_id=j["id"], name=j.get("name"), status=j.get("status"),
                next="Call wait_for_reel with this reel_id, then view_reel to check it.")


def t_update_reel(a):
    ensure_app()
    body = {k: a[k] for k in ("hook_text", "overlays", "settings", "edits", "fixed") if k in a}
    j = _http("POST", f"/api/jobs/{urllib.parse.quote(a['reel_id'])}/apply", body)
    return dict(reel_id=j["id"], status=j.get("status"), next="Call wait_for_reel, then view_reel.")


def t_wait(a):
    ensure_app()
    jid = a["reel_id"]
    deadline = time.time() + min(900, float(a.get("timeout_seconds") or 600))
    while time.time() < deadline:
        j = next((x for x in _http("GET", "/api/jobs") if x["id"] == jid), None)
        if j is None:
            raise AppError("No reel with that id.")
        if j["status"] in ("done", "error", "cancelled"):
            return dict(reel_id=jid, status=j["status"], error=j.get("error"), result=j.get("result"),
                        transcript=j.get("transcript"))
        time.sleep(3)
    return dict(reel_id=jid, status="still working", note="Not finished yet. Call wait_for_reel again.")


def t_save_caption(a):
    ensure_app()
    j = _http("POST", f"/api/jobs/{urllib.parse.quote(a['reel_id'])}/caption", dict(text=a.get("text", "")))
    return dict(saved=True, caption_file=j.get("caption_file"), note="A 'Copy caption' button now shows on the reel in Reel Studio.")


def t_open_app(a):
    ensure_app()
    url = f"http://127.0.0.1:{_port()}/"
    if sys.platform == "darwin":
        subprocess.run(["open", url], capture_output=True)
    return dict(opened=url)


OVERLAY_SCHEMA = {
    "type": "array",
    "description": "Text and stickers on top of the video. Each one is pinned to a moment of the ORIGINAL clip "
                   "('at', seconds) and shows for 'dur' seconds of the finished reel.",
    "items": {"type": "object", "properties": {
        "kind": {"type": "string", "enum": ["text", "sticker"]},
        "text": {"type": "string", "description": "For text: up to 80 characters."},
        "emoji": {"type": "string", "description": "For stickers: one emoji."},
        "style": {"type": "string", "enum": ["pill", "outline", "accent", "clean"]},
        "color": {"type": "string", "description": "#RRGGBB"},
        "font": {"type": "string", "enum": ["Montserrat", "Anton", "Archivo Black", "DM Sans", "Playfair Display", "Instrument Serif"]},
        "anim": {"type": "string", "enum": ["pop", "slide", "fade", "bounce", "none"]},
        "x": {"type": "number", "description": "0-1 across, centre of the item"},
        "y": {"type": "number", "description": "0-1 down, centre. Keep 0.13-0.78 to stay clear of Instagram's buttons."},
        "size": {"type": "number", "description": "Text height or sticker size in pixels of a 1080x1920 frame (text 60-130, stickers 150-300)."},
        "rot": {"type": "number"},
        "at": {"type": "number"}, "dur": {"type": "number"}}, "required": ["kind"]}}

SETTINGS_SCHEMA = {"type": "object", "description": "Reel Studio settings to use. See the plugin's settings reference "
                   "(skill reference) for every key and allowed value."}

TOOLS = [
    ("reel_studio_status", t_status, "Check Reel Studio is open (opens it if not) and summarise what's there: reels, "
     "learning notes collected, whether a style profile exists. Call this first.", {}),
    ("list_reels", t_list_reels, "List recent reels in Reel Studio, newest first.",
     {"limit": {"type": "integer"}}),
    ("get_reel", t_get_reel, "One reel in detail: settings used, hook, text & stickers, transcript with what was cut "
     "and why (<cut:filler>, <cut:retake>, <cut:you> = cut by the person, <cut:trim>), files.",
     {"reel_id": {"type": "string"}, "timings": {"type": "boolean", "description": "Include each word's start/end."}}, ["reel_id"]),
    ("view_reel", t_view_reel, "See stills from a finished reel (or its original clip) to judge how it looks.",
     {"reel_id": {"type": "string"}, "times": {"type": "array", "items": {"type": "number"}, "description": "Seconds."},
      "count": {"type": "integer", "description": "Evenly spaced stills if no times (max 8)."},
      "from_original": {"type": "boolean"}}, ["reel_id"]),
    ("get_learning_notes", t_get_learning, "What the person has changed in Reel Studio's editor and settings over "
     "time: words they put back that were auto-cut (with context), words they cut themselves, spelling fixes, "
     "hooks they wrote, text & stickers they added (style, colour, animation, position, timing), settings they "
     "switched, which covers they downloaded, what they added to Photos. The raw material for learning their style.",
     {"limit": {"type": "integer"}}),
    ("get_style_profile", t_get_profile, "The saved style profile (plain-language notes + the settings it sets) and "
     "Reel Studio's current defaults.", {}),
    ("save_style_profile", t_save_profile, "Save the style profile. 'notes' is the whole profile in plain language "
     "(replaces the old one, so include everything worth keeping). 'settings' become Reel Studio's defaults for new "
     "reels. Only call after the person has seen and agreed to the changes.",
     {"notes": {"type": "string"}, "settings": SETTINGS_SCHEMA, "why": {"type": "string", "description": "One line on what changed and why."},
      "apply": {"type": "boolean", "description": "false = save notes but leave the app's defaults alone."}}, ["notes"]),
    ("make_reel", t_make_reel, "Edit a video file on this Mac into a reel. Several paths = joined into one reel in "
     "that order. Uses Reel Studio's defaults (the style profile) plus anything given here.",
     {"path": {"type": "string"}, "paths": {"type": "array", "items": {"type": "string"}}, "name": {"type": "string"},
      "hook_text": {"type": "string", "description": "Title shown for the first seconds. Empty = none."},
      "overlays": OVERLAY_SCHEMA, "settings": SETTINGS_SCHEMA}),
    ("update_reel", t_update_reel, "Change a reel and edit it again: hook, text & stickers (replaces the list), "
     "settings, cuts. edits = {drop:[word numbers], keep:[word numbers], trim:[start,end]} using get_reel's word order.",
     {"reel_id": {"type": "string"}, "hook_text": {"type": "string"}, "overlays": OVERLAY_SCHEMA,
      "settings": SETTINGS_SCHEMA, "edits": {"type": "object"}, "fixed": {"type": "object"}}, ["reel_id"]),
    ("wait_for_reel", t_wait, "Wait until a reel finishes editing (a minute or two per minute of video).",
     {"reel_id": {"type": "string"}, "timeout_seconds": {"type": "number"}}, ["reel_id"]),
    ("save_post_caption", t_save_caption, "Save the Instagram caption for a reel: written next to the video as a "
     ".txt file, with a Copy caption button in the app.",
     {"reel_id": {"type": "string"}, "text": {"type": "string"}}, ["reel_id", "text"]),
    ("open_reel_studio", t_open_app, "Bring the Reel Studio window up in the browser.", {}),
]


def tool_list():
    out = []
    for name, _, desc, props, *req in TOOLS:
        schema = {"type": "object", "properties": props}
        if req:
            schema["required"] = req[0]
        out.append(dict(name=name, description=desc, inputSchema=schema))
    return out


# ---------------------------------------------------------------- MCP over stdio (JSON-RPC, one message per line)

def send(msg):
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle(msg):
    mid, method = msg.get("id"), msg.get("method")
    if method == "initialize":
        want = (msg.get("params") or {}).get("protocolVersion") or PROTOCOL
        return dict(protocolVersion=want, capabilities={"tools": {}},
                    serverInfo={"name": "reel-studio", "version": "0.1.0"},
                    instructions="Tools for the Reel Studio Mac app. Start with reel_studio_status.")
    if method == "tools/list":
        return dict(tools=tool_list())
    if method == "tools/call":
        p = msg.get("params") or {}
        fn = next((f for n, f, *_ in TOOLS if n == p.get("name")), None)
        if fn is None:
            return dict(content=[dict(type="text", text=f"Unknown tool {p.get('name')}")], isError=True)
        try:
            res = fn(p.get("arguments") or {})
            if isinstance(res, list) and res and isinstance(res[0], dict) and res[0].get("type") in ("text", "image"):
                return dict(content=res)
            return dict(content=[dict(type="text", text=json.dumps(res, ensure_ascii=False, indent=1))])
        except AppError as e:
            return dict(content=[dict(type="text", text=str(e))], isError=True)
        except Exception as e:
            return dict(content=[dict(type="text", text=f"Something went wrong: {e!r}")], isError=True)
    if method == "ping":
        return {}
    if mid is not None:
        raise LookupError(method)
    return None


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if "id" not in msg:  # notification
            continue
        try:
            send(dict(jsonrpc="2.0", id=msg["id"], result=handle(msg)))
        except LookupError:
            send(dict(jsonrpc="2.0", id=msg["id"], error=dict(code=-32601, message=f"Method not found: {msg.get('method')}")))
        except Exception as e:
            send(dict(jsonrpc="2.0", id=msg["id"], error=dict(code=-32603, message=repr(e))))


if __name__ == "__main__":
    main()
