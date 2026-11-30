"""Extras for Reel Studio: person cut-out masks (text behind your head), sound effects, cover options."""
from __future__ import annotations

import os
import re
import subprocess
import wave

from PIL import Image

import captions as cap
import engine
from engine import FPS, H, W, Cancelled, ffmpeg

HERE = os.path.dirname(os.path.abspath(__file__))
SEG_MODEL = os.path.join(HERE, "models", "selfie_segmentation.tflite")
SOUNDS = os.path.join(HERE, "sounds")
SR = 48000


# ---------------------------------------------------------------- person segmentation

_net = None


def _segmenter():
    """MediaPipe's selfie segmentation model, run through OpenCV (no extra install)."""
    global _net
    if _net is None:
        _net = False
        try:
            import cv2
            if os.path.exists(SEG_MODEL) and hasattr(cv2.dnn, "readNetFromTFLite"):
                _net = cv2.dnn.readNetFromTFLite(SEG_MODEL)
        except Exception as e:
            print(f"segmentation unavailable: {e!r}")
            _net = False
    return _net or None


def segment(rgb):
    """rgb: HxWx3 uint8 numpy array -> float mask 256x256 (1 = person)."""
    import cv2
    import numpy as np
    net = _segmenter()
    blob = cv2.dnn.blobFromImage(rgb, 1 / 255.0, (256, 256), swapRB=False)
    net.setInput(blob)
    return np.squeeze(net.forward()).astype(np.float32)


def refine(m, w, h, prev=None):
    """Clean up a raw 256x256 mask and scale it to w x h (uint8)."""
    import cv2
    import numpy as np
    if prev is not None:
        m = 0.55 * m + 0.45 * prev  # steadier edges between frames
    hard = np.clip((m - 0.35) / 0.3, 0, 1)
    big = cv2.resize(hard, (w, h), interpolation=cv2.INTER_LINEAR)
    big = cv2.GaussianBlur(big, (0, 0), 2.2)
    return (big * 255).astype(np.uint8), m


