"""Run real model forwards on CUDA; no camera or database connection required."""
from __future__ import annotations

import argparse
import gc
from pathlib import Path
import sys
import time

import cv2
import numpy as np
import torch

from safety_monitor.detection import PPEDetector
from safety_monitor.identity import prepare_ocr, read_digits
from safety_monitor.inference import ROOT, resolve_model_path


def check_model(path: Path, crop: np.ndarray) -> None:
    detector = PPEDetector(path)
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    torch.cuda.reset_peak_memory_stats()
    result = detector.analyze(frame)
    torch.cuda.synchronize()
    if detector.backend == "yolo":
        # Ultralytics keeps the training model on CPU and moves a predictor copy.
        module = detector._model.predictor.model.model
        labels = detector._model.names
    else:
        module = detector._model.model.model.model
        labels = detector._model.labels
    device = next(module.parameters()).device
    if device.type != "cuda":
        raise RuntimeError(f"{path.name}: model parameters are on {device}")
    print(f"{path.name}: inference OK, parameters={device}, "
          f"peak={torch.cuda.max_memory_allocated() / 1024**2:.0f} MiB")
    print(f"  classes={labels}")
    print(f"  {result.status}")
    detection_times, ocr_times = [], []
    for _ in range(3):
        started = time.perf_counter()
        detector.analyze(frame)
        torch.cuda.synchronize()
        detection_times.append(time.perf_counter() - started)
        started = time.perf_counter()
        read_digits(crop)
        torch.cuda.synchronize()
        ocr_times.append(time.perf_counter() - started)
    print(f"  resident PPE + OCR: detection={sum(detection_times)/3:.3f}s, "
          f"OCR={sum(ocr_times)/3:.3f}s, peak={torch.cuda.max_memory_allocated()/1024**2:.0f} MiB")
    del detector, module, result
    gc.collect()
    torch.cuda.empty_cache()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", action="append", help="Model path; repeat to check several models")
    args = parser.parse_args()
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA unavailable. Run run.ps1 setup-gpu and check the NVIDIA driver.")
    print(f"PyTorch {torch.__version__}; CUDA {torch.version.cuda}")
    print(f"GPU: {torch.cuda.get_device_name(0)}")
    # Exercise a GPU kernel, not just the driver/device discovery API.
    sample = torch.ones((32, 32), device="cuda")
    assert (sample @ sample).sum().item() == 32768
    del sample
    paths = [resolve_model_path(path) for path in args.model] if args.model else [
        path for path in (ROOT / "best.pt", ROOT / "weights/model-v2.pt") if path.is_file()
    ]
    if not paths:
        raise FileNotFoundError("No local PPE weights found; provide --model PATH")
    reader = prepare_ocr()
    crop = np.full((140, 380, 3), 255, dtype=np.uint8)
    cv2.putText(crop, "1234", (24, 105), cv2.FONT_HERSHEY_SIMPLEX, 3, (0, 0, 0), 6, cv2.LINE_AA)
    readings = read_digits(crop)
    torch.cuda.synchronize()
    devices = {next(model.parameters()).device.type for model in (reader.detector, reader.recognizer)}
    if devices != {"cuda"}:
        raise RuntimeError(f"OCR parameters are on {devices}")
    if not any(text == "1234" and confidence >= .8 for _, text, confidence in readings):
        raise RuntimeError(f"OCR smoke check did not read the printed ID: {readings}")
    print(f"OCR: inference OK, detector/recognizer=cuda, ID=1234, confidence="
          f"{max(float(confidence) for _, text, confidence in readings if text == '1234'):.3f}")
    for path in paths:
        check_model(path, crop)
    print("GPU check passed.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"GPU check failed: {exc}", file=sys.stderr)
        sys.exit(1)
