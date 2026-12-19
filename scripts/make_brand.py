"""Generate the brand images (original artwork: a water drop with a meter dial)."""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "custom_components" / "aguasgo" / "brand"
S = 2048  # supersampling canvas


def drop_polygon(cx: float, cy: float, r: float, tip_y: float) -> list[tuple[float, float]]:
    """Return a convex teardrop: a circle joined to the tip by tangent lines."""
    theta = math.acos(r / (cy - tip_y))  # angle from the vertical to each tangent point
    first = math.pi / 2 - theta  # right tangent point (math angles, y up)
    sweep = 2 * math.pi - 2 * theta  # around the bottom to the left tangent point
    steps = 720
    points: list[tuple[float, float]] = [(cx, tip_y)]
    for i in range(steps + 1):
        a = first - sweep * i / steps
        points.append((cx + r * math.cos(a), cy - r * math.sin(a)))
    return points


def draw_icon(*, dark: bool) -> Image.Image:
    """Draw the icon on a large canvas."""
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    blue = (79, 195, 247, 255) if dark else (3, 155, 229, 255)
    deep = (2, 136, 209, 255) if dark else (1, 87, 155, 255)
    white = (255, 255, 255, 255)
    cx, cy, r = S / 2, S * 0.62, S * 0.37
    d.polygon(drop_polygon(cx, cy, r, S * 0.02), fill=blue)
    # dial
    dr = r * 0.66
    d.ellipse((cx - dr, cy - dr, cx + dr, cy + dr), fill=white)
    ir = dr * 0.84
    d.ellipse((cx - ir, cy - ir, cx + ir, cy + ir), fill=deep)
    for k in range(5):  # ticks over the upper half
        a = math.radians(180 - k * 45)
        x1, y1 = cx + ir * 0.88 * math.cos(a), cy - ir * 0.88 * math.sin(a)
        x2, y2 = cx + ir * 0.68 * math.cos(a), cy - ir * 0.68 * math.sin(a)
        d.line((x1, y1, x2, y2), fill=white, width=int(S * 0.022))
    a = math.radians(60)  # needle
    d.line(
        (cx, cy, cx + ir * 0.78 * math.cos(a), cy - ir * 0.78 * math.sin(a)),
        fill=white,
        width=int(S * 0.034),
    )
    hub = S * 0.045
    d.ellipse((cx - hub, cy - hub, cx + hub, cy + hub), fill=white)
    return img


def main() -> None:
    """Write every brand image."""
    OUT.mkdir(parents=True, exist_ok=True)
    for dark in (False, True):
        icon = draw_icon(dark=dark)
        prefix = "dark_" if dark else ""
        for size, suffix in ((256, ""), (512, "@2x")):
            icon.resize((size, size), Image.Resampling.LANCZOS).save(
                OUT / f"{prefix}icon{suffix}.png", optimize=True
            )


if __name__ == "__main__":
    main()
