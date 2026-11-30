"""Caption and title rendering for Reel Studio.

Captions are drawn with Pillow into transparent PNG "states" (one per
chunk + highlighted word) and stitched into an overlay stream with
ffmpeg's concat demuxer. This keeps styling fully under our control and
works with any ffmpeg build (no libass needed).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FONT_DIR = os.path.join(HERE, "fonts")

W, H = 1080, 1920
BAND_H = 560  # height of the caption overlay band
FPS = 30

FONTS = {
    "Montserrat": ("Montserrat.ttf", "Black"),
    "Anton": ("Anton.ttf", None),
    "Archivo Black": ("ArchivoBlack.ttf", None),
    "DM Sans": ("DMSans.ttf", "Bold"),
    "Instrument Serif": ("InstrumentSerif.ttf", None),
    "Instrument Serif Italic": ("InstrumentSerif-Italic.ttf", None),
    "Playfair Display": ("PlayfairDisplay-Bold.ttf", None),
}

# Per-style layout rules
STYLES = {
    "pop":   dict(size=86, max_words=3, max_chars=18, upper=True,  max_width=900),
    "clean": dict(size=64, max_words=7, max_chars=34, upper=False, max_width=920),
    "boxed": dict(size=64, max_words=4, max_chars=24, upper=False, max_width=900),
}

POSITIONS = {"upper": 0.20, "middle": 0.50, "lower": 0.68}

FILLERS = {"um", "umm", "uh", "uhh", "uhm", "erm", "er", "ah", "hmm", "mm", "mhm"}


@dataclass
class Word:
    text: str
    s: float
    e: float


@dataclass
class Chunk:
    words: list
    s: float = 0.0
    e: float = 0.0
    emph: int = -1      # index of the stand-out word, or -1
    emoji: str = ""     # emoji shown above this caption


def load_font(name: str, size: int, weight: str | None = None) -> ImageFont.FreeTypeFont:
    fname, default_weight = FONTS.get(name, FONTS["Montserrat"])
    font = ImageFont.truetype(os.path.join(FONT_DIR, fname), size)
    w = weight or default_weight
    if w:
        try:
            font.set_variation_by_name(w)
        except Exception:
            pass
    return font


def hex_to_rgb(h: str, default=(255, 225, 77)):
    h = (h or "").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    except Exception:
        return default


def is_filler(text: str) -> bool:
    return re.sub(r"[^a-z]", "", text.lower()) in FILLERS


def clean_word(text: str, upper: bool) -> str:
    t = text.strip()
    if upper:
        t = re.sub(r"[.,;:]+$", "", t)  # keep ? and !
        t = t.upper()
    return t


# ---------------------------------------------------------------- chunking

def chunk_words(words: list[Word], style: str) -> list[Chunk]:
    rules = STYLES[style]
    chunks: list[Chunk] = []
    cur: list[Word] = []

    def flush():
        nonlocal cur
        if cur:
            chunks.append(Chunk(cur))
        cur = []

    for w in words:
        txt = w.text.strip()
        if not txt:
            continue
        if cur:
            chars = sum(len(x.text.strip()) + 1 for x in cur) + len(txt)
            gap = w.s - cur[-1].e
            if len(cur) >= rules["max_words"] or chars > rules["max_chars"] or gap > 0.45:
                flush()
        cur.append(w)
        if re.search(r"[.?!]$", txt) or (style == "pop" and txt.endswith(",")):
            flush()
    flush()

    # merge single-word orphans back into the previous chunk when it reads better
    merged: list[Chunk] = []
    for c in chunks:
        if (merged and len(c.words) == 1
                and not re.search(r"[.?!]$", merged[-1].words[-1].text.strip())
                and c.words[0].s - merged[-1].words[-1].e < 0.3
                and len(merged[-1].words) <= rules["max_words"]
                and sum(len(x.text.strip()) + 1 for x in merged[-1].words) + len(c.words[0].text.strip())
                <= rules["max_chars"] + 6):
            merged[-1].words.extend(c.words)
        else:
            merged.append(c)
    chunks = merged

    # timing: show from first word; hold until the next chunk if the gap is short
    for i, c in enumerate(chunks):
        c.s = c.words[0].s
        c.e = c.words[-1].e
        if i + 1 < len(chunks):
            nxt = chunks[i + 1].words[0].s
            c.e = nxt if nxt - c.e < 0.6 else c.e + 0.25
        else:
            c.e += 0.35
    return chunks


# ---------------------------------------------------------------- emphasis

# Words that get a matching emoji (keys are lowercase, punctuation stripped)
EMOJI = {
    "money": "💸", "cash": "💸", "dollars": "💸", "paid": "💸", "pay": "💸", "rich": "💸", "profit": "💸",
    "love": "💖", "loved": "💖", "loves": "💖", "heart": "💖",
    "fire": "🔥", "hot": "🔥", "lit": "🔥",
    "secret": "🤫", "secrets": "🤫",
    "mistake": "❌", "mistakes": "❌", "wrong": "❌", "never": "❌", "dont": "❌",
    "yes": "✅", "correct": "✅", "done": "✅",
    "time": "⏰", "hours": "⏰", "minutes": "⏰", "fast": "⚡", "quick": "⚡", "quickly": "⚡", "instantly": "⚡",
    "grow": "📈", "growing": "📈", "growth": "📈", "followers": "📈", "views": "👀", "watch": "👀", "look": "👀",
    "idea": "💡", "ideas": "💡", "tip": "💡", "tips": "💡", "hack": "💡", "hacks": "💡",
    "nail": "💅", "nails": "💅", "manicure": "💅",
    "crazy": "🤯", "insane": "🤯", "mindblowing": "🤯", "shocked": "😱", "scary": "😱",
    "easy": "👌", "easiest": "👌", "simple": "👌",
    "best": "🏆", "win": "🏆", "winning": "🏆",
    "stop": "🛑", "think": "🤔", "thinking": "🤔", "why": "🤔",
    "phone": "📱", "video": "🎬", "videos": "🎬", "reel": "🎬", "reels": "🎬",
    "home": "🏠", "house": "🏠", "food": "🍽", "coffee": "☕", "gym": "💪", "workout": "💪", "strong": "💪",
    "sleep": "😴", "tired": "😴", "funny": "😂", "laugh": "😂", "amazing": "🤩", "wow": "🤩", "obsessed": "😍",
    "new": "✨", "free": "🎁", "gift": "🎁", "important": "🚨", "warning": "🚨",
    "happy": "😊", "sad": "😢", "cry": "😢", "angry": "😤", "goal": "🎯", "goals": "🎯", "focus": "🎯",
}
# Strong words that get emphasised (bigger + highlight colour) without an emoji of their own
STRONG = {
    "always", "every", "everything", "nothing", "nobody", "everyone", "worst", "biggest", "huge", "massive",
    "only", "must", "need", "truth", "actually", "literally", "finally", "perfect", "favorite", "first", "last",
    "real", "exactly", "seriously", "honestly", "game-changer", "viral", "hard", "ever", "impossible", "guaranteed",
} | set(EMOJI)

EMPH_SCALE = {"pop": 1.28, "clean": 1.2, "boxed": 1.16}


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9\-]", "", text.lower().replace("’", "").replace("'", ""))


def mark_emphasis(chunks: list, mode: str = "words") -> None:
    """Pick at most one stand-out word per caption: numbers first, then emoji words, then strong words."""
    if mode not in ("words", "emoji"):
        return
    prev_emph, prev_emoji = False, False
    for c in chunks:
        best, rank = -1, 0
        for i, w in enumerate(c.words):
            t = w.text.strip()
            k = _key(t)
            if len(k) < 2 and not re.search(r"\d", t):
                continue
            r = 3 if re.search(r"\d|\$|%", t) else 2 if k in EMOJI else 1 if k in STRONG else 0
            if r > rank:
                best, rank = i, r
        # don't make every caption shout: plain strong words only when the last one wasn't emphasised
        if best >= 0 and (rank >= 2 or not prev_emph):
            c.emph = best
            k = _key(c.words[best].text)
            if mode == "emoji" and k in EMOJI and not prev_emoji:
                c.emoji = EMOJI[k]
        prev_emph, prev_emoji = c.emph >= 0, bool(c.emoji)


_EMOJI_FONT = None


def emoji_image(ch: str, size: int):
    """Render a colour emoji (Apple Color Emoji on a Mac). Returns None if no emoji font is available."""
    global _EMOJI_FONT
    if _EMOJI_FONT is None:
        _EMOJI_FONT = False
        for path, native in (("/System/Library/Fonts/Apple Color Emoji.ttc", 160),
                             ("/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf", 109)):
            if os.path.exists(path):
                try:
                    _EMOJI_FONT = (ImageFont.truetype(path, native), native)
                    break
                except Exception:
                    continue
    if not _EMOJI_FONT:
        return None
    font, native = _EMOJI_FONT
    im = Image.new("RGBA", (native * 2, native * 2), (0, 0, 0, 0))
    try:
        ImageDraw.Draw(im).text((native // 2, native // 2), ch, font=font, embedded_color=True)
    except Exception:
        return None
    bb = im.getbbox()
    if not bb:
        return None
    im = im.crop(bb)
    scale = size / max(im.size)
    return im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)


# ---------------------------------------------------------------- layout

def layout_lines(widths, max_width, space):
    """Wrap into the fewest lines, then balance so lines are similar widths."""
    greedy = _greedy_lines(widths, max_width, space)
    k = len(greedy)
    if k <= 1 or len(widths) > 14:
        return greedy

    def span(a, b):
        return sum(widths[a:b]) + space * (b - a - 1)

    from functools import lru_cache
    n = len(widths)

    @lru_cache(None)
    def best(start, lines_left):
        if lines_left == 1:
            w = span(start, n)
            return (w, [list(range(start, n))]) if w <= max_width or n - start == 1 else (float("inf"), [])
        out = (float("inf"), [])
        for end in range(start + 1, n - lines_left + 2):
            w = span(start, end)
            if w > max_width and end - start > 1:
                break
            sub_w, sub = best(end, lines_left - 1)
            m = max(w, sub_w)
            if m < out[0]:
                out = (m, [list(range(start, end))] + sub)
        return out

    _, lines = best(0, k)
    return lines if lines else greedy


def _greedy_lines(widths, max_width, space):
    lines, cur, cur_w = [], [], 0
    for i, tw in enumerate(widths):
        add = tw if not cur else cur_w + space + tw
        if cur and add > max_width:
            lines.append(cur)
            cur, cur_w = [i], tw
        else:
            cur.append(i)
            cur_w = add
    if cur:
        lines.append(cur)
    return lines


def _line_width(line, widths, space):
    return sum(widths[i] for i in line) + space * (len(line) - 1)


class CaptionRenderer:
    def __init__(self, style="pop", font="Montserrat", accent="#FFE14D", position="lower", scale=1.0):
        self.style = style
        self.rules = dict(STYLES[style])
        self.rules["size"] = int(round(self.rules["size"] * scale))
        self.accent = hex_to_rgb(accent)
        self.font_name = font
        self.position = position
        self.y = int(H * POSITIONS.get(position, 0.68) - BAND_H / 2)
        self.y = max(0, min(H - BAND_H, self.y))
        self._fonts = {}

    def _font(self, size):
        if size not in self._fonts:
            self._fonts[size] = load_font(self.font_name, size)
        return self._fonts[size]

    def render(self, chunk: Chunk, active: int) -> Image.Image:
        upper = self.rules["upper"]
        tokens = [clean_word(w.text, upper) for w in chunk.words]
        emph = getattr(chunk, "emph", -1)
        mw = self.rules["max_width"]
        size = self.rules["size"]
        # shrink until it fits in two lines and no single word overflows
        while True:
            base = self._font(size)
            big = self._font(int(size * EMPH_SCALE[self.style]))
            fonts = [big if i == emph else base for i in range(len(tokens))]
            widths = [f.getlength(t) for f, t in zip(fonts, tokens)]
            space = base.getlength(" ")
            lines = layout_lines(widths, mw, space)
            fits = len(lines) <= 2 and all(_line_width(ln, widths, space) <= mw for ln in lines)
            if fits or size <= 30:
                break
            size -= 6

        factor = 1.08 if self.style != "boxed" else 1.3
        metrics = []  # (ascent, descent, line height) per line
        for ln in lines:
            asc = max(fonts[i].getmetrics()[0] for i in ln)
            desc = max(fonts[i].getmetrics()[1] for i in ln)
            metrics.append((asc, desc, int((asc + desc) * factor)))
        text_h = sum(m[2] for m in metrics)

        emoji = None
        if getattr(chunk, "emoji", ""):
            emoji = emoji_image(chunk.emoji, int(size * 1.35))
        emoji_h = emoji.height + 14 if emoji else 0

        img = Image.new("RGBA", (W, BAND_H), (0, 0, 0, 0))
        top = max(0, (BAND_H - text_h - emoji_h) // 2) + emoji_h
        if emoji:
            # soft shadow, then the emoji, sitting just above the words
            ex, ey = (W - emoji.width) // 2, top - emoji_h
            sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
            alpha = emoji.split()[3].point(lambda a: int(a * 0.45))
            sh.paste((0, 0, 0, 255), (ex, ey + 6), alpha)
            img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(6)))
            img.alpha_composite(emoji, (ex, ey))

        placements = []  # (idx, x, baseline_y, width, font, line_top, line_bottom)
        y = top
        for ln, (asc, desc, lh) in zip(lines, metrics):
            x = (W - _line_width(ln, widths, space)) / 2
            baseline = y + asc + (lh - asc - desc) // 2
            for i in ln:
                placements.append((i, x, baseline, widths[i], fonts[i], baseline - asc, baseline + desc))
                x += widths[i] + space
            y += lh

        if self.style == "pop":
            self._draw_pop(img, tokens, placements, active, emph, size)
        elif self.style == "clean":
            self._draw_clean(img, tokens, placements, active, emph)
        else:
            self._draw_boxed(img, tokens, placements, active, size)
        return img

    def _draw_pop(self, img, tokens, placements, active, emph, size):
        stroke = max(4, int(size * 0.085))
        shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        for i, x, by, _, f, *_ in placements:
            sd.text((x, by + 6), tokens[i], font=f, anchor="ls", fill=(0, 0, 0, 150),
                    stroke_width=stroke, stroke_fill=(0, 0, 0, 150))
        img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(8)))
        d = ImageDraw.Draw(img)
        for i, x, by, _, f, *_ in placements:
            fill = self.accent + (255,) if i in (active, emph) else (255, 255, 255, 255)
            d.text((x, by), tokens[i], font=f, anchor="ls", fill=fill,
                   stroke_width=stroke + (2 if i == emph else 0), stroke_fill=(0, 0, 0, 255))

    def _draw_clean(self, img, tokens, placements, active, emph):
        shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        for i, x, by, _, f, *_ in placements:
            sd.text((x, by + 3), tokens[i], font=f, anchor="ls", fill=(0, 0, 0, 200))
        shadow = shadow.filter(ImageFilter.GaussianBlur(6))
        img.alpha_composite(shadow)
        img.alpha_composite(shadow)
        d = ImageDraw.Draw(img)
        for i, x, by, _, f, *_ in placements:
            if i in (active, emph):
                fill = self.accent + (255,)
            elif i < active:
                fill = (255, 255, 255, 255)
            else:
                fill = (255, 255, 255, 205)
            d.text((x, by), tokens[i], font=f, anchor="ls", fill=fill)

    def _draw_boxed(self, img, tokens, placements, active, size):
        d = ImageDraw.Draw(img)
        pad_x, pad_y = int(size * 0.38), int(size * 0.16)
        by_line = {}
        for p in placements:
            by_line.setdefault(round(p[2]), []).append(p)
        for _, items in by_line.items():
            lt = min(p[5] for p in items)
            lb = max(p[6] for p in items)
            x0 = items[0][1] - pad_x
            x1 = items[-1][1] + items[-1][3] + pad_x
            d.rounded_rectangle([x0, lt - pad_y, x1, lb + pad_y], radius=int(size * 0.32), fill=(255, 255, 255, 245))
        for i, x, by, w, f, lt, lb in placements:
            if i == active:
                hp = int(size * 0.14)
                d.rounded_rectangle([x - hp, lt - pad_y * 0.4, x + w + hp, lb + pad_y * 0.4],
                                    radius=int(size * 0.22), fill=self.accent + (255,))
        for i, x, by, _, f, *_ in placements:
            d.text((x, by), tokens[i], font=f, anchor="ls", fill=(17, 17, 17, 255))


def text_color_on(rgb):
    r, g, b = rgb
    return (17, 17, 17) if (0.299 * r + 0.587 * g + 0.114 * b) > 150 else (255, 255, 255)


# ---------------------------------------------------------------- overlay stream

def build_caption_track(chunks: list[Chunk], renderer: CaptionRenderer, duration: float,
                        workdir: str, animate=True) -> str:
    """Render caption states to PNGs and write an ffmpeg concat list.

    Returns the path of the concat list file.
    """
    os.makedirs(workdir, exist_ok=True)
    q = lambda t: round(t * FPS) / FPS  # snap to frame grid
    cache: dict = {}

    blank_path = os.path.join(workdir, "blank.png")
    Image.new("RGBA", (W, BAND_H), (0, 0, 0, 0)).save(blank_path)

    def state(ci, ai, scale=1.0):
        key = (ci, ai, scale)
        if key not in cache:
            base_key = (ci, ai, 1.0)
            if base_key not in cache:
                im = renderer.render(chunks[ci], ai)
                p = os.path.join(workdir, f"c{ci:04d}_{ai:02d}.png")
                im.save(p, optimize=False, compress_level=1)
                cache[base_key] = (p, im)
            if scale != 1.0:
                base = cache[base_key][1]
                sw, sh = int(W * scale), int(BAND_H * scale)
                scaled = base.resize((sw, sh), Image.LANCZOS)
                canvas = Image.new("RGBA", (W, BAND_H), (0, 0, 0, 0))
                canvas.alpha_composite(scaled.crop((max(0, (sw - W) // 2), max(0, (sh - BAND_H) // 2),
                                                    max(0, (sw - W) // 2) + min(W, sw),
                                                    max(0, (sh - BAND_H) // 2) + min(BAND_H, sh))),
                                       ((W - min(W, sw)) // 2, (BAND_H - min(BAND_H, sh)) // 2))
                p = os.path.join(workdir, f"c{ci:04d}_{ai:02d}_{int(scale * 100)}.png")
                canvas.save(p, compress_level=1)
                cache[key] = (p, None)
        return cache[key][0]

    events = []  # (start, end, path)
    for ci, c in enumerate(chunks):
        n = len(c.words)
        for ai, w in enumerate(c.words):
            s = c.s if ai == 0 else w.s
            e = c.words[ai + 1].s if ai + 1 < n else c.e
            events.append([q(s), q(e), ci, ai])

    # resolve overlaps (later events win) and drop empties
    timeline = []
    for ev in events:
        if timeline and ev[0] < timeline[-1][1]:
            timeline[-1][1] = ev[0]
            if timeline[-1][1] <= timeline[-1][0]:
                timeline.pop()
        if ev[1] > ev[0]:
            timeline.append(ev)

    entries = []  # (path, dur)
    t = 0.0
    prev_chunk = None
    end_total = q(duration)
    for s, e, ci, ai in timeline:
        if s >= end_total:
            break
        e = min(e, end_total)
        if s > t:
            entries.append((blank_path, s - t))
            prev_chunk = None
        start = max(s, t)
        if animate and ai == 0 and ci != prev_chunk and e - start >= 4 / FPS:
            for sc in (0.82, 0.96, 1.05):
                entries.append((state(ci, ai, sc), 1 / FPS))
            start += 3 / FPS
        entries.append((state(ci, ai), e - start))
        t = e
        prev_chunk = ci
    if t < end_total:
        entries.append((blank_path, end_total - t))

    list_path = os.path.join(workdir, "captions.txt")
    with open(list_path, "w") as f:
        f.write("ffconcat version 1.0\n")
        for p, d in entries:
            if d <= 0:
                continue
            f.write(f"file {concat_quote(p)}\nduration {d:.5f}\n")
        f.write(f"file {concat_quote(blank_path)}\n")
    return list_path


def concat_quote(path: str) -> str:
    """Quote a path for ffmpeg's concat demuxer."""
    return "'" + path.replace("'", "'\\''") + "'"


