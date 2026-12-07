"""Bar chart image for server / user activity stats (Pillow only)."""
from __future__ import annotations

import io

from PIL import Image, ImageDraw

from utils.welcome_card import _font

W, H = 900, 300
BG = (18, 18, 22)
GRID = (42, 42, 50)
BAR = (196, 198, 214)
BAR_ZERO = (52, 52, 60)
TEXT = (170, 172, 184)
TITLE = (240, 240, 244)


def _nice_max(v: int) -> int:
    if v <= 5:
        return 5
    mag = 10 ** (len(str(v)) - 1)
    for step in (1, 2, 2.5, 5, 10):
        if v <= step * mag:
            return int(step * mag)
    return v


def render_bar_chart(labels: list[str], values: list[int], title: str) -> bytes:
    img = Image.new("RGBA", (W, H), BG + (255,))
    d = ImageDraw.Draw(img)
    f_title, f_small = _font(["Poppins-Medium.ttf", "DejaVuSans.ttf"], 18), _font(["Poppins-Light.ttf", "DejaVuSans.ttf"], 13)

    left, right, top, bottom = 56, W - 24, 56, H - 40
    d.text((24, 22), title, font=f_title, fill=TITLE, anchor="lm")

    ymax = _nice_max(max(values) if values else 0)
    for i in range(5):
        y = bottom - (bottom - top) * i / 4
        d.line((left, y, right, y), fill=GRID, width=1)
        d.text((left - 10, y), f"{int(ymax * i / 4):,}", font=f_small, fill=TEXT, anchor="rm")

    n = max(len(values), 1)
    slot = (right - left) / n
    bw = max(3, min(46, slot * 0.62))
    step = max(1, n // 10)  # keep x labels readable
    for i, (lab, val) in enumerate(zip(labels, values)):
        cx = left + slot * (i + 0.5)
        h = (bottom - top) * val / ymax if ymax else 0
        if val:
            d.rounded_rectangle((cx - bw / 2, bottom - h, cx + bw / 2, bottom), radius=min(6, bw / 2), fill=BAR)
        else:
            d.rounded_rectangle((cx - bw / 2, bottom - 3, cx + bw / 2, bottom), radius=1, fill=BAR_ZERO)
        if i % step == 0 or i == n - 1:
            d.text((cx, bottom + 16), lab, font=f_small, fill=TEXT, anchor="mm")

    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, W - 1, H - 1), radius=22, fill=255)
    img.putalpha(mask)
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()
