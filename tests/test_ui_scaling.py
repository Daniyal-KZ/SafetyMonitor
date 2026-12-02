"""Opt-in, database-free desktop regressions for saved interface scaling.

Run with SAFETY_MONITOR_TEST_UI=1; every application window remains withdrawn.
"""

import copy
import gc
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tests.test_models import TestStore


class PreferenceStore(TestStore):
    can_manage = True
    revision = 0

    def fork(self):
        return copy.deepcopy(self)

    def adopt(self, other):
        self.settings = dict(other.settings)
        self.snapshot = copy.deepcopy(other.snapshot)


@unittest.skipUnless(os.getenv('SAFETY_MONITOR_TEST_UI') == '1', 'Desktop scaling test is opt-in')
class InterfaceScalingTests(unittest.TestCase):
    def test_fast_tab_switch_keeps_last_selected_camera_view_mapped(self):
        import customtkinter as ctk
        from safety_monitor.theme import tabview

        root = ctk.CTk()
        try:
            root.attributes('-alpha', 0)
            tabs = tabview(root)
            tabs.pack(fill='both', expand=True)
            preview = tabs.add('Наблюдение')
            table = tabs.add('Камеры')
            root.update()
            tabs.set('Камеры')
            tabs.set('Наблюдение')
            root.after(200, root.quit)
            root.mainloop()
            self.assertTrue(preview.winfo_viewable())
            self.assertFalse(table.winfo_viewable())
        finally:
            for pending in root.tk.call('after', 'info'):
                root.tk.call('after', 'cancel', pending)
            root.destroy()

    def test_live_scaling_save_failure_dialog_cancel_and_logout(self):
        import customtkinter as ctk
        from tkinter import Wm, ttk
        from safety_monitor.app import App
        from safety_monitor.dialogs import ApplicationSettingsDialog
        from safety_monitor.models import UI_SCALE_VALUES

        was_enabled = gc.isenabled()
        gc.disable()
        root = None
        database = Mock()
        database.user.return_value = SimpleNamespace(is_admin=True, display_name='UI test')
        recorder = Mock(last_error='')
        store = PreferenceStore()
        errors = []
        try:
            with patch('safety_monitor.app.EventRecorder', return_value=recorder):
                root = App(database=database)
                root.withdraw()
                root.report_callback_exception = lambda *args: errors.append(args[1])
                root.start_session(('test-token', store))
            root.update_idletasks()

            def pump(predicate, timeout=5):
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    root.update()
                    if errors:
                        raise errors[0]
                    if predicate():
                        return
                    time.sleep(.01)
                self.fail('Interface scaling did not finish')

            def save_scale(scale):
                root.set_ui_scale(scale)
                pump(lambda: not getattr(root.screen, '_busy', False))
                self.assertEqual(root.store.settings['ui_scale'], scale)
                self.assertEqual(root._scale_var.get(), scale)

            table = root.screen.camera_table
            original_width = table.column('id', 'width')
            original_rows = root.style.lookup('Camera.Treeview', 'rowheight')
            original_control_scale = root.screen.add_button._get_widget_scaling()
            original_window_scale = root._get_window_scaling()
            size_limits = Wm.wm_minsize(root), Wm.wm_maxsize(root)
            for scale in UI_SCALE_VALUES:
                save_scale(scale)
                self.assertAlmostEqual(root.screen.add_button._get_widget_scaling(),
                                       original_control_scale * scale / 100)
                self.assertEqual(int(root.style.lookup('Camera.Treeview', 'rowheight')),
                                 round(34 * original_window_scale * scale / 100))
                self.assertEqual(root._get_window_scaling(), original_window_scale)
                self.assertEqual((Wm.wm_minsize(root), Wm.wm_maxsize(root)), size_limits)
            self.assertGreater(table.column('id', 'width'), original_width)
            self.assertGreater(int(root.style.lookup('Camera.Treeview', 'rowheight')), int(original_rows))

            root.change_ui_scale(1)
            self.assertFalse(getattr(root.screen, '_busy', False))
            self.assertEqual(store.settings['ui_scale'], max(UI_SCALE_VALUES))
            save_scale(min(UI_SCALE_VALUES))
            root.change_ui_scale(-1)
            self.assertFalse(getattr(root.screen, '_busy', False))
            self.assertEqual(store.settings['ui_scale'], min(UI_SCALE_VALUES))
            root.change_ui_scale(0)
            pump(lambda: not getattr(root.screen, '_busy', False))
            self.assertEqual(store.settings['ui_scale'], 100)

            # A table opened after changing scale must inherit the current zoom.
            save_scale(150)
            late_table = ttk.Treeview(root, columns=('id',), style='Camera.Treeview')
            late_table.column('id', width=80, minwidth=40)
            late_table.event_generate('<Map>')
            self.assertEqual(late_table.column('id', 'width'), round(80 * original_window_scale * 1.5))
            late_table.destroy()

            store.fail_save = True
            with patch('safety_monitor.app.messagebox.showerror') as message:
                root._scale_var.set(90)
                root.set_ui_scale(90)
                pump(lambda: not getattr(root.screen, '_busy', False))
                message.assert_called_once()
            self.assertEqual(store.settings['ui_scale'], 150)
            self.assertEqual(root._scale_var.get(), 150)
            self.assertAlmostEqual(root.screen.add_button._get_widget_scaling(), original_control_scale * 1.5)
            store.fail_save = False

            # Neither blocked shortcuts nor cancelled preferences change zoom.
            with patch.object(root, 'grab_current', return_value=object()):
                root.set_ui_scale(80)
            self.assertEqual(store.settings['ui_scale'], 150)
            with patch('safety_monitor.dialogs.CreationDialog._activate'):
                dialog = ApplicationSettingsDialog(root.screen, store, root.screen.apply_settings)
                dialog.withdraw()
                dialog.zoom_menu.set('90%')
                dialog.destroy()
            self.assertEqual(store.settings['ui_scale'], 150)

            with patch('safety_monitor.dialogs.CreationDialog._activate'):
                dialog = ApplicationSettingsDialog(root.screen, store, root.screen.apply_settings)
                dialog.withdraw()
                dialog.zoom_menu.set('110%')
                dialog.submit()
                pump(lambda: not getattr(root.screen, '_busy', False))
                self.assertFalse(dialog.winfo_exists())
            self.assertEqual(store.settings['ui_scale'], 110)
            self.assertAlmostEqual(root.screen.add_button._get_widget_scaling(), original_control_scale * 1.1)

            root.logout()
            self.assertIsNone(root.store)
            self.assertEqual(root._ui_scale, 100)
            self.assertEqual(ctk.get_appearance_mode(), 'Light')
            self.assertAlmostEqual(root.login_frame.username._get_widget_scaling(), original_control_scale)
            database.logout.assert_called_once_with('test-token')
            self.assertEqual(errors, [])
        finally:
            if root is not None:
                for after_id in root.tk.call('after', 'info'):
                    root.tk.call('after', 'cancel', after_id)
                root.close()
            gc.collect()
            if was_enabled:
                gc.enable()
