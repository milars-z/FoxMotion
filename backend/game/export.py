from zipfile import ZipFile

from .godot import generate


def package(directory, metadata, video, inputs=None):
    with ZipFile(directory / "asset.zip", "w") as archive:
        for name, content in generate(metadata).items():
            archive.writestr(name, content)
        if inputs:
            for ref in metadata["references"]:
                archive.write(inputs / ref["name"], "references/" + ref["name"])
        for filename in (
            "animation.json",
            "sprite_sheet.png",
            "preview.gif",
            "preview.webp",
            "seam.png",
        ):
            archive.write(directory / filename, filename)
        for path in sorted((directory / "frames").glob("*.png")):
            archive.write(path, "frames/" + path.name)
        archive.write(video, "original" + video.suffix)
