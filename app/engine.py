"""Reel Studio editing engine.

raw clip -> transcript (faster-whisper, on-device)
         -> jump cuts (dead air + filler words removed)
         -> 9:16 reframe + color look
         -> punch-in zooms, animated captions, optional hook title
         -> voice cleanup, optional ducked music, loudness normalised
         -> 1080x1920 H.264 MP4 ready for Reels / TikTok / Shorts
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import wave
from concurrent.futures import ThreadPoolExecutor

import captions as cap
from captions import Word

FPS = 30
W, H = 1080, 1920
IS_MAC = sys.platform == "darwin"

HOME = os.environ.get("REELSTUDIO_HOME") or os.path.join(
    os.path.expanduser("~"), "Library", "Application Support", "Reel Studio") if IS_MAC else \
    os.environ.get("REELSTUDIO_HOME", os.path.join(os.path.expanduser("~"), ".reelstudio"))
MODELS_DIR = os.path.join(HOME, "models")

DEFAULTS = dict(
    cut="tight",              # off | natural | tight | snappy
    remove_fillers=True,
    remove_breaths=True,      # turn breaths and noise between words right down
    zoom=True,
    caption_style="pop",      # pop | clean | boxed | none
    caption_font="Montserrat",
    accent="#FFE14D",
    caption_position="lower",  # upper | middle | lower
    look="natural",           # none | natural | warm | bright | moody | golden
    frame="crop",             # crop | blur
    denoise=True,
    hook_text="",
    hook_seconds=3.0,
    music_path="",
    music_volume=0.12,
    language="en",            # en | auto | es | fr ...
    custom_words="",
    quality="standard",       # standard | best
    caption_size="m",         # s | m | l
    handle="",                # e.g. @yourname, shown small near the bottom
    emphasis="words",         # off | words | emoji  (stand-out keywords in captions)
    face_follow=True,         # keep the face in frame when cropping wide clips
    remove_retakes=True,      # retakes, false starts and stumbles come out (the last take stays)
    max_length=60,            # seconds; 0 = no limit. Tightens pacing to fit, never speeds the voice up
    sounds=True,              # whoosh on zooms, pops on key words, a rise under the hook title
    hook_style="behind",      # behind (serif, behind your head) | box | bold
    hook_font="Instrument Serif",
)

CAPTION_SCALE = {"s": 0.84, "m": 1.0, "l": 1.18}

CUT_PRESETS = {
    "off": None,
    "natural": dict(max_gap=0.40, pad_in=0.10, pad_out=0.14),
    "tight":   dict(max_gap=0.16, pad_in=0.06, pad_out=0.09),
    "snappy":  dict(max_gap=0.06, pad_in=0.04, pad_out=0.06),
}

LOOKS = {
    "none": "",
    "natural": "eq=contrast=1.05:saturation=1.12,unsharp=5:5:0.45",
    "warm": ("colorbalance=rs=0.04:gs=0.01:bs=-0.05:rm=0.03:bm=-0.04:rh=0.02:bh=-0.03,"
             "eq=contrast=1.05:saturation=1.15:brightness=0.015,unsharp=5:5:0.4"),
    "bright": ("eq=brightness=0.035:contrast=0.97:saturation=1.06:gamma=1.07,"
               "colorbalance=bs=0.015:bm=0.02,curves=master='0/0.035 0.5/0.53 1/1',unsharp=5:5:0.4"),
    "moody": ("eq=contrast=1.13:saturation=0.82:brightness=-0.025,"
              "colorbalance=rs=-0.04:bs=0.05:rh=0.06:bh=-0.05,vignette=PI/5,unsharp=5:5:0.35"),
    "golden": ("colorbalance=rs=0.07:gs=0.03:bs=-0.07:rm=0.05:gm=0.02:bm=-0.05,"
               "eq=contrast=1.04:saturation=1.2:gamma=1.03,curves=master='0/0.03 1/0.98',vignette=PI/6,unsharp=5:5:0.35"),
}


class Cancelled(Exception):
    pass


class EditError(Exception):
    pass


# ---------------------------------------------------------------- ffmpeg helpers

_FF = None
_FILTERS = None
_ENCODERS = None


def _works(path):
    try:
        out = subprocess.run([path, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=20)
        return out.returncode == 0, out.stdout
    except Exception:
        return False, ""


def ffmpeg():
    """Locate a working ffmpeg. Prefers one with libx264."""
    global _FF, _ENCODERS
    if _FF:
        return _FF
    cands = []
    if os.environ.get("REELSTUDIO_FFMPEG"):
        cands.append(os.environ["REELSTUDIO_FFMPEG"])
    try:
        import imageio_ffmpeg
        cands.append(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:
        pass
    cands += ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", shutil.which("ffmpeg") or ""]
    fallback = None
    for c in cands:
        if not c or not os.path.exists(c):
            continue
        ok, enc = _works(c)
        if not ok:
            continue
        if "libx264" in enc:
            _FF, _ENCODERS = c, enc
            return _FF
        fallback = fallback or (c, enc)
    if fallback:
        _FF, _ENCODERS = fallback
        return _FF
    raise EditError("Couldn't find ffmpeg. Try re-running setup (delete the 'Reel Studio' folder in "
                    "~/Library/Application Support and open the app again).")


def has_filter(name):
    """Whether this ffmpeg has a filter. Works with old and new `-filters` layouts
    (ffmpeg 9 dropped a flag column), and falls back to asking about the one filter."""
    global _FILTERS
    if _FILTERS is None:
        out = subprocess.run([ffmpeg(), "-hide_banner", "-filters"], capture_output=True, text=True,
                             errors="replace").stdout
        _FILTERS = set(re.findall(r"^\s*[.A-Z|]{2,4}\s+(\w+)\s+[A-Z|N]*->[A-Z|N]*", out, re.M))
    if name in _FILTERS:
        return True
    if len(_FILTERS) > 50:
        return False  # the list parsed fine and the filter isn't in it
    r = subprocess.run([ffmpeg(), "-hide_banner", "-h", f"filter={name}"], capture_output=True, text=True,
                       errors="replace")
    ok = r.returncode == 0 and "Unknown filter" not in (r.stdout + r.stderr)
    if ok:
        _FILTERS.add(name)
    return ok


def self_test():
    """Run a tiny edit through every filter family Reel Studio relies on. Raises EditError if any fail."""
    missing = [f for f in ("loudnorm", "overlay", "acompressor", "highpass", "amix", "fade", "tpad", "apad",
                           "alphamerge", "sidechaincompress") if not has_filter(f)]
    if missing:
        raise EditError("This ffmpeg is missing: " + ", ".join(missing))
    r = subprocess.run([ffmpeg(), "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=320x568:d=0.5:r=30",
                        "-f", "lavfi", "-i", "sine=f=300:d=0.5:r=48000",
                        "-filter_complex", "[0:v]split[a][b];[a][b]overlay=0:0,format=yuv420p[v];"
                                           "[1:a]highpass=f=75,acompressor,loudnorm=I=-14[au]",
                        "-map", "[v]", "-map", "[au]", *video_codec(), "-c:a", "aac", "-f", "null", "-"], capture_output=True, text=True, errors="replace", timeout=120)
    if r.returncode != 0:
        raise EditError("Test edit failed: " + r.stderr[-400:])
    return True


def video_codec(quality="standard"):
    ffmpeg()
    if "libx264" in (_ENCODERS or ""):
        if quality == "best":
            return ["-c:v", "libx264", "-preset", "medium", "-crf", "17"]
        return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18"]
    if "h264_videotoolbox" in (_ENCODERS or ""):
        return ["-c:v", "h264_videotoolbox", "-b:v", "14M" if quality == "best" else "10M"]
    return ["-c:v", "mpeg4", "-q:v", "2"]


def intermediate_codec():
    ffmpeg()
    if "libx264" in (_ENCODERS or ""):
        return ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "12"]
    return ["-c:v", "mpeg4", "-q:v", "1"]


_HW = None


def hw_decode_args():
    """Use the Mac's hardware video decoder when this ffmpeg supports it (much faster for iPhone HEVC)."""
    global _HW
    if _HW is None:
        _HW = []
        if IS_MAC:
            try:
                out = subprocess.run([ffmpeg(), "-hide_banner", "-hwaccels"], capture_output=True, text=True).stdout
                if "videotoolbox" in out:
                    _HW = ["-hwaccel", "videotoolbox"]
            except Exception:
                pass
    return list(_HW)


