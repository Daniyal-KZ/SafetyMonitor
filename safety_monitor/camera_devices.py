"""Discover local and virtual video inputs without opening their streams."""
from __future__ import annotations

from dataclasses import dataclass
import platform

import cv2


@dataclass(frozen=True)
class CameraDevice:
    index: int
    name: str
    path: str = ""
    backend: int = 0


def camera_backend() -> int:
    """Keep enumeration and capture in the same device-index namespace."""
    backend = {
        "Windows": cv2.CAP_DSHOW,
        "Linux": cv2.CAP_V4L2,
        "Darwin": cv2.CAP_AVFOUNDATION,
    }.get(platform.system())
    if backend is None:
        raise RuntimeError("Выбор локальной камеры недоступен на этой системе.")
    return backend


def _enumerate(backend):
    try:
        from cv2_enumerate_cameras import enumerate_cameras
    except ImportError as exc:
        raise RuntimeError("Для выбора камеры установите зависимости из requirements.txt.") from exc
    return enumerate_cameras(backend)


def list_camera_devices() -> tuple[CameraDevice, ...]:
    """List driver-reported names with the exact indices used by OpenCV.

    CAP_ANY would combine multiple backend lists and duplicate devices. An
    explicit backend also keeps virtual inputs such as Camo in the same order
    as capture. Device indices must never be renumbered after sorting names.
    """
    backend = camera_backend()
    try:
        registered = _enumerate(backend)
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError("Не удалось получить список камер.") from exc
    devices = []
    seen = set()
    for device in registered:
        index = getattr(device, "index", None)
        if type(index) is not int or index < 0 or index in seen:
            continue
        # Never mix a Media Foundation index into a DirectShow selection.
        if getattr(device, "backend", backend) != backend:
            continue
        name = getattr(device, "name", "")
        name = name.strip() if isinstance(name, str) else ""
        path = getattr(device, "path", "")
        path = path if isinstance(path, str) else ""
        devices.append(CameraDevice(index, name or f"Камера {index + 1}", path, backend))
        seen.add(index)
    return tuple(sorted(devices, key=lambda device: device.index))
