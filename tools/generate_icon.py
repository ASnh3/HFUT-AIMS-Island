"""Generate the application icon and PNG preview with Pillow."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def make_icon() -> Image.Image:
    scale = 4
    size = 256 * scale
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    radius = 56 * scale
    draw.rounded_rectangle(
        (8 * scale, 8 * scale, size - 8 * scale, size - 8 * scale),
        radius=radius,
        fill="#0B1220",
        outline="#263449",
        width=4 * scale,
    )
    # Cyan ring
    margin = 52 * scale
    draw.ellipse(
        (margin, margin, size - margin, size - margin),
        outline="#38BDF8",
        width=14 * scale,
    )
    # Inner dark disc so the letter has contrast
    inner = 70 * scale
    draw.ellipse((inner, inner, size - inner, size - inner), fill="#111C2E")
    font_path = Path(r"C:\Windows\Fonts\segoeuib.ttf")
    try:
        font = ImageFont.truetype(str(font_path), 114 * scale)
    except OSError:
        font = ImageFont.load_default()
    text = "T"
    box = draw.textbbox((0, 0), text, font=font)
    width = box[2] - box[0]
    height = box[3] - box[1]
    draw.text(
        ((size - width) / 2 - box[0], (size - height) / 2 - box[1] - 2 * scale),
        text,
        font=font,
        fill="#F8FAFC",
    )
    # Green online dot
    dot_radius = 20 * scale
    cx, cy = size - 70 * scale, 70 * scale
    draw.ellipse(
        (cx - dot_radius, cy - dot_radius, cx + dot_radius, cy + dot_radius),
        fill="#34D399",
        outline="#0B1220",
        width=5 * scale,
    )
    return image.resize((256, 256), Image.Resampling.LANCZOS)


if __name__ == "__main__":
    output = Path(__file__).resolve().parent.parent / "assets" / "aims.ico"
    output.parent.mkdir(parents=True, exist_ok=True)
    icon = make_icon()
    icon.save(
        output,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    icon.save(output.with_suffix(".png"))
    print(output)