def render_hook(text: str, font_name="Montserrat", accent="#FFE14D") -> Image.Image:
    """Big title card shown over the first seconds of the reel."""
    text = text.strip()
    font = load_font(font_name, 74)
    max_w = 860
    words = text.split()
    size = 74
    while True:
        space = font.getlength(" ")
        widths = [font.getlength(w_) for w_ in words]
        lines = layout_lines(widths, max_w, space)
        if (len(lines) <= 3 and all(_line_width(ln, widths, space) <= max_w for ln in lines)) or size <= 36:
            break
        size -= 6
        font = load_font(font_name, size)
    asc, desc = font.getmetrics()
    line_h = int((asc + desc) * 1.42)
    pad_x, pad_y = int(size * 0.42), int(size * 0.22)
    img = Image.new("RGBA", (W, line_h * len(lines) + 80), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    acc = hex_to_rgb(accent)
    txt_col = text_color_on(acc)
    y = 40
    for line in lines:
        s = " ".join(words[i] for i in line)
        lw = font.getlength(s)
        x = (W - lw) / 2
        d.rounded_rectangle([x - pad_x, y - pad_y, x + lw + pad_x, y + asc + desc + pad_y * 0.6],
                            radius=int(size * 0.3), fill=acc + (255,))
        d.text((x, y), s, font=font, fill=txt_col + (255,))
        y += line_h
    return img


def _fit_lines(words, font_name, size, max_w, max_lines, min_size, upper=False, weight=None):
    words = [w.upper() if upper else w for w in words]
    while True:
        font = load_font(font_name, size, weight)
        space = font.getlength(" ")
        widths = [font.getlength(w_) for w_ in words]
        lines = layout_lines(widths, max_w, space)
        if (len(lines) <= max_lines and all(_line_width(ln, widths, space) <= max_w for ln in lines)) or size <= min_size:
            return font, size, [" ".join(words[i] for i in ln) for ln in lines]
        size -= 8


def render_hook_serif(text: str, font_name="Instrument Serif", shadow=False) -> Image.Image:
    """Big elegant serif title (the 'text behind your head' look)."""
    words = text.strip().split()
    font, size, lines = _fit_lines(words, font_name, 196, 1000, 3, 90)
    asc, desc = font.getmetrics()
    line_h = int((asc + desc) * 0.86)
    pad = 40
    img = Image.new("RGBA", (W, line_h * len(lines) + pad * 2 + desc), (0, 0, 0, 0))
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d, sd = ImageDraw.Draw(img), ImageDraw.Draw(sh)
    y = pad
    for line in lines:
        x = (W - font.getlength(line)) / 2
        sd.text((x, y + 5), line, font=font, fill=(0, 0, 0, 150 if shadow else 90))
        d.text((x, y), line, font=font, fill=(255, 255, 255, 255))
        y += line_h
    out = Image.new("RGBA", img.size, (0, 0, 0, 0))
    out.alpha_composite(sh.filter(ImageFilter.GaussianBlur(10)))
    out.alpha_composite(img)
    return out


def render_hook_bold(text: str, font_name="Montserrat", accent="#FFE14D") -> Image.Image:
    """Uppercase, heavy, outlined title; the last line in the highlight colour."""
    words = text.strip().split()
    font, size, lines = _fit_lines(words, font_name, 104, 940, 3, 52, upper=True)
    stroke = max(5, int(size * 0.09))
    asc, desc = font.getmetrics()
    line_h = int((asc + desc) * 1.04)
    img = Image.new("RGBA", (W, line_h * len(lines) + 80), (0, 0, 0, 0))
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d, sd = ImageDraw.Draw(img), ImageDraw.Draw(sh)
    acc = hex_to_rgb(accent)
    y = 30
    for k, line in enumerate(lines):
        x = (W - font.getlength(line)) / 2
        sd.text((x, y + 7), line, font=font, fill=(0, 0, 0, 150), stroke_width=stroke, stroke_fill=(0, 0, 0, 150))
        fill = acc + (255,) if (k == len(lines) - 1 and len(lines) > 1) else (255, 255, 255, 255)
        d.text((x, y), line, font=font, fill=fill, stroke_width=stroke, stroke_fill=(0, 0, 0, 255))
        y += line_h
    out = Image.new("RGBA", img.size, (0, 0, 0, 0))
    out.alpha_composite(sh.filter(ImageFilter.GaussianBlur(8)))
    out.alpha_composite(img)
    return out


def render_handle(text: str, font_name="Montserrat") -> Image.Image:
    """Small @handle watermark, centered near the bottom."""
    text = text.strip()
    if not text.startswith("@") and " " not in text:
        text = "@" + text
    font = load_font(font_name, 38, "Bold" if font_name in ("Montserrat", "DM Sans") else None)
    img = Image.new("RGBA", (W, 90), (0, 0, 0, 0))
    lw = font.getlength(text)
    x = (W - lw) / 2
    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).text((x, 24), text, font=font, fill=(0, 0, 0, 170))
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(4)))
    ImageDraw.Draw(img).text((x, 22), text, font=font, fill=(255, 255, 255, 215))
    return img


def write_srt(chunks: list[Chunk], path: str, upper=False):
    def ts(t):
        ms = int(round(t * 1000))
        h, ms = divmod(ms, 3600000)
        m, ms = divmod(ms, 60000)
        s, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
    with open(path, "w") as f:
        for i, c in enumerate(chunks, 1):
            text = " ".join(w.text.strip() for w in c.words)
            f.write(f"{i}\n{ts(c.s)} --> {ts(c.e)}\n{text}\n\n")
