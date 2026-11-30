"""Carousel maker: words (+ optional photos) in, branded 4:5 slides out."""
from __future__ import annotations

import os
import re
import zipfile

from PIL import Image, ImageDraw, ImageOps

import captions as cap

CW, CH = 1080, 1350
MARGIN = 84

THEMES = {
    # background, text, muted text
    "light": ((248, 244, 240), (30, 24, 34), (122, 112, 128)),
    "dark": ((26, 22, 30), (248, 244, 240), (170, 160, 178)),
    "accent": (None, None, None),  # uses the highlight colour as background
}


def colors(theme, accent):
    acc = cap.hex_to_rgb(accent)
    if theme == "accent":
        ink = cap.text_color_on(acc)
        muted = tuple(int(c * 0.75 + (255 if ink[0] < 128 else 0) * 0.25) for c in ink)
        return acc, ink, muted, (255, 255, 255) if ink[0] < 128 else (30, 24, 34)
    bg, ink, muted = THEMES.get(theme, THEMES["light"])
    return bg, ink, muted, acc


def parse_slides(text):
    """Blank lines separate slides. A short first line ending in ':' or a '# ' line becomes the slide heading."""
    blocks = [b.strip() for b in re.split(r"\n\s*\n", (text or "").strip()) if b.strip()]
    out = []
    for b in blocks:
        lines = [l.strip() for l in b.split("\n") if l.strip()]
        heading, body = "", lines
        if lines and (lines[0].startswith("#") or (len(lines) > 1 and len(lines[0].split()) <= 7)):
            heading, body = lines[0].lstrip("#").strip().rstrip(":"), lines[1:]
        out.append((heading, "\n".join(body)))
    return out


def _tokens(text):
    """Split into (word, highlighted, glued) triples; **like this** marks highlighted words.

    glued: no space before it (punctuation straight after a highlight, "**time**,").
    """
    toks, hl, prev_space = [], False, True
    for part in re.split(r"(\*\*)", text):
        if part == "**":
            hl = not hl
            continue
        if not part:
            continue
        words = part.split()
        for k, w in enumerate(words):
            glued = k == 0 and bool(toks) and not part[:1].isspace() and not prev_space
            toks.append((w, hl, glued))
        prev_space = part[-1:].isspace()
    return toks


def _wrap_rich(paragraphs, font, max_w):
    space = font.getlength(" ")
    lines = []
    for para in paragraphs:
        cur, cur_w = [], 0
        for w, hl, glued in _tokens(para):
            tw = font.getlength(w)
            gap = 0 if glued else space
            if cur and cur_w + gap + tw > max_w and not glued:
                lines.append(cur)
                cur, cur_w = [], 0
            cur.append((w, hl, tw, glued and bool(cur)))
            cur_w = tw if len(cur) == 1 else cur_w + gap + tw
        lines.append(cur)
        lines.append(None)  # paragraph gap
    while lines and lines[-1] is None:
        lines.pop()
    return lines


def _draw_rich(d, lines, font, x, y, ink, hl_col, line_h, gap, marker=True):
    """Draw wrapped text. Highlighted words get a marker stroke (or the highlight colour on dark slides)."""
    space = font.getlength(" ")
    asc, desc = font.getmetrics()
    for ln in lines:
        if ln is None:
            y += gap
            continue
        xs, cx = [], x
        for k, (w, hl, tw, glued) in enumerate(ln):
            if k and not glued:
                cx += space
            xs.append(cx)
            cx += tw
        if marker:  # one continuous stroke behind each run of highlighted words
            run_start = None
            for k, (w, hl, tw, glued) in enumerate(ln):
                if hl and run_start is None:
                    run_start = xs[k]
                if hl and (k == len(ln) - 1 or not ln[k + 1][1]):
                    d.rounded_rectangle([run_start - 6, y + asc * 0.52, xs[k] + tw + 6, y + asc + desc * 0.2],
                                        radius=5, fill=hl_col)
                    run_start = None
        for k, (w, hl, tw, glued) in enumerate(ln):
            d.text((xs[k], y), w, font=font, fill=(hl_col[:3] if (hl and not marker) else ink))
        y += line_h
    return y