def run(cmd, total=None, on_progress=None, cancel=None):
    """Run ffmpeg, report progress (0..1) from -progress output, honour cancel."""
    if total:
        cmd = cmd[:1] + ["-progress", "pipe:1", "-nostats"] + cmd[1:]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE if total else subprocess.DEVNULL,
                         stderr=subprocess.PIPE, text=True, errors="replace")
    err_lines = []

    def drain():
        for line in p.stderr:
            err_lines.append(line)
            if len(err_lines) > 200:
                del err_lines[:100]

    t = threading.Thread(target=drain, daemon=True)
    t.start()
    if total:
        for line in p.stdout:
            if cancel is not None and cancel.is_set():
                p.kill()
                raise Cancelled()
            if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                try:
                    us = int(line.split("=")[1])
                    if on_progress:
                        on_progress(min(1.0, us / 1e6 / total))
                except ValueError:
                    pass
    while True:
        try:
            p.wait(timeout=0.5)
            break
        except subprocess.TimeoutExpired:
            if cancel is not None and cancel.is_set():
                p.kill()
                raise Cancelled()
    t.join(timeout=2)
    if p.returncode != 0:
        tail = "".join(err_lines[-15:])
        raise EditError(f"ffmpeg failed:\n{tail}")


# ---------------------------------------------------------------- probing

def probe(path, audio_only_ok=False):
    out = subprocess.run([ffmpeg(), "-hide_banner", "-i", path], capture_output=True, text=True,
                         errors="replace").stderr
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", out)
    duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0
    has_audio = bool(re.search(r"Stream #.*Audio:", out))
    vlines = [l for l in re.findall(r"Stream #.*Video:.*", out) if "attached pic" not in l]
    if not vlines:
        if audio_only_ok and has_audio and duration:
            return dict(duration=duration, width=0, height=0, has_audio=True, hdr=None, audio_only=True)
        raise EditError("That file doesn't have any video in it.")
    vline = vlines[0]
    hdr = "pq" if "smpte2084" in vline else "hlg" if "arib-std-b67" in vline else None
    # effective (auto-rotated) size from an actual decoded frame
    from PIL import Image
    fr = subprocess.run([ffmpeg(), "-v", "error", "-i", path, "-map", "0:V:0?", "-frames:v", "1", "-f", "image2pipe",
                         "-vcodec", "png", "-"], capture_output=True)
    if fr.returncode != 0 or not fr.stdout:
        raise EditError("Couldn't read the video (unsupported or damaged file).")
    im = Image.open(io.BytesIO(fr.stdout))
    w, h = im.size
    if not duration:
        raise EditError("Couldn't read the video length.")
    return dict(duration=duration, width=w, height=h, has_audio=has_audio, hdr=hdr)


# ---------------------------------------------------------------- transcription

_models = {}
_model_lock = threading.Lock()


def model_name(language):
    return "small.en" if language in ("en", "", None) else "small"


def get_model(name):
    from faster_whisper import WhisperModel
    with _model_lock:
        if name not in _models:
            os.makedirs(MODELS_DIR, exist_ok=True)
            _models[name] = WhisperModel(name, device="cpu", compute_type="int8",
                                         download_root=MODELS_DIR, cpu_threads=max(2, (os.cpu_count() or 4) - 1))
        return _models[name]


def load_wav(path):
    """16 kHz mono 16-bit WAV (as written by our ffmpeg call) -> float32 numpy array in -1..1."""
    import wave
    import numpy as np
    with wave.open(path, "rb") as w:
        if w.getsampwidth() != 2 or w.getframerate() != 16000:
            raise EditError("Unexpected audio format while transcribing.")
        data = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
        if w.getnchannels() > 1:
            data = data.reshape(-1, w.getnchannels()).mean(axis=1)
    return (data.astype(np.float32) / 32768.0).copy()


def transcribe(wav, settings, on_progress=None, cancel=None):
    fake = os.environ.get("REELSTUDIO_FAKE_WORDS")  # developer testing only
    if fake:
        return [Word(t, a, b) for t, a, b in json.load(open(fake))]
    lang = settings.get("language") or "en"
    model = get_model(model_name(lang))
    prompt_bits = []
    if settings.get("remove_fillers"):
        # nudges Whisper to actually write the ums/uhs down so we can cut them
        prompt_bits.append("Umm, so, uh, I was like, hmm, okay.")
    cw = (settings.get("custom_words") or "").strip()
    if cw:
        prompt_bits.append(cw if cw.endswith(".") else cw + ".")
    kwargs = dict(word_timestamps=True, vad_filter=True,
                  vad_parameters=dict(min_silence_duration_ms=250, speech_pad_ms=120),
                  condition_on_previous_text=False, beam_size=5,
                  initial_prompt=" ".join(prompt_bits) or None)
    if lang not in ("auto", ""):
        kwargs["language"] = lang
    # Hand Whisper the samples ourselves: its own file reader breaks with newer PyAV releases
    # (PyAV 19 removed an option faster-whisper still passes).
    segments, info = model.transcribe(load_wav(wav), **kwargs)
    words = []
    total = max(0.1, info.duration)
    for seg in segments:
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        for w in (seg.words or []):
            if w.word.strip():
                words.append(Word(w.word, float(w.start), float(w.end)))
        if on_progress:
            on_progress(min(1.0, seg.end / total))
    return words

# ---------------------------------------------------------------- listening to the sound itself
# Whisper's word timings are loose: a word often "lasts" through the pause after it, and an "um" it didn't
# write down gets glued onto the next word. Checking where there's actually voice fixes both, so pauses,
# ums and breaths can really be cut.

HOP = 0.01  # seconds per analysis frame


def audio_envelope(wav):
    """Per 10 ms of a 16 kHz mono wav: loudness (dB), noisiness (zero-crossing rate) and brightness
    (spectral centroid, Hz). A hummed "mmm"/"umm" is a steady, very dark sound; words are much brighter."""
    import numpy as np
    x = load_wav(wav)
    step = int(16000 * HOP)
    n = len(x) // step
    if n == 0:
        return np.zeros(0), np.zeros(0), np.zeros(0)
    fr = x[:n * step].reshape(n, step)
    db = 20 * np.log10(np.sqrt((fr ** 2).mean(axis=1)) + 1e-7)
    zcr = (np.abs(np.diff(np.signbit(fr).astype(np.int8), axis=1)) > 0).mean(axis=1)
    win = 2 * step  # 20 ms windows for a usable spectrum
    pad = np.concatenate([x[:n * step], np.zeros(step)])
    idx = np.arange(n)[:, None] * step + np.arange(win)[None, :]
    centroid = np.zeros(n)
    freqs = np.fft.rfftfreq(win, 1 / 16000)
    for k in range(0, n, 4000):  # in chunks, to keep memory small on long clips
        mag = np.abs(np.fft.rfft(pad[idx[k:k + 4000]] * np.hanning(win), axis=1))
        centroid[k:k + 4000] = (mag * freqs).sum(axis=1) / (mag.sum(axis=1) + 1e-9)
    return db, zcr, centroid


def _runs(mask):
    """[(start, end)] index ranges where mask is True."""
    import numpy as np
    m = np.concatenate([[False], mask, [False]]).astype(np.int8)
    d = np.diff(m)
    return list(zip(np.where(d == 1)[0], np.where(d == -1)[0]))


def voice_activity(db, zcr, centroid=None):
    """Which frames have a voice in them (not silence, room noise, breaths or a hummed "umm")."""
    import numpy as np
    if len(db) == 0:
        return np.zeros(0, bool), np.zeros(0, bool), {}
    floor = float(np.percentile(db, 10))
    loud = float(np.percentile(db, 97))
    thr = max(floor + 9, loud - 32)
    sound = db > thr
    # breaths are noisy (lots of zero crossings) and well below the voice
    breathy = (zcr > 0.28) & (db < loud - 15)
    voiced = sound & ~breathy
    # tidy up: fill tiny holes, drop tiny blips
    for a, b in _runs(~voiced):
        if 0 < a and b < len(voiced) and b - a <= 6:
            voiced[a:b] = True
    for a, b in _runs(voiced):
        if b - a < 4:
            voiced[a:b] = False
    if centroid is not None:
        # "mmm", "umm", "hmm": dark (energy all down low), not noisy, and held for a while
        dark = voiced & (centroid < 380) & (zcr < 0.08)
        for a, b in _runs(dark):
            if b - a >= 18:
                a, b = max(0, a - 3), min(len(voiced), b + 3)  # and its soft start and end
                voiced[a:b] = False
                sound[a:b] = False
        for a, b in _runs(voiced):
            if b - a < 4:
                voiced[a:b] = False
    return voiced, sound, dict(floor=floor, loud=loud, thr=thr)


