"""Generate a custom rupee/invoice .icns icon for Invoice Studio."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def draw_icon(size: int) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = int(size * 0.08)
    radius = int(size * 0.22)
    # Deep emerald/teal rounded square background
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=radius,
        fill=(15, 118, 110, 255),
    )

    # White invoice sheet inside
    doc_l = int(size * 0.24)
    doc_r = int(size * 0.76)
    doc_t = int(size * 0.18)
    doc_b = int(size * 0.82)
    doc_rad = max(2, int(size * 0.06))
    draw.rounded_rectangle(
        [doc_l, doc_t, doc_r, doc_b],
        radius=doc_rad,
        fill=(255, 255, 255, 255),
    )

    # Rupee symbol (₹) or geometric rupee glyph
    glyph_top = int(size * 0.30)
    glyph_left = int(size * 0.36)
    glyph_right = int(size * 0.64)
    stroke = max(2, int(size * 0.045))
    teal = (15, 118, 110, 255)

    # Top two horizontal bars of ₹
    bar1_y = glyph_top
    bar2_y = glyph_top + int(size * 0.08)
    draw.line([(glyph_left, bar1_y), (glyph_right, bar1_y)], fill=teal, width=stroke)
    draw.line([(glyph_left, bar2_y), (glyph_right, bar2_y)], fill=teal, width=stroke)

    # Curved bowl and diagonal leg
    mid_x = int(size * 0.54)
    bowl_b = glyph_top + int(size * 0.18)
    draw.arc(
        [glyph_left - int(size * 0.04), bar1_y, mid_x, bowl_b],
        start=-90,
        end=90,
        fill=teal,
        width=stroke,
    )
    draw.line([(glyph_left, bowl_b), (int(size * 0.58), int(size * 0.63))], fill=teal, width=stroke)

    # Subtle invoice line at bottom of sheet
    line_y = int(size * 0.72)
    draw.line(
        [(int(size * 0.34), line_y), (int(size * 0.66), line_y)],
        fill=(203, 213, 225, 255),
        width=max(1, int(size * 0.03)),
    )
    return img


def build_icns(output_icns: Path) -> Path:
    iconset_dir = output_icns.with_suffix(".iconset")
    if iconset_dir.exists():
        shutil.rmtree(iconset_dir)
    iconset_dir.mkdir(parents=True, exist_ok=True)

    sizes = [
        (16, "icon_16x16.png"),
        (32, "icon_16x16@2x.png"),
        (32, "icon_32x32.png"),
        (64, "icon_32x32@2x.png"),
        (128, "icon_128x128.png"),
        (256, "icon_128x128@2x.png"),
        (256, "icon_256x256.png"),
        (512, "icon_256x256@2x.png"),
        (512, "icon_512x512.png"),
        (1024, "icon_512x512@2x.png"),
    ]
    for px, filename in sizes:
        draw_icon(px).save(iconset_dir / filename, format="PNG")

    subprocess.run(
        ["iconutil", "-c", "icns", str(iconset_dir), "-o", str(output_icns)],
        check=True,
    )
    shutil.rmtree(iconset_dir, ignore_errors=True)
    return output_icns


if __name__ == "__main__":
    out = Path(__file__).resolve().parent / "InvoiceStudio.icns"
    build_icns(out)
    print(f"Created {out}")
