"""Read printed worker numbers and confirm them on independent tracked frames.

The OCR number is never the tracker ID. Only a current zone roster can turn a
four-digit reading into an identity; no clothing/appearance similarity is used.
"""
from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, field
from pathlib import Path
import math
import logging
import re
import threading
import time

import cv2
import numpy as np

from .compute import INFERENCE_LOCK, select_device


OCR_MODEL_DIR = Path(__file__).resolve().parent.parent / "weights" / "ocr"
_READER = None
_LOAD_ERROR = None
_RETRY_AFTER = 0.0
_NUMBER = re.compile(r"[1-9][0-9]{3}")
_OCR_LOCK = threading.RLock()


class _RapidReader:
    device = "cpu"
    name = "RapidOCR"

    def __init__(self):
        from rapidocr_onnxruntime import RapidOCR

        self.engine = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1, use_cls=False)

    def read(self, crop):
        # The default 736 px short side is intended for a document. Keep small
        # torso crops readable without magnifying tall, narrow crops excessively.
        height, width = crop.shape[:2]
        self.engine.text_det.limit_side_len = min(224, max(32, 640 * min(width, height) // max(width, height)))
        rows, _ = self.engine(crop)
        return rows or []


class _EasyReader:
    name = "EasyOCR"

    def __init__(self, download):
        import easyocr

        with INFERENCE_LOCK:
            self.engine = easyocr.Reader(
                ["en"], gpu=select_device(), model_storage_directory=str(OCR_MODEL_DIR),
                user_network_directory=str(OCR_MODEL_DIR / "user_network"),
                download_enabled=download, verbose=False,
            )
        self.device = self.engine.device

    def read(self, crop):
        import torch

        with INFERENCE_LOCK, torch.inference_mode():
            return self.engine.readtext(
                crop, allowlist="0123456789", detail=1, paragraph=False,
                batch_size=1, workers=0, canvas_size=640, mag_ratio=1.5,
                min_size=10, decoder="greedy",
            )


def prepare_ocr(*, download: bool = False):
    """Load one local reader; only the explicit setup command downloads models."""
    global _READER, _LOAD_ERROR, _RETRY_AFTER
    with _OCR_LOCK:
        if _READER is not None:
            return _READER
        if not download and _LOAD_ERROR is not None and time.monotonic() < _RETRY_AFTER:
            error_type, message = _LOAD_ERROR
            raise error_type(message)
        try:
            try:
                _READER = _RapidReader()
            except Exception as error:
                logging.getLogger(__name__).info("RapidOCR unavailable, trying EasyOCR: %s", error)
                _READER = _EasyReader(download)
            _LOAD_ERROR = None
            return _READER
        except Exception as exc:
            # Do not retain a failed loader's traceback and its partially loaded
            # CUDA tensors (especially when the original error was out of memory).
            error_type = (ModuleNotFoundError if isinstance(exc, ModuleNotFoundError)
                          else FileNotFoundError if isinstance(exc, FileNotFoundError)
                          else RuntimeError)
            _LOAD_ERROR, _RETRY_AFTER = (error_type, str(exc)), time.monotonic() + 60
            raise


def read_digits(crop: np.ndarray):
    """Return text polygons, strings and confidence for one raw clothing crop."""
    with _OCR_LOCK:
        return prepare_ocr().read(crop)


def _numbers(results, shape, minimum_confidence):
    """Reject partial numbers, character substitutions and unreadable text."""
    height, width = shape[:2]
    found = set()
    for result in results:
        try:
            polygon, text, confidence = result
            confidence = float(confidence)
            if (not isinstance(text, str) or not _NUMBER.fullmatch(text.strip())
                    or not math.isfinite(confidence) or confidence < minimum_confidence):
                continue
            points = np.asarray(polygon, dtype=float)
            if points.shape != (4, 2) or not np.isfinite(points).all():
                continue
            left, top = points.min(axis=0)
            right, bottom = points.max(axis=0)
            if (left < 0 or top < 0 or right > width or bottom > height
                    or bottom - top < 10 or right - left < 16):
                continue
            found.add(int(text.strip()))
        except (TypeError, ValueError, OverflowError):
            continue
    return found


def _overlaps(one, other):
    return (min(one[2], other[2]) > max(one[0], other[0])
            and min(one[3], other[3]) > max(one[1], other[1]))


def _crop(frame, box):
    height, width = frame.shape[:2]
    x1, y1, x2, y2 = box
    if (not np.isfinite(box).all() or x2 - x1 < 40 or y2 - y1 < 100
            or x1 < 0 or y1 < 0 or x2 > width or y2 > height):
        return None
    # The central torso excludes most background and a neighbour's arms.
    left, right = int(x1 + (x2 - x1) * .10), int(x2 - (x2 - x1) * .10)
    top, bottom = int(y1 + (y2 - y1) * .12), int(y1 + (y2 - y1) * .88)
    crop = frame[top:bottom, left:right]
    if crop.size == 0:
        return None
    factor = min(1.0, 480 / max(crop.shape[:2]))
    if factor < 1:
        crop = cv2.resize(crop, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA)
    else:
        crop = crop.copy()
    sharpness = float(cv2.Laplacian(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), cv2.CV_32F).var())
    return crop, sharpness


@dataclass
class _TrackEvidence:
    track: object
    last_seen: float
    samples: deque = field(default_factory=lambda: deque(maxlen=3))
    readings: deque = field(default_factory=lambda: deque(maxlen=12))
    last_buffered: float = -math.inf
    last_read: float = -math.inf
    consumed: float = -math.inf
    confirmed: int | None = None
    stable: bool = False
    duplicate: bool = False

    def clear(self):
        self.samples.clear()
        self.readings.clear()
        self.confirmed = None
        self.stable = False
        self.duplicate = False


class TrackIdentityResolver:
    """Bounded, camera-local OCR evidence owned by the analysis worker thread.

    ``tracks`` contains the currently observed Track objects. Call with the raw
    captured frame and its capture time, never a rendered detection overlay.
    The optional reader is a callable with EasyOCR's detail=1 output contract.
    """

    def __init__(self, reader=None, *, minimum_confidence=.7, confirmations=3,
                 sample_interval=.7, evidence_seconds=6.0, max_gap=1.5,
                 max_tracks=32, crops_per_step=2):
        self.reader = reader or read_digits
        self.minimum_confidence = minimum_confidence
        self.confirmations = confirmations
        self.sample_interval = sample_interval
        self.evidence_seconds = evidence_seconds
        self.max_gap = max_gap
        self.max_tracks = max_tracks
        self.crops_per_step = crops_per_step
        self._states = {}
        self._roster = frozenset()
        self._last_frame = -math.inf
        self._retry_after = -math.inf
        self.status = ""
        self.last_error = ""

    def step(self, frame, tracks, roster, captured) -> dict[int, int]:
        roster = frozenset(value for value in roster
                           if isinstance(value, int) and not isinstance(value, bool)
                           and 1000 <= value <= 9999)
        if roster != self._roster:
            self._states.clear()
            self._roster = roster
        if not roster:
            self.status = ""
            return {}
        if not math.isfinite(captured) or captured < self._last_frame:
            return {}
        self._last_frame = captured
        people = [track for track in tracks if track.kind == "PERSON"]
        # Check overlap against every visible person, even beyond the memory cap.
        crowded = {track.id for index, track in enumerate(people)
                   if any(index != other and _overlaps(track.box, person.box)
                          for other, person in enumerate(people))}
        active_ids = {track.id for track in people}
        self._states = {key: state for key, state in self._states.items()
                        if key in active_ids and captured - state.last_seen <= self.max_gap}
        for track in people:
            state = self._states.get(track.id)
            if state is not None and state.track is not track:
                del self._states[track.id]
                state = None
            if state is None:
                if len(self._states) >= self.max_tracks:
                    continue
                state = self._states[track.id] = _TrackEvidence(track, captured)
            state.last_seen = captured
            while state.readings and captured - state.readings[0][0] > self.evidence_seconds:
                state.readings.popleft()
            # The window limits votes used to establish an identity, not its
            # lifetime. Keep a confirmed badge while this track is continuous,
            # including when the person turns and the badge is no longer visible.
            if track.id in crowded:
                state.clear()
                continue
            # Once a confirmed badge has been verified again, gather sharp
            # crops shortly before the next check rather than throughout the
            # entire interval. Continuity and overlap checks still run above.
            if (captured < self._retry_after or captured - state.last_buffered < .2
                    or (state.stable and captured - state.last_read < self._read_interval(state) - .4)):
                continue
            state.last_buffered = captured
            crop = _crop(frame, track.box)
            if crop is not None:
                image, quality = crop
                state.samples.append((captured, quality, image))

        if captured >= self._retry_after:
            eligible = sorted(
                ((state.last_read, key, state) for key, state in self._states.items()
                 if key in active_ids and key not in crowded
                 and captured - state.last_read >= self._read_interval(state)),
                key=lambda item: (item[0], item[1]),
            )
            spent = 0
            for _, key, state in eligible:
                samples = [sample for sample in state.samples
                           if sample[0] > state.consumed and captured - sample[0] <= self.max_gap]
                if not samples:
                    continue
                stamp, _, image = max(samples, key=lambda sample: (sample[1], sample[0]))
                state.last_read = captured
                state.consumed = stamp
                # A frame can vote only once, even if it was kept as the sharpest crop.
                state.samples = deque((sample for sample in state.samples if sample[0] > stamp), maxlen=3)
                spent += 1
                try:
                    numbers = _numbers(self.reader(image), image.shape, self.minimum_confidence)
                    self.last_error = ""
                    device = getattr(_READER, "device", "")
                    if device:
                        backend = "CUDA" if str(device).startswith("cuda") else "CPU"
                        self.status = f"{_READER.name} · {backend}"
                except Exception as exc:
                    self.last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
                    self.status = ("ID: OCR не установлен" if isinstance(exc, ModuleNotFoundError)
                                   else "ID: нет весов OCR" if isinstance(exc, FileNotFoundError)
                                   else "ID: ошибка OCR")
                    self._retry_after = captured + 60
                    # A failed engine must not silently keep a previously verified identity.
                    for candidate in self._states.values():
                        candidate.clear()
                    break
                if numbers:
                    number = next(iter(numbers)) if len(numbers) == 1 else None
                    if number not in roster:
                        state.clear()
                    else:
                        if ((state.confirmed is not None and state.confirmed != number)
                                or (state.readings and state.readings[-1][1] != number)):
                            state.clear()
                        if state.confirmed == number:
                            state.stable = True
                        state.readings.append((stamp, number))
                        if len(state.readings) >= self.confirmations:
                            state.confirmed = number
                if spent >= self.crops_per_step:
                    break

        # Two simultaneous tracks claiming one badge make both associations uncertain.
        candidates = Counter(state.confirmed if state.confirmed is not None else state.readings[-1][1]
                             for key, state in self._states.items()
                             if key in active_ids and (state.confirmed is not None or state.readings))
        result = {}
        for key, state in self._states.items():
            if key not in active_ids:
                continue
            candidate = (state.confirmed if state.confirmed is not None
                         else state.readings[-1][1] if state.readings else None)
            if candidate is not None and candidates[candidate] > 1:
                state.duplicate = True
                state.confirmed = None
                state.stable = False
            elif state.duplicate:
                # After the ambiguity ends, require fresh independent observations.
                state.clear()
            if state.confirmed is not None:
                result[key] = state.confirmed
        return result

    def _read_interval(self, state):
        # New and disputed numbers use the fast three-frame confirmation path.
        return max(2.0, self.sample_interval) if state.stable else self.sample_interval
