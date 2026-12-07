"""
Welcome card - wide dark banner: blurred avatar/banner background,
"you're the" + "193rd member" in the middle and a "MEMBER #193" pill in the corner.
Pure Pillow; call render_welcome_card() in a thread (it is CPU work).
"""
from __future__ import annotations

import io
from pathlib import Path
from typing import Optional

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont

W, H = 1000, 165
RADIUS = 28
FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"

_MAIN = ["welcome_main.ttf", "Poppins-Light.ttf", "DejaVuSans.ttf"]
_SUB = ["welcome_sub.ttf", "DejaVuSerif.ttf", "LiberationSerif-Regular.ttf", "Poppins-Light.ttf"]
_PILL = ["welcome_pill.ttf", "Poppins-Bold.ttf", "DejaVuSans-Bold.ttf"]


def _font(names: list[str], size: int) -> ImageFont.ImageFont:
    for name in names:
        for base in (FONT_DIR, None):
            try:
                return ImageFont.truetype(str(base / name) if base else name, size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _cover(img: Image.Image, w: int, h: int) -> Image.Image:
    """Scale + centre-crop so the image fully covers w x h."""
    scale = max(w / img.width, h / img.height)
    img = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))), Image.LANCZOS)
    left, top = (img.width - w) // 2, (img.height - h) // 2
    return img.crop((left, top, left + w, top + h))


def _background(source: Optional[bytes]) -> Image.Image:
    base = Image.new("RGB", (W, H), (14, 14, 17))
    if not source:
        return base
    try:
        img = Image.open(io.BytesIO(source)).convert("RGB")
    except Exception:
        return base
    # Blur a small copy (fast) then scale up: gives the soft, smoky look.
    img = _cover(img, W, H)
    small = img.resize((W // 8, H // 8), Image.LANCZOS).filter(ImageFilter.GaussianBlur(6))
    img = small.resize((W, H), Image.BICUBIC).filter(ImageFilter.GaussianBlur(14))
    img = ImageEnhance.Color(img).enhance(0.22)        # mostly grey, a hint of colour
    img = ImageEnhance.Brightness(img).enhance(0.42)   # dark
    return img


def _vignette() -> Image.Image:
    """Darker towards the edges so text in the middle stays readable."""
    mask = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(mask)
    d.ellipse((-W * 0.15, -H * 0.9, W * 1.15, H * 1.9), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(60))
    return ImageChops.invert(mask).point(lambda v: int(v * 0.55))


def _avatar_circle(raw: bytes, size: int) -> Optional[Image.Image]:
    """Round avatar with a soft ring, drawn at 4x and scaled down so the edge is smooth."""
    try:
        av = Image.open(io.BytesIO(raw)).convert("RGBA")
    except Exception:
        return None
    big = size * 4
    av = _cover(av, big, big)
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, big - 1, big - 1), fill=255)
    av.putalpha(mask)
    ring = 8 * 4
    canvas = Image.new("RGBA", (big + ring * 2, big + ring * 2), (0, 0, 0, 0))
    cd = ImageDraw.Draw(canvas)
    cd.ellipse((0, 0, canvas.width - 1, canvas.height - 1), fill=(255, 255, 255, 38))
    cd.ellipse((ring - 6, ring - 6, canvas.width - ring + 5, canvas.height - ring + 5), fill=(20, 20, 24, 255))
    canvas.alpha_composite(av, (ring, ring))
    return canvas.resize((canvas.width // 4, canvas.height // 4), Image.LANCZOS)


def render_welcome_card(
    number: int,
    background: Optional[bytes] = None,
    avatar: Optional[bytes] = None,
    name: Optional[str] = None,
) -> bytes:
    """Return PNG bytes. `background` is the server's card image, the member's banner, or their avatar.
    `avatar` (optional) is drawn as a round picture on the left, `name` is shown under the member count."""
    img = _background(background).convert("RGBA")
    img.paste(Image.new("RGBA", (W, H), (0, 0, 0, 255)), (0, 0), _vignette())

    d = ImageDraw.Draw(img, "RGBA")

    # --- centre text
    sub_font = _font(_SUB, 17)
    main_font = _font(_MAIN, 40)
    d.text((W / 2, 50), "you're the", font=sub_font, fill=(190, 190, 195, 255), anchor="mm")
    d.text((W / 2, 94), f"{ordinal(number)} member", font=main_font, fill=(246, 246, 248, 255), anchor="mm")
    if name:
        name = name.strip()
        name_font = _font(_SUB, 15)
        while len(name) > 3 and d.textlength(name, font=name_font) > 380:
            name = name[:-2]
        d.text((W / 2, 134), name, font=name_font, fill=(150, 152, 160, 255), anchor="mm")

    # --- round avatar on the left
    if avatar:
        circle = _avatar_circle(avatar, 110)
        if circle is not None:
            img.alpha_composite(circle, (60, (H - circle.height) // 2))
            d = ImageDraw.Draw(img, "RGBA")

    # --- top-right pill
    pill_font = _font(_PILL, 16)
    label = f"MEMBER #{number}"
    tw = d.textlength(label, font=pill_font)
    pw, ph = int(tw + 40), 40
    x1, y0 = W - 24, 16
    x0, y1 = x1 - pw, y0 + ph
    d.rounded_rectangle((x0, y0, x1, y1), radius=ph // 2, fill=(40, 40, 46, 190), outline=(255, 255, 255, 22), width=2)
    d.text(((x0 + x1) / 2, (y0 + y1) / 2), label, font=pill_font, fill=(190, 192, 205, 255), anchor="mm")

    # --- rounded corners
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, W - 1, H - 1), radius=RADIUS, fill=255)
    img.putalpha(mask)

    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()
