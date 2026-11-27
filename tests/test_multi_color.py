"""
35단계: 여러 색 공 함께 인식 · 색마다 공 크기 보정 · 검출 색 삭제 테스트.
"""

import unittest
from unittest import mock

import cv2
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from src.config import load_settings
from src.detector import BallDetector, detect_profile_keys, profiles_from_settings
from tests.base import EngineTestCase, qt_app

MAGENTA = {"name": "자홍", "hsv_lower": [140, 80, 80], "hsv_upper": [170, 255, 255],
           "min_area": 200, "max_area": 8000, "min_circularity": 0.7}
ORANGE = {"name": "주황", "hsv_lower": [5, 120, 120], "hsv_upper": [25, 255, 255],
          "min_area": 200, "max_area": 8000, "min_circularity": 0.7}


def scene(balls):
    """회색 바닥에 색 공(원)들을 그린다. balls = [((x, y), BGR색), ...]"""
    frame = np.full((400, 600, 3), (60, 60, 60), dtype=np.uint8)
    for center, color in balls:
        cv2.circle(frame, center, 18, color, -1)
    return frame


FRAME = scene([((150, 200), (255, 0, 255)), ((450, 200), (0, 128, 255))])


class DetectorMultiColorTests(unittest.TestCase):
    def detector(self, detect_profiles, orange=ORANGE, ball=None):
        settings = {"active_profile": "m", "profiles": {"m": MAGENTA, "o": orange}, "detect_profiles": detect_profiles}
        return BallDetector(settings, ball=ball or {})

    def test_only_selected_color_is_found(self):
        found = self.detector(["m"]).detect(FRAME, prefer=(450, 200))
        self.assertEqual((found.x, found.profile), (150, "m"))  # 주황 공은 안 찾는다

    def test_all_registered_colors_are_found(self):
        detector = self.detector(["m", "o"])
        near_orange = detector.detect(FRAME, prefer=(450, 200))
        self.assertEqual((near_orange.x, near_orange.profile), (450, "o"))
        near_magenta = detector.detect(FRAME, prefer=(150, 200))
        self.assertEqual(near_magenta.profile, "m")
        # 고정 물체 수집용 목록에도 두 색이 모두 나온다
        blobs = detector.find_blobs(FRAME)
        self.assertEqual({b.profile for b in blobs if b.accepted}, {"m", "o"})
        # 컵 확인용 덩어리 찾기도 두 색 모두
        self.assertIsNotNone(detector.blob_around(FRAME, (450, 200), 40))

    def test_each_color_has_own_size_scale(self):
        area = np.pi * 18 * 18
        half = lambda _x, _y: area / 2  # noqa: E731 - 계산한 공 크기가 실제의 절반 (빛 번짐 흉내)
        plain = self.detector(["o"]).detect(FRAME, expected_area=half)
        self.assertIsNone(plain)  # x2.0 -> 크기가 안 맞아 걸러짐
        scaled = self.detector(["o"], orange={**ORANGE, "area_scale": 2.0}).detect(FRAME, expected_area=half)
        self.assertIsNotNone(scaled)
        # 기본 배율(ball.area_scale)이 이미 2.0이면, 프로필 배율 2.0은 '기본 대비 1배'다
        both = self.detector(["o"], orange={**ORANGE, "area_scale": 2.0}, ball={"area_scale": 2.0})
        self.assertIsNone(both.detect(FRAME, expected_area=half))


class ProfileListHelperTests(unittest.TestCase):
    def test_deleted_default_profile_stays_deleted(self):
        profiles = profiles_from_settings({"deleted_profiles": ["practice"]})
        self.assertNotIn("practice", profiles)
        self.assertIn("real", profiles)

    def test_detect_keys_fallback_to_active(self):
        profiles = {"a": {}, "b": {}}
        self.assertEqual(detect_profile_keys({"detect_profiles": ["b", "x"]}, profiles), ["b"])
        self.assertEqual(detect_profile_keys({"detect_profiles": [], "active_profile": "a"}, profiles), ["a"])
        self.assertEqual(detect_profile_keys({"active_profile": "zzz"}, profiles), ["a"])