def person_masks(video, seconds, out_path, cancel=None):
    """Masks of the person for the first `seconds` of `video` (1080x1920), saved losslessly.

    Returns (path, head_top) where head_top is 0..1 down the frame, or None if no person is found.
    """
    if _segmenter() is None:
        return None
    import numpy as np
    n = max(1, int(round(seconds * FPS)))
    sw, sh = 288, 512
    dec = subprocess.Popen([ffmpeg(), "-v", "error", "-i", video, "-frames:v", str(n), "-vf", f"scale={sw}:{sh}",
                            "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL)
    enc = subprocess.Popen([ffmpeg(), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{W}x{H}",
                            "-r", str(FPS), "-i", "-", "-c:v", "ffv1", "-pix_fmt", "gray", out_path],
                           stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
    prev, head_top, coverage, got = None, None, [], 0
    try:
        while got < n:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            buf = dec.stdout.read(sw * sh * 3)
            if len(buf) < sw * sh * 3:
                break
            rgb = np.frombuffer(buf, np.uint8).reshape(sh, sw, 3)
            raw = segment(rgb)
            mask, prev = refine(raw, W, H, prev)
            coverage.append(float((raw > 0.5).mean()))
            if head_top is None:
                band = raw[:, 77:179] > 0.5  # middle 40% of the frame
                rows = np.where(band.mean(axis=1) > 0.08)[0]
                if len(rows):
                    head_top = rows[0] / 256
            enc.stdin.write(mask.tobytes())
            got += 1
        # pad if the clip is shorter than the hook
        last = mask if got else np.zeros((H, W), np.uint8)
        for _ in range(n - got):
            enc.stdin.write(last.tobytes())
    finally:
        try:
            enc.stdin.close()
        except Exception:
            pass
        enc.wait()
        dec.stdout.close()
        dec.wait()
    if not coverage or sum(coverage) / len(coverage) < 0.04 or head_top is None:
        return None  # nobody in frame: fall back to a title in front
    return out_path, head_top


# ---------------------------------------------------------------- sound effects

def _load(name):
    import numpy as np
    with wave.open(os.path.join(SOUNDS, name + ".wav")) as w:
        data = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32768
        return data.reshape(-1, w.getnchannels())


LEVELS = {"whoosh": 0.20, "pop": 0.30, "ding": 0.16, "rise": 0.26}


def sound_events(duration, zoom_iv, chunks, has_hook, shots=False):
    """When to play what: a rise under the hook, whooshes on punch-ins, pops/dings on key words."""
    ev = []
    if has_hook:
        ev.append((0.0, "rise"))
    last = -10.0
    for a, _ in zoom_iv or []:
        if a > 1.0 and a - last >= 3.0:
            ev.append((max(0, a - 0.18), "whoosh"))
            last = a
    last_word = -10.0
    for c in chunks or []:
        if c.emph < 0:
            continue
        w = c.words[c.emph]
        if w.s < 1.0 or w.s - last_word < 3.5:
            continue
        if any(abs(w.s - t) < 0.6 for t, _ in ev):
            continue
        kind = "ding" if re.search(r"\d|\$|%", w.text) else "pop"
        ev.append((max(0, w.s - 0.02), kind))
        last_word = w.s
    return sorted(e for e in ev if e[0] < duration - 0.2)


def build_sfx_track(events, duration, out):
    import numpy as np
    n = int(duration * SR) + SR
    track = np.zeros((n, 2), np.float32)
    cache = {}
    for t, name in events:
        if name not in cache:
            cache[name] = _load(name) * LEVELS.get(name, 0.2)
        snd = cache[name]
        i = int(t * SR)
        j = min(n, i + len(snd))
        track[i:j] += snd[:j - i]
    track = np.clip(track[:int(duration * SR)], -1, 1)
    with wave.open(out, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((track * 32767).astype("<i2").tobytes())
    return out


# ---------------------------------------------------------------- covers

def auto_title(words, max_words=8):
    """First sentence of what was said, as a cover title."""
    out = []
    for w in words:
        t = w.text.strip()
        out.append(t)
        if re.search(r"[.?!]$", t) or len(out) >= max_words:
            break
    title = " ".join(out).strip()
    return re.sub(r"[.,;:]+$", "", title)


def _frame(video, t):
    import io
    r = subprocess.run([ffmpeg(), "-v", "error", "-ss", f"{t:.3f}", "-i", video, "-frames:v", "1",
                        "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True)
    if r.returncode or not r.stdout:
        return None
    return Image.open(io.BytesIO(r.stdout)).convert("RGB")


def _pick_times(video, duration, k=3, cancel=None):
    """Frames where a face is clearly visible with both eyes open, spread through the reel."""
    times = [duration * (0.06 + 0.8 * i / 15) for i in range(16)] if duration > 2 else [duration / 2]
    scored = []
    try:
        import cv2
        import numpy as np
        _, face = engine._cascade()
        eye = cv2.CascadeClassifier(os.path.join(cv2.data.haarcascades, "haarcascade_eye.xml")) \
            if face is not None and hasattr(cv2, "data") else None
    except Exception:
        face = eye = None
    for t in times:
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        score = 0.0
        if face is not None:
            im = _frame(video, t)
            if im is None:
                continue
            g = np.array(im.resize((360, 640)).convert("L"))
            faces = face.detectMultiScale(g, 1.1, 6, minSize=(40, 40))
            if len(faces):
                x, y, fw, fh = max(faces, key=lambda f: f[2] * f[3])
                score = fw * fh
                if eye is not None and not eye.empty():
                    eyes = eye.detectMultiScale(g[y:y + fh // 2 + 10, x:x + fw], 1.1, 5)
                    score *= 1.6 if len(eyes) >= 2 else 0.8
        scored.append((score, t))
    scored.sort(reverse=True)
    picked = []
    gap = max(1.0, duration * 0.12)
    for sc, t in scored:
        if all(abs(t - p) >= gap for p in picked):
            picked.append(t)
        if len(picked) == k:
            break
    for t in times:  # top up if the video is short or faceless
        if len(picked) == k:
            break
        if t not in picked:
            picked.append(t)
    return sorted(picked)[:k]


def _behind_cover(img, title, font):
    import numpy as np
    title_img = cap.render_hook_serif(title, font)
    if _segmenter() is None:
        return None
    raw = segment(np.array(img.resize((288, 512))))
    mask, _ = refine(raw, W, H)
    rows = np.where((raw[:, 77:179] > 0.5).mean(axis=1) > 0.08)[0]
    if not len(rows) or (raw > 0.5).mean() < 0.04:
        return None
    y = int(max(H * 0.07, min(H * 0.40, rows[0] / 256 * H + H * 0.05 - title_img.height / 2)))
    base = img.convert("RGBA")
    base.alpha_composite(title_img, (0, y))
    person = img.convert("RGBA")
    person.putalpha(Image.fromarray(mask))
    base.alpha_composite(person)
    return base


def _shade(img, top=True, bottom=False):
    """Soft dark gradient so titles read on bright footage."""
    g = Image.new("L", (1, 256))
    for i in range(256):
        v = 0
        if top:
            v = max(v, int(120 * max(0, 1 - i / 110)))
        if bottom:
            v = max(v, int(140 * max(0, (i - 150) / 106)))
        g.putpixel((0, i), v)
    g = g.resize(img.size)
    dark = Image.new("RGBA", img.size, (0, 0, 0, 255))
    dark.putalpha(g)
    out = img.convert("RGBA")
    out.alpha_composite(dark)
    return out


def make_covers(video, duration, title, s, paths, work, cancel=None, on_progress=None):
    """Three cover options with different title treatments. Returns the saved paths."""
    times = _pick_times(video, duration, 3, cancel)
    if not title:  # nothing to write on them: still offer three good frames
        out = []
        for t, path in zip(times, paths):
            img = _frame(video, t)
            if img is not None:
                img.resize((W, H)).save(path, quality=92)
                out.append(path)
        return out
    if on_progress:
        on_progress(0.5)
    out = []
    styles = ["behind", "box", "bold"]
    # lead with the style the person picked for their hook
    pref = s.get("hook_style", "behind")
    styles.sort(key=lambda x: x != pref)
    for k, (t, style, path) in enumerate(zip(times, styles, paths)):
        img = _frame(video, t)
        if img is None:
            continue
        img = img.resize((W, H))
        res = None
        if style == "behind":
            res = _behind_cover(img, title, s.get("hook_font") or "Instrument Serif")
            if res is None:
                res = _shade(img)
                res.alpha_composite(cap.render_hook_serif(title, s.get("hook_font") or "Instrument Serif", shadow=True),
                                    (0, int(H * 0.12)))
        elif style == "box":
            res = img.convert("RGBA")
            res.alpha_composite(cap.render_hook(title, s["caption_font"], s["accent"]), (0, int(H * 0.16)))
        else:
            res = _shade(img, top=False, bottom=True)
            b = cap.render_hook_bold(title, s["caption_font"], s["accent"])
            res.alpha_composite(b, (0, int(H * 0.60 - b.height / 2)))
        res.convert("RGB").save(path, quality=92)
        out.append(path)
        if on_progress:
            on_progress(0.5 + 0.5 * (k + 1) / 3)
    return out
