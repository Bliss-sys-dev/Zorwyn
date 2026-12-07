"""Build the help-menu emoji PNGs (assets/emojis/hx_*.png) from scripts/help_icon_sources/*.png.

Each source is a small screenshot crop of a dark rounded tile with a gold icon. It is upscaled,
the icon is re-thresholded into a crisp mask and redrawn on a clean rounded tile.
Usage:  python scripts/make_help_icons.py
"""
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
SRC = HERE / "help_icon_sources"
OUT = HERE.parent / "assets" / "emojis"
BIG, FINAL = 1024, 128


def build(path: Path) -> Image.Image:
    im = Image.open(path).convert("RGB")
    w, h = im.size
    arr = np.asarray(im).astype(np.float32)
    m = max(2, int(w * 0.30))                      # inner area, clear of the rounded corners
    inner = arr[m:h - m, m:w - m].reshape(-1, 3)
    lum = inner.max(axis=1)
    bg = np.array([17.0, 18.0, 21.0])                                  # same dark tile for every icon
    ink_px = inner[lum > np.percentile(lum, 94)]
    ink = np.median(ink_px, axis=0)                                    # icon colour
    # "inkness" 0..1 from the distance to the tile colour, on the upscaled image
    up = np.asarray(im.resize((BIG, BIG), Image.BICUBIC)).astype(np.float32)
    d = np.linalg.norm(up - bg, axis=2) / max(1.0, np.linalg.norm(ink - bg))
    a = np.clip((d - 0.30) / 0.30, 0, 1)
    a = a * a * (3 - 2 * a)                                            # smoothstep -> crisp edge
    a = np.asarray(Image.fromarray((a * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(1.2))).astype(np.float32) / 255
    # keep the icon off the corner area (screenshot panel colour leaks in there)
    keep = Image.new("L", (BIG, BIG), 0)
    ImageDraw.Draw(keep).rounded_rectangle((int(BIG*0.12),) * 2 + (int(BIG*0.88),) * 2, radius=int(BIG*0.2), fill=255)
    a *= np.asarray(keep).astype(np.float32) / 255
    canvas = np.empty((BIG, BIG, 3), np.float32); canvas[:] = bg
    canvas = canvas * (1 - a[..., None]) + ink * a[..., None]
    out = Image.fromarray(canvas.astype(np.uint8)).convert("RGBA")
    mask = Image.new("L", (BIG, BIG), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, BIG - 1, BIG - 1), radius=int(BIG * 0.25), fill=255)
    out.putalpha(mask)
    return out.resize((FINAL, FINAL), Image.LANCZOS)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    n = 0
    for p in sorted(SRC.glob("*.png")):
        build(p).save(OUT / f"hx_{p.stem}.png", optimize=True); n += 1
    print("wrote", n, "emojis ->", OUT)
