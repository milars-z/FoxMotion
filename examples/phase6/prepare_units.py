"""Prepare the two private example references for the measured 608×352 Draft canvas."""

from pathlib import Path
from PIL import Image

root = Path(__file__).resolve().parents[2]
dest = root / "data/phase6/real-input"
dest.mkdir(parents=True, exist_ok=True)
for name in ("F02", "F11"):
    with Image.open(root / "assert/unit_f" / f"{name}.png") as source:
        artwork = source.convert("RGB")
    artwork.thumbnail((340, 340), Image.Resampling.LANCZOS)
    card = Image.new("RGB", (608, 352), "white")
    card.paste(artwork, ((608 - artwork.width) // 2, (352 - artwork.height) // 2))
    card.save(dest / f"{name}.png")
