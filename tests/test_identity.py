import unittest
from unittest.mock import Mock, patch

import numpy as np

from safety_monitor.identity import TrackIdentityResolver, _numbers
from safety_monitor import identity
from safety_monitor.ppe import Track


def reading(number="1234", confidence=.98):
    return [([(8, 12), (88, 12), (88, 36), (8, 36)], number, confidence)]


class IdentityTests(unittest.TestCase):

    def test_missing_rapidocr_uses_existing_easyocr_without_downloading(self):
        with (patch.object(identity, '_READER', None),
              patch.object(identity, '_LOAD_ERROR', None),
              patch.object(identity, '_RapidReader', side_effect=ImportError()),
              patch.object(identity, '_EasyReader') as legacy):
            self.assertIs(identity.prepare_ocr(), legacy.return_value)
            self.assertIs(identity.prepare_ocr(), legacy.return_value)
        legacy.assert_called_once_with(False)

    def setUp(self):
        self.frame = np.zeros((500, 800, 3), dtype=np.uint8)
        self.person = Track(1, (50, 30, 250, 470), 0)
        self.reader = Mock(return_value=reading())
        self.resolver = TrackIdentityResolver(self.reader)

    def step(self, when, tracks=None, roster=(1234, 5678), frame=None):
        return self.resolver.step(self.frame if frame is None else frame,
                                  [self.person] if tracks is None else tracks, roster, when)

    def confirm(self):
        self.assertEqual(self.step(0), {})
        self.assertEqual(self.step(.8), {})
        self.assertEqual(self.step(1.6), {1: 1234})

    def test_three_independent_frames_are_required(self):
        self.assertEqual(self.step(0), {})
        for _ in range(10):
            self.assertEqual(self.step(0), {})
        self.assertEqual(self.reader.call_count, 1)
        self.assertEqual(self.step(.8), {})
        self.assertEqual(self.step(1.6), {1: 1234})

    def test_badge_1000_with_measured_ocr_confidence_requires_three_frames_and_roster(self):
        self.reader.return_value = reading("1000", .7898)
        self.assertEqual(self.step(0, roster=(1000,)), {})
        self.assertEqual(self.step(0, roster=(1000,)), {})
        self.assertEqual(self.step(.8, roster=(1000,)), {})
        self.assertEqual(self.step(1.6, roster=(1000,)), {1: 1000})
        self.resolver = TrackIdentityResolver(self.reader)
        for moment in (0, .8, 1.6, 2.4):
            self.assertEqual(self.step(moment, roster=(1234,)), {})

    def test_known_roster_does_not_fix_partial_or_ambiguous_ocr(self):
        for results in (reading("123"), reading("12345"), reading("I234"), reading("１２３４"),
                        reading("1234", .69), reading("9999"), reading() + reading("9999")):
            with self.subTest(results=results):
                self.reader.return_value = results
                self.resolver = TrackIdentityResolver(self.reader)
                for time in (0, .8, 1.6, 2.4):
                    self.assertEqual(self.step(time), {})

    def test_conflicting_number_clears_identity_and_needs_three_new_readings(self):
        self.confirm()
        self.reader.return_value = reading("5678")
        self.assertEqual(self.step(2.4), {})
        self.assertEqual(self.step(3.2), {})
        self.assertEqual(self.step(4), {1: 5678})

    def test_stable_badge_is_rechecked_and_recovers_fast_cadence_after_a_change(self):
        self.confirm()
        self.assertEqual(self.step(2.4), {1: 1234})
        self.reader.return_value = reading("5678")
        with patch.object(identity, "_crop", wraps=identity._crop) as crop:
            for t in (2.7, 3, 3.3, 3.6):
                self.assertEqual(self.step(t), {1: 1234})
            self.assertEqual(crop.call_count, 0)
            self.assertEqual(self.reader.call_count, 4)
            self.assertEqual(self.step(4.5), {})
        self.assertEqual(self.step(5.3), {})
        self.assertEqual(self.step(6.1), {1: 5678})

    def test_foreign_worker_number_clears_existing_identity(self):
        self.confirm()
        self.reader.return_value = reading("9999")
        self.assertEqual(self.step(2.4), {})

    def test_overlap_immediately_clears_both_tracks_then_reconfirms(self):
        self.confirm()
        other = Track(2, (200, 50, 400, 450), 2)
        before = self.reader.call_count
        self.assertEqual(self.step(2.4, [self.person, other]), {})
        self.assertEqual(self.reader.call_count, before)
        self.assertEqual(self.step(3.2), {})
        self.assertEqual(self.step(4), {})
        self.assertEqual(self.step(4.8), {1: 1234})

    def test_duplicate_badge_on_two_people_is_not_assigned_to_either(self):
        other = Track(2, (450, 30, 650, 470), 0)
        for moment in (0, .8, 1.6, 2.4):
            self.assertEqual(self.step(moment, [self.person, other]), {})
        self.assertEqual(self.step(3.2), {})
        self.assertEqual(self.step(4), {})
        self.assertEqual(self.step(4.8), {})
        self.assertEqual(self.step(5.6), {1: 1234})

    def test_id_is_not_transferred_to_recreated_track_or_after_gap(self):
        self.confirm()
        self.person = Track(1, self.person.box, 2.4)
        self.assertEqual(self.step(2.4), {})
        self.assertEqual(self.step(3.2), {})
        self.assertEqual(self.step(4), {1: 1234})
        self.assertEqual(self.step(6), {})
        self.assertEqual(self.step(6.8), {})
        self.assertEqual(self.step(7.6), {1: 1234})

    def test_one_missing_frame_requires_new_identity_even_when_tracker_reuses_object(self):
        self.confirm()
        self.assertEqual(self.step(1.8, tracks=[]), {})
        self.reader.return_value = reading("5678")
        self.assertEqual(self.step(2), {})
        self.assertEqual(self.step(2.8), {})
        self.assertEqual(self.step(3.6), {1: 5678})

    def test_roster_changes_invalidate_previous_evidence(self):
        self.confirm()
        self.assertEqual(self.step(2.4, roster=(5678,)), {})
        self.assertEqual(self.step(3.2, roster=(1234, 5678)), {})
        self.assertEqual(self.step(4), {})
        self.assertEqual(self.step(4.8), {1: 1234})

    def test_confirmed_id_survives_hidden_badge_while_person_stays_visible(self):
        self.confirm()
        self.reader.return_value = []
        for moment in range(3, 42):
            self.assertEqual(self.step(moment), {1: 1234})

    def test_unconfirmed_votes_expire_when_badge_is_hidden(self):
        self.assertEqual(self.step(0), {})
        self.assertEqual(self.step(.8), {})
        self.reader.return_value = []
        for moment in range(2, 9):
            self.assertEqual(self.step(moment), {})
        self.reader.return_value = reading()
        self.assertEqual(self.step(9), {})
        self.assertEqual(self.step(10), {})
        self.assertEqual(self.step(11), {1: 1234})

    def test_new_badge_clears_confirmed_identity_after_old_votes_expire(self):
        self.confirm()
        self.reader.return_value = []
        for moment in range(3, 10):
            self.assertEqual(self.step(moment), {1: 1234})
        self.reader.return_value = reading("5678")
        self.assertEqual(self.step(10), {})
        self.assertEqual(self.step(11), {})
        self.assertEqual(self.step(12), {1: 5678})

    def test_duplicate_badge_conflicts_with_retained_identity_without_recent_votes(self):
        self.confirm()
        self.reader.return_value = []
        for moment in range(3, 10):
            self.assertEqual(self.step(moment), {1: 1234})
        other = Track(2, (450, 30, 650, 470), 10)
        # New track reads the retained badge; original track still cannot see it.
        self.reader.side_effect = [reading(), []]
        self.assertEqual(self.step(10, tracks=[self.person, other]), {})

    def test_failure_clears_identity_and_throttles_retries(self):
        self.confirm()
        self.reader.side_effect = ModuleNotFoundError("easyocr")
        self.assertEqual(self.step(2.4), {})
        self.assertEqual(self.resolver.status, "ID: OCR не установлен")
        calls = self.reader.call_count
        for moment in (3.2, 4, 4.8):
            self.assertEqual(self.step(moment), {})
        self.assertEqual(self.reader.call_count, calls)
        self.reader.side_effect = None
        self.assertEqual(self.step(63), {})
        self.assertEqual(self.reader.call_count, calls + 1)

    def test_standalone_ppe_or_empty_roster_never_calls_ocr(self):
        head = Track(2, (40, 20, 150, 140), 0, kind="NO HELMET")
        self.assertEqual(self.step(0, tracks=[head]), {})
        self.assertEqual(self.step(.8, roster=()), {})
        self.reader.assert_not_called()

    def test_ocr_work_and_crop_memory_are_bounded_and_fair(self):
        self.resolver = TrackIdentityResolver(self.reader, max_tracks=4, crops_per_step=2)
        frame = np.zeros((500, 1600, 3), dtype=np.uint8)
        tracks = [Track(i + 1, (i * 150 + 10, 20, i * 150 + 120, 480), 0) for i in range(8)]
        self.step(0, tracks, frame=frame)
        self.assertEqual(self.reader.call_count, 2)
        self.step(.3, tracks, frame=frame)
        self.assertEqual(self.reader.call_count, 4)
        self.assertEqual(len(self.resolver._states), 4)
        self.assertTrue(all(state.last_read >= 0 for state in self.resolver._states.values()))
        for moment in (.6, .9, 1.2, 1.5, 1.8, 2.1):
            before = self.reader.call_count
            self.step(moment, tracks, frame=frame)
            self.assertLessEqual(self.reader.call_count - before, 2)
            self.assertTrue(all(len(state.samples) <= 3 for state in self.resolver._states.values()))

    def test_sharp_buffered_crop_is_used_once(self):
        with patch("safety_monitor.identity._crop") as crop:
            crop.side_effect = [(np.full((100, 100, 3), value, dtype=np.uint8), quality)
                                for value, quality in ((1, 1), (2, 100), (3, 1), (4, 1), (5, 1))]
            self.step(0)
            self.step(.3)
            self.step(.6)
            self.step(.9)
            self.assertEqual(int(self.reader.call_args.args[0][0, 0, 0]), 2)
            self.step(1.7)
            self.assertNotEqual(int(self.reader.call_args.args[0][0, 0, 0]), 2)
            self.assertEqual(self.reader.call_count, 3)

    def test_out_of_order_frames_do_not_change_current_identity(self):
        self.confirm()
        self.reader.return_value = reading("5678")
        self.assertEqual(self.step(.4), {})
        self.assertEqual(self.reader.call_count, 3)
        self.assertEqual(self.step(1.7), {1: 1234})

    def test_invalid_ocr_geometry_and_confidence_are_rejected(self):
        results = reading("1234", float("nan")) + [
            ([(1, 1), (200, 1), (200, 50), (1, 50)], "1234", .99),
            ([(1, 1), (90, 1), (90, 5), (1, 5)], "1234", .99),
            ([(1, 1)], "1234", .99),
            (None, "1234", .99),
        ]
        self.assertEqual(_numbers(results, (100, 100, 3), .8), set())


if __name__ == "__main__":
    unittest.main()