class EngineProfileTests(EngineTestCase):
    def test_set_detect_profiles_and_delete(self):
        used = self.engine.set_detect_profiles(["test", "real"])
        self.assertEqual(used, ["test", "real"])
        self.assertEqual(self.engine.detector.profile_keys, ["test", "real"])
        self.assertEqual(self.engine.delete_profile("real"), "OK")
        _active, profiles = self.engine.profiles()
        self.assertNotIn("real", profiles)  # 기본 프로필이어도 다시 생기지 않는다
        self.assertEqual(self.engine.detect_profiles(), ["test"])
        self.assertIn("real", load_settings()["detection"]["deleted_profiles"])
        self.assertEqual(self.engine.delete_profile("없는것"), "unknown_profile")

    def test_cannot_delete_last_profile(self):
        for key in ("practice", "real", "practice_lime"):
            self.assertEqual(self.engine.delete_profile(key), "OK")
        self.assertEqual(self.engine.delete_profile("test"), "last_profile")

    def test_delete_active_switches_active(self):
        self.assertEqual(self.engine.delete_profile("test"), "OK")
        active, profiles = self.engine.profiles()
        self.assertIn(active, profiles)
        self.assertNotEqual(active, "test")

    def test_empty_detect_list_uses_active(self):
        self.assertEqual(self.engine.set_detect_profiles([]), ["test"])


class DialogTests(EngineTestCase):
    def setUp(self):
        super().setUp()
        from src.ui.main_window import MainWindow

        self.window = MainWindow(self.engine)
        self.engine.set_detect_profiles(["test"])

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        qt_app.processEvents()
        super().tearDown()

    def test_tuning_dialog_checkbox_and_delete(self):
        self.window._open_tuning_dialog()
        dialog = self.window.tuning_dialog
        dialog._select_profile_in_combo("real")
        dialog._on_profile_selected(dialog.profile_combo.currentIndex())
        self.assertFalse(dialog.detect_checkbox.isChecked())
        dialog.detect_checkbox.setChecked(True)  # 분홍 공도 인식
        self.assertEqual(self.engine.detect_profiles(), ["test", "real"])
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            dialog._on_delete_clicked()
        _active, profiles = self.engine.profiles()
        self.assertNotIn("real", profiles)
        self.assertEqual(dialog.profile_combo.findData("real"), -1)
        self.assertEqual(self.engine.detect_profiles(), ["test"])

    def test_new_saved_color_is_used_automatically(self):
        self.window._open_tuning_dialog()
        dialog = self.window.tuning_dialog
        dialog.profile_combo.setEditText("주황 공")
        dialog._on_save_clicked()
        self.assertIn("주황 공", self.engine.detect_profiles())
        self.assertIn("test", self.engine.detect_profiles())

    def test_settings_dialog_checkboxes(self):
        self.window._open_settings_dialog()
        dialog = self.window.settings_dialog
        items = {dialog.profile_list.item(i).data(Qt.UserRole): dialog.profile_list.item(i)
                 for i in range(dialog.profile_list.count())}
        self.assertEqual(items["test"].checkState(), Qt.Checked)
        self.assertEqual(items["real"].checkState(), Qt.Unchecked)
        items["real"].setCheckState(Qt.Checked)
        self.assertEqual(load_settings()["detection"]["detect_profiles"], ["test", "real"])
        # 마지막 하나는 끌 수 없다
        items["real"].setCheckState(Qt.Unchecked)
        with mock.patch.object(QMessageBox, "information"):
            items["test"].setCheckState(Qt.Unchecked)
        self.assertEqual(items["test"].checkState(), Qt.Checked)
        self.assertEqual(load_settings()["detection"]["detect_profiles"], ["test"])


if __name__ == "__main__":
    unittest.main()
