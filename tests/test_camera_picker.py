"""Opt-in named webcam picker regressions; no devices or database are opened."""
import gc
import os
import threading
import time
import unittest
from unittest.mock import Mock, patch


@unittest.skipUnless(os.getenv('SAFETY_MONITOR_TEST_UI') == '1',
                     'Desktop camera picker tests are opt-in')
class CameraPickerTests(unittest.TestCase):
    def setUp(self):
        import customtkinter as ctk
        from safety_monitor.camera_devices import CameraDevice

        self._gc_enabled = gc.isenabled()
        gc.disable()
        self.addCleanup(self._collect)
        self.root = ctk.CTk()
        self.root.withdraw()
        self.errors = []
        self.root.report_callback_exception = lambda *args: self.errors.append(args[1])
        self.dialog = None
        self.release_events = []
        self.enumerate = Mock(return_value=(
            CameraDevice(index=2, name='Integrated Camera', path='builtin-device', backend=700),
            CameraDevice(index=7, name='Camo', path='camo-device', backend=700),
        ))
        self.on_submit = Mock(return_value=(Mock(), Mock()))
        self._enumeration_patch = patch('safety_monitor.dialogs.list_camera_devices', self.enumerate)
        self._enumeration_patch.start()
        self._activation_patch = patch('safety_monitor.dialogs.CreationDialog._activate', lambda _self: None)
        self._activation_patch.start()
        self.addCleanup(self._cleanup)

    def _collect(self):
        gc.collect()
        if self._gc_enabled:
            gc.enable()

    def _cleanup(self):
        for event in self.release_events:
            event.set()
        if self.dialog is not None and not self.dialog._destroyed:
            self.dialog.destroy()
        for timer in self.root.tk.call('after', 'info'):
            self.root.tk.call('after', 'cancel', timer)
        self.root.destroy()
        self._activation_patch.stop()
        self._enumeration_patch.stop()
        self.root.report_callback_exception = None
        self.dialog = self.root = None

    def pump(self, predicate, timeout=4):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.root.update()
            if self.errors:
                raise self.errors[0]
            if predicate():
                return
            time.sleep(.005)
        self.fail('Camera picker did not finish its background update')

    def open_dialog(self, camera=None, *, wait=True):
        from safety_monitor.dialogs import CameraDialog

        self.dialog = CameraDialog(self.root, self.on_submit, camera=camera)
        self.dialog.save_changes = Mock()
        if wait:
            self.pump(lambda: not self.dialog._jobs.any_running())
        return self.dialog

    def switch_kind(self, kind):
        self.dialog.source_menu._dropdown_callback(kind)

    def choose(self, path):
        label = next(label for label, device in self.dialog._device_choices.items() if device.path == path)
        self.dialog.source_menu._dropdown_callback(label)
        return label

    def gated_enumerator(self):
        started, release = threading.Event(), threading.Event()
        self.release_events.append(release)
        devices = self.enumerate.return_value

        def enumerate_after_release():
            started.set()
            if not release.wait(5):
                raise TimeoutError('Camera picker test did not release discovery')
            return devices

        self.enumerate.side_effect = enumerate_after_release
        return started, release

    def test_selecting_camo_saves_its_device_index_and_fills_empty_name(self):
        import customtkinter as ctk

        dialog = self.open_dialog()
        self.assertIsInstance(dialog.source_menu, ctk.CTkOptionMenu)
        self.assertEqual(dialog.SOURCE_KINDS, ('IP-камера (RTSP)',))
        self.assertNotIn('Видеофайл', dialog.source_menu.cget('values'))
        self.assertFalse(hasattr(dialog, 'browse_button'))
        self.assertIn('Camo', dialog.source_menu.cget('values'))
        self.assertIn('Integrated Camera', dialog.source_menu.cget('values'))
        self.assertNotIn('Камера компьютера', dialog.source_menu.cget('values'))
        self.assertFalse(hasattr(dialog, 'device_menu'))
        self.assertFalse(hasattr(dialog, 'refresh_devices_button'))
        self.choose('camo-device')
        self.assertEqual(dialog.name_entry.get(), 'Camo')
        dialog.submit()
        self.on_submit.assert_called_once_with('Camo', '', 7, 'tcp', True)
        dialog.save_changes.assert_called_once()

    def test_existing_source_and_unsaved_rtsp_address_survive_form_edits(self):
        from safety_monitor.models import Camera

        dialog = self.open_dialog(Camera(name='Entry', source='older-video.avi'))
        dialog.description_entry.insert(0, 'Updated description')
        dialog.submit()
        self.on_submit.assert_called_once_with('Entry', 'Updated description', 'older-video.avi', 'tcp', True)
        self.assertNotIn(dialog.SAVED_SOURCE, dialog.source_menu.cget('values'))
        self.switch_kind(dialog.SOURCE_KINDS[0])
        self.assertEqual(dialog.source_entry.get(), '')
        dialog.source_entry.insert(0, 'rtsp://test.invalid/entry')
        self.choose('camo-device')
        self.switch_kind(dialog.SOURCE_KINDS[0])
        self.assertEqual(dialog.source_entry.get(), 'rtsp://test.invalid/entry')

    def test_duplicate_names_remain_distinct_and_refresh_follows_device_path(self):
        from safety_monitor.camera_devices import CameraDevice

        self.enumerate.return_value = (
            CameraDevice(index=2, name='Camera', path='first-camera', backend=700),
            CameraDevice(index=7, name='Camera', path='second-camera', backend=700),
        )
        dialog = self.open_dialog()
        self.assertEqual(len(dialog._device_choices), 2)
        self.assertEqual(len(set(dialog._device_choices)), 2)
        self.choose('second-camera')
        self.enumerate.return_value = (
            CameraDevice(index=0, name='Camera', path='second-camera', backend=700),
            CameraDevice(index=1, name='Camera', path='first-camera', backend=700),
        )
        dialog._refresh_devices()
        self.pump(lambda: not dialog._jobs.any_running())
        self.assertEqual(dialog._selected_device.path, 'second-camera')
        self.assertEqual(dialog._selected_device.index, 0)
        dialog.submit()
        self.assertEqual(self.on_submit.call_args.args[2], 0)

    def test_removed_selection_does_not_fall_back_to_other_camera_at_same_index(self):
        from safety_monitor.camera_devices import CameraDevice

        dialog = self.open_dialog()
        self.choose('camo-device')
        self.enumerate.return_value = (
            CameraDevice(index=7, name='Different Camera', path='different-camera', backend=700),
        )
        dialog._refresh_devices()
        self.pump(lambda: not dialog._jobs.any_running())
        self.assertIsNone(dialog._selected_device)
        dialog.submit()
        self.on_submit.assert_not_called()

    def test_existing_index_is_selected_without_changing_saved_name(self):
        from safety_monitor.models import Camera

        dialog = self.open_dialog(Camera(name='Entrance', source=7, display_id=1000))
        self.assertEqual(dialog._selected_device.path, 'camo-device')
        self.assertEqual(dialog.name_entry.get(), 'Entrance')
        dialog.submit()
        self.on_submit.assert_called_once_with('Entrance', '', 7, 'tcp', True)

    def test_loading_empty_and_failed_discovery_do_not_save_unselected_device(self):
        from safety_monitor.models import Camera

        started, release = self.gated_enumerator()
        dialog = self.open_dialog(Camera(name='Camera', source=7), wait=False)
        self.assertTrue(started.wait(1))
        dialog.submit()
        self.on_submit.assert_not_called()
        release.set()
        self.pump(lambda: not dialog._jobs.any_running())
        self.enumerate.side_effect = None
        self.enumerate.return_value = ()
        dialog._refresh_devices()
        self.pump(lambda: not dialog._jobs.any_running())
        dialog.submit()
        self.on_submit.assert_not_called()
        self.assertTrue(dialog.hint_label.cget('text'))
        self.enumerate.side_effect = RuntimeError('Discovery unavailable')
        dialog._refresh_devices()
        self.pump(lambda: not dialog._jobs.any_running())
        dialog.submit()
        self.on_submit.assert_not_called()
        self.assertIsNone(dialog._selected_device)
        self.assertNotEqual(dialog.source_menu.cget('state'), 'disabled')

    def test_async_discovery_does_not_replace_new_rtsp_source(self):
        from safety_monitor.models import Camera

        started, release = self.gated_enumerator()
        dialog = self.open_dialog(Camera(name='RTSP Camera', source=7), wait=False)
        self.assertTrue(started.wait(1))
        self.switch_kind(dialog.SOURCE_KINDS[0])
        address = 'rtsp://192.0.2.1/live'
        dialog.source_entry.insert(0, address)
        hint = dialog.hint_label.cget('text')
        # Background local-device discovery must not block other source types.
        self.assertNotEqual(dialog.source_menu.cget('state'), 'disabled')
        dialog.submit()
        self.on_submit.assert_called_once_with('RTSP Camera', '', address, 'tcp', True)
        self.on_submit.reset_mock()
        release.set()
        self.pump(lambda: not dialog._jobs.any_running())
        self.assertEqual(dialog.source_menu.get(), dialog.SOURCE_KINDS[0])
        self.assertEqual(dialog.source_entry.get(), address)
        self.assertEqual(dialog.hint_label.cget('text'), hint)
        dialog.submit()
        self.on_submit.assert_called_once_with('RTSP Camera', '', address, 'tcp', True)

    def test_closing_dialog_ignores_inflight_discovery_result(self):
        started, release = self.gated_enumerator()
        dialog = self.open_dialog(wait=False)
        self.assertTrue(started.wait(1))
        dialog.destroy()
        release.set()
        self.pump(lambda: dialog._jobs._closed)
        self.assertFalse(self.errors)
        self.on_submit.assert_not_called()


if __name__ == '__main__':
    unittest.main()
