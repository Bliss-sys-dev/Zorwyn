"""Draw the extra Zorwyn emoji icons in the same style as the Kuroo pack.

Style: 128x128 tile (#0A0A0A, border #4B4B52), white 2px-round-stroke glyph on a 24x24 grid.
Writes assets/emojis/ku_<name>.png and assets/emojis/svg/<name>.svg
Run:  python scripts/make_kuroo_icons.py
Add a new icon = add one entry to ICONS below (coordinates are on a 24x24 grid).
"""
from __future__ import annotations
import math
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets" / "emojis"
SVG = OUT / "svg"
SS = 8                       # supersampling
BG, BORDER, FG = (10, 10, 10, 255), (75, 75, 82, 255), (255, 255, 255, 255)
S = 76 / 24                  # glyph scale (glyph box is 76px at x=26,y=26)
OFF = 26


# ---------- primitives (24x24 grid) ----------
def bez(p0, p1, p2, p3, n=18):
    pts = []
    for i in range(n + 1):
        t = i / n; u = 1 - t
        pts.append((u**3*p0[0] + 3*u*u*t*p1[0] + 3*u*t*t*p2[0] + t**3*p3[0],
                    u**3*p0[1] + 3*u*u*t*p1[1] + 3*u*t*t*p2[1] + t**3*p3[1]))
    return pts


def arc(cx, cy, r, a0, a1, n=24):
    """angles in degrees, 0 = east, 90 = south (screen coordinates)."""
    return [(cx + r*math.cos(math.radians(a0 + (a1 - a0)*i/n)),
             cy + r*math.sin(math.radians(a0 + (a1 - a0)*i/n))) for i in range(n + 1)]


def circle(cx, cy, r):
    return arc(cx, cy, r, 0, 360, 48)


def rrect(x, y, w, h, r):
    pts = []
    pts += arc(x + w - r, y + r, r, -90, 0, 8)
    pts += arc(x + w - r, y + h - r, r, 0, 90, 8)
    pts += arc(x + r, y + h - r, r, 90, 180, 8)
    pts += arc(x + r, y + r, r, 180, 270, 8)
    pts.append(pts[0])
    return pts


def join(*parts):
    out = []
    for p in parts:
        out += list(p)
    return out


def mirror(pts, axis=12):
    return [(2*axis - x, y) for x, y in pts]


def dot(x, y):
    return [(x, y), (x + 0.01, y)]


def _bat():
    right = [(12, 7.5), (13.3, 4), (14.6, 7.3), (22, 5), (20.5, 11.5), (17, 10), (12, 17)]
    left = mirror(right[1:-1])[::-1]
    return right + [(12, 17)] + left + [right[0]]


