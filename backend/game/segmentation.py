"""Optional CPU segmentation using a provisioned U2NETP ONNX model."""

import os
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image


@lru_cache(maxsize=1)
def session(path, mtime):
    try:
        import onnxruntime as ort
    except ImportError as exc:
        raise ValueError("AI 抠图需要在 Studio Python 环境安装 onnxruntime") from exc
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    return ort.InferenceSession(path, options, providers=["CPUExecutionProvider"])


def segment(image):
    path = Path(os.environ.get("FOXMOTION_U2NETP", "/workspace/models/u2netp.onnx"))
    if not path.is_file():
        raise ValueError("AI 抠图缺少本地 U2NETP 权重，请设置 FOXMOTION_U2NETP")
    net = session(str(path), path.stat().st_mtime_ns)
    rgb = np.asarray(
        image.convert("RGB").resize((320, 320), Image.Resampling.LANCZOS),
        dtype=np.float32,
    )
    rgb /= max(float(rgb.max()), 1)
    rgb = (rgb - np.array([0.485, 0.456, 0.406], dtype="float32")) / np.array(
        [0.229, 0.224, 0.225], dtype="float32"
    )
    out = net.run(None, {net.get_inputs()[0].name: rgb.transpose(2, 0, 1)[None]})[0][
        0, 0
    ]
    alpha = (out - out.min()) / max(float(np.ptp(out)), 1e-8)
    mask = Image.fromarray(np.rint(alpha * 255).astype("uint8")).resize(
        image.size, Image.Resampling.LANCZOS
    )
    result = image.copy()
    result.putalpha(mask)
    return result


def temporal_alpha(images, originals, strength):
    for index in range(1, len(images)):
        a = np.asarray(originals[index - 1].convert("RGB"), dtype="int16")
        b = np.asarray(originals[index].convert("RGB"), dtype="int16")
        weight = np.clip(1 - np.abs(a - b).max(axis=2) / 24, 0, 1) * strength
        prev = np.asarray(images[index - 1].getchannel("A"))
        current = np.asarray(images[index].getchannel("A"))
        images[index].putalpha(
            Image.fromarray(
                np.rint(prev * weight + current * (1 - weight)).astype("uint8")
            )
        )
