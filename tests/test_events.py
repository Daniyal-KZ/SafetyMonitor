from types import SimpleNamespace
import unittest
import threading
import time
from unittest.mock import Mock, patch

import cv2
import numpy as np

from safety_monitor.detection import Analysis
from safety_monitor.events import EventRecorder


class RecorderTests(unittest.TestCase):
    def test_each_confirmed_ppe_kind_is_recorded_and_acknowledged(self):
        database = Mock()
        database.recording_token.return_value = 'recorder-token'
        recorder = EventRecorder(database, 'token')
        callback = Mock()
        frame = np.zeros((40, 60, 3), dtype=np.uint8)
        analysis = SimpleNamespace(frame=frame, violations=3, kind='no_helmet',
                                   violation_counts=(('no_helmet', 2), ('no_vest', 1)),
                                   on_recorded=callback)
        with patch('safety_monitor.events.cv2.imencode', wraps=cv2.imencode) as encode:
            try:
                recorder.submit(SimpleNamespace(id='1', name='Camera'), 'Factory', analysis)
            finally:
                recorder.close()
            encode.assert_called_once()
        self.assertEqual([(call.kwargs['kind'], call.args[4])
                          for call in database.record_event.call_args_list],
                         [('no_helmet', 2), ('no_vest', 1)])
        self.assertEqual([call.args[0] for call in callback.call_args_list],
                         ['no_helmet', 'no_vest'])

    def test_unconfirmed_observations_do_not_fall_back_to_legacy_count(self):
        database = Mock()
        recorder = EventRecorder(database, 'token')
        try:
            recorder.submit(SimpleNamespace(id='1', name='Camera'), 'Factory',
                            SimpleNamespace(frame=np.zeros((20, 20, 3), dtype=np.uint8),
                                            violations=2, kind='no_helmet', violation_counts=()))
        finally:
            recorder.close()
        database.record_event.assert_not_called()

    def test_failed_ppe_write_is_not_acknowledged_and_can_retry(self):
        database = Mock()
        database.record_event.side_effect = [RuntimeError('offline'), 123]
        callback = Mock()
        recorder = EventRecorder(database, 'token')
        camera = SimpleNamespace(id='1', name='Camera')
        analysis = SimpleNamespace(frame=np.zeros((20, 20, 3), dtype=np.uint8),
                                   violations=1, kind='no_vest',
                                   violation_counts=(('no_vest', 1),), on_recorded=callback)
        try:
            recorder.submit(camera, 'Factory', analysis)
            recorder._queue.join()
            callback.assert_not_called()
            recorder.submit(camera, 'Factory', analysis)
        finally:
            recorder.close()
        self.assertEqual(database.record_event.call_count, 2)
        callback.assert_called_once_with('no_vest')

    def test_database_cooldown_does_not_acknowledge_unsaved_incident(self):
        database = Mock()
        database.record_event.return_value = None
        callback = Mock()
        recorder = EventRecorder(database, 'token')
        try:
            recorder.submit(SimpleNamespace(id='1', name='Camera'), 'Factory',
                            SimpleNamespace(frame=np.zeros((20, 20, 3), dtype=np.uint8),
                                            violations=1, kind='no_vest',
                                            violation_counts=(('no_vest', 1),), on_recorded=callback))
        finally:
            recorder.close()
        database.record_event.assert_called_once()
        callback.assert_not_called()

    def test_nonblocking_close_does_not_wait_for_database(self):
        started, release = threading.Event(), threading.Event()
        database = Mock()
        database.recording_token.return_value = 'recorder-token'

        def blocked_write(*args, **kwargs):
            started.set()
            release.wait(3)

        database.record_event.side_effect = blocked_write
        recorder = EventRecorder(database, 'token')
        try:
            recorder.submit(SimpleNamespace(id='1', name='Camera'), 'Factory',
                            Analysis((1,), np.zeros((40, 60, 3), dtype=np.uint8), 'violation', 1))
            self.assertTrue(started.wait(2))
            before = time.perf_counter()
            recorder.close(wait=False)
            self.assertLess(time.perf_counter() - before, .2)
            self.assertTrue(recorder._thread.is_alive())
        finally:
            release.set()
            recorder.close()
        database.record_event.assert_called_once()
        database.release_recording_token.assert_called_once_with('recorder-token')

    def test_only_positive_detections_are_saved_with_cooldown_and_jpeg(self):
        database = Mock()
        database.recording_token.return_value = 'recorder-token'
        recorder = EventRecorder(database, 'token')
        camera = SimpleNamespace(id='1', name='Camera')
        frame = np.zeros((40, 60, 3), dtype=np.uint8)
        try:
            recorder.submit(camera, 'Factory', Analysis((1,), frame, 'ok', 0))
            recorder.submit(camera, 'Factory', Analysis((2,), frame, 'violation', 2))
            recorder.submit(camera, 'Factory', Analysis((3,), frame, 'violation', 2))
        finally:
            recorder.close()
        database.record_event.assert_called_once()
        args = database.record_event.call_args.args
        self.assertEqual(args[:5], ('recorder-token', '1', 'Camera', 'Factory', 2))
        database.release_recording_token.assert_called_once_with('recorder-token')
        decoded = cv2.imdecode(np.frombuffer(args[5], dtype=np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(decoded.shape, frame.shape)


if __name__ == '__main__':
    unittest.main()