# every icon is a list of polylines (each a list of (x, y))
ICONS: dict[str, list] = {
    "search": [circle(11, 11, 8), [(21, 21), (16.65, 16.65)]],
    "smartphone": [rrect(5, 2, 14, 20, 2), dot(12, 18)],
    "trendingup": [[(22, 7), (13.5, 15.5), (8.5, 10.5), (2, 17)], [(16, 7), (22, 7), (22, 13)]],
    "circlearrowup": [circle(12, 12, 10), [(16, 12), (12, 8), (8, 12)], [(12, 16), (12, 8)]],
    "flame": [
        join(bez((12, 2.5), (11.5, 6.5), (6, 9), (6, 14.5)),
             arc(12, 14.5, 6, 180, 0, 24)[::-1][::-1][:0] or arc(12, 14.5, 6, 180, 0, 24),
             bez((18, 14.5), (18, 11.5), (16, 9.8), (14.8, 8.2)),
             bez((14.8, 8.2), (13.6, 6.8), (12.4, 5), (12, 2.5))),
        join(bez((12, 20.5), (10, 20.5), (8.8, 19), (8.8, 17.5)),
             bez((8.8, 17.5), (8.8, 16), (10.8, 15), (12, 12.5)),
             bez((12, 12.5), (13, 14.5), (15.2, 15.8), (15.2, 17.5)),
             bez((15.2, 17.5), (15.2, 19), (14, 20.5), (12, 20.5))),
    ],
    "cake": [
        rrect(4, 11, 16, 10, 2), [(2, 21), (22, 21)],
        [(4 + i*0.5, 16 + 1.1*math.sin(i*math.pi/4)) for i in range(0, 33)],
        [(7, 8), (7, 11)], [(12, 8), (12, 11)], [(17, 8), (17, 11)],
        dot(7, 4), dot(12, 4), dot(17, 4),
    ],
    "coffee": [
        join([(3, 8), (3, 17)], bez((3, 17), (3, 19.5), (5, 21), (7, 21)), [(13, 21)],
             bez((13, 21), (15, 21), (17, 19.5), (17, 17)), [(17, 8), (3, 8)]),
        arc(17, 12.5, 4.5, -90, 90, 16),
        [(6, 2), (6, 4)], [(10, 2), (10, 4)], [(14, 2), (14, 4)],
    ],
    "box": [
        [(12, 2), (21, 7), (21, 17), (12, 22), (3, 17), (3, 7), (12, 2)],
        [(3, 7), (12, 12), (21, 7)], [(12, 12), (12, 22)],
    ],
    "pin": [
        join(arc(8, 4, 2, 270, 90, 10)[::-1][::-1] if False else [(8, 2)], [(16, 2)],
             arc(16, 4, 2, -90, 90, 10), [(15, 6)], [(15, 10.76)], [(18, 13), (19, 15), (19, 16), (18, 17)],
             [(6, 17), (5, 16), (5, 15), (6, 13)], [(9, 10.76), (9, 6)], [(8, 6)],
             arc(8, 4, 2, 90, 270, 10)),
        [(12, 17), (12, 22)],
    ],
    "lightbulb": [
        join(arc(12, 8, 6, 180, 360, 20), [(17.8, 10.5), (16.5, 12), (15.4, 13), (15, 14.4)],
             [(9, 14.4), (8.6, 13), (7.5, 12), (6.2, 10.5), (6, 8)]),
        [(9, 18), (15, 18)], [(10, 22), (14, 22)], [(9, 14.4), (15, 14.4)],
    ],
    "pot": [  # honey jar
        rrect(7, 2.5, 10, 3.5, 1), [(8.5, 6), (8.5, 7.5)], [(15.5, 7.5), (15.5, 6)],
        rrect(5, 7.5, 14, 13.5, 4.5),
        join(bez((12, 11.5), (12, 11.5), (9.8, 14), (9.8, 15.4)), arc(12, 15.4, 2.2, 180, 0, 12)[::-1][::-1],
             bez((14.2, 15.4), (14.2, 14), (12, 11.5), (12, 11.5))),
    ],
    "bat": [_bat()],
}


# ---------- rendering ----------
def _px(p):
    return ((OFF + p[0]*S)*SS, (OFF + p[1]*S)*SS)


def render_png(name: str, strokes: list) -> Path:
    N = 128 * SS
    img = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([2*SS, 2*SS, 126*SS, 126*SS], radius=36*SS, fill=BORDER)
    d.rounded_rectangle([6*SS, 6*SS, 122*SS, 122*SS], radius=32*SS, fill=BG)
    w = 2 * S * SS
    for pts in strokes:
        P = [_px(p) for p in pts]
        for a, b in zip(P, P[1:]):
            d.line([a, b], fill=FG, width=round(w))
        for x, y in P:
            d.ellipse([x - w/2, y - w/2, x + w/2, y + w/2], fill=FG)
    out = img.resize((128, 128), Image.LANCZOS)
    path = OUT / f"ku_{name}.png"
    out.save(path, optimize=True)
    return path


def render_svg(name: str, strokes: list) -> Path:
    els = "".join('<polyline points="' + " ".join(f"{x:.2f},{y:.2f}" for x, y in pts) + '"></polyline>'
                  for pts in strokes)
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128">'
           '<rect x="4" y="4" width="120" height="120" rx="34" fill="#0A0A0A" stroke="#4B4B52" stroke-width="4"/>'
           '<svg stroke="currentColor" fill="none" stroke-width="2" viewBox="0 0 24 24" stroke-linecap="round" '
           'stroke-linejoin="round" x="26" y="26" color="#FFFFFF" style="color:#FFFFFF" height="76" width="76" '
           f'xmlns="http://www.w3.org/2000/svg">{els}</svg></svg>')
    path = SVG / f"{name}.svg"
    path.write_text(svg, encoding="utf-8")
    return path


def main():
    OUT.mkdir(parents=True, exist_ok=True); SVG.mkdir(parents=True, exist_ok=True)
    for name, strokes in ICONS.items():
        render_png(name, strokes); render_svg(name, strokes)
    print(f"Wrote {len(ICONS)} icons: {', '.join(ICONS)}")


if __name__ == "__main__":
    main()
