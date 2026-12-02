"""Opt-in, transparent-window camera wall regressions; no camera or DB access."""

import gc
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tests.test_ui_scaling import PreferenceStore


@unittest.skipUnless(os.getenv('SAFETY_MONITOR_TEST_UI') == '1', 'Desktop camera wall test is opt-in')
class CameraWallTests(unittest.TestCase):
    def setUp(self):
        from safety_monitor.app import App

        self._gc_enabled = gc.isenabled()
        gc.disable()
        self.addCleanup(self._cleanup)
        self.root = None
        self.errors = []
        database = Mock()
        database.user.return_value = SimpleNamespace(is_admin=True, display_name='Wall test')
        self.store = PreferenceStore()
        self.store.settings.update(auto_connect=False, view_layout='auto')
        with patch('safety_monitor.app.EventRecorder', return_value=Mock(last_error='')):
            self.root = App(database=database)
            self.root.attributes('-alpha', 0)
            self.root.geometry('1280x800')
            self.root.report_callback_exception = lambda *args: self.errors.append(args[1])
            self.root.start_session(('wall-test', self.store))
        self.screen = self.root.screen
        self.settle()

    def _cleanup(self):
        if self.root is not None:
            for timer in self.root.tk.call('after', 'info'):
                self.root.tk.call('after', 'cancel', timer)
            self.root.close()
        gc.collect()
        if self._gc_enabled:
            gc.enable()

    def settle(self, seconds=.25):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.root.update()
            if self.errors:
                raise self.errors[0]
            time.sleep(.01)

    def cameras(self, count):
        from safety_monitor.models import Camera, Workspace
        zone = Workspace('Test zone', cameras=[Camera(f'Camera {index + 1}', source=0,
                                                     display_id=1000 + index)
                                              for index in range(count)])
        self.store.workspaces = [zone]
        self.screen.select_workspace(zone)
        self.settle()
        return zone.cameras

    def assert_tiles_fit(self):
        width, height = self.screen.wall.winfo_width(), self.screen.wall.winfo_height()
        scale = self.screen._get_widget_scaling()
        for tile in self.screen.tiles.values():
            if self.screen._focused_camera_id and tile.camera.id != self.screen._focused_camera_id:
                continue
            self.assertTrue(tile.winfo_viewable())
            self.assertTrue(tile.video_area.winfo_viewable())
            self.assertGreaterEqual(tile.winfo_x(), -1)
            self.assertGreaterEqual(tile.winfo_y(), -1)
            self.assertLessEqual(tile.winfo_x() + tile.winfo_width(), width + 2)
            self.assertLessEqual(tile.winfo_y() + tile.winfo_height(), height + 2)
            self.assertAlmostEqual(tile.video_area.winfo_height(),
                                   tile.video_area.winfo_width() * 9 / 16,
                                   delta=2 * scale)

    def test_connect_from_table_recreates_missing_player_and_reports_capture_result(self):
        from tests.test_video_worker import _CaptureFactory
        from safety_monitor.detection import Detection

        camera = self.cameras(1)[0]
        self.root.show_section('Камеры')
        for unavailable in (set(), {0}):
            with self.subTest(unavailable=bool(unavailable)):
                self.screen._retire_tiles()
                self.screen._refresh_table()
                self.screen.camera_table.selection_set(camera.id)
                factory = _CaptureFactory(unavailable=unavailable)
                with patch('safety_monitor.video.cv2.VideoCapture', side_effect=factory), patch(
                        'safety_monitor.detection._analyze_shared',
                        side_effect=lambda path, frame, required: Detection(frame, 'Test stream', 0)):
                    self.screen.connect_button.invoke()
                    tile = self.screen.tiles[camera.id]
                    self.assertEqual(tile.state, 'connecting')
                    self.assertEqual(self.screen.camera_table.set(camera.id, 'state'), 'Подключение…')
                    self.settle(.5)
                    self.assertEqual(tile.state, 'error' if unavailable else 'streaming')
                    self.assertNotEqual(self.screen.camera_table.set(camera.id, 'state'), 'Не подключена')
                    if not unavailable:
                        self.assertEqual(self.screen.connect_button.cget('state'), 'disabled')
                        generation = tile._generation
                        self.screen.connect_cameras()
                        self.assertEqual(tile._generation, generation)
                    self.assertEqual(self.screen.disconnect_button.cget('state'), 'normal')
                    self.screen._retire_tiles()

    def test_auto_wall_one_two_nine_and_resize_preserve_tiles(self):
        for count in (1, 2, 9):
            with self.subTest(count=count):
                self.cameras(count)
                self.assertEqual(self.screen._page_size, count)
                self.assertEqual(len(self.screen.tiles), count)
                original = dict(self.screen.tiles)
                for zoom, geometry in ((100, '1280x800'), (150, '1280x800'), (100, '1000x700')):
                    self.store.settings['ui_scale'] = zoom
                    self.root.geometry(geometry)
                    self.screen.apply_settings()
                    self.settle()
                    self.assert_tiles_fit()
                    self.assertEqual(original, self.screen.tiles)
                    self.assertTrue(all(tile.cap is None for tile in original.values()))
                    self.assertTrue(all(bool(tile._footer.winfo_ismapped()) == (count != 9)
                                        for tile in original.values()))
                self.assertTrue(all(tile._compact == (count == 9) for tile in original.values()))

    def test_small_window_keeps_nine_preview_areas_visible_when_zoom_changes(self):
        self.root.geometry('900x520')
        self.cameras(12)
        original = dict(self.screen.tiles)
        for zoom in (80, 150, 100, 150):
            self.store.settings['ui_scale'] = zoom
            self.screen.apply_settings()
            self.settle()
            for tile in self.screen.tiles.values():
                self.assertTrue(tile.video_area.winfo_viewable())
                self.assertGreaterEqual(tile.winfo_y(), 0)
                self.assertLessEqual(tile.winfo_y() + tile.winfo_height(), self.screen.wall.winfo_height() + 1)
                self.assertGreaterEqual(tile.video_area.winfo_width(), 48)
                self.assertGreaterEqual(tile.video_area.winfo_height(), 28)
            self.assertEqual(self.screen.tiles, original)
            self.assertTrue(self.screen.next_button.winfo_viewable())

    def test_focus_escape_and_automatic_paging(self):
        # Previous saved preferences cannot force the removed manual layout.
        self.store.settings['view_layout'] = '1'
        cameras = self.cameras(12)
        self.assertEqual(self.screen._page_size, 9)
        self.assertFalse(hasattr(self.screen, 'layout_menu'))
        self.assertFalse(hasattr(self.screen, 'focus_button'))
        self.assertEqual(list(self.screen.tiles), [camera.id for camera in cameras[:9]])
        self.assertIn('1 из 2', self.screen.page_label.cget('text'))
        original = dict(self.screen.tiles)
        generations = {key: tile._generation for key, tile in original.items()}
        workers = {key: (tile._worker, tile._analysis) for key, tile in original.items()}
        for tile in original.values():
            tile._analysis_context = ('retained-context',)
        target = cameras[1].id
        self.screen.toggle_camera_focus(target)
        self.settle()
        self.assertEqual(self.screen._focused_camera_id, target)
        self.assertEqual([key for key, tile in original.items() if tile.winfo_ismapped()], [target])
        self.assert_tiles_fit()
        self.root.focus_force()
        self.root.event_generate('<Escape>')
        self.settle()
        self.assertIsNone(self.screen._focused_camera_id)
        self.assertEqual(self.screen.tiles, original)
        self.assertTrue(all(tile.winfo_ismapped() for tile in original.values()))
        self.assertEqual({key: tile._generation for key, tile in original.items()}, generations)
        self.assertEqual({key: (tile._worker, tile._analysis) for key, tile in original.items()}, workers)
        self.assertTrue(all(tile._analysis_context == ('retained-context',) for tile in original.values()))

        # A new selection must not stay hidden behind another enlarged camera.
        self.screen.toggle_camera_focus(target)
        self.screen._select_camera(cameras[2].id)
        self.settle()
        self.assertTrue(self.screen.tiles[cameras[2].id].winfo_ismapped())

        self.screen.change_page(1)
        self.settle()
        self.assertIsNone(self.screen.selected_camera_id)
        self.assertEqual(list(self.screen.tiles), [camera.id for camera in cameras[9:]])
        self.assertTrue(all(tile.closed for tile in original.values()))
        self.screen._select_camera(cameras[10].id)
        self.settle()
        self.assertEqual(self.screen._page, 1)
        self.assertEqual(self.screen.selected_camera_id, cameras[10].id)
        self.assertIn(cameras[10].id, self.screen.tiles)
        self.assertEqual(self.screen.next_button.cget('state'), 'disabled')
        self.assert_tiles_fit()

        from safety_monitor.models import Camera, Workspace
        other = Workspace('Other zone', cameras=[Camera(f'Other {index}', source=0,
                                                        display_id=1100 + index)
                                                 for index in range(12)])
        self.store.workspaces.append(other)
        self.screen.select_workspace(other, other.cameras[10])
        self.settle()
        self.assertEqual(self.screen.selected_camera_id, other.cameras[10].id)
        self.assertIn(other.cameras[10].id, self.screen.tiles)
        self.assertEqual(self.screen._page, 1)
