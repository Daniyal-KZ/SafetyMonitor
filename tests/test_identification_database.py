"""Tracked, buffered identity through the real recorder and isolated PostgreSQL."""

import os
from pathlib import Path
import time
import unittest
from uuid import uuid4

import cv2
from dotenv import load_dotenv
import numpy as np
import psycopg
from psycopg import sql

from safety_monitor.database import Database, DatabaseWorkspaceStore
from safety_monitor.detection import AnalysisWorker, Detection
from safety_monitor.events import EventRecorder
from safety_monitor.identity import TrackIdentityResolver
from safety_monitor.ppe import BoxDetection


@unittest.skipUnless(os.getenv('SAFETY_MONITOR_TEST_DB') == '1',
                     'PostgreSQL integration tests are opt-in')
class IdentificationDatabaseTests(unittest.TestCase):
    def setUp(self):
        load_dotenv(Path(__file__).resolve().parent.parent / '.env')
        self.options = dict(host=os.getenv('SAFETY_MONITOR_DB_HOST', '127.0.0.1'),
                            port=os.getenv('SAFETY_MONITOR_DB_PORT', '5432'), dbname='safety_monitor',
                            user='postgres', password=os.environ['POSTGRES_PASSWORD'])
        self.schema = 'test_identity_' + uuid4().hex
        with psycopg.connect(**self.options) as conn:
            conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.cleanup_schema)
        self.database = Database(schema=self.schema, **self.options)
        self.database.initialize()
        self.token = self.database.login('admin', '12345')
        self.workers = (self.database.create_worker(self.token, 'First', 'Worker'),
                        self.database.create_worker(self.token, 'Second', 'Worker'))
        self.store = DatabaseWorkspaceStore(self.database, self.token)
        self.zone = self.store.add_workspace('Factory', worker_ids=list(self.workers))
        self.camera = self.store.add_camera(self.zone.id, 'Gate', source=0)
        self.camera_context = (self.zone.id, self.camera.source, self.camera.transport)
        self.frame = np.zeros((260, 360, 3), dtype=np.uint8)
        self.people = (BoxDetection('PERSON', .99, (30, 20, 150, 240)),
                       BoxDetection('PERSON', .99, (210, 20, 330, 240)))
        self.frame[20:240, 30:150] = 60
        self.frame[20:240, 210:330] = 180
        owner = self

        class Detector:
            def analyze(self, frame):
                return Detection(frame.copy(), 'test model', 0, violation_counts=(),
                                 observations=tuple((person, ('helmet',)) for person in owner.people),
                                 boxes=owner.people, required=('helmet',))

        def read_digits(crop):
            # Simulate only the OCR network. The real resolver must still collect
            # independent crops and confirm three readings against the zone roster.
            value = self.workers[0] if crop[0, 0, 0] == 60 else self.workers[1]
            return [([[10, 10], [70, 10], [70, 30], [10, 30]], str(value), .99)]

        self.analysis = AnalysisWorker(Detector(), identity_factory=lambda: TrackIdentityResolver(reader=read_digits))
        self.addCleanup(self.close_analysis)
        self.recorder = EventRecorder(self.database, self.token)
        self.addCleanup(self.recorder.close)

    def cleanup_schema(self):
        with psycopg.connect(**self.options) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))

    def close_analysis(self):
        self.analysis.close()
        self.analysis._thread.join(3)

    def frame_result(self, second):
        key = ('capture-generation', second)
        self.analysis.submit(key, self.frame, worker_ids=self.workers, captured_at=float(second),
                             camera_context=self.camera_context)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            result = self.analysis.snapshot()
            if result is not None and result.key == key:
                return result
            time.sleep(.005)
        self.fail('Analysis did not finish the submitted frame')

    def record(self, result):
        self.recorder.submit(self.camera, self.zone.name, result)
        deadline = time.monotonic() + 6
        while self.recorder._queue.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertEqual(self.recorder._queue.unfinished_tasks, 0)
        self.assertEqual(self.recorder.last_error, '')

    def confirmed(self):
        for second in range(31):
            result = self.frame_result(second)
        self.assertEqual([event.worker_id for event in result.person_events], list(self.workers))
        return result

    def test_two_identified_workers_persist_separately_and_receive_acknowledgements(self):
        result = self.confirmed()
        first = result.person_events[0]
        encoded = cv2.imencode('.jpg', first.frame)[1].tobytes()
        original = self.database.record_event(self.token, self.camera.id, self.camera.name, self.zone.name,
                                              1, encoded, kind=first.kind, worker_id=first.worker_id,
                                              incident_key=first.incident_key, camera_context=self.camera_context)
        # Simulate a committed event whose acknowledgement was lost. A later
        # recorder retry must acknowledge that original row and keep its image.
        with self.database.connect() as conn:
            conn.execute("UPDATE events SET occurred_at=now()-interval '1 day' WHERE id=%s", (original,))
        self.record(result)
        rows = self.database.list_events(self.token)
        self.assertEqual({row['worker_id'] for row in rows}, set(self.workers))
        self.assertEqual(len(rows), 2)
        self.assertEqual(self.database.event_snapshot(self.token, original), encoded)
        self.assertEqual({row['worker_name'] for row in rows}, {'First Worker', 'Second Worker'})
        for row in rows:
            self.assertEqual((row['object_count'], row['kind'], row['workspace_id']), (1, 'no_helmet', self.zone.id))
            jpeg = self.database.event_snapshot(self.token, row['id'])
            snapshot = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
            self.assertIsNotNone(snapshot)
            self.assertEqual(snapshot.shape, self.frame.shape)
        self.assertEqual(self.frame_result(31).person_events, ())

    def test_deleted_worker_cannot_be_attached_from_a_delayed_analysis_result(self):
        result = self.confirmed()
        self.database.delete_worker(self.token, self.workers[0])
        self.record(result)
        rows = self.database.list_events(self.token)
        self.assertEqual({row['worker_id'] for row in rows}, {None, self.workers[1]})
        self.assertEqual(len(rows), 2)
        unknown = next(row for row in rows if row['worker_id'] is None)
        self.assertEqual(unknown['worker_name'], '')
        self.assertEqual(self.frame_result(31).person_events, ())

    def test_changed_source_discards_queued_evidence_and_starts_new_confirmation(self):
        result = self.confirmed()
        self.store.update_camera(self.zone.id, self.camera.id, name=self.camera.name,
                                 description='', source=1, transport='tcp', enabled=True)
        self.record(result)
        self.assertEqual(self.database.list_events(self.token), [])
        self.camera_context = (self.zone.id, 1, 'tcp')
        self.assertEqual(self.frame_result(31).person_events, ())
