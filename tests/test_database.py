"""Run real PostgreSQL integration tests with SAFETY_MONITOR_TEST_DB=1.

Every run uses a new schema; application objects and events remain untouched.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import unittest
from uuid import uuid4

from dotenv import load_dotenv
import psycopg
from psycopg import sql

from safety_monitor.database import AccessDenied, Database, DatabaseWorkspaceStore, hash_password, verify_password
from safety_monitor.models import DEFAULT_SETTINGS, WorkspaceStore


class PasswordTests(unittest.TestCase):
    def test_salted_hash_and_verification(self):
        first, second = hash_password('12345'), hash_password('12345')
        self.assertNotEqual(first, second)
        self.assertNotIn('12345', first.split('$')[-1])
        self.assertTrue(verify_password('12345', first))
        self.assertFalse(verify_password('wrong', first))
        self.assertFalse(verify_password('12345', 'bad-hash'))


@unittest.skipUnless(os.getenv('SAFETY_MONITOR_TEST_DB') == '1', 'PostgreSQL integration tests are opt-in')
class DatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_dotenv(Path(__file__).resolve().parent.parent / '.env')
        cls.options = dict(host=os.getenv('SAFETY_MONITOR_DB_HOST', '127.0.0.1'),
                           port=os.getenv('SAFETY_MONITOR_DB_PORT', '5432'), dbname='safety_monitor',
                           user='postgres', password=os.environ['POSTGRES_PASSWORD'])

    def setUp(self):
        self.schema = 'test_' + uuid4().hex
        with psycopg.connect(**self.options) as conn:
            conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.cleanup_schema)
        self.db = Database(schema=self.schema, **self.options)
        self.db.initialize()
        self.admin = self.db.login('admin', '12345')
        self.inspector = self.db.login('daniyal', '12345')

    def cleanup_schema(self):
        with psycopg.connect(**self.options) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))

    def assigned_zone(self, name='Factory'):
        store = DatabaseWorkspaceStore(self.db, self.admin)
        zone = store.add_workspace(name, inspector_ids=[self.db.user(self.inspector).id])
        return store, zone

    def test_login_roles_logout_and_seed_idempotence(self):
        self.assertTrue(self.db.user(self.admin).is_admin)
        self.assertFalse(self.db.user(self.inspector).is_admin)
        for username, password in [('admin', 'bad'), ('missing', '12345'), ("admin' OR true --", '12345')]:
            with self.assertRaises(AccessDenied):
                self.db.login(username, password)
        self.db.initialize()
        with self.db.connect() as conn:
            users = conn.execute('SELECT username FROM users ORDER BY username').fetchall()
        self.assertEqual([row['username'] for row in users], ['admin', 'daniyal'])
        token = self.db.login('daniyal', '12345')
        self.db.logout(token)
        with self.assertRaises(AccessDenied):
            self.db.load_config(token)

    def test_inspector_cannot_mutate_objects(self):
        inspector_store = DatabaseWorkspaceStore(self.db, self.inspector)
        with self.assertRaises(AccessDenied):
            inspector_store.add_workspace('Forbidden')
        self.assertEqual(inspector_store.workspaces, [])
        admin_store = DatabaseWorkspaceStore(self.db, self.admin)
        zone = admin_store.add_workspace('Factory', inspector_ids=[self.db.user(self.inspector).id])
        admin_store.add_camera(zone.id, 'Camera', source=0)
        reloaded = DatabaseWorkspaceStore(self.db, self.inspector)
        self.assertEqual(reloaded.workspaces[0].cameras[0].name, 'Camera')

    def test_concurrent_configuration_changes_are_not_overwritten(self):
        first = DatabaseWorkspaceStore(self.db, self.admin)
        second = DatabaseWorkspaceStore(self.db, self.admin)
        first.add_workspace('Saved')
        with self.assertRaises(ValueError):
            second.add_workspace('Stale')
        self.assertEqual(second.workspaces, [])
        self.assertEqual(DatabaseWorkspaceStore(self.db, self.admin).workspaces[0].name, 'Saved')

    def test_model_selection_persists_and_requires_administrator(self):
        administrator = DatabaseWorkspaceStore(self.db, self.admin)
        self.assertEqual(administrator.settings['model_path'], 'best.pt')
        administrator.update_settings(model_path='weights/model-v2.pt')
        inspector = DatabaseWorkspaceStore(self.db, self.inspector)
        self.assertEqual(inspector.settings['model_path'], 'weights/model-v2.pt')
        with self.assertRaises(AccessDenied):
            inspector.update_settings(model_path='best.pt')
        self.assertEqual(inspector.settings['model_path'], 'weights/model-v2.pt')

    def test_events_cooldown_filters_snapshot_review_and_history(self):
        image = b'jpeg-content'
        store, zone = self.assigned_zone()
        entrance = store.add_camera(zone.id, 'Entrance', source=0)
        exit_camera = store.add_camera(zone.id, 'Exit', source=1)
        event = self.db.record_event(self.inspector, entrance.id, 'Entrance', 'Factory', 2, image)
        self.assertIsNotNone(event)
        self.assertIsNone(self.db.record_event(self.admin, entrance.id, 'Entrance', 'Factory', 3, image))
        second = self.db.record_event(self.admin, exit_camera.id, 'Exit', 'Factory', 1, image)
        rows = self.db.list_events(self.inspector, state='new')
        self.assertEqual(len(rows), 2)
        self.assertEqual(self.db.event_snapshot(self.inspector, event), image)
        self.assertEqual(len(self.db.list_events(self.admin, search='Entrance')), 1)
        self.assertEqual(self.db.list_events(self.admin, before=second)[0]['id'], event)
        self.db.review_event(self.inspector, event, 'Checked')
        reviewed = self.db.list_events(self.admin, state='reviewed')
        self.assertEqual(reviewed[0]['note'], 'Checked')
        self.assertEqual(reviewed[0]['reviewer'], 'Даниял')
        with self.assertRaises(ValueError):
            self.db.review_event(self.admin, event, 'Overwrite')
        # Config deletion does not erase historical events or their images.
        store = DatabaseWorkspaceStore(self.db, self.admin)
        zone = store.add_workspace('Temporary')
        store.remove_workspace(zone.id)
        self.assertEqual(len(self.db.list_events(self.inspector)), 2)

    def test_database_starts_empty_and_preserves_saved_objects(self):
        document, _ = self.db.load_config(self.admin)
        self.assertEqual(document['workspaces'], [])
        self.assertEqual(document['settings'], DEFAULT_SETTINGS)
        store = DatabaseWorkspaceStore(self.db, self.admin)
        store.add_workspace('Saved in PostgreSQL', inspector_ids=[self.db.user(self.inspector).id])
        self.db.initialize()
        reloaded = DatabaseWorkspaceStore(self.db, self.inspector)
        self.assertEqual(reloaded.workspaces[0].name, 'Saved in PostgreSQL')

    def test_local_or_in_memory_persistence_is_not_available(self):
        with self.assertRaises(TypeError):
            WorkspaceStore()

    def test_recording_can_drain_after_logout_without_account_permissions(self):
        store, zone = self.assigned_zone()
        camera = store.add_camera(zone.id, 'Camera', source=0)
        recording = self.db.recording_token(self.inspector)
        self.db.logout(self.inspector)
        with self.assertRaises(AccessDenied):
            self.db.load_config(recording)
        with self.assertRaises(AccessDenied):
            self.db.load_config(self.inspector)
        self.assertIsNotNone(self.db.record_event(recording, camera.id, 'Camera', 'Factory', 1, b'jpeg'))
        self.db.release_recording_token(recording)
        with self.assertRaises(AccessDenied):
            self.db.record_event(recording, camera.id, 'Camera', 'Factory', 1, b'jpeg')

    def test_committed_draft_preserves_live_references(self):
        store = DatabaseWorkspaceStore(self.db, self.admin)
        workspace = store.add_workspace('Factory')
        camera = store.add_camera(workspace.id, 'Before', source=0)
        draft = store.fork()
        draft.update_camera(workspace.id, camera.id, name='After', description='',
                            source=0, transport='tcp', enabled=True)
        draft.update_workspace(workspace.id, workspace.name, [self.db.user(self.inspector).id], [])
        self.assertEqual(camera.name, 'Before')
        store.adopt(draft)
        self.assertIs(store.get_workspace(workspace.id), workspace)
        self.assertIs(workspace.cameras[0], camera)
        self.assertEqual(camera.name, 'After')
        self.assertEqual(workspace.inspector_ids, [self.db.user(self.inspector).id])

    def test_journal_kinds_notes_deletion_permissions_and_migration(self):
        store, zone = self.assigned_zone()
        camera = store.add_camera(zone.id, 'Camera', source=0)
        original = self.db.record_event(self.admin, camera.id, 'Camera', 'Factory', 1, b'jpeg')
        # Reproduce the original constraint to verify the upgrade path too.
        with self.db.connect() as conn:
            conn.execute('ALTER TABLE events DROP CONSTRAINT events_kind_check')
            conn.execute("ALTER TABLE events ADD CONSTRAINT events_kind_check CHECK (kind='no_helmet')")
            conn.execute('DELETE FROM schema_version WHERE version=2')
        upgraded = Database(schema=self.schema, **self.options)
        upgraded.initialize()
        self.assertEqual(self.db.event_snapshot(self.inspector, original), b'jpeg')
        other_kind = self.db.record_event(self.admin, camera.id, 'Camera', 'Factory', 1, b'jpeg', kind='no_vest')
        self.assertIsNotNone(other_kind)
        self.assertEqual(self.db.list_events(self.admin)[0]['kind'], 'no_vest')
        self.db.update_event_note(self.inspector, other_kind, 'Needs review')
        self.assertEqual(self.db.list_events(self.admin)[0]['note'], 'Needs review')
        self.assertIsNone(self.db.list_events(self.admin)[0]['reviewed_at'])
        with self.assertRaises(AccessDenied):
            self.db.delete_events(self.inspector, [other_kind])
        self.assertEqual(self.db.delete_events(self.admin, [original, other_kind]), 2)
        self.assertEqual(self.db.list_events(self.admin), [])
        with self.assertRaises(ValueError):
            self.db.event_snapshot(self.inspector, original)

    def test_journal_lookahead_does_not_change_export_page_size(self):
        store, zone = self.assigned_zone()
        camera = store.add_camera(zone.id, 'Camera', source=0)
        with self.db.connect() as conn:
            conn.execute("INSERT INTO events(camera_id,workspace_id,camera_name,workspace_name,object_count,snapshot) "
                         "SELECT %s,%s,'Camera','Factory',1,%s FROM generate_series(1,101)",
                         (camera.id, zone.id, b'jpeg'))
        self.assertEqual(len(self.db.list_events(self.inspector)), 100)
        page = self.db.list_events(self.inspector, limit=101)
        self.assertEqual(len(page), 101)
        remaining = self.db.list_events(self.inspector, before=page[99]['id'], limit=101)
        self.assertEqual(len(remaining), 1)
        with self.assertRaises(ValueError):
            self.db.list_events(self.inspector, limit=10000)

    def test_identified_events_keep_identity_history_and_respect_zone_access(self):
        worker = self.db.create_worker(self.admin, 'Daniyal', 'Worker')
        stranger = self.db.create_worker(self.admin, 'Other', 'Zone')
        store, zone = self.assigned_zone()
        store.update_workspace(zone.id, zone.name, zone.inspector_ids, [worker])
        camera = store.add_camera(zone.id, 'Camera', source=0)
        event = self.db.record_event(self.inspector, camera.id, 'Ignored', 'Ignored', 1, b'person',
                                     worker_id=worker, incident_key='session:track1:episode1')
        unknown = self.db.record_event(self.inspector, camera.id, camera.name, zone.name, 1, b'other',
                                       worker_id=stranger, incident_key='session:track2:episode1')
        rows = {row['id']: row for row in self.db.list_events(self.inspector)}
        self.assertEqual((rows[event]['worker_id'], rows[event]['worker_name']), (worker, 'Daniyal Worker'))
        self.assertEqual((rows[unknown]['worker_id'], rows[unknown]['worker_name']), (None, ''))
        self.assertEqual(rows[event]['camera_name'], camera.name)
        self.assertEqual([row['id'] for row in self.db.list_events(self.inspector, search=str(worker))], [event])
        self.assertEqual([row['id'] for row in self.db.list_events(self.inspector, search='daniyal')], [event])
        self.db.update_worker(self.admin, worker, 'Renamed', 'Worker')
        self.db.delete_worker(self.admin, worker)
        history = next(row for row in self.db.list_events(self.inspector) if row['id'] == event)
        self.assertEqual((history['worker_id'], history['worker_name']), (worker, 'Daniyal Worker'))
        self.assertEqual(self.db.event_snapshot(self.inspector, event), b'person')
        stale = self.db.record_event(self.inspector, camera.id, camera.name, zone.name, 1, b'stale',
                                     worker_id=worker, incident_key='session:track3:episode1')
        self.assertIsNone(next(row for row in self.db.list_events(self.inspector) if row['id'] == stale)['worker_id'])
        store = DatabaseWorkspaceStore(self.db, self.admin)
        store.update_workspace(zone.id, zone.name, [], [])
        self.assertEqual(self.db.list_events(self.inspector, search=str(worker)), [])
        with self.assertRaises(AccessDenied):
            self.db.record_event(self.inspector, camera.id, camera.name, zone.name, 1, b'forbidden',
                                 worker_id=stranger, incident_key='forbidden')

    def test_person_event_deduplication_is_per_incident_and_atomic(self):
        first_worker = self.db.create_worker(self.admin, 'First', 'Worker')
        second_worker = self.db.create_worker(self.admin, 'Second', 'Worker')
        store, zone = self.assigned_zone()
        store.update_workspace(zone.id, zone.name, zone.inspector_ids, [first_worker, second_worker])
        camera = store.add_camera(zone.id, 'Camera', source=0)

        def record(key, worker=None, kind='no_helmet'):
            return self.db.record_event(self.inspector, camera.id, camera.name, zone.name, 1, b'jpeg',
                                        worker_id=worker, incident_key=key, kind=kind)

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: record('track1', first_worker), range(2)))
        self.assertIsNotNone(results[0])
        self.assertEqual(results[0], results[1])
        # A lost acknowledgement can be retried long after the old aggregate
        # cooldown. The same episode is still durable, with its original ID.
        with self.db.connect() as conn:
            conn.execute("UPDATE events SET occurred_at=now()-interval '1 day' WHERE id=%s", (results[0],))
        self.assertEqual(record('track1', second_worker), results[0])
        self.assertIsNotNone(record('track2', second_worker))
        unknown = record('unknown1')
        self.assertIsNotNone(unknown)
        self.assertIsNotNone(record('unknown2'))
        self.assertEqual(record('unknown1', first_worker), unknown)
        self.assertIsNotNone(record('track1', first_worker, 'no_vest'))
        self.assertIsNotNone(record(None))
        self.assertIsNone(record(None))
        rows = self.db.list_events(self.inspector)
        self.assertEqual(len(rows), 6)
        first = next(row for row in rows if row['id'] in results)
        self.assertEqual(first['worker_id'], first_worker)
        self.assertEqual(sum(row['worker_id'] is None for row in rows), 3)

    def test_identity_migration_preserves_aggregate_events_and_is_idempotent(self):
        store, zone = self.assigned_zone()
        camera = store.add_camera(zone.id, 'Camera', source=0)
        original = self.db.record_event(self.inspector, camera.id, camera.name, zone.name, 3, b'legacy')
        with self.db.connect() as conn:
            conn.execute('ALTER TABLE events DROP COLUMN worker_id, DROP COLUMN worker_name, DROP COLUMN incident_key')
            conn.execute('DELETE FROM schema_version WHERE version=6')
        for _ in range(2):
            upgraded = Database(schema=self.schema, **self.options)
            upgraded.initialize()
        row = self.db.list_events(self.inspector)[0]
        self.assertEqual((row['id'], row['object_count'], row['worker_id'], row['worker_name']),
                         (original, 3, None, ''))
        self.assertEqual(self.db.event_snapshot(self.inspector, original), b'legacy')
        for kwargs in ({'worker_id': 1000}, {'incident_key': 'track'}):
            with self.assertRaises(ValueError):
                self.db.record_event(self.inspector, camera.id, camera.name, zone.name, 2, b'multiple', **kwargs)
        for kwargs in ({'worker_id': '1000'}, {'worker_id': 999}, {'incident_key': ''}, {'incident_key': 123}):
            with self.assertRaises(ValueError):
                self.db.record_event(self.inspector, camera.id, camera.name, zone.name, 1, b'invalid', **kwargs)

    def test_delayed_events_require_unchanged_camera_source_zone_and_enabled_state(self):
        store, zone = self.assigned_zone()
        camera = store.add_camera(zone.id, 'Camera', source=0)
        context = (zone.id, 0, 'tcp')

        def record(key, expected=context):
            return self.db.record_event(self.admin, camera.id, camera.name, zone.name, 1, b'jpeg',
                                        incident_key=key, camera_context=expected)

        self.assertIsNotNone(record('current'))
        store.update_camera(zone.id, camera.id, name=camera.name, description='', source=1,
                            transport='tcp', enabled=True)
        self.assertIsNone(record('old-source'))
        self.assertIsNotNone(record('new-source', (zone.id, 1, 'tcp')))
        store.update_camera(zone.id, camera.id, name=camera.name, description='', source=1,
                            transport='udp', enabled=True)
        self.assertIsNone(record('old-transport', (zone.id, 1, 'tcp')))
        store.update_camera(zone.id, camera.id, name=camera.name, description='', source=1,
                            transport='udp', enabled=False)
        self.assertIsNone(record('disabled', (zone.id, 1, 'udp')))
        other = store.add_workspace('Other zone')
        document, revision = self.db.load_config(self.admin)
        original = next(item for item in document['workspaces'] if item['id'] == zone.id)
        target = next(item for item in document['workspaces'] if item['id'] == other.id)
        moved = original['cameras'].pop()
        moved['enabled'] = True
        target['cameras'].append(moved)
        self.db.save_config(self.admin, document, revision)
        self.assertIsNone(record('old-zone', (zone.id, 1, 'udp')))
        self.assertIsNotNone(record('new-zone', (other.id, 1, 'udp')))
        store = DatabaseWorkspaceStore(self.db, self.admin)
        store.remove_camera(other.id, camera.id)
        self.assertIsNone(record('removed', (other.id, 1, 'udp')))
        self.assertEqual(len(self.db.list_events(self.admin)), 3)
        for invalid in ((), (zone.id, 0), ('', 0, 'tcp'), (zone.id, True, 'tcp'), (zone.id, 0, 'http')):
            with self.assertRaises(ValueError):
                record('invalid', invalid)

    def test_unmapped_legacy_events_are_visible_only_to_administrator(self):
        event_id = self.db.record_event(self.admin, 'legacy-camera', 'Old camera',
                                        'Unknown old workplace', 1, b'historical-image')
        self.assertEqual(self.db.list_events(self.inspector), [])
        with self.assertRaises(AccessDenied):
            self.db.event_snapshot(self.inspector, event_id)
        self.assertEqual(self.db.event_snapshot(self.admin, event_id), b'historical-image')
        self.assertEqual(len(self.db.list_events(self.admin)), 1)

    def test_deleted_zone_history_is_retained_for_admin_without_regrant_by_name(self):
        store, zone = self.assigned_zone()
        camera = store.add_camera(zone.id, 'Camera', source=0)
        event_id = self.db.record_event(self.inspector, camera.id, camera.name, zone.name, 1, b'history')
        store.remove_workspace(zone.id)
        self.assertEqual(self.db.list_events(self.inspector), [])
        with self.assertRaises(AccessDenied):
            self.db.event_snapshot(self.inspector, event_id)
        self.assertEqual(self.db.event_snapshot(self.admin, event_id), b'history')
        # Reusing a display name must not authorize the old object's evidence.
        store.add_workspace(zone.name, inspector_ids=[self.db.user(self.inspector).id])
        self.assertEqual(self.db.list_events(self.inspector), [])


if __name__ == '__main__':
    unittest.main()
