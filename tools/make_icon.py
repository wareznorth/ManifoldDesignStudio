"""Generate a small original application icon from geometric primitives."""

from pathlib import Path
from PIL import Image, ImageDraw

root = Path(__file__).resolve().parents[1]
destination = root / "manifold_studio" / "assets"
destination.mkdir(parents=True, exist_ok=True)
image = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((4, 4, 252, 252), radius=48, fill="#11263d")
draw.polygon([(43, 91), (130, 43), (215, 92), (128, 141)], fill="#9ed9df")
draw.polygon([(43, 91), (128, 141), (128, 223), (43, 172)], fill="#4f8eab")
draw.polygon([(128, 141), (215, 92), (215, 173), (128, 223)], fill="#257a90")
draw.ellipse((95, 64, 163, 106), fill="#17384c")
draw.ellipse((110, 75, 149, 98), fill="#0b1e31")
draw.ellipse((65, 128, 100, 174), fill="#14374c")
draw.ellipse((163, 128, 194, 169), fill="#0d3044")
draw.line([(128, 141), (128, 221)], fill="#d4f1ef", width=3)
image.save(destination / "app.png")
image.save(destination / "app.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
