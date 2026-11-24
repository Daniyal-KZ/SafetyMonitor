"""Worker identity travels with one person's evidence, including DB acknowledgements."""
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import numpy as np

from safety_monitor.detection import Analysis, AnalysisWorker, Detection, HelmetDetector
from safety_monitor.events import EventRecorder
from safety_monitor.incidents import IncidentCoordinator
from safety_monitor.identity import TrackIdentityResolver
from safety_monitor.ppe import BoxDetection, Track


class KnownWorkers:
    status = 'OCR · CUDA'

    def step(self, frame, tracks, roster, captured):
        return {track.id: worker_id for track, worker_id in zip(tracks, roster)}


class IdentificationFlowTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((500, 700, 3), dtype=np.uint8)
        self.people = (BoxDetection('PERSON', .99, (50, 30, 250, 470)),
                       BoxDetection('PERSON', .99, (400, 30, 600, 470)))
        self.detection = Detection(self.frame, 'model', 0, violation_counts=(),
                                   observations=tuple((person, ('helmet',)) for person in self.people),
                                   boxes=self.people, required=('helmet',))

    def worker(self, identity_factory=KnownWorkers):
        worker = AnalysisWorker(identity_factory=identity_factory)
        worker.close()
        worker._thread.join(3)
        worker._closed = False
        worker._requested_context = ('camera-session',)
        self.addCleanup(worker.close)
        return worker

    def test_journal_keeps_early_badge_after_person_turns_for_rest_of_confirmation(self):
        reader = Mock(return_value=[([(8, 12), (88, 12), (88, 36), (8, 36)], "1000", .95)])
        worker = self.worker(lambda: TrackIdentityResolver(reader))
        single = replace(self.detection, observations=self.detection.observations[:1], boxes=self.people[:1])
        for second in range(21):
            if second == 3:
                reader.return_value = []
            worker._confirm(single, self.frame, worker._requested_context, second, (1000,))
            if second < 20:
                self.assertFalse(worker._person_events)
        self.assertEqual([event.worker_id for event in worker._person_events], [1000])
        np.testing.assert_array_equal(worker._person_events[0].frame, self.frame)
        self.assertFalse(np.shares_memory(worker._person_events[0].frame, self.frame))
        database = Mock()
        database.record_event.return_value = 10
        recorder = EventRecorder(database, 'session')
        try:
            recorder.submit(SimpleNamespace(id='camera', name='Camera'), 'Zone',
                            Analysis((1,), self.frame, '', 1, 'no_helmet', (('no_helmet', 1),),
                                     None, worker._person_events))
        finally:
            recorder.close()
        self.assertEqual(database.record_event.call_args.kwargs['worker_id'], 1000)

    def test_two_workers_same_violation_get_separate_rows_and_acknowledgements(self):
        worker = self.worker()
        context = worker._requested_context
        for second in range(31):
            counts, status, callback = worker._confirm(self.detection, self.frame, context, second, (1234, 5678))
        self.assertEqual(counts, (('no_helmet', 2),))
        events = worker._person_events
        self.assertEqual([event.worker_id for event in events], [1234, 5678])
        self.assertNotEqual(events[0].incident_key, events[1].incident_key)
        database = Mock()
        database.record_event.return_value = 10
        recorder = EventRecorder(database, 'session')
        try:
            recorder.submit(SimpleNamespace(id='camera', name='Camera'), 'Zone',
                            Analysis((1,), self.frame, status, 2, 'no_helmet', counts, callback, events))
        finally:
            recorder.close()
        calls = database.record_event.call_args_list
        self.assertEqual([call.kwargs['worker_id'] for call in calls], [1234, 5678])
        self.assertEqual([call.args[4] for call in calls], [1, 1])
        self.assertEqual(worker._confirm(self.detection, self.frame, context, 31, (1234, 5678))[0], ())

    def test_one_saved_person_does_not_acknowledge_other_person(self):
        worker = self.worker()
        context = worker._requested_context
        for second in range(31):
            worker._confirm(self.detection, self.frame, context, second, (1234, 5678))
        worker._person_events[0].on_recorded('no_helmet')
        worker._confirm(self.detection, self.frame, context, 31, (1234, 5678))
        self.assertEqual([event.worker_id for event in worker._person_events], [5678])

    def test_empty_roster_keeps_person_violation_unidentified(self):
        worker = self.worker()
        for second in range(31):
            worker._confirm(self.detection, self.frame, worker._requested_context, second)
        self.assertEqual(len(worker._person_events), 2)
        self.assertTrue(all(event.worker_id is None for event in worker._person_events))

    def test_reused_track_after_missing_frame_does_not_inherit_unknown_timer(self):
        worker = self.worker()
        context = worker._requested_context
        single = replace(self.detection, observations=self.detection.observations[:1], boxes=self.people[:1])
        absent = replace(single, observations=(), boxes=())
        for second in range(30):
            worker._confirm(single, self.frame, context, second)
        old_track = worker._tracker.observed[0][0]
        old_person = next(iter(worker._incidents.people.values()))
        self.assertEqual(old_person.rules['helmet'].seconds, 29)
        worker._confirm(absent, self.frame, context, 29.2)
        self.assertFalse(worker._incidents.people)
        worker._confirm(single, self.frame, context, 30, (5678,))
        self.assertIs(worker._tracker.observed[0][0], old_track)
        new_person = next(iter(worker._incidents.people.values()))
        self.assertNotEqual(new_person.id, old_person.id)
        for second in range(31, 50):
            worker._confirm(single, self.frame, context, second, (5678,))
            self.assertFalse(worker._person_events)
        worker._confirm(single, self.frame, context, 50, (5678,))
        self.assertEqual([event.worker_id for event in worker._person_events], [5678])

    def test_delayed_ack_for_lost_track_cannot_suppress_replacement_event(self):
        worker = self.worker()
        context = worker._requested_context
        single = replace(self.detection, observations=self.detection.observations[:1], boxes=self.people[:1])
        for second in range(31):
            worker._confirm(single, self.frame, context, second)
        old_event = worker._person_events[0]
        worker._confirm(replace(single, observations=(), boxes=()), self.frame, context, 30.2)
        worker._confirm(single, self.frame, context, 31, (5678,))
        old_event.on_recorded('no_helmet')
        for second in range(32, 51):
            worker._confirm(single, self.frame, context, second, (5678,))
            self.assertFalse(worker._person_events)
        worker._confirm(single, self.frame, context, 51, (5678,))
        self.assertEqual([event.worker_id for event in worker._person_events], [5678])
        self.assertNotEqual(worker._person_events[0].incident_key, old_event.incident_key)

    def test_capture_gap_discards_timer_despite_same_track_and_clothing(self):
        worker = self.worker()
        context = worker._requested_context
        self.frame[30:250, 50:250] = (30, 40, 200)
        self.frame[250:470, 50:250] = (200, 100, 20)
        single = replace(self.detection, observations=self.detection.observations[:1], boxes=self.people[:1])
        for second in range(30):
            worker._confirm(single, self.frame, context, second)
        old_track = worker._tracker.observed[0][0]
        old_person = next(iter(worker._incidents.people.values()))
        self.assertIsNotNone(old_person.descriptor)
        worker._confirm(single, self.frame, context, 31, (5678,))
        self.assertIs(worker._tracker.observed[0][0], old_track)
        self.assertNotEqual(next(iter(worker._incidents.people)), old_person.id)
        for second in range(32, 51):
            worker._confirm(single, self.frame, context, second, (5678,))
            self.assertFalse(worker._person_events)
        worker._confirm(single, self.frame, context, 51, (5678,))
        self.assertEqual([event.worker_id for event in worker._person_events], [5678])

    def test_busy_frame_bounds_snapshots_and_retries_remaining_people(self):
        worker = self.worker()
        frame = np.zeros((1500, 2000, 3), dtype=np.uint8)
        people = tuple(BoxDetection('PERSON', .99, (10 + i * 100, 20, 80 + i * 100, 1400))
                       for i in range(17))
        detection = Detection(frame, 'model', 0, violation_counts=(),
                              observations=tuple((person, ('helmet',)) for person in people),
                              boxes=people, required=('helmet',))
        for second in range(31):
            worker._confirm(detection, frame, worker._requested_context, second)
        self.assertEqual(len(worker._person_events), 16)
        self.assertTrue(all(event.frame.shape[1] == 1280 for event in worker._person_events))
        for event in worker._person_events:
            event.on_recorded(event.kind)
        worker._confirm(detection, frame, worker._requested_context, 31)
        self.assertEqual(len(worker._person_events), 1)

    def test_yolo_direct_negative_is_attached_to_person_and_waits_for_confirmation(self):
        detector = HelmetDetector()
        result = SimpleNamespace(names={0: 'Person', 1: 'Helmet', 2: 'No-Helmet'},
                                 boxes=SimpleNamespace(cls=np.array([0, 0, 2]),
                                                       conf=np.array([.99, .99, .99]),
                                                       xyxy=np.array([self.people[0].box, self.people[1].box,
                                                                      (100, 40, 200, 90)])),
                                 plot=lambda: self.frame.copy())
        detector._model = Mock()
        detector._model.predict.return_value = [result]
        detection = detector.analyze(self.frame)
        self.assertEqual(detection.violation_counts, ())
        self.assertEqual([missing for _, missing in detection.observations], [('helmet',), ()])
        # The other person's missing helmet is not inferred by the legacy YOLO path.
        self.assertEqual([person.name for person, _ in detection.observations], ['PERSON', 'PERSON'])

    def test_different_confirmed_id_does_not_inherit_another_workers_timer(self):
        coordinator = IncidentCoordinator()
        track = Track(1, self.people[0].box, 0)
        for second in range(30):
            coordinator.begin_frame(second)
            before, _ = coordinator.observe('camera', 0, 'zone', track, ('helmet',), (), self.frame,
                                             second, worker_id=1234)
        coordinator.begin_frame(30)
        after, confirmed = coordinator.observe('camera', 0, 'zone', track, ('helmet',), (), self.frame,
                                                30, worker_id=5678)
        self.assertNotEqual(before.id, after.id)
        self.assertEqual(confirmed, ())


if __name__ == '__main__':
    unittest.main()