def refine_words(words, wav):
    """Snap each word to where the voice really is. Words keep their text; only their times move."""
    try:
        db, zcr, centroid = audio_envelope(wav)
    except Exception as e:
        print(f"couldn't analyse audio: {e!r}", file=sys.stderr)
        return words
    voiced, sound, lv = voice_activity(db, zcr, centroid)
    import numpy as np
    n = len(voiced)
    if not n or not words:
        return words
    fi = lambda t: max(0, min(n, int(round(t / HOP))))
    out, prev_e = [], 0.0
    for k, w in enumerate(words):
        lo, hi = max(prev_e, w.s - 0.08), w.e + 0.06
        if k + 1 < len(words):
            hi = min(hi, max(w.e, words[k + 1].s + 0.02))
        a, b = fi(lo), fi(hi)
        regs = [(a + x, a + y) for x, y in _runs(voiced[a:b])]
        if not regs:
            out.append(Word(w.text, max(w.s, prev_e), max(w.e, max(w.s, prev_e) + 0.05)))
            prev_e = out[-1].e
            continue
        merged = [list(regs[0])]
        for x, y in regs[1:]:
            if x - merged[-1][1] <= 15:   # gaps under 0.15 s are inside the word
                merged[-1][1] = y
            else:
                merged.append([x, y])
        # more than one burst: Whisper glued something on (an "uh", a cough, the next word's start).
        # Keep the burst closest to how long this word should take to say.
        x, y = merged[-1]
        if len(merged) > 1:
            letters = len(re.sub(r"[^\w]", "", w.text)) or 1
            expect = 0.05 + 0.065 * letters
            x, y = min(merged, key=lambda r: abs(np.log(max(0.03, (r[1] - r[0]) * HOP) / expect)))
        # keep soft starts and endings ("s", "f", "th") that run straight into the voiced part
        while x > a and sound[x - 1] and (merged[0][0] - x) < 20:
            x -= 1
        while y < b and sound[y] and (y - merged[-1][1]) < 20:
            y += 1
        s = max(lo, x * HOP - 0.02, prev_e)
        e = min(hi, y * HOP + 0.03)
        if e - s < 0.05:
            e = s + 0.05
        out.append(Word(w.text, round(s, 3), round(e, 3)))
        prev_e = out[-1].e
    return out


