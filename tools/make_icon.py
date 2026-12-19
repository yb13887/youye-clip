from pathlib import Path

from PIL import Image

ROOT = Path(r"D:\dsh-install\liveclip-desktop")
SRC = Path(r"D:\ds\attachments\v1\objects\14\14fbc776a6900007b8443e29a57050309304e5d56169649a9068ab2a2e1bb8fd")

img = Image.open(SRC).convert("RGBA")
bbox = img.getbbox()
if bbox:
    img = img.crop(bbox)

side = max(img.size)
canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
canvas.paste(img, ((side - img.width) // 2, (side - img.height) // 2), img)

canvas.resize((512, 512), Image.LANCZOS).save(ROOT / "assets" / "app.png")
canvas.save(ROOT / "assets" / "app.ico",
            sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
print("bbox", bbox, "icon", (ROOT / "assets" / "app.ico").stat().st_size)
