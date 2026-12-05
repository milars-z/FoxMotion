"""CPU matte refinement for studio footage photographed against a light background."""

from bisect import bisect_right

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps


def exterior_mask(candidate):
    """Visit horizontal runs connected to any image edge using four-way connectivity."""
    h, w = candidate.shape
    transitions = np.diff(np.pad(candidate, ((0, 0), (1, 1))), axis=1)
    if np.count_nonzero(transitions) > max(8192, candidate.size // 8):
        # Noisy masks may have almost one run per pixel. Bound intermediate storage.
        mask = ImageOps.expand(Image.fromarray(candidate.astype("uint8")), 1, fill=1)
        ImageDraw.floodfill(mask, (0, 0), 2)
        return np.asarray(mask)[1:-1, 1:-1] == 2
    rows = [np.flatnonzero(row).tolist() for row in transitions]
    ends = [row[1::2] for row in rows]
    exterior = np.zeros_like(candidate)
    stack = [
        (y, i)
        for y, row in enumerate(rows)
        for i in range(0, len(row), 2)
        if y in (0, h - 1) or row[i] == 0 or row[i + 1] == w
    ]
    while stack:
        y, i = stack.pop()
        start, stop = rows[y][i : i + 2]
        if exterior[y, start]:
            continue
        exterior[y, start:stop] = True
        for neighbor in (y - 1, y + 1):
            if not 0 <= neighbor < h:
                continue
            spans = rows[neighbor]
            j = 2 * bisect_right(ends[neighbor], start)
            while j < len(spans) and spans[j] < stop:
                if not exterior[neighbor, spans[j]]:
                    stack.append((neighbor, j))
                j += 2
    return exterior


def dilate(mask, radius):
    return (
        np.asarray(
            Image.fromarray((mask * 255).astype("uint8")).filter(
                ImageFilter.MaxFilter(2 * radius + 1)
            )
        )
        != 0
    )


def ramp(x, low, high):
    t = np.clip((x - low) / (high - low), 0, 1)
    return t * t * (3 - 2 * t)


def blur(values, radius):
    plane = Image.fromarray(np.rint(np.clip(values, 0, 1) * 255).astype("uint8"))
    return np.asarray(plane.filter(ImageFilter.BoxBlur(radius)), dtype=np.float32) / 255


def light_matte(image, prediction, floor_strength):
    rgb = np.asarray(image.convert("RGB"), dtype=np.float32) / 255
    prior = np.asarray(prediction.getchannel("A"), dtype=np.float32) / 255
    high = rgb.max(axis=2)
    low = rgb.min(axis=2)
    saturation = (high - low) / np.maximum(high, 0.01)
    luminance = rgb @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
    # Include narrow saturated accessories even when the low-resolution network
    # softened their alpha. The model still supplies the region of interest.
    reliable = (prior > 0.65) & ((saturation > 0.22) | (luminance < 0.45))
    ys, xs = np.nonzero(reliable)
    if not len(xs):
        return prediction
    h, w = prior.shape
    roi = np.zeros((h, w), bool)
    margin = max(4, round(min(w, h) * 0.08))
    roi[
        max(0, ys.min() - margin) : ys.max() + margin + 1,
        max(0, xs.min() - margin) : xs.max() + margin + 1,
    ] = True
    color_support = ramp(saturation, 0.18, 0.36) * roi
    alpha = np.maximum(ramp(prior, 0.14, 0.90), color_support)

    # Remove connected pale background and floor shadows while protecting white
    # interiors. At foot level the background can be much darker than the plate.
    height = max(1, np.ptp(ys))
    floor = (
        ramp(np.arange(h)[:, None], ys.min() + 0.77 * height, ys.min() + 0.91 * height)
        * floor_strength
    )
    protected = dilate(((saturation > 0.28) | (luminance < 0.32)) & roi, 1)
    evidence = ((saturation > 0.28) | (luminance < 0.36)) & (prior > 0.30) & roi
    ygrid = np.arange(h)[:, None]
    sole = ((saturation > 0.44) | (luminance < 0.25)) & (prior > 0.35) & roi
    supported = sole.copy()
    supported[3:] &= dilate(sole, 1)[:-3]
    last = np.max(np.where(supported, ygrid, -h), axis=0)
    padded = np.pad(last, (2, 2), mode="edge")
    last = np.maximum.reduce([padded[i : i + w] for i in range(5)])
    # A white boot cap enclosed by the ankle and sole is foreground. A neutral
    # horizontal streak below the last supported pixel in a column is a shadow.
    upper = np.maximum.accumulate(np.where(evidence, ygrid, -h), axis=0)
    lower = np.minimum.accumulate(np.where(evidence, ygrid, 2 * h)[::-1], axis=0)[::-1]
    enclosed = (ygrid - upper < 0.08 * h) & (lower - ygrid < 0.08 * h) & (prior > 0.65)
    # Recover bright boot caps between two reliable edges in the same row.
    # Restrict the span so independent feet cannot bridge the floor between them.
    xgrid = np.arange(w)[None, :]
    left = np.maximum.accumulate(np.where(evidence, xgrid, -w), axis=1)
    right = np.minimum.accumulate(np.where(evidence, xgrid, 2 * w)[:, ::-1], axis=1)[
        :, ::-1
    ]
    enclosed |= ((right - left) <= max(4, round(height * 0.14))) & (prior > 0.85)
    protected |= enclosed
    light_boundary = (
        (low > 0.79 - 0.47 * floor) & (saturation < 0.12 + 0.13 * floor) & ~protected
    )
    exterior = exterior_mask(light_boundary | (alpha < 0.1))
    alpha[exterior & light_boundary] = 0
    ground = (ygrid > last + 1) & (luminance > 0.23) & (saturation < 0.48)
    alpha *= 1 - floor * (ground & ~enclosed)

    # Cast shadows can be blue enough to look like a prop to the colour prior.
    # Trace support downward from the legs. A short neutral ankle can bridge to a
    # boot, while an isolated horizontal streak cannot grow across an empty floor.
    gap = max(4, round(height * 0.038))
    start = max(0, int(ys.min() + height * 0.70))
    age = np.where(reliable[start], 0, gap + 1)
    detached = np.zeros_like(roi)
    structure = ((saturation > 0.40) | (luminance < 0.32)) & (prior > 0.35)
    for row in range(start + 1, h):
        padded_age = np.pad(age, (1, 1), mode="edge")
        age = np.minimum.reduce([padded_age[k : k + w] for k in range(3)]) + 1
        age = np.where(structure[row] & (age <= gap + 1), 0, np.minimum(age, gap + 2))
        detached[row] = age > gap
    alpha *= 1 - floor * (detached & (saturation < 0.48) & (luminance > 0.19))

    # A pale specular fragment may survive near a shoe without touching it.
    # Retain the antialiased margin of attached feet and neighbourhood of
    # saturated toe caps, including caps separated by a weak ankle prediction.
    lower_alpha = alpha[start:]
    connected = np.pad(lower_alpha > 0.24, ((1, 1), (1, 1)), constant_values=False)
    connected[0] = True
    attached = exterior_mask(connected)[1:-1, 1:-1]
    toes = (lower_alpha > 0.75) & (saturation[start:] > 0.48)
    loose = ~dilate(attached, 1) & ~dilate(toes, 2) & (saturation[start:] < 0.48)
    lower_alpha *= 1 - floor[start:] * loose

    # Estimate the colour on the opaque side of the contour. Project the
    # observed RGB onto the segment from local foreground to the light plate.
    core = Image.fromarray((alpha > 0.90).astype("uint8") * 255).filter(
        ImageFilter.MinFilter(3)
    )
    weights = np.asarray(core, dtype=np.float32) / 255
    coverage = blur(weights, 3)
    interior = np.stack(
        [
            blur(rgb[:, :, c] * weights, 3) / np.maximum(coverage, 1 / 255)
            for c in range(3)
        ],
        axis=2,
    )
    interior = np.clip(interior, 0, 1)
    plate = np.median(np.concatenate((rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1])), axis=0)
    line = interior - plate
    axis = np.sum(line * line, axis=2)
    mix = np.clip(np.sum((rgb - plate) * line, axis=2) / np.maximum(axis, 0.001), 0, 1)
    contour = dilate(alpha < 0.35, 2) & (coverage > 0.10) & (axis > 0.055) & (alpha > 0)
    # Keep highlights inside the silhouette. Only pixels on the contour with a
    # colour consistent with a mixture of foreground and plate are unmixed.
    fit = np.max(np.abs(rgb - (plate + mix[:, :, None] * line)), axis=2)
    use = contour & (fit < 0.14) & (mix < 0.94)
    alpha[use] = np.minimum(alpha[use], mix[use])
    rgb[use] = interior[use]
    alpha = np.clip(alpha, 0, 1)
    rgba = np.dstack((np.clip(rgb, 0, 1), alpha))
    rgba[alpha < 0.025] = 0
    return Image.fromarray(np.rint(rgba * 255).astype("uint8"))


def gif_frames(frames):
    """Reserve palette index 255 for transparency and quantize opaque pixels only."""
    output = []
    for frame in frames:
        rgba = np.asarray(frame)
        visible = rgba[:, :, 3] >= 128
        rgb = rgba[:, :, :3].copy()
        rgb[~visible] = 0
        palette = Image.fromarray(rgb).quantize(
            colors=255, method=Image.Quantize.MEDIANCUT
        )
        indices = np.asarray(palette).copy()
        indices[~visible] = 255
        result = Image.frombytes("P", frame.size, indices.tobytes())
        colors = palette.getpalette() or []
        result.putpalette((colors + [0] * 768)[:765] + [0, 0, 0])
        output.append(result)
    return output


def save_gif(path, frames, durations, loop):
    gifs = gif_frames(frames)
    boundaries = np.rint(np.cumsum([0, *durations]) / 10).astype(int)
    gifs[0].save(
        path,
        format="GIF",
        save_all=True,
        append_images=gifs[1:],
        duration=(10 * np.diff(boundaries)).tolist(),
        transparency=255,
        background=255,
        disposal=2,
        optimize=False,
        **({"loop": 0} if loop else {}),
    )
