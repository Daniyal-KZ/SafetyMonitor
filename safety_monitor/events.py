"""Bounded background snapshot recorder: inference never waits for PostgreSQL."""

import logging
from dataclasses import dataclass
import queue
import threading
import time

import cv2
import numpy as np


@dataclass(eq=False)
class _Snapshot:
    frame: np.ndarray
    jpeg: bytes | None = None

    def encode(self) -> bytes:
        # Only the writer thread encodes. All events sharing this capture can
        # use the same bytes while keeping separate rows and acknowledgements.
        if self.jpeg is None:
            frame = self.frame
            height, width = frame.shape[:2]
            if width > 1280:
                frame = cv2.resize(frame, (1280, max(1, round(height * 1280 / width))))
            ok, encoded = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if not ok:
                raise ValueError('Не удалось сохранить кадр.')
            self.jpeg = encoded.tobytes()
        return self.jpeg


class EventRecorder:
    def __init__(self, database, token):
        self.database, self.token = database, database.recording_token(token)
        self._queue = queue.Queue(maxsize=16)
        self._stop = threading.Event()
        self._last = {}
        self._cooldown_lock = threading.Lock()
        self.last_error = ''
        self._thread = threading.Thread(target=self._run, name='SafetyMonitorJournal', daemon=False)
        self._thread.start()

    def submit(self, camera, workspace_name, analysis):
        if self._stop.is_set():
            return
        now = time.monotonic()
        events = getattr(analysis, 'person_events', None)
        counts = getattr(analysis, 'violation_counts', None)
        if counts is None:
            counts = ((analysis.kind, analysis.violations),)
        if events is not None:
            entries = ((event.kind, 1, event.frame, event.on_recorded, event.worker_id, event.incident_key)
                       for event in events)
        else:
            raw_frame = getattr(analysis, 'raw_frame', None)
            source_frame = analysis.frame if raw_frame is None else raw_frame
            entries = ((kind, count, source_frame, getattr(analysis, 'on_recorded', None), None, None)
                       for kind, count in counts)
        snapshots = {}
        for kind, count, frame, callback, worker_id, incident_key in entries:
            key = camera.id, kind, incident_key
            # Reserve before publication: a fast failed write must be able to
            # remove the cooldown and let the next analysis retry immediately.
            with self._cooldown_lock:
                self._last = {key: last for key, last in self._last.items() if now - last < 30}
                if count <= 0 or key in self._last:
                    continue
                self._last[key] = now
            try:
                snapshot = snapshots.get(id(frame))
                if snapshot is None:
                    snapshot = snapshots[id(frame)] = _Snapshot(frame)
                self._queue.put_nowait((camera.id, camera.name, workspace_name,
                                       count, snapshot, kind, callback, worker_id, incident_key,
                                       getattr(analysis, 'camera_context', None)))
            except queue.Full:
                with self._cooldown_lock:
                    self._last.pop(key, None)
                self.last_error = 'Очередь журнала заполнена; часть событий не сохранена.'

    def _run(self):
        try:
            self._drain()
        finally:
            self.database.release_recording_token(self.token)

    def _drain(self):
        while not self._stop.is_set() or not self._queue.empty():
            try:
                (camera_id, camera_name, workspace, count, snapshot, kind, on_recorded,
                 worker_id, incident_key, camera_context) = self._queue.get(timeout=.2)
            except queue.Empty:
                continue
            try:
                jpeg = snapshot.encode()
                identity = {} if incident_key is None else {'worker_id': worker_id, 'incident_key': incident_key}
                if camera_context is not None:
                    identity['camera_context'] = camera_context
                event_id = self.database.record_event(self.token, camera_id, camera_name, workspace,
                                                      count, jpeg, kind=kind, **identity)
                self.last_error = ''
                if event_id is not None and on_recorded is not None:
                    try:
                        on_recorded(kind)
                    except Exception:
                        # The row is already durable; an acknowledgement failure
                        # must not turn a successful insert into a storage retry.
                        logging.getLogger(__name__).exception('Не удалось подтвердить запись анализатору.')
            except Exception:
                # Retry the next positive analysis instead of hiding a DB outage for 30s.
                with self._cooldown_lock:
                    self._last.pop((camera_id, kind, incident_key), None)
                self.last_error = 'Событие не сохранено. Проверьте подключение к PostgreSQL.'
                logging.getLogger(__name__).warning(self.last_error)
            finally:
                self._queue.task_done()

    def close(self, wait=True):
        self._stop.set()
        if wait:
            self._thread.join(timeout=6)
        if wait and self._thread.is_alive():
            logging.getLogger(__name__).warning('Запись журнала ещё не завершена при выходе.')
