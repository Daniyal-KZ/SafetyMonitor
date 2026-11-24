"""Share the GPU between detection and OCR instead of overlapping their peaks."""
from __future__ import annotations

import threading


INFERENCE_LOCK = threading.RLock()


def select_device() -> str:
    import torch

    return "cuda" if torch.cuda.is_available() else "cpu"
