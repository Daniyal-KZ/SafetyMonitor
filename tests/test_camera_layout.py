"""Geometry and paging contracts for the fixed surveillance wall."""

import itertools
import unittest

from safety_monitor.camera_layout import page_capacity, tile_rectangles


class CameraLayoutTests(unittest.TestCase):
    def test_auto_capacity_and_fixed_capacity_keep_predictable_pages(self):
        for count, expected in ((0, 1), (1, 1), (2, 2), (3, 4), (4, 4),
                                (5, 9), (9, 9), (10, 9), (25, 9)):
            self.assertEqual(page_capacity(count, 'auto'), expected)
        for count, capacity in itertools.product((0, 1, 2, 12), (1, 2, 4, 9)):
            self.assertEqual(page_capacity(count, str(capacity)), capacity)

    def test_all_layouts_fit_centered_without_overlap_or_video_distortion(self):
        for (width, height), capacity in itertools.product(
                ((400, 240), (900, 600), (1600, 800), (450, 850)), (1, 2, 4, 9)):
            with self.subTest(size=(width, height), capacity=capacity):
                chrome = 32 if capacity == 9 else 52
                rectangles = tile_rectangles(width, height, capacity, chrome)
                self.assertEqual(len(rectangles), capacity)
                for x, y, w, h in rectangles:
                    self.assertGreaterEqual(x, 0)
                    self.assertGreaterEqual(y, 0)
                    self.assertLessEqual(x + w, width + 1)
                    self.assertLessEqual(y + h, height + 1)
                    self.assertAlmostEqual(h - chrome, (w - 2) * 9 / 16, delta=1)
                for first, second in itertools.combinations(rectangles, 2):
                    x, y, w, h = first
                    a, b, c, d = second
                    self.assertTrue(x + w <= a or a + c <= x or y + h <= b or b + d <= y)
                left = min(rect[0] for rect in rectangles)
                right = max(rect[0] + rect[2] for rect in rectangles)
                top = min(rect[1] for rect in rectangles)
                bottom = max(rect[1] + rect[3] for rect in rectangles)
                self.assertAlmostEqual(left, width - right, delta=1)
                self.assertAlmostEqual(top, height - bottom, delta=1)

    def test_two_cameras_stack_only_when_it_gives_larger_video(self):
        landscape = tile_rectangles(1000, 400, 2)
        portrait = tile_rectangles(400, 1000, 2)
        self.assertEqual(landscape[0][1], landscape[1][1])
        self.assertNotEqual(landscape[0][0], landscape[1][0])
        self.assertEqual(portrait[0][0], portrait[1][0])
        self.assertNotEqual(portrait[0][1], portrait[1][1])

    def test_single_camera_does_not_grow_unbounded_on_large_screens(self):
        (x, y, width, height), = tile_rectangles(3840, 2160, 1)
        self.assertLessEqual(width, 962)
        self.assertGreater(x, 0)
        self.assertGreater(y, 0)
        self.assertAlmostEqual(height - 52, (width - 2) * 9 / 16, delta=1)
