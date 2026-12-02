"""Exercise cached-frame rendering without a display or a real camera."""
from types import SimpleNamespace
import os
import unittest
from unittest.mock import Mock, patch

import numpy as np

from safety_monitor.video import VideoPlayerFrame


class RenderChecks(unittest.TestCase):
    @unittest.skipUnless(os.getenv('SAFETY_MONITOR_TEST_UI') == '1', 'Tk display required')
    def test_cached_image_fits_real_viewport_on_zoom_and_remap_without_capture(self):
        import customtkinter as ctk
        from customtkinter.windows.widgets.scaling import ScalingTracker

        previous_scale = ScalingTracker.widget_scaling
        root = ctk.CTk()
        try:
            root.geometry('750x520')
            tile = VideoPlayerFrame(root)
            tile.pack(fill='both', expand=True)
            root.update()
            tile._cached_frame = np.full((360, 640, 3), 125, np.uint8)
            tile._render_current_frame()

            def check_fit():
                # Compare physical Tk pixels (including Windows DPI), not the
                # logical CTkImage size or the analysis render cache.
                name = tile.video_label._label.cget('image')
                width, height = [int(root.tk.call('image', axis, name)) for axis in ('width', 'height')]
                viewport = tile.video_area.winfo_width(), tile.video_area.winfo_height()
                self.assertLessEqual(width, viewport[0])
                self.assertLessEqual(height, viewport[1])
                self.assertGreater(max(width / viewport[0], height / viewport[1]), .95)
                self.assertAlmostEqual(width / height, 16 / 9, delta=.025)

            for zoom in (1.5, .8, 1.25):
                ctk.set_widget_scaling(zoom)
                root.update()
                check_fit()
            tile.set_compact(True, hide_header=True)
            for zoom in (1.5, 1.0):
                ctk.set_widget_scaling(zoom)
                root.update()
                self.assertFalse(tile._header.winfo_ismapped())
                self.assertFalse(tile._footer.winfo_ismapped())
                physical_chrome = tile.winfo_height() - tile.video_area.winfo_height()
                self.assertAlmostEqual(physical_chrome, 2 * tile._get_widget_scaling(), delta=1)
                check_fit()
            tile.set_compact(True)
            root.update()
            self.assertTrue(tile._header.winfo_ismapped())
            self.assertFalse(tile._footer.winfo_ismapped())
            tile.set_compact(False)
            root.update()
            self.assertTrue(tile._footer.winfo_ismapped())
            tile.pack_forget()
            root.update()
            ctk.set_widget_scaling(.9)
            root.update()
            tile.pack(fill='x')
            root.update()
            check_fit()
            self.assertIsNone(tile._after_id)  # No capture tick helped this test.
        finally:
            ctk.set_widget_scaling(previous_scale)
            for pending in root.tk.call('after', 'info'):
                root.tk.call('after', 'cancel', pending)
            root.destroy()

    def test_idle_tiles_stop_polling_and_hidden_rtsp_tiles_keep_polling(self):
        tile = SimpleNamespace(_closed=False, _after_id=None, state='disconnected',
                               camera=SimpleNamespace(source=0), _tick=Mock(), after=Mock(),
                               video_area=SimpleNamespace(winfo_viewable=lambda: False))
        VideoPlayerFrame._schedule_tick(tile)
        tile.state = 'error'
        VideoPlayerFrame._schedule_tick(tile)
        tile.after.assert_not_called()
        tile.camera.source = 'rtsp://camera/stream'
        VideoPlayerFrame._schedule_tick(tile)
        VideoPlayerFrame._schedule_tick(tile)
        tile.after.assert_called_once_with(200, tile._tick)

    def test_native_size_preview_decodes_bgr_even_for_noncontiguous_input(self):
        frame = np.zeros((100, 400, 3), np.uint8)[:, ::2]
        frame[:] = (3, 17, 227)
        tile = self.tile(frame)
        with patch('safety_monitor.video.cv2.resize') as resize, patch('safety_monitor.video.ctk.CTkImage') as image:
            VideoPlayerFrame._render_current_frame(tile)
        resize.assert_not_called()
        self.assertEqual(image.call_args.kwargs['light_image'].getpixel((0, 0)), (227, 17, 3))

    def tile(self, frame):
        return SimpleNamespace(
            _cached_frame=frame, _analysis_sequence=19, _analysis_context=(1, True, 0),
            _get_widget_scaling=lambda: 1,
            video_area=SimpleNamespace(winfo_width=lambda: 204, winfo_height=lambda: 104,
                                       winfo_viewable=lambda: True),
            _last_packet_sequence=123, _last_render_key=None, video_label=Mock(),
        )

    def test_render_uses_annotated_cached_frame_and_preserves_aspect_ratio(self):
        analyzed = np.full((100, 200, 3), 40, dtype=np.uint8)
        tile = self.tile(analyzed)
        with patch('safety_monitor.video.ctk.CTkImage', return_value='test-image') as image:
            VideoPlayerFrame._render_current_frame(tile)
        self.assertEqual(image.call_args.kwargs['size'], (200, 100))
        self.assertTrue(np.all(np.asarray(image.call_args.kwargs['light_image']) == 40))
        self.assertEqual(tile._last_render_key[1], 19)
        self.assertEqual(tile._image, 'test-image')

    def test_unchanged_frame_is_not_redrawn_and_hidden_tile_does_not_render(self):
        tile = self.tile(np.zeros((100, 200, 3), dtype=np.uint8))
        with patch('safety_monitor.video.ctk.CTkImage', return_value='test-image') as image:
            VideoPlayerFrame._render_current_frame(tile)
            VideoPlayerFrame._render_current_frame(tile)
            image.assert_called_once()
            tile.video_area.winfo_viewable = lambda: False
            tile._cached_frame = np.ones((100, 200, 3), dtype=np.uint8)
            VideoPlayerFrame._render_current_frame(tile)
            image.assert_called_once()
