"""Optional local text detector for custom-drawn windows. No model downloads."""

from __future__ import annotations

import math
from functools import lru_cache
from importlib import import_module
from threading import Lock

from PIL import Image

from .options import ocr_label

_inference = Lock()


@lru_cache(maxsize=1)
def _engine():
    try:
        api = import_module("rapidocr_onnxruntime")
        return api.RapidOCR(
            use_cls=False,
            intra_op_num_threads=3,
            inter_op_num_threads=1,
            det_limit_side_len=768,
            det_limit_type="max",
            text_score=0.5,
        )
    except (ImportError, OSError, RuntimeError, ValueError, AttributeError, TypeError):
        return None


def detect(frame: Image.Image) -> list[tuple[str, list[int]]]:
    """One CPU session for the optional installed detector. No cross-frame results."""
    import numpy as np

    # Never queue images behind cancelled work. A busy detector falls
    # through to the existing bounded local text reader.
    if not _inference.acquire(blocking=False):
        return []
    try:
        engine = _engine()
        if engine is None:
            return []
        pixels = np.asarray(frame.convert("RGB"))[:, :, ::-1].copy()
        rows, _ = engine(pixels, use_cls=False)
    except Exception:
        return []
    finally:
        _inference.release()
    lines = []
    for box, value, score in rows or ():
        text = ocr_label(" ".join(value.split()))
        if not text or not 0.60 <= score <= 1:
            continue
        x, y = zip(*box, strict=True)
        left, top = max(0, math.floor(min(x))), max(0, math.floor(min(y)))
        right, bottom = min(frame.width, math.ceil(max(x))), min(frame.height, math.ceil(max(y)))
        if left < right and top < bottom:
            lines.append((text[:320], [left, top, right - left, bottom - top]))
    return lines