def voice_track(joined, work, words, gate=True):
    """The edited voice as a wav, with breaths and noise between words turned down. Also returns how loud
    the voice is, so sound effects can sit at the right level."""
    import numpy as np
    raw = os.path.join(work, "voice_raw.wav")
    run([ffmpeg(), "-y", "-v", "error", "-i", joined, "-vn", "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", raw])
    with wave.open(raw) as f:
        x = np.frombuffer(f.readframes(f.getnframes()), "<i2").astype(np.float32).reshape(-1, 2) / 32768
    sr = 48000
    mono = x.mean(axis=1)
    hop = int(sr * 0.02)
    nfr = len(mono) // hop
    level = 0.1
    if nfr:
        rms = np.sqrt((mono[:nfr * hop].reshape(nfr, hop) ** 2).mean(axis=1))
        loud = rms[rms > np.percentile(rms, 60)] if (rms > 0).any() else rms
        level = float(np.percentile(loud, 80)) if len(loud) else 0.1
    if gate and words:
        g = np.ones(len(mono), np.float32)
        ramp = int(sr * 0.015)
        quiet = 0.1  # -20 dB
        edges = [(0.0, words[0].s)] + [(a.e, b.s) for a, b in zip(words, words[1:])] + [(words[-1].e, len(mono) / sr)]
        for a, b in edges:
            a, b = a + 0.03, b - 0.03
            if b - a < 0.08:
                continue
            i, j = int(a * sr), int(b * sr)
            r = min(ramp, (j - i) // 3)
            g[i:j] = quiet
            if r > 0:
                g[i:i + r] = np.linspace(1, quiet, r)
                g[j - r:j] = np.linspace(quiet, 1, r)
        x = x * g[:, None]
    out = os.path.join(work, "voice.wav")
    with wave.open(out, "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(sr)
        f.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
    os.remove(raw)
    return out, max(0.005, level)



# ---------------------------------------------------------------- cut planning

# short words that are fine to drop when doubled ("the the", "I I")
FUNCTION_WORDS = {"i", "the", "a", "an", "to", "and", "so", "we", "it", "my", "you", "that", "like", "is", "was",
                  "in", "of", "but", "if", "this", "its", "it's", "i'm", "im", "for", "on", "with", "just", "um", "uh"}


def _norm(t):
    return re.sub(r"[^a-z0-9']", "", t.lower().replace("’", "'"))


def find_retakes(words):
    """Indices of words that belong to an abandoned take, a false start or a stumble.

    The later take is always the one kept. Heuristics only, tuned to be conservative:
      - immediate repeats ("I think I think", "the the")
      - a phrase that is (almost) restarted by one of the next few phrases
    """
    n = len(words)
    toks = [_norm(w.text) for w in words]
    drop = set()

    # 1. stumbles: a run of 1-3 words said twice in a row
    for size in (3, 2, 1):
        i = 0
        while i + 2 * size <= n:
            a, b = toks[i:i + size], toks[i + size:i + 2 * size]
            close = words[i + size].s - words[i + size - 1].e < 1.2
            if (all(a) and a == b and close and not drop.intersection(range(i, i + 2 * size))
                    and (size > 1 or a[0] in FUNCTION_WORDS)):
                drop.update(range(i, i + size))
                i += size
                continue
            i += 1

    # 2. phrases, split on sentence ends and pauses
    phrases, start = [], 0
    for i in range(n):
        end_here = (i == n - 1 or re.search(r"[.?!]$", words[i].text.strip())
                    or words[i + 1].s - words[i].e > 0.55)
        if end_here:
            phrases.append((start, i + 1))
            start = i + 1

    import difflib
    for pi, (a0, a1) in enumerate(phrases):
        a = [toks[k] for k in range(a0, a1) if k not in drop and toks[k]]
        if len(a) < 2 and not (len(a) == 1 and a[0] in FUNCTION_WORDS):
            continue
        for pj in range(pi + 1, min(pi + 4, len(phrases))):
            b0, b1 = phrases[pj]
            if words[b0].s - words[a1 - 1].e > 20:
                break
            b = [toks[k] for k in range(b0, b1) if toks[k]]
            if not b or b[0] != a[0] or len(b) < len(a) * 0.8:
                continue
            head = b[:len(a) + 3]
            sm = difflib.SequenceMatcher(a=a, b=head, autojunk=False)
            matched = sum(m.size for m in sm.get_matching_blocks())
            complete = bool(re.search(r"[.?!]$", words[a1 - 1].text.strip()))
            # A finished sentence only counts as a retake when every word of it comes back, in order,
            # in the next take ("This is the best serum." -> "This is honestly the best serum ever.").
            # Parallel sentences ("Step 1 is..." / "Step 2 is...") differ in a word, so they stay.
            need = 1.0 if complete else 0.8
            if len(a) <= 2:
                need = 1.0  # tiny fragments must match exactly ("So the— So the reason")
            if matched / len(a) >= need:
                drop.update(range(a0, a1))
                break
    return drop


def drop_mask(words, s, edits=None):
    """Which words come out, and why: 'filler', 'retake', 'you' (cut in the editor) or 'trim'."""
    n = len(words)
    why = [""] * n
    if s.get("remove_fillers"):
        for i, w in enumerate(words):
            if cap.is_filler(w.text):
                why[i] = "filler"
    if s.get("remove_retakes", True):
        for i in find_retakes(words):
            why[i] = why[i] or "retake"
    edits = edits or {}
    for i in edits.get("keep", []):
        if 0 <= i < n:
            why[i] = ""
    for i in edits.get("drop", []):
        if 0 <= i < n:
            why[i] = "you"
    trim = edits.get("trim")
    if trim:
        ta, tb = trim
        for i, w in enumerate(words):
            if w.e <= ta + 0.02 or w.s >= tb - 0.02:
                why[i] = "trim"
    return why


def plan_cuts(words, duration, preset, drop, trim=None):
    """Return (segments, kept_words). Segments are (start, end) in source time.

    drop: list of truthy values (one per word) for words that should be cut out.
    """
    q = lambda t: round(t * FPS) / FPS
    lo, hi = (max(0.0, trim[0]), min(duration, trim[1])) if trim else (0.0, duration)
    drop = [bool(x) for x in drop]
    kept = [w for w, d in zip(words, drop) if not d]
    if not kept:
        return [(q(lo), q(hi))], kept
    keep_all = preset is None
    if keep_all:
        if not any(drop) and not trim:
            return [(0.0, q(duration))], kept
        # keep every pause, only lift out the dropped words
        preset = dict(max_gap=1e9, pad_in=0.06, pad_out=0.10)

    spans = []  # [start, end, hard_start]
    for i, w in enumerate(words):
        if drop[i]:
            continue
        s, e = w.s - preset["pad_in"], w.e + preset["pad_out"]
        hard = False
        if i > 0 and drop[i - 1]:
            # keep-all mode keeps the whole pause; otherwise just a little lead-in
            s, hard = (words[i - 1].e if keep_all else max(s, words[i - 1].e)), True
        if i + 1 < len(words) and drop[i + 1]:
            e = words[i + 1].s if keep_all else min(e, words[i + 1].s)
        if i + 1 < len(words) and not drop[i + 1]:
            e = min(e, max(w.e, words[i + 1].s))  # never pad into the next word
        spans.append([max(lo, s), min(hi, e), hard])

    merged = []
    for s, e, hard in spans:
        if e <= s:
            continue
        if merged and not hard and s - merged[-1][1] <= preset["max_gap"]:
            merged[-1][1] = max(merged[-1][1], e)
        elif merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])

    segs = []
    for s, e in merged:
        s = max(lo, int(s * FPS) / FPS)
        e = min(q(hi), -(-e * FPS // 1) / FPS)
        if segs and s <= segs[-1][1]:
            segs[-1] = (segs[-1][0], max(segs[-1][1], e))
        elif e - s >= 2 / FPS:
            segs.append((s, e))
    if keep_all and segs:
        first_kept = next(i for i, d in enumerate(drop) if not d)
        last_kept = max(i for i, d in enumerate(drop) if not d)
        if not any(drop[:first_kept]):
            segs[0] = (q(lo), segs[0][1])
        if not any(drop[last_kept + 1:]):
            segs[-1] = (segs[-1][0], q(hi))
    return segs or [(q(lo), q(hi))], kept


PACE_ORDER = ["off", "natural", "tight", "snappy"]


def plan_edit(words, duration, s, edits=None):
    """Full edit plan: which words stay, the source segments, and whether it fits the length target."""
    why = drop_mask(words, s, edits)
    trim = (edits or {}).get("trim")
    pace = s.get("cut", "tight")
    segs, kept = plan_cuts(words, duration, CUT_PRESETS.get(pace), why, trim)
    total = sum(b - a for a, b in segs)
    target = float(s.get("max_length") or 0)
    tightened = None
    if target and total > target + 0.5 and pace != "off":
        # tighten the pacing before giving up; never speeds the voice up
        for p in PACE_ORDER[PACE_ORDER.index(pace) + 1:]:
            segs, kept = plan_cuts(words, duration, CUT_PRESETS[p], why, trim)
            total = sum(b - a for a, b in segs)
            tightened = p
            if total <= target + 0.5:
                break
    over = bool(target and total > target + 0.5)
    return dict(segs=segs, kept=kept, why=why, duration=total, over_target=over, tightened=tightened)


def retime(words, segs):
    """Map source-time words onto the edited timeline."""
    out, offsets, acc = [], [], 0.0
    for s, e in segs:
        offsets.append(acc)
        acc += e - s
    j = 0
    for w in words:
        mid = (w.s + w.e) / 2
        while j < len(segs) - 1 and mid > segs[j][1]:
            j += 1
        s, e = segs[j]
        if mid < s or mid > e:
            continue
        ns = offsets[j] + max(0.0, w.s - s)
        ne = offsets[j] + min(e - s, w.e - s)
        out.append(Word(w.text, ns, max(ns + 0.05, ne)))
    return out, offsets[1:], acc


# ---------------------------------------------------------------- filters

def reframe_filter(info, mode, framing=None, d=1.0):
    ar = info["width"] / info["height"]
    if abs(ar - 9 / 16) < 0.02:
        return f"[vin]scale={W}:{H}:flags=lanczos,setsar=1[vr]"
    if mode != "blur" and framing and ar > 9 / 16:
        x0, x1 = framing
        cx = f"({x0:.4f}+({x1 - x0:.4f})*min(1,t/{max(d, 0.1):.3f}))" if abs(x1 - x0) > 1e-4 else f"{x0:.4f}"
        return (f"[vin]scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,"
                f"crop={W}:{H}:'max(0,min(in_w-{W},{cx}*in_w-{W}/2))':0,setsar=1[vr]")
    if mode == "blur" and ar > 9 / 16 + 0.05:
        return (f"[vin]split=2[bga][fga];"
                f"[bga]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,"
                f"boxblur=10:2,eq=brightness=-0.06:saturation=1.1,scale={W}:{H}[bg];"
                f"[fga]scale={W}:-2:flags=lanczos[fg];"
                f"[bg][fg]overlay=(W-w)/2:(H-h)/2-80,setsar=1[vr]")
    return (f"[vin]scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={W}:{H}:(in_w-{W})/2:(in_h-{H})*0.45,setsar=1[vr]")


def hdr_filter(kind):
    """iPhones record HDR (HLG) by default; map it to normal SDR so colors don't come out grey and flat."""
    if not kind or not (has_filter("zscale") and has_filter("tonemap")):
        return ""
    tin = "arib-std-b67" if kind == "hlg" else "smpte2084"
    algo = "mobius:param=0.3" if kind == "hlg" else "hable"
    return (f"zscale=tin={tin}:min=bt2020nc:pin=bt2020:rin=tv:t=linear:npl=100,format=gbrpf32le,"
            f"zscale=p=bt709,tonemap=tonemap={algo}:desat=0,zscale=t=bt709:m=bt709:r=tv")


# ---------------------------------------------------------------- face follow

def _cascade():
    try:
        import cv2
    except Exception:
        return None, None
    paths = []
    if hasattr(cv2, "data"):
        paths.append(os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml"))
    paths.append(os.path.join(os.path.dirname(cv2.__file__), "data", "haarcascade_frontalface_default.xml"))
    for p in paths:
        if os.path.exists(p):
            c = cv2.CascadeClassifier(p)
            if not c.empty():
                return cv2, c
    return None, None


def face_track(src, info, cancel=None, on_progress=None, rate=3):
    """Sample a few frames a second and find the speaker's face. Returns [(t, cx)] with cx in 0..1, or None."""
    cv2, cascade = _cascade()
    if cascade is None:
        return None
    import numpy as np
    sw = 480
    sh = max(2, int(round(sw * info["height"] / info["width"] / 2)) * 2)
    p = subprocess.Popen([ffmpeg(), "-v", "error", *hw_decode_args(), "-i", src, "-an",
                          "-vf", f"fps={rate},scale={sw}:{sh}", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    size, n, hits = sw * sh, 0, []
    total = max(1, int(info["duration"] * rate))
    min_face = max(24, int(min(sw, sh) * 0.10))
    try:
        while True:
            if cancel is not None and cancel.is_set():
                p.kill()
                raise Cancelled()
            buf = p.stdout.read(size)
            if len(buf) < size:
                break
            img = np.frombuffer(buf, np.uint8).reshape(sh, sw)
            faces = cascade.detectMultiScale(img, scaleFactor=1.1, minNeighbors=6, minSize=(min_face, min_face))
            if len(faces):
                x, y, fw, fh = max(faces, key=lambda f: f[2] * f[3])
                hits.append((n / rate, float((x + fw / 2) / sw)))
            n += 1
            if on_progress and n % 10 == 0:
                on_progress(min(1.0, n / total))
    finally:
        p.stdout.close()
        p.wait()
    if n == 0 or len(hits) < max(3, 0.2 * n):
        return None  # not a talking-head shot; keep the centre crop
    # drop jumpy outliers (false detections) with a running median
    xs = [h[1] for h in hits]
    smooth = []
    for i in range(len(xs)):
        win = sorted(xs[max(0, i - 3): i + 4])
        smooth.append(win[len(win) // 2])
    return [(t, x) for (t, _), x in zip(hits, smooth)]


def segment_framing(track, a, b):
    """Face centre at the start and end of a source segment (a, b): hold still, or pan gently if they move."""
    if not track:
        return None

    def near(t0, t1):
        pts = [x for t, x in track if t0 <= t <= t1]
        if not pts:  # nothing in the window: use the closest detection
            pts = [min(track, key=lambda tx: abs(tx[0] - (t0 + t1) / 2))[1]]
        pts.sort()
        return pts[len(pts) // 2]

    whole = near(a, b)
    if b - a < 3.0:
        return whole, whole
    x0, x1 = near(a, a + 1.5), near(b - 1.5, b)
    if abs(x1 - x0) < 0.07:
        return whole, whole
    return x0, x1


def look_filter(name):
    f = LOOKS.get(name, "")
    if not f:
        return ""
    if "vignette" in f and not has_filter("vignette"):
        f = re.sub(r",?vignette=[^,]+", "", f)
    if "curves" in f and not has_filter("curves"):
        f = re.sub(r",?curves=master='[^']+'", "", f)
    return f.strip(",")


def zoom_intervals(cut_points, duration, words, every=4.5, min_gap=1.2):
    """Alternate between wide and punched-in framing at cuts (and on long takes)."""
    toggles, last = [], 0.0
    sentence_ends = [w.e for w in words if re.search(r"[.?!]$", w.text.strip())]
    candidates = sorted(set([round(c, 3) for c in cut_points] + [round(t, 3) for t in sentence_ends]))
    for c in candidates:
        is_cut = any(abs(c - x) < 1e-3 for x in cut_points)
        if c - last >= (min_gap if is_cut else every) and duration - c > 0.8:
            toggles.append(c)
            last = c
    # very long unbroken takes: punch in every ~5s anyway
    bounds = [0.0] + toggles + [duration]
    extra = []
    for a, b in zip(bounds, bounds[1:]):
        t = a + 5.0
        while b - t > 1.5:
            extra.append(t)
            t += 5.0
    bounds = sorted(bounds[:-1] + extra) + [duration]
    return [(bounds[i], bounds[i + 1]) for i in range(1, len(bounds) - 1, 2)]


# ---------------------------------------------------------------- main pipeline

def unique_path(path):
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    i = 2
    while os.path.exists(f"{base} ({i}){ext}"):
        i += 1
    return f"{base} ({i}){ext}"


def _workroot():
    p = os.path.join(HOME, "work")
    os.makedirs(p, exist_ok=True)
    return p


class Progress:
    """Maps named stages onto one 0..1 progress bar."""

    def __init__(self, cb, stages):
        self.cb, self.stages = cb, stages
        self.names = [k for k, _ in stages]

    def stage(self, key, label):
        start = sum(w for k, w in self.stages[:self.names.index(key)])
        weight = dict(self.stages)[key]

        def f(x):
            if self.cb:
                self.cb(label, min(0.999, start + weight * max(0.0, min(1.0, x))))
        f(0)
        return f


def settings_with_defaults(settings):
    s = dict(DEFAULTS)
    s.update({k: v for k, v in (settings or {}).items() if v is not None})
    return s


ZOOM = 1.24  # how far a punch-in goes: enough to see, not so far it gets soft


def zoom_graph(src, dst, iv, tag):
    """The punch-in zoom as filter-graph lines (also applied to masks so they line up)."""
    if not iv:
        return [f"{src}null{dst}"]
    zw, zh = int(W * ZOOM) // 2 * 2, int(H * ZOOM) // 2 * 2
    expr = "+".join(f"between(t,{a:.3f},{b - 0.001:.3f})" for a, b in iv)
    return [f"{src}split=2[{tag}b][{tag}z0]",
            f"[{tag}z0]scale={zw}:{zh}:flags=bicubic,crop={W}:{H}:(in_w-{W})/2:(in_h-{H})*0.35[{tag}z]",
            f"[{tag}b][{tag}z]overlay=0:0:enable='{expr}'{dst}"]


def render_talking_segments(src, info, segs, s, work, cancel, cb, track=None):
    """Cut, reframe and grade each kept segment, then join them into one intermediate file."""
    look = ",".join(x for x in (hdr_filter(info.get("hdr")), look_filter(s["look"])) if x)
    seg_files = [os.path.join(work, f"seg_{i:04d}.mov") for i in range(len(segs))]
    prog = [0.0] * len(segs)
    lock = threading.Lock()

    def render_seg(i):
        if cancel.is_set():
            raise Cancelled()
        a, b = segs[i]
        d = b - a
        nframes = max(1, round(d * FPS))
        cmd = [ffmpeg(), "-y", "-v", "error", *hw_decode_args(), "-ss", f"{a:.4f}", "-i", src]
        if not info["has_audio"]:
            cmd += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        ain = "[0:a]" if info["has_audio"] else "[1:a]"
        fade = min(0.012, d / 4)
        reframe = reframe_filter(info, s["frame"], segment_framing(track, a, b), d)
        fc = (f"[0:v]setpts=PTS-STARTPTS,fps={FPS},tpad=stop_mode=clone:stop_duration=0.2[vin];"
              f"{reframe};"
              f"[vr]{(look + ',') if look else ''}format=yuv420p[vout];"
              f"{ain}asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo,"
              f"atrim=0:{d:.4f},apad=whole_dur={d:.4f},"
              f"afade=t=in:d={fade:.3f},afade=t=out:st={d - fade:.4f}:d={fade:.3f}[aout]")
        cmd += ["-filter_complex", fc, "-map", "[vout]", "-map", "[aout]",
                "-frames:v", str(nframes), *intermediate_codec(),
                "-c:a", "pcm_s16le", "-t", f"{d:.4f}", seg_files[i]]

        def p(f):
            with lock:
                prog[i] = f
                cb(sum(prog) / len(prog))
        _run_with_hw_fallback(cmd, d, p, cancel)
        p(1.0)

    with ThreadPoolExecutor(max_workers=3 if len(segs) > 2 else 1) as ex:
        for f in [ex.submit(render_seg, i) for i in range(len(segs))]:
            f.result()
    return _concat(seg_files, os.path.join(work, "joined.mov"), cancel)


def _run_with_hw_fallback(cmd, d, p, cancel):
    try:
        run(cmd, total=d, on_progress=p, cancel=cancel)
    except EditError:
        hw = hw_decode_args()
        if not hw or hw[0] not in cmd:
            raise
        # hardware decoding choked on this file: retry in software
        cmd = list(cmd)
        for x in hw:
            cmd.remove(x)
        run(cmd, total=d, on_progress=p, cancel=cancel)


def _concat(files, out, cancel):
    if len(files) == 1:
        return files[0]
    lst = out + ".txt"
    with open(lst, "w") as f:
        for p_ in files:
            f.write(f"file {cap.concat_quote(p_)}\n")
    run([ffmpeg(), "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", out], cancel=cancel)
    return out


# ---------------------------------------------------------------- combining clips

def _even(x):
    return max(2, int(round(x / 2)) * 2)


def combine_target(infos):
    """Pick one frame size for clips filmed separately: the shape most of the footage has."""
    portrait_time = sum(i["duration"] for i in infos if i["height"] >= i["width"])
    landscape_time = sum(i["duration"] for i in infos) - portrait_time
    portrait = portrait_time >= landscape_time
    ref = next(i for i in infos if (i["height"] >= i["width"]) == portrait)
    w, h = ref["width"], ref["height"]
    limit = 1920 if portrait else 3840        # portrait reels never need more than 1080x1920
    k = min(1.0, limit / max(w, h))
    return _even(w * k), _even(h * k)


def _fit_filter(info, W, H, blur_fill):
    """Scale one clip onto the shared W x H canvas: fill it, or (when the shape is very different) sit it on a blurred copy."""
    pre = hdr_filter(info.get("hdr"))
    pre = (pre + ",") if pre else ""
    if not blur_fill:
        return (f"[0:v]{pre}scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,"
                f"fps={FPS},format=yuv420p[v]")
    return (f"[0:v]{pre}split[a][b];"
            f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=30:3,eq=brightness=-0.06[bg];"
            f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease,setsar=1[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,fps={FPS},format=yuv420p[v]")


def clip_layout(infos, frame="crop"):
    """The shared canvas for a set of clips, and how each one sits on it (fill, or on a blurred copy)."""
    W, H = combine_target(infos)
    portrait_canvas = H >= W
    blurs = []
    for info in infos:
        portrait_clip = info["height"] >= info["width"]
        if portrait_clip == portrait_canvas:
            # same shape: fill, unless the proportions differ a lot (e.g. 4:3 in a 9:16 canvas)
            blurs.append(abs((info["width"] / info["height"]) / (W / H) - 1) > 0.45)
        elif portrait_canvas:
            blurs.append(frame == "blur")  # a sideways clip in a vertical reel: crop to the middle like usual
        else:
            blurs.append(True)  # a vertical clip among sideways ones: never chop the head off
    return W, H, blurs


def normalize_clip(src, info, W, H, blur, out, cancel=None, on_progress=None):
    """One clip onto the shared canvas at 30 fps with 48 kHz stereo sound. Returns its exact length."""
    d = max(1, round(info["duration"] * FPS)) / FPS  # whole frames, so sound and picture stay in step when joined
    cmd = [ffmpeg(), "-y", "-v", "error", *hw_decode_args(), "-i", src]
    if not info["has_audio"]:
        cmd += ["-f", "lavfi", "-t", f"{d:.4f}", "-i", "anullsrc=r=48000:cl=stereo"]
    ain = "[0:a:0]" if info["has_audio"] else "[1:a]"
    fc = (_fit_filter(info, W, H, blur).replace(f"fps={FPS},", f"fps={FPS},tpad=stop_mode=clone:stop_duration=0.2,") + ";"
          f"{ain}aresample=48000,aformat=sample_fmts=s16:channel_layouts=stereo,apad=whole_dur={d:.4f}[a]")
    tmp = out + ".partial.mkv"
    cmd += ["-filter_complex", fc, "-map", "[v]", "-map", "[a]", "-frames:v", str(round(d * FPS)),
            *intermediate_codec(), "-c:a", "pcm_s16le", "-t", f"{d:.4f}", tmp]
    try:
        _run_with_hw_fallback(cmd, d, on_progress or (lambda f: None), cancel or threading.Event())
        os.replace(tmp, out)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return d


def concat_parts(parts, out, cancel=None):
    """Join normalized clips (from normalize_clip) into one mp4 that browsers can play."""
    lst = out + ".txt"
    tmp = out + ".partial.mp4"
    with open(lst, "w") as f:
        for p_ in parts:
            f.write(f"file {cap.concat_quote(p_)}\n")
    try:
        run([ffmpeg(), "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c:v", "copy",
             "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", tmp], cancel=cancel)
        os.replace(tmp, out)
    finally:
        for x in (lst, tmp):
            if os.path.exists(x):
                os.remove(x)
    return out


def join_clips(paths, out, settings=None, cancel=None, on_progress=None):
    """Join clips filmed separately into one source file (in order), evening out size, color, frame rate and sound."""
    s = settings_with_defaults(settings)
    cancel = cancel or threading.Event()
    infos = []
    for k, p_ in enumerate(paths):
        try:
            infos.append(probe(p_))
        except EditError as e:
            raise EditError(f"Clip {k + 1} ({os.path.basename(p_)}): {e}") from None
    W, H, blurs = clip_layout(infos, s["frame"])
    total = sum(i["duration"] for i in infos) or 1
    work = tempfile.mkdtemp(prefix="join-", dir=_workroot())
    try:
        parts, done, durs = [], 0.0, []
        for k, (p_, info) in enumerate(zip(paths, infos)):
            part = os.path.join(work, f"part_{k:03d}.mkv")
            d = info["duration"]
            durs.append(normalize_clip(p_, info, W, H, blurs[k], part, cancel,
                                       lambda f, base=done, d=d: on_progress and on_progress(min(0.97, (base + f * d) / total))))
            done += d
            parts.append(part)
        concat_parts(parts, out, cancel)
        if on_progress:
            on_progress(1.0)
        return dict(path=out, width=W, height=H, durations=durs, clips=len(paths))
    finally:
        shutil.rmtree(work, ignore_errors=True)

# ---------------------------------------------------------------- text & stickers added in the editor

OVERLAY_ANIMS = ("pop", "slide", "fade", "bounce", "none")
TEXT_STYLES = ("pill", "outline", "accent", "clean")


def _ink_for(rgb):
    r, g, b = rgb[:3]
    return (33, 23, 47) if 0.299 * r + 0.587 * g + 0.114 * b > 150 else (255, 255, 255)


def _hex(c, default="#FFE14D"):
    c = (c or default).lstrip("#")
    try:
        return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return _hex(default)


def overlay_image(o):
    """One text box or sticker as a transparent PNG, at its final size and angle."""
    from PIL import Image, ImageDraw, ImageFilter
    size = int(max(24, min(400, o.get("size") or 84)))
    if o.get("kind") == "sticker":
        img = cap.emoji_image(o.get("emoji") or "✨", size)
        if img is None:  # no colour emoji font: draw the character as plain text
            f = cap.load_font("Montserrat", size)
            img = Image.new("RGBA", (int(size * 1.4), int(size * 1.4)), (0, 0, 0, 0))
            ImageDraw.Draw(img).text((size * 0.2, size * 0.1), o.get("emoji") or "*", font=f, fill=(255, 255, 255, 255))
        img = img.convert("RGBA")
    else:
        style = o.get("style") if o.get("style") in TEXT_STYLES else "pill"
        color = _hex(o.get("color"))
        font = cap.load_font(o.get("font") or "Montserrat", size, "Black" if (o.get("font") or "Montserrat") == "Montserrat" else None)
        text = " ".join((o.get("text") or "").split())[:80] or "Text"
        maxw = W * 0.84
        lines, cur = [], ""
        for word in text.split(" "):
            t = (cur + " " + word).strip()
            if cur and font.getlength(t) > maxw:
                lines.append(cur)
                cur = word
            else:
                cur = t
        lines.append(cur)
        lh = int(size * 1.18)
        tw = int(max(font.getlength(x) for x in lines))
        pad_x, pad_y = (int(size * 0.45), int(size * 0.22)) if style == "pill" else (int(size * 0.2), int(size * 0.15))
        img = Image.new("RGBA", (tw + 2 * pad_x, lh * len(lines) + 2 * pad_y), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        if style == "pill":
            d.rounded_rectangle((0, 0, img.width - 1, img.height - 1), radius=int(size * 0.32), fill=color + (255,))
        if style == "clean":
            sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
            sd = ImageDraw.Draw(sh)
        for k, line in enumerate(lines):
            x = pad_x + (tw - font.getlength(line)) / 2
            y = pad_y + k * lh + (lh - size) / 2 - size * 0.08
            if style == "pill":
                d.text((x, y), line, font=font, fill=_ink_for(color))
            elif style == "outline":
                d.text((x, y), line, font=font, fill=(255, 255, 255), stroke_width=max(3, size // 9), stroke_fill=(0, 0, 0))
            elif style == "accent":
                d.text((x, y), line, font=font, fill=color, stroke_width=max(3, size // 9), stroke_fill=(0, 0, 0))
            else:
                sd.text((x + 2, y + 4), line, font=font, fill=(0, 0, 0, 190))
        if style == "clean":
            img = Image.alpha_composite(sh.filter(ImageFilter.GaussianBlur(max(2, size // 20))), img)
            d = ImageDraw.Draw(img)
            for k, line in enumerate(lines):
                x = pad_x + (tw - font.getlength(line)) / 2
                y = pad_y + k * lh + (lh - size) / 2 - size * 0.08
                d.text((x, y), line, font=font, fill=color)
    rot = float(o.get("rot") or 0)
    if abs(rot) > 0.5:
        img = img.rotate(-rot, expand=True, resample=Image.BICUBIC)
    return img


def place_overlays(overlays, segs):
    """Editor overlays are pinned to a moment of the original clip; work out when they show in the edit."""
    out = []
    for o in overlays or []:
        at = float(o.get("at") or 0)
        acc, t0 = 0.0, None
        for a, b in segs:
            if at < b:
                t0 = acc + max(0.0, at - a)
                break
            acc += b - a
        if t0 is None:
            continue
        out.append(dict(o, t0=round(t0, 3), t1=round(t0 + max(0.3, min(30.0, float(o.get("dur") or 2.5))), 3)))
    return out


def overlay_filters(items, cur, idx, newD, work):
    """ffmpeg inputs + filter lines that put the overlays on top of `cur`. Returns (inputs, lines, cur, idx)."""
    inputs, lines = [], []
    for k, o in enumerate(items):
        t0, t1 = o["t0"], min(newD, o["t1"])
        if t1 - t0 < 0.2:
            continue
        png = os.path.join(work, f"overlay_{k}.png")
        overlay_image(o).save(png)
        inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{t1 - t0 + 0.2:.3f}", "-i", png]
        anim = o.get("anim") if o.get("anim") in OVERLAY_ANIMS else "pop"
        p = f"min(1,max(0,(t-{t0:.3f})/0.28))"
        chain = f"[{idx}:v]format=rgba,setpts=PTS+{t0:.3f}/TB"
        if anim in ("pop", "bounce"):
            grow = f"(0.25+0.75*(1+2.70158*pow({p}-1,3)+1.70158*pow({p}-1,2)))"
            chain += f",scale=w='max(2,trunc(iw*{grow}/2)*2)':h=-2:eval=frame"
        if anim in ("fade", "slide"):
            chain += f",fade=t=in:st={t0:.3f}:d=0.3:alpha=1"
        chain += f",fade=t=out:st={max(t0, t1 - 0.18):.3f}:d=0.18:alpha=1[ov{k}]"
        lines.append(chain)
        cx, cy = float(o.get("x", 0.5)) * W, float(o.get("y", 0.4)) * H
        y = f"{cy:.1f}-overlay_h/2"
        if anim == "slide":
            y += f"+160*pow(1-{p},3)"
        if anim == "bounce":
            y += f"-18*abs(sin(3.1416*1.6*(t-{t0:.3f})))"
        lines.append(f"{cur}[ov{k}]overlay=x='{cx:.1f}-overlay_w/2':y='{y}':eval=frame:"
                     f"enable='between(t,{t0:.3f},{t1:.3f})':eof_action=pass:format=auto[vo{k}]")
        cur = f"[vo{k}]"
        idx += 1
    return inputs, lines, cur, idx


def finish(joined, newD, new_words, cut_points, s, work, out_dir, stem, cancel, pr, shots=False, overlays=None):
    """Everything on top of the cut: zooms, hook title, captions, handle, sounds, music, covers."""
    import fx
    cb = pr.stage("captions", "Designing captions")
    inputs = ["-i", joined]
    idx = 1
    fc = []
    cur = "[0:v]"
    chunks = []
    renderer = None
    style = s["caption_style"]
    if style in cap.STYLES and new_words:
        chunks = cap.chunk_words(new_words, style)
        cap.mark_emphasis(chunks, s.get("emphasis", "words"))
        renderer = cap.CaptionRenderer(style, s["caption_font"], s["accent"], s["caption_position"],
                                       scale=CAPTION_SCALE.get(s.get("caption_size"), 1.0))
        cap_list = cap.build_caption_track(chunks, renderer, newD, os.path.join(work, "caps"))
    cb(0.5)

    iv = zoom_intervals(cut_points, newD, new_words) if s["zoom"] else []
    lines = zoom_graph(cur, "[vzd]", iv, "z")
    fc += lines
    cur = "[vzd]"

    hook = (s.get("hook_text") or "").strip()
    hook_style = s.get("hook_style", "behind")
    hs = max(1.0, min(float(s.get("hook_seconds") or 3.0), newD)) if hook else 0
    behind_ok = False
    if hook:
        hp = os.path.join(work, "hook.png")
        if hook_style == "behind":
            masks = fx.person_masks(joined, hs, os.path.join(work, "mask.mkv"), cancel=cancel)
            if masks:
                mask_path, head_top = masks
                himg = cap.render_hook_serif(hook, s.get("hook_font") or "Instrument Serif")
                himg.save(hp)
                # sit the words over the top of the head, so the head covers part of them
                hy = int(max(H * 0.12, min(H * 0.40, head_top * H + H * 0.05 - himg.height / 2)))
                inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{hs:.2f}", "-i", hp]
                fc.append(f"[{idx}:v]format=rgba,fade=t=in:st=0:d=0.3:alpha=1,"
                          f"fade=t=out:st={max(0, hs - 0.35):.2f}:d=0.35:alpha=1[hk]")
                idx += 1
                inputs += ["-i", mask_path]
                fc += zoom_graph(f"[{idx}:v]", "[mz0]", iv, "m")
                fc.append("[mz0]format=gray[mz]")
                idx += 1
                fc.append(f"{cur}split=2[bga][bgb]")
                fc.append(f"[bga][hk]overlay=0:{hy}:eof_action=pass:format=auto[wt]")
                fc.append(f"[bgb]trim=0:{hs:.3f},setpts=PTS-STARTPTS,format=yuv420p[pp]")
                fc.append("[pp][mz]alphamerge[person]")
                fc.append("[wt][person]overlay=0:0:eof_action=pass:format=auto[vhk]")
                cur = "[vhk]"
                behind_ok = True
        if not behind_ok:
            if hook_style == "bold":
                himg = cap.render_hook_bold(hook, s["caption_font"], s["accent"])
            elif hook_style == "behind":
                himg = cap.render_hook_serif(hook, s.get("hook_font") or "Instrument Serif", shadow=True)
            else:
                himg = cap.render_hook(hook, s["caption_font"], s["accent"])
            himg.save(hp)
            hy = int(H * (0.40 if s["caption_position"] == "upper" else 0.135))
            inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{hs:.2f}", "-i", hp]
            fc.append(f"[{idx}:v]format=rgba,fade=t=in:st=0:d=0.18:alpha=1,"
                      f"fade=t=out:st={max(0, hs - 0.3):.2f}:d=0.3:alpha=1[hk]")
            fc.append(f"{cur}[hk]overlay=0:{hy}:eof_action=pass:format=auto[vhk]")
            cur = "[vhk]"
            idx += 1

    if chunks:
        inputs += ["-f", "concat", "-safe", "0", "-i", cap_list]
        fc.append(f"[{idx}:v]format=rgba,setpts=PTS-STARTPTS[capv]")
        fc.append(f"{cur}[capv]overlay=0:{renderer.y}:eof_action=pass:format=auto[vcap]")
        cur = "[vcap]"
        idx += 1

    handle = (s.get("handle") or "").strip()
    if handle:
        hp2 = os.path.join(work, "handle.png")
        cap.render_handle(handle, s["caption_font"]).save(hp2)
        inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{newD:.3f}", "-i", hp2]
        fc.append(f"{cur}[{idx}:v]overlay=0:{int(H * 0.77)}:eof_action=pass:format=auto[vwm]")
        cur = "[vwm]"
        idx += 1
    if overlays:
        o_in, o_lines, cur, idx = overlay_filters(overlays, cur, idx, newD, work)
        inputs += o_in
        fc += o_lines
    fc.append(f"{cur}format=yuv420p[vout]")
    cb(1)

    # ---- audio
    cb = pr.stage("render", "Rendering your reel")
    voice_level = 0.1
    a = "[0:a]highpass=f=75"
    try:
        vpath, voice_level = voice_track(joined, work, new_words, gate=s.get("remove_breaths", True))
        inputs += ["-i", vpath]
        a = f"[{idx}:a]highpass=f=75"
        idx += 1
    except Exception as e:  # keep the original sound rather than fail the edit
        print(f"voice clean-up skipped: {e!r}", file=sys.stderr)
    if s["denoise"] and has_filter("afftdn"):
        a += ",afftdn=nf=-25:tn=1"
    a += ",acompressor=threshold=0.089:ratio=3:attack=5:release=150:makeup=2"
    if s.get("sounds", True):
        events = fx.sound_events(newD, iv, chunks, bool(hook), shots=shots)
        if events:
            sfx_path = fx.build_sfx_track(events, newD, os.path.join(work, "sfx.wav"), voice_level)
            inputs += ["-i", sfx_path]
            fc.append(f"{a}[vo0]")
            fc.append(f"[vo0][{idx}:a]amix=inputs=2:duration=first:normalize=0[vsfx]")
            a = "[vsfx]"
            idx += 1
    music = (s.get("music_path") or "").strip()
    if music and os.path.exists(music):
        vol = max(0.0, min(1.0, float(s.get("music_volume") or 0.12)))
        inputs += ["-stream_loop", "-1", "-i", music]
        sep = "" if a.endswith("]") else ","
        fc.append(f"{a}{sep}asplit=2[voice][sc]")
        fc.append(f"[{idx}:a]aresample=48000,aformat=channel_layouts=stereo,volume={vol:.3f},"
                  f"atrim=0:{newD:.3f},afade=t=in:d=0.6,afade=t=out:st={max(0, newD - 1.5):.3f}:d=1.5[mus]")
        fc.append("[mus][sc]sidechaincompress=threshold=0.02:ratio=6:attack=15:release=350[duck]")
        fc.append("[voice][duck]amix=inputs=2:duration=first:normalize=0[mix]")
        a = "[mix]"
        idx += 1
    sep = "" if a.endswith("]") else ","
    fc.append(f"{a}{sep}loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[aout]")

    out = unique_path(os.path.join(out_dir, f"{stem} - reel.mp4"))
    cmd = [ffmpeg(), "-y", "-v", "error", *inputs, "-filter_complex", ";".join(fc),
           "-map", "[vout]", "-map", "[aout]", *video_codec(s["quality"]),
           "-pix_fmt", "yuv420p", "-r", str(FPS), "-g", str(FPS * 2),
           "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
           "-movflags", "+faststart", "-t", f"{newD:.3f}", out]
    run(cmd, total=newD, on_progress=lambda f: cb(f * 0.9), cancel=cancel)

    def sibling(kind, ext):
        base = os.path.splitext(out)[0]
        i = base.rfind(" - reel")
        return base[:i] + f" - {kind}" + base[i + len(" - reel"):] + ext

    result = dict(output=out, duration=newD, words=len(new_words), behind=behind_ok)
    cb = pr.stage("covers", "Picking cover options")
    try:
        title = hook or fx.auto_title(new_words)
        covers = fx.make_covers(joined, newD, title, s, [sibling(f"cover {k}", ".jpg") for k in range(1, fx.COVER_COUNT + 1)],
                                work, cancel=cancel, on_progress=cb)
        if covers:
            result["covers"] = covers
            result["cover"] = covers[0]
    except Cancelled:
        raise
    except Exception as e:  # covers are a bonus; never fail the reel over them
        print(f"covers skipped: {e!r}", file=sys.stderr)
    if chunks:
        srt = sibling("captions", ".srt")
        cap.write_srt(chunks, srt)
        result["srt"] = srt
    if new_words:
        txt = sibling("transcript", ".txt")
        with open(txt, "w") as f:
            f.write(" ".join(w.text.strip() for w in new_words).strip() + "\n")
        result["transcript"] = txt
    cb(1)
    return result


STAGES = [("analyze", 0.06), ("transcribe", 0.28), ("cut", 0.27), ("captions", 0.06), ("render", 0.27),
          ("covers", 0.06)]


def process(src, out_dir, settings=None, progress=None, cancel=None, words_override=None, name=None,
            on_words=None, edits=None, overlays=None):
    """Edit one talking-to-camera clip. progress(stage_label, fraction_0_1). Returns dict of output paths."""
    s = settings_with_defaults(settings)
    cancel = cancel or threading.Event()
    os.makedirs(out_dir, exist_ok=True)
    work = tempfile.mkdtemp(prefix="job-", dir=_workroot())
    pr = Progress(progress, STAGES)
    try:
        cb = pr.stage("analyze", "Reading your clip")
        info = probe(src)
        D = info["duration"]
        track = None
        ar = info["width"] / info["height"]
        if s.get("face_follow") and s["frame"] != "blur" and ar > 9 / 16 + 0.02:
            try:
                track = face_track(src, info, cancel=cancel, on_progress=lambda f: cb(0.1 + 0.9 * f))
            except Cancelled:
                raise
            except Exception as e:  # never let framing break an edit
                track = None
                print(f"face tracking skipped: {e!r}", file=sys.stderr)
        cb(1)

        cb = pr.stage("transcribe", "Listening & transcribing")
        words = []
        if info["has_audio"]:
            wav = os.path.join(work, "audio.wav")
            run([ffmpeg(), "-y", "-v", "error", "-i", src, "-vn", "-ac", "1", "-ar", "16000", wav], cancel=cancel)
            if words_override is not None:
                words = refine_words(words_override, wav) if s.get("cut") != "off" else words_override
            else:
                words = transcribe(wav, s, on_progress=cb, cancel=cancel)
                words = refine_words(words, wav)
                if on_words:
                    on_words(words)
        elif words_override is not None:
            words = words_override
        cb(1)

        cb = pr.stage("cut", "Cutting dead air & retakes")
        plan = plan_edit(words, D, s, edits)
        segs = plan["segs"]
        new_words, cut_points, newD = retime(plan["kept"], segs)
        joined = render_talking_segments(src, info, segs, s, work, cancel, cb, track)
        cb(1)

        stem = name or os.path.splitext(os.path.basename(src))[0]
        result = finish(joined, newD, new_words, cut_points, s, work, out_dir, stem, cancel, pr,
                        overlays=place_overlays(overlays, segs))
        result.update(source_duration=D, cuts=len(segs) - 1, hdr=bool(info.get("hdr")), face=bool(track),
                      over_target=plan["over_target"], tightened=plan["tightened"],
                      retakes=sum(1 for w in plan["why"] if w == "retake"),
                      fillers=sum(1 for w in plan["why"] if w == "filler"))
        if progress:
            progress("Done", 1.0)
        return result
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------------------------------------------------------------- vlog mode

VLOG_STAGES = [("analyze", 0.06), ("transcribe", 0.24), ("cut", 0.31), ("captions", 0.06), ("render", 0.27),
               ("covers", 0.06)]


def plan_shots(new_words, newD, min_len=1.6, max_len=4.2, split_at=3.0):
    """Shot boundaries on the edited timeline: change shot at sentence ends, never too short or too long."""
    ends = sorted({round(w.e, 3) for w in new_words if re.search(r"[.?!,;:]$", w.text.strip())})
    starts = [w.s for w in new_words]
    bounds, t = [0.0], 0.0
    while newD - t > max_len:
        cands = [e for e in ends if t + min_len <= e <= t + max_len]
        if cands:
            nxt = max(cands) if max(cands) - t <= max_len else cands[-1]
        else:
            target = t + split_at
            nxt = min(starts, key=lambda x: abs(x - target)) if starts else target
            if not (t + min_len <= nxt <= t + max_len):
                nxt = target
        bounds.append(round(nxt * FPS) / FPS)
        t = bounds[-1]
    bounds.append(newD)
    if len(bounds) > 2 and bounds[-1] - bounds[-2] < min_len * 0.6:
        bounds.pop(-2)  # fold a tiny last shot into the one before
    return [(bounds[i], bounds[i + 1]) for i in range(len(bounds) - 1)]


def process_vlog(voice_src, clip_srcs, out_dir, settings=None, progress=None, cancel=None,
                 words_override=None, name=None, on_words=None, edits=None):
    """Voiceover + a set of clips: shots follow the clips in order and change on sentences."""
    s = settings_with_defaults(settings)
    cancel = cancel or threading.Event()
    os.makedirs(out_dir, exist_ok=True)
    work = tempfile.mkdtemp(prefix="vlog-", dir=_workroot())
    pr = Progress(progress, VLOG_STAGES)
    try:
        cb = pr.stage("analyze", "Reading your clips")
        vinfo = probe(voice_src, audio_only_ok=True)
        if not vinfo["has_audio"]:
            raise EditError("The voiceover file doesn't have any sound in it.")
        D = vinfo["duration"]
        clips = []
        for k, c in enumerate(clip_srcs):
            ci = probe(c)
            clips.append((c, ci))
            cb((k + 1) / len(clip_srcs))
        if not clips:
            raise EditError("Add at least one video clip.")

        cb = pr.stage("transcribe", "Listening to your voiceover")
        if words_override is not None:
            words = words_override
        else:
            wav = os.path.join(work, "voice16k.wav")
            run([ffmpeg(), "-y", "-v", "error", "-i", voice_src, "-vn", "-ac", "1", "-ar", "16000", wav],
                cancel=cancel)
            words = transcribe(wav, s, on_progress=cb, cancel=cancel)
            if on_words:
                on_words(words)
        cb(1)

        cb = pr.stage("cut", "Matching shots to your words")
        plan = plan_edit(words, D, s, edits)
        segs = plan["segs"]
        new_words, cut_points, newD = retime(plan["kept"], segs)

        # voiceover with the gaps taken out
        voice = os.path.join(work, "voice.wav")
        n = len(segs)
        parts = []
        for i, (a, b) in enumerate(segs):
            d = b - a
            fade = min(0.012, d / 4)
            parts.append(f"[v{i}]atrim={a:.4f}:{b:.4f},asetpts=PTS-STARTPTS,"
                         f"afade=t=in:d={fade:.3f},afade=t=out:st={d - fade:.4f}:d={fade:.3f}[p{i}]")
        fcv = (f"[0:a]aresample=48000,aformat=channel_layouts=stereo,asplit={n}" + "".join(f"[v{i}]" for i in range(n))
               + ";" + ";".join(parts) + ";" + "".join(f"[p{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1[aout]") \
            if n > 1 else (f"[0:a]aresample=48000,aformat=channel_layouts=stereo,"
                           f"atrim={segs[0][0]:.4f}:{segs[0][1]:.4f},asetpts=PTS-STARTPTS[aout]")
        run([ffmpeg(), "-y", "-v", "error", "-i", voice_src, "-filter_complex", fcv, "-map", "[aout]",
             "-c:a", "pcm_s16le", voice], cancel=cancel)
        cb(0.1)

        # shots: clips in the order given, each continuing where it left off
        shots = plan_shots(new_words, newD)
        per_clip = max(1, -(-len(shots) // len(clips)))
        pointers = {}
        tracks = {}
        shot_files = []
        look_cache = {}
        for k, (t0, t1) in enumerate(shots):
            if cancel.is_set():
                raise Cancelled()
            L = t1 - t0
            ci = min(len(clips) - 1, k // per_clip)
            path, info = clips[ci]
            start = pointers.get(ci, min(0.3, max(0.0, info["duration"] - L)))
            if start + L > info["duration"]:
                start = 0.0 if info["duration"] >= L else 0.0
            pointers[ci] = start + L
            ar = info["width"] / info["height"]
            if ci not in tracks:
                tracks[ci] = None
                if s.get("face_follow") and s["frame"] != "blur" and ar > 9 / 16 + 0.02:
                    try:
                        tracks[ci] = face_track(path, info, cancel=cancel)
                    except Cancelled:
                        raise
                    except Exception:
                        tracks[ci] = None
            if ci not in look_cache:
                look_cache[ci] = ",".join(x for x in (hdr_filter(info.get("hdr")), look_filter(s["look"])) if x)
            look = look_cache[ci]
            reframe = reframe_filter(info, s["frame"], segment_framing(tracks[ci], start, start + L), L)
            outp = os.path.join(work, f"shot_{k:04d}.mov")
            fc = (f"[0:v]setpts=PTS-STARTPTS,fps={FPS},tpad=stop_mode=clone:stop_duration={L + 1:.2f}[vin];"
                  f"{reframe};[vr]{(look + ',') if look else ''}format=yuv420p[vout]")
            cmd = [ffmpeg(), "-y", "-v", "error", *hw_decode_args(), "-ss", f"{start:.4f}", "-i", path,
                   "-filter_complex", fc, "-map", "[vout]", "-an", "-frames:v", str(max(1, round(L * FPS))),
                   *intermediate_codec(), outp]
            _run_with_hw_fallback(cmd, L, None, cancel)
            shot_files.append(outp)
            cb(0.1 + 0.85 * (k + 1) / len(shots))

        video = _concat(shot_files, os.path.join(work, "shots.mov"), cancel)
        joined = os.path.join(work, "joined.mov")
        run([ffmpeg(), "-y", "-v", "error", "-i", video, "-i", voice, "-map", "0:v", "-map", "1:a",
             "-c:v", "copy", "-c:a", "pcm_s16le", "-shortest", joined], cancel=cancel)
        cb(1)

        stem = name or os.path.splitext(os.path.basename(voice_src))[0]
        result = finish(joined, newD, new_words, [b for _, b in shots[:-1]], s, work, out_dir, stem, cancel, pr,
                        shots=True)
        result.update(source_duration=D, cuts=len(shots) - 1, hdr=any(ci.get("hdr") for _, ci in clips),
                      face=any(bool(t) for t in tracks.values()), over_target=plan["over_target"],
                      tightened=plan["tightened"], shots=len(shots),
                      retakes=sum(1 for w in plan["why"] if w == "retake"),
                      fillers=sum(1 for w in plan["why"] if w == "filler"))
        if progress:
            progress("Done", 1.0)
        return result
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Reel Studio command line")
    ap.add_argument("input")
    ap.add_argument("out_dir")
    ap.add_argument("--settings", help="JSON string of settings")
    ap.add_argument("--words", help="JSON file of [[text,start,end],...] to skip transcription (testing)")
    ap.add_argument("--clips", nargs="*", help="vlog mode: input is the voiceover, these are the clips")
    a = ap.parse_args()
    st = json.loads(a.settings) if a.settings else {}
    wo = None
    if a.words:
        wo = [Word(t, s_, e_) for t, s_, e_ in json.load(open(a.words))]
    prog = lambda l, f: print(f"\r{l:32s} {f * 100:5.1f}%", end="", flush=True)
    if a.clips:
        res = process_vlog(a.input, a.clips, a.out_dir, st, progress=prog, words_override=wo)
    else:
        res = process(a.input, a.out_dir, st, progress=prog, words_override=wo)
    print("\n" + json.dumps(res, indent=2))
