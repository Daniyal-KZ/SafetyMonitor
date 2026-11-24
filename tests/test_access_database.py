"""PostgreSQL access, personnel and preference regressions in isolated schemas."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import asdict
from io import BytesIO
import os
from pathlib import Path
import unittest
from uuid import uuid4

from dotenv import load_dotenv
from PIL import Image
import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from safety_monitor.database import AccessDenied, Database, DatabaseWorkspaceStore, User
from safety_monitor.models import Camera, DEFAULT_SETTINGS, Workspace


class InspectorCameraScopeTests(unittest.TestCase):
    def setUp(self):
        self.user = User(2, 'inspector', 'Inspector', 'inspector')
        self.visible = Workspace('Assigned', inspector_ids=[2], worker_ids=[1000],
                                 cameras=[Camera('Gate', source=0, display_id=1000)])
        self.hidden = Workspace('Hidden', cameras=[Camera('Private', source=1, display_id=1001)])
        self.current = dict(version=1, settings=dict(DEFAULT_SETTINGS),
                            workspaces=[asdict(self.visible), asdict(self.hidden)])
        self.incoming = deepcopy(self.current)
        self.incoming['workspaces'] = self.incoming['workspaces'][:1]

    def test_property_changes_preserve_hidden_zones_and_shared_settings(self):
        camera = self.incoming['workspaces'][0]['cameras'][0]
        camera.update(name='New name', description='Gate 2', source=2, transport='udp', enabled=False)
        self.incoming['settings']['ui_scale'] = 150
        merged = Database._merge_inspector_cameras(self.user, self.incoming, self.current)
        self.assertEqual(merged['workspaces'][0]['cameras'][0], camera)
        self.assertEqual(merged['workspaces'][1], self.current['workspaces'][1])
        self.assertEqual(merged['settings'], self.current['settings'])
        self.assertEqual(self.current['workspaces'][0]['cameras'][0]['name'], 'Gate')

    def test_camera_add_remove_move_and_ppe_changes_are_denied(self):
        mutations = (
            lambda cameras: cameras.append(asdict(Camera('Added', source=3))),
            lambda cameras: cameras.clear(),
            lambda cameras: cameras[0].update(id=self.hidden.cameras[0].id, display_id=None),
            lambda cameras: cameras[0]['rules'].update(helmet=False),
        )
        for mutation in mutations:
            incoming = deepcopy(self.incoming)
            mutation(incoming['workspaces'][0]['cameras'])
            with self.subTest(mutation=mutation), self.assertRaises(AccessDenied):
                Database._merge_inspector_cameras(self.user, incoming, self.current)

    def test_zone_metadata_assignments_and_global_model_changes_are_denied(self):
        for values in ({'name': 'Renamed'}, {'worker_ids': []}, {'inspector_ids': [2, 3]}):
            incoming = deepcopy(self.incoming)
            incoming['workspaces'][0].update(values)
            with self.subTest(values=values), self.assertRaises(AccessDenied):
                Database._merge_inspector_cameras(self.user, incoming, self.current)
        self.incoming['settings']['model_path'] = 'different.pt'
        with self.assertRaises(AccessDenied):
            Database._merge_inspector_cameras(self.user, self.incoming, self.current)

    def test_revoked_or_injected_workspace_is_denied(self):
        self.current['workspaces'][0]['inspector_ids'] = []
        with self.assertRaises(AccessDenied):
            Database._merge_inspector_cameras(self.user, self.incoming, self.current)
        self.current['workspaces'][0]['inspector_ids'] = [2]
        self.incoming['workspaces'].append(asdict(self.hidden))
        with self.assertRaises(AccessDenied):
            Database._merge_inspector_cameras(self.user, self.incoming, self.current)


@unittest.skipUnless(os.getenv('SAFETY_MONITOR_TEST_DB') == '1', 'PostgreSQL integration tests are opt-in')
class WorkspaceAccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_dotenv(Path(__file__).resolve().parent.parent / '.env')
        cls.options = dict(host=os.getenv('SAFETY_MONITOR_DB_HOST', '127.0.0.1'),
                           port=os.getenv('SAFETY_MONITOR_DB_PORT', '5432'), dbname='safety_monitor',
                           user='postgres', password=os.environ['POSTGRES_PASSWORD'])

    def setUp(self):
        self.schema = 'test_access_' + uuid4().hex
        with psycopg.connect(**self.options) as conn:
            conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.cleanup_schema)
        self.db = Database(schema=self.schema, **self.options)
        self.db.initialize()
        self.admin = self.db.login('admin', '12345')
        self.inspector = self.db.login('daniyal', '12345')
        self.inspector_id = self.db.user(self.inspector).id
        self.store = DatabaseWorkspaceStore(self.db, self.admin)

    def cleanup_schema(self):
        with psycopg.connect(**self.options) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))

    def zone(self, name='Factory', inspectors=None, workers=None):
        return self.store.add_workspace(name, inspector_ids=inspectors or [], worker_ids=workers or [])

    def test_personal_settings_survive_login_without_mutating_other_accounts_or_revision(self):
        inspector = DatabaseWorkspaceStore(self.db, self.inspector)
        original_revision = inspector.revision
        inspector.update_settings(theme='Dark', ui_scale=125, view_columns=3, view_layout='4',
                                  auto_connect=False, reconnect_seconds=9)
        self.assertEqual(inspector.revision, original_revision)
        self.store.reload()
        self.assertEqual(self.store.settings['theme'], 'Light')
        self.assertEqual(self.store.settings['ui_scale'], 100)
        self.assertEqual(self.store.settings['view_layout'], 'auto')
        self.assertEqual(self.store.revision, original_revision)
        self.store.update_settings(theme='System', ui_scale=90, model_path='weights/model-v2.pt')
        self.db.logout(self.inspector)
        token = self.db.login('daniyal', '12345')
        reloaded = DatabaseWorkspaceStore(self.db, token)
        self.assertEqual(reloaded.settings['theme'], 'Dark')
        self.assertEqual(reloaded.settings['ui_scale'], 125)
        self.assertEqual(reloaded.settings['view_columns'], 3)
        self.assertEqual(reloaded.settings['view_layout'], '4')
        self.assertFalse(reloaded.settings['auto_connect'])
        self.assertEqual(reloaded.settings['reconnect_seconds'], 9)
        self.assertEqual(reloaded.settings['model_path'], 'weights/model-v2.pt')
        admin_reloaded = DatabaseWorkspaceStore(self.db, self.admin)
        self.assertEqual(admin_reloaded.settings['ui_scale'], 90)
        # Saving a workspace must not publish this admin's zoom to other users.
        admin_reloaded.add_workspace('Scale remains personal')
        reloaded.reload()
        self.assertEqual(reloaded.settings['ui_scale'], 125)
        with self.assertRaises(AccessDenied):
            reloaded.update_settings(model_path='best.pt')
        with self.assertRaises(AccessDenied):
            self.db.save_preferences(token, {'model_path': 'best.pt'})
        self.assertEqual(reloaded.settings['model_path'], 'weights/model-v2.pt')

    def test_preferences_do_not_make_stale_workspace_state_current(self):
        stale = self.store.fork()
        self.zone('Saved')
        stale.update_settings(theme='Dark')
        with self.assertRaises(ValueError):
            stale.add_workspace('Must not overwrite Saved')
        stale.reload()
        self.assertEqual([zone.name for zone in stale.workspaces], ['Saved'])
        self.assertEqual(stale.settings['theme'], 'Dark')

    def test_minimal_valid_config_and_personal_document_cannot_override_global_model(self):
        revision = self.db.save_config(self.admin, {'version': 1, 'workspaces': []}, self.store.revision)
        self.assertGreater(revision, self.store.revision)
        with self.db.connect() as conn:
            conn.execute('INSERT INTO user_preferences(user_id,document) VALUES (%s,%s) '
                         'ON CONFLICT (user_id) DO UPDATE SET document=EXCLUDED.document',
                         (self.inspector_id, Jsonb({'theme': 'Dark', 'model_path': 'untrusted.pt'})))
        settings = self.db.load_config(self.inspector)[0]['settings']
        self.assertEqual(settings['theme'], 'Dark')
        self.assertEqual(settings['model_path'], 'best.pt')

    def test_two_inspectors_see_only_assigned_zones_workers_and_journal(self):
        other_user = self.db.create_inspector(self.admin, '  SECOND  ', 'Второй инспектор', 'pass123')
        other_token = self.db.login('second', 'pass123')
        first_worker = self.db.create_worker(self.admin, 'Арман', 'Первый')
        other_worker = self.db.create_worker(self.admin, 'Аслан', 'Второй')
        first = self.zone('One', [self.inspector_id], [first_worker])
        second = self.zone('Two', [other_user.id], [other_worker])
        camera = self.store.add_camera(first.id, 'First camera', source=0)
        other_camera = self.store.add_camera(second.id, 'Second camera', source=1)
        event = self.db.record_event(self.inspector, camera.id, 'spoofed', 'spoofed', 1, b'jpeg')
        other_event = self.db.record_event(other_token, other_camera.id, 'also spoofed', 'One', 1, b'other')
        self.assertEqual([zone['id'] for zone in self.db.load_config(self.inspector)[0]['workspaces']], [first.id])
        self.assertEqual([zone['id'] for zone in self.db.load_config(other_token)[0]['workspaces']], [second.id])
        self.assertEqual([worker['id'] for worker in self.db.list_workers(self.inspector)], [first_worker])
        self.assertEqual(self.db.get_worker(other_token, other_worker)['first_name'], 'Аслан')
        self.assertEqual([row['id'] for row in self.db.list_events(self.inspector)], [event])
        self.assertEqual(self.db.list_events(self.inspector)[0]['camera_name'], 'First camera')
        self.assertEqual(self.db.list_events(self.inspector)[0]['workspace_name'], 'One')
        self.assertEqual(len(self.db.list_events(self.admin)), 2)
        for operation in (
            lambda: self.db.event_snapshot(self.inspector, other_event),
            lambda: self.db.review_event(self.inspector, other_event, 'forbidden'),
            lambda: self.db.update_event_note(self.inspector, other_event, 'forbidden'),
            lambda: self.db.get_worker(self.inspector, other_worker),
            lambda: self.db.list_workers(self.inspector, workspace_id=second.id),
            lambda: self.db.record_event(self.inspector, other_camera.id, '', 'One', 1, b'jpeg'),
        ):
            with self.assertRaises(AccessDenied):
                operation()

    def test_revocation_applies_to_live_session_and_draining_recorder(self):
        zone = self.zone(inspectors=[self.inspector_id])
        camera = self.store.add_camera(zone.id, 'Camera', source=0)
        recorder = self.db.recording_token(self.inspector)
        event = self.db.record_event(recorder, camera.id, camera.name, zone.name, 1, b'jpeg')
        self.store.update_workspace(zone.id, zone.name, [], [])
        self.assertEqual(self.db.load_config(self.inspector)[0]['workspaces'], [])
        self.assertEqual(self.db.list_events(self.inspector), [])
        with self.assertRaises(AccessDenied):
            self.db.event_snapshot(self.inspector, event)
        self.db.logout(self.inspector)
        with self.assertRaises(AccessDenied):
            self.db.record_event(recorder, camera.id, camera.name, zone.name, 1, b'jpeg', kind='no_vest')
        self.db.release_recording_token(recorder)

    def test_inspector_edits_only_existing_camera_properties_in_assigned_zones(self):
        zone = self.zone(inspectors=[self.inspector_id])
        camera = self.store.add_camera(zone.id, 'Gate', source=0)
        hidden = self.zone('Hidden')
        self.store.add_camera(hidden.id, 'Private', source=1)
        inspector = DatabaseWorkspaceStore(self.db, self.inspector)
        self.assertTrue(inspector.can_edit_cameras)
        self.assertFalse(inspector.can_manage)
        inspector.update_camera(zone.id, camera.id, name='Updated gate', description='Entrance',
                                source=2, transport='udp', enabled=False)
        edited = inspector.get_workspace(zone.id).cameras[0]
        self.assertEqual(edited.display_id, camera.display_id)
        self.store.reload()
        self.assertEqual(self.store.get_workspace(zone.id).cameras[0].name, 'Updated gate')
        self.assertEqual(self.store.get_workspace(hidden.id).cameras[0].name, 'Private')
        document, revision = self.db.load_config(self.inspector)
        returned, _ = self.db.save_config(self.inspector, document, revision, return_document=True)
        self.assertEqual([item['id'] for item in returned['workspaces']], [zone.id])
        inspector.reload()
        for operation in (
            lambda: inspector.add_camera(zone.id, 'Forbidden', source=3),
            lambda: inspector.remove_camera(zone.id, camera.id),
            lambda: inspector.rename_workspace(zone.id, 'Forbidden'),
            lambda: inspector.remove_workspace(zone.id),
        ):
            with self.assertRaises(AccessDenied):
                operation()
        draft = inspector.fork()
        draft.get_workspace(zone.id).cameras[0].rules.helmet = False
        with self.assertRaises(AccessDenied):
            draft.save()
        draft = inspector.fork()
        draft.get_workspace(zone.id).cameras[0].display_id = 9999
        with self.assertRaises(ValueError):
            draft.save()
        self.store.reload()
        self.store.update_workspace(zone.id, zone.name, [], [])
        with self.assertRaises(AccessDenied):
            inspector.update_camera(zone.id, camera.id, name='Revoked', description='',
                                    source=4, transport='tcp', enabled=True)
        self.assertEqual(inspector.get_workspace(zone.id).cameras[0].name, 'Updated gate')

    def test_worker_photo_update_delete_and_stale_assignment_rollback(self):
        output = BytesIO()
        Image.new('RGB', (1000, 800), 'navy').save(output, format='PNG')
        worker_id = self.db.create_worker(self.admin, '  Тимур ', ' Иманов ', output.getvalue())
        self.assertEqual(worker_id, 1000)
        worker = self.db.get_worker(self.admin, worker_id)
        self.assertEqual((worker['first_name'], worker['last_name']), ('Тимур', 'Иманов'))
        self.assertTrue(worker['has_photo'])
        with Image.open(BytesIO(worker['photo'])) as photo:
            self.assertEqual(photo.format, 'JPEG')
            self.assertEqual(photo.size, (640, 512))
        self.db.update_worker(self.admin, worker_id, 'Новое имя', 'Иманов')
        self.assertEqual(self.db.get_worker(self.admin, worker_id)['photo'], worker['photo'])
        self.db.update_worker(self.admin, worker_id, 'Новое имя', 'Иманов', photo=None)
        self.assertFalse(self.db.get_worker(self.admin, worker_id)['has_photo'])
        zone = self.zone(workers=[worker_id])
        stale = self.store.fork()
        self.db.delete_worker(self.admin, worker_id)
        with self.assertRaises(ValueError):
            stale.rename_workspace(zone.id, 'Stale name')
        self.store.reload()
        self.assertEqual(self.store.get_workspace(zone.id).worker_ids, [])
        next_id = self.db.create_worker(self.admin, 'Новый', 'Рабочий')
        self.assertEqual(next_id, worker_id + 1)
        with self.assertRaises(ValueError):
            self.store.update_workspace(zone.id, 'Invalid', [], [worker_id])
        self.assertEqual(self.store.get_workspace(zone.id).name, 'Factory')

    def test_inspector_cannot_manage_people_or_accounts(self):
        worker_id = self.db.create_worker(self.admin, 'Worker', 'One')
        for operation in (
            lambda: self.db.create_worker(self.inspector, 'Worker', 'Two'),
            lambda: self.db.update_worker(self.inspector, worker_id, 'Worker', 'Two'),
            lambda: self.db.delete_worker(self.inspector, worker_id),
            lambda: self.db.create_inspector(self.inspector, 'illegal', 'User', '12345'),
        ):
            with self.assertRaises(AccessDenied):
                operation()
        with self.assertRaises(ValueError):
            self.db.create_worker(self.admin, 'Worker', 'Three', b'not an image')
        with self.assertRaises(ValueError):
            self.db.create_worker(self.admin, ' ', 'Three')
        with self.assertRaises(ValueError):
            self.db.create_inspector(self.admin, 'ADMIN', 'Duplicate', '12345')
        self.assertEqual([user.id for user in self.db.list_inspectors(self.inspector)], [self.inspector_id])

    def test_worker_ids_are_unique_during_concurrent_creation_and_bounded(self):
        with ThreadPoolExecutor(max_workers=3) as pool:
            ids = list(pool.map(lambda number: self.db.create_worker(self.admin, 'Worker', str(number)), range(6)))
        self.assertEqual(sorted(ids), list(range(1000, 1006)))
        with self.db.connect() as conn:
            conn.execute('ALTER SEQUENCE workers_id_seq RESTART WITH 9999')
        self.assertEqual(self.db.create_worker(self.admin, 'Last', 'Worker'), 9999)
        with self.assertRaisesRegex(ValueError, 'закончились'):
            self.db.create_worker(self.admin, 'Overflow', 'Worker')

    def test_migration_preserves_preferences_events_and_never_regrants_by_name(self):
        zone = self.zone('Legacy')
        camera = self.store.add_camera(zone.id, 'Old camera', source=0)
        document, _ = self.db.load_config(self.admin)
        document['settings']['theme'] = 'Dark'
        for workspace in document['workspaces']:
            workspace.pop('inspector_ids')
            workspace.pop('worker_ids')
        with self.db.connect() as conn:
            conn.execute('UPDATE application_config SET document=%s', (Jsonb(document),))
            conn.execute('DELETE FROM user_preferences')
            conn.execute('DELETE FROM schema_version WHERE version=3')
            camera_event = conn.execute('INSERT INTO events(camera_id,camera_name,workspace_name,object_count,snapshot) '
                                        'VALUES (%s,%s,%s,1,%s) RETURNING id',
                                        (camera.id, 'Old camera', 'Renamed in the past', b'camera')).fetchone()['id']
            name_event = conn.execute('INSERT INTO events(camera_id,camera_name,workspace_name,object_count,snapshot) '
                                      'VALUES (%s,%s,%s,1,%s) RETURNING id',
                                      ('removed-camera', 'Removed camera', 'Legacy', b'name')).fetchone()['id']
            orphan_event = conn.execute('INSERT INTO events(camera_id,camera_name,workspace_name,object_count,snapshot) '
                                        'VALUES (%s,%s,%s,1,%s) RETURNING id',
                                        ('unknown-camera', 'Unknown', 'Not yet created', b'orphan')).fetchone()['id']
        migrated = Database(schema=self.schema, **self.options)
        migrated.initialize()
        self.store.reload()
        self.assertEqual(self.store.settings['theme'], 'Dark')
        self.assertEqual(self.db.load_config(self.inspector)[0]['settings']['theme'], 'Dark')
        self.assertEqual(self.db.load_config(self.inspector)[0]['workspaces'], [])
        with self.db.connect() as conn:
            mapping = {row['id']: row['workspace_id'] for row in conn.execute('SELECT id,workspace_id FROM events')}
        self.assertEqual(mapping, {camera_event: zone.id, name_event: zone.id, orphan_event: None})
        self.store.update_workspace(zone.id, 'Legacy', [self.inspector_id], [])
        self.assertEqual({row['id'] for row in self.db.list_events(self.inspector)}, {camera_event, name_event})
        self.zone('Not yet created', inspectors=[self.inspector_id])
        Database(schema=self.schema, **self.options).initialize()
        self.assertEqual({row['id'] for row in self.db.list_events(self.inspector)}, {camera_event, name_event})
        self.assertEqual(self.db.event_snapshot(self.admin, orphan_event), b'orphan')


if __name__ == '__main__':
    unittest.main()
