"""Generate CallTrack PWA icons from the master logo.

Usage:  python tools/make_icons.py path/to/logo.png

The master logo is a rounded purple square on a black canvas. We produce:
  * "any" icons   - rounded square with transparent corners (favicons, in-app logo)
  * "maskable"    - full-bleed square (corners filled with brand purple) so
                    Android/iOS can apply their own mask without black edges.
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

OUT = Path(__file__).resolve().parent.parent / "static" / "icons"
CROP = (74, 69, 1180, 1182)          # bounding box of the rounded square
RADIUS_RATIO = 165 / 1106            # corner radius relative to width


def rounded_mask(size, ratio, scale=4):
    big = Image.new("L", (size * scale, size * scale), 0)
    ImageDraw.Draw(big).rounded_rectangle(
        (0, 0, size * scale - 1, size * scale - 1), radius=int(size * scale * ratio), fill=255
    )
    return big.resize((size, size), Image.LANCZOS)


def main(src):
    OUT.mkdir(parents=True, exist_ok=True)
    base = Image.open(src).convert("RGB").crop(CROP).resize((1024, 1024), Image.LANCZOS)

    # Full-bleed: paint the four (black) corners with a blurred copy of the art so
    # the colour continues naturally underneath any platform mask.
    inner = base.crop((120, 120, 904, 904)).resize((1024, 1024)).filter(ImageFilter.GaussianBlur(60))
    full = inner.copy()
    full.paste(base, (0, 0), rounded_mask(1024, RADIUS_RATIO))

    rounded = base.convert("RGBA")
    rounded.putalpha(rounded_mask(1024, RADIUS_RATIO))

    for s in (512, 192):
        full.resize((s, s), Image.LANCZOS).save(OUT / f"maskable-{s}.png", optimize=True)
    for s in (512, 192, 128, 64, 32, 16):
        rounded.resize((s, s), Image.LANCZOS).save(OUT / f"icon-{s}.png", optimize=True)
    full.resize((180, 180), Image.LANCZOS).save(OUT / "apple-touch-icon.png", optimize=True)
    rounded.resize((48, 48), Image.LANCZOS).save(
        OUT / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)]
    )
    print("icons written to", OUT)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "logo.png")
