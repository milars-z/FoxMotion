"""Draw two original reference images for reproducible Game Studio smoke tests."""

import argparse
from pathlib import Path

from PIL import Image, ImageDraw


def draw(directory):
    directory.mkdir(exist_ok=True, parents=True)
    for weapon in (False, True):
        image = Image.new("RGB", (160, 96), "#00ff00")
        d = ImageDraw.Draw(image)
        if not weapon:
            d.rectangle((66, 74, 72, 84), fill="#382d3c")
            d.rectangle((78, 74, 84, 84), fill="#382d3c")
            d.polygon(
                [(69, 45), (80, 44), (90, 75), (60, 75)],
                fill="#573656",
                outline="#372941",
                width=2,
            )
            d.polygon([(63, 69), (84, 66), (88, 74), (61, 74)], fill="#ecaa59")
            d.ellipse((65, 31, 84, 51), fill="#eead76", outline="#4a3248", width=2)
            d.rectangle((80, 39, 82, 41), fill="#322c3c")
            d.polygon(
                [(59, 36), (70, 13), (83, 21), (75, 22), (88, 34)],
                fill="#654b76",
                outline="#392e48",
                width=2,
            )
            d.line((59, 36, 88, 34), fill="#efba64", width=3)
            d.line((78, 51, 87, 57, 96, 53), fill="#ecb184", width=4)
        x = 96 if not weapon else 80
        d.line((x - 2, 80, x + 2, 35), fill="#513849", width=3)
        d.polygon(
            [(x - 4, 36), (x, 25), (x + 7, 31), (x + 4, 38)],
            fill="#6bd8db",
            outline="#355461",
        )
        image.resize((640, 384), Image.Resampling.NEAREST).save(
            directory / ("staff.png" if weapon else "mage.png")
        )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path)
    draw(cli.parse_args().directory)
