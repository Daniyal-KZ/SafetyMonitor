"""Device enumeration preserves the capture backend's actual index mapping."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cv2

from safety_monitor.camera_devices import camera_backend, list_camera_devices


class CameraDeviceTests(unittest.TestCase):
    def devices(self, rows):
        with patch('safety_monitor.camera_devices.platform.system', return_value='Windows'), \
             patch('safety_monitor.camera_devices._enumerate', return_value=rows) as enumerate_devices, \
             patch('safety_monitor.camera_devices.cv2.VideoCapture') as capture:
            result = list_camera_devices()
            enumerate_devices.assert_called_once_with(cv2.CAP_DSHOW)
            capture.assert_not_called()
            return result

    def test_virtual_camera_keeps_directshow_index_not_alphabetical_position(self):
        rows = [SimpleNamespace(index=3, name='Camo', path='virtual-path', backend=cv2.CAP_DSHOW),
                SimpleNamespace(index=0, name='Integrated Camera', path='usb-path', backend=cv2.CAP_DSHOW)]
        devices = self.devices(rows)
        self.assertEqual([(device.index, device.name, device.path) for device in devices],
                         [(0, 'Integrated Camera', 'usb-path'), (3, 'Camo', 'virtual-path')])

    def test_empty_list_means_no_devices_not_a_guessed_camera_zero(self):
        self.assertEqual(self.devices([]), ())

    def test_duplicate_names_remain_separate_devices(self):
        devices = self.devices([SimpleNamespace(index=0, name='USB Camera', path='one'),
                                SimpleNamespace(index=2, name='USB Camera', path='two')])
        self.assertEqual([device.index for device in devices], [0, 2])

    def test_invalid_and_duplicate_indices_and_mixed_backends_are_ignored(self):
        devices = self.devices([SimpleNamespace(index=-1, name='Negative'),
                                SimpleNamespace(index=True, name='Boolean'),
                                SimpleNamespace(index='1', name='String'),
                                SimpleNamespace(index=0, name='  Camo  ', path=None),
                                SimpleNamespace(index=0, name='Repeated'),
                                SimpleNamespace(index=1, name='Other backend', backend=cv2.CAP_MSMF),
                                SimpleNamespace(index=2, name=None)])
        self.assertEqual([(device.index, device.name, device.path) for device in devices],
                         [(0, 'Camo', ''), (2, 'Камера 3', '')])

    def test_backend_failure_does_not_return_a_fake_empty_result(self):
        with patch('safety_monitor.camera_devices.platform.system', return_value='Windows'), \
             patch('safety_monitor.camera_devices._enumerate', side_effect=OSError('driver failed')):
            with self.assertRaisesRegex(RuntimeError, 'Не удалось получить список камер'):
                list_camera_devices()

    def test_platform_backend_is_explicit_and_unknown_system_is_unsupported(self):
        for system, backend in (('Windows', cv2.CAP_DSHOW), ('Linux', cv2.CAP_V4L2),
                                ('Darwin', cv2.CAP_AVFOUNDATION)):
            with self.subTest(system=system), patch('safety_monitor.camera_devices.platform.system', return_value=system):
                self.assertEqual(camera_backend(), backend)
        with patch('safety_monitor.camera_devices.platform.system', return_value='Other'):
            with self.assertRaisesRegex(RuntimeError, 'недоступен'):
                camera_backend()


if __name__ == '__main__':
    unittest.main()