def _fit_body(paragraphs, font_name, box_w, box_h, start=62, minimum=34):
    size = start
    while True:
        font = cap.load_font(font_name, size, "Medium")
        lines = _wrap_rich(paragraphs, font, box_w)
        asc, desc = font.getmetrics()
        lh = int((asc + desc) * 1.28)
        gap = int(lh * 0.55)
        h = sum(gap if ln is None else lh for ln in lines)
        if h <= box_h or size <= minimum:
            return font, lines, lh, gap, h
        size -= 3


def _photo_cover(path, w, h):
    im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    return ImageOps.fit(im, (w, h), Image.LANCZOS, centering=(0.5, 0.42))


def _rounded(im, r):
    mask = Image.new("L", im.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, im.width - 1, im.height - 1], radius=r, fill=255)
    out = im.convert("RGBA")
    out.putalpha(mask)
    return out


def _footer(d, n, total, handle, ink, muted, body_font_name):
    f = cap.load_font(body_font_name, 30, "Bold")
    if handle:
        d.text((MARGIN, CH - 74), handle, font=f, fill=muted)
    t = f"{n}/{total}"
    d.text((CW - MARGIN - f.getlength(t), CH - 74), t, font=f, fill=muted)


def render(spec, photos, out_dir):
    """spec: title, slides (text), cta, theme, title_font, accent, handle, photo_slots (slide index per photo).

    Returns list of PNG paths (plus a .zip of them at out_dir/<name>.zip).
    """
    theme = spec.get("theme", "light")
    accent = spec.get("accent") or "#FFE14D"
    bg, ink, muted, hl = colors(theme, accent)
    title_font = spec.get("title_font") or "Instrument Serif"
    body_font = "DM Sans"
    handle = (spec.get("handle") or "").strip()
    if handle and not handle.startswith("@") and " " not in handle:
        handle = "@" + handle
    slides = parse_slides(spec.get("slides", ""))
    title = (spec.get("title") or "").strip() or (slides[0][0] if slides else "")
    cta = (spec.get("cta") or "").strip()
    slots = {}
    for k, p in enumerate(photos):
        slot = (spec.get("photo_slots") or [])[k] if k < len(spec.get("photo_slots") or []) else k
        slots.setdefault(int(slot), p)
    total = 1 + len(slides) + (1 if cta else 0)
    lum = lambda c: 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]
    label_col = hl if theme == "accent" or abs(lum(hl) - lum(bg)) > 90 else ink  # yellow on cream is unreadable
    hl_col = hl + (110,) if theme != "accent" else hl + (90,)
    os.makedirs(out_dir, exist_ok=True)
    paths = []

    def new():
        im = Image.new("RGBA", (CW, CH), bg + (255,))
        return im, ImageDraw.Draw(im, "RGBA")

    # --- cover
    im, d = new()
    cover_photo = slots.get(0)
    tf_size = 150 if title_font.startswith("Instrument") else 118
    if cover_photo:
        ph = _photo_cover(cover_photo, CW, CH).convert("RGBA")
        im.alpha_composite(ph)
        shade = Image.new("L", (1, 256))
        for i in range(256):
            shade.putpixel((0, i), int(215 * max(0, (i - 90) / 166) ** 1.3))
        dark = Image.new("RGBA", (CW, CH), (10, 8, 12, 255))
        dark.putalpha(shade.resize((CW, CH)))
        im.alpha_composite(dark)
        d = ImageDraw.Draw(im, "RGBA")
        font, _, lines = cap._fit_lines(title.split(), title_font, tf_size, CW - 2 * MARGIN, 4, 60)
        asc, desc = font.getmetrics()
        lh = int((asc + desc) * (0.9 if title_font.startswith("Instrument") else 1.05))
        y = CH - 150 - lh * len(lines)
        for line in lines:
            d.text((MARGIN, y), line, font=font, fill=(255, 255, 255))
            y += lh
        cover_ink = (255, 255, 255)
    else:
        font, _, lines = cap._fit_lines(title.split(), title_font, tf_size, CW - 2 * MARGIN, 5, 60)
        asc, desc = font.getmetrics()
        lh = int((asc + desc) * (0.9 if title_font.startswith("Instrument") else 1.05))
        block = lh * len(lines)
        y = (CH - block) // 2 - 40
        for line in lines:
            d.text((MARGIN, y), line, font=font, fill=ink)
            y += lh
        d.rounded_rectangle([MARGIN, y + 26, MARGIN + 150, y + 40], radius=7, fill=hl if theme != "accent" else ink)
        cover_ink = ink
    sf = cap.load_font(body_font, 30, "Bold")
    if handle:
        d.text((MARGIN, 70), handle, font=sf, fill=cover_ink)
    if total > 1:
        t = "swipe"
        x = CW - MARGIN - sf.getlength(t) - 44
        d.text((x, CH - 74), t, font=sf, fill=cover_ink)
        ax, ay = CW - MARGIN - 30, CH - 74 + 19
        d.line([ax, ay, ax + 30, ay], fill=cover_ink, width=4)
        d.line([ax + 18, ay - 12, ax + 30, ay, ax + 18, ay + 12], fill=cover_ink, width=4, joint="curve")
    p = os.path.join(out_dir, "slide-01.png")
    im.convert("RGB").save(p)
    paths.append(p)

    # --- content slides
    for k, (heading, body) in enumerate(slides, start=1):
        im, d = new()
        top = 110
        photo = slots.get(k)
        if photo:
            ph_h = 600
            ph = _rounded(_photo_cover(photo, CW - 2 * MARGIN, ph_h), 34)
            im.alpha_composite(ph, (MARGIN, top))
            d = ImageDraw.Draw(im, "RGBA")
            top += ph_h + 54
        num = f"{k:02d}"
        nf = cap.load_font(body_font, 34, "Bold")
        if not photo:
            d.text((MARGIN, top - 36), num, font=nf, fill=label_col if theme != "accent" else ink)
            top += 40
        hlines, hlh, hfont = [], 0, None
        if heading:
            hfont, _, hlines = cap._fit_lines(heading.split(), title_font,
                                              92 if title_font.startswith("Instrument") else 70,
                                              CW - 2 * MARGIN, 3, 44)
            asc, desc = hfont.getmetrics()
            hlh = int((asc + desc) * (0.95 if title_font.startswith("Instrument") else 1.08))
        head_h = hlh * len(hlines) + (26 if hlines else 0)
        box_h = CH - 150 - top - head_h
        paras = [p_ for p_ in body.split("\n") if p_.strip()]
        body_res = None
        if paras:
            short = len(body) < 140
            body_res = _fit_body(paras, body_font, CW - 2 * MARGIN, box_h,
                                 start=52 if photo else (68 if short else 60))
        block = head_h + (body_res[4] if body_res else 0)
        y = top if photo else top + max(0, (CH - 150 - top - block) // 3)
        for line in hlines:
            d.text((MARGIN, y), line, font=hfont, fill=ink)
            y += hlh
        y += 26 if hlines else 0
        if body_res:
            font, lines, lh, gap, h = body_res
            _draw_rich(d, lines, font, MARGIN, y, ink, hl_col, lh, gap, marker=theme != "dark")
        _footer(d, k + 1, total, handle, ink, muted, body_font)
        p = os.path.join(out_dir, f"slide-{k + 1:02d}.png")
        im.convert("RGB").save(p)
        paths.append(p)

    # --- call to action
    if cta:
        im, d = new()
        font, _, lines = cap._fit_lines(cta.split(), title_font, 120 if title_font.startswith("Instrument") else 92,
                                        CW - 2 * MARGIN, 4, 50)
        asc, desc = font.getmetrics()
        lh = int((asc + desc) * (0.92 if title_font.startswith("Instrument") else 1.06))
        y = (CH - lh * len(lines)) // 2 - 60
        for line in lines:
            d.text(((CW - font.getlength(line)) / 2, y), line, font=font, fill=ink)
            y += lh
        if handle:
            pf = cap.load_font(body_font, 40, "Bold")
            tw = pf.getlength(handle)
            pill_bg = hl if theme != "accent" else ink
            pill_ink = cap.text_color_on(pill_bg)
            d.rounded_rectangle([(CW - tw) / 2 - 36, y + 40, (CW + tw) / 2 + 36, y + 120], radius=40, fill=pill_bg)
            d.text(((CW - tw) / 2, y + 56), handle, font=pf, fill=pill_ink)
        _footer(d, total, total, "", ink, muted, body_font)
        p = os.path.join(out_dir, f"slide-{total:02d}.png")
        im.convert("RGB").save(p)
        paths.append(p)

    zpath = os.path.join(out_dir, os.path.basename(out_dir.rstrip("/")) + ".zip")
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for p in paths:
            z.write(p, os.path.basename(p))
    return paths, zpath
