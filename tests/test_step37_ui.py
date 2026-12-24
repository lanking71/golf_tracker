"""
37단계: 고정 물체 자동 수집 끄기·모두 지우기 · 회전 버튼 · 설정창 스크롤 · 깨끗한 화면(평균) · 돋보기 개선 테스트.
"""

import unittest
from unittest import mock

import numpy as np
from PySide6.QtWidgets import QMessageBox, QScrollArea

from src.config import load_settings
from src.static_objects import StaticObject, hole_numbers_mm
from src.tracker import TrackerState
from src.ui.main_window import MAGNIFIER_SIZE, VIEW_CAMERA, MainWindow, _draw_magnifier_cross, _enhance_for_magnifier
from tests.base import EngineTestCase, qt_app
from tests.fake_camera import MAT_CORNERS


class AutoScanOffTests(EngineTestCase):
    settings_overrides = {"static": {"auto_scan": False}}

    def test_calibration_does_not_start_scan(self):
        self.step()
        self.assertEqual(self.engine.align_corners([list(c) for c in MAT_CORNERS]), "OK")
        self.assertFalse(self.engine.static_scan_active)  # 예전에는 캘리브레이션 직후 자동 수집
        # 메뉴의 수동 수집은 된다
        self.engine.tracker.state = TrackerState.READY
        self.assertTrue(self.engine.rescan_static_objects())
        self.assertTrue(self.engine.static_scan_active)


class ClearStaticTests(EngineTestCase):
    def test_clear_keeps_manual_holes(self):
        self.step()
        self.assertEqual(self.engine.align_corners([list(c) for c in MAT_CORNERS]), "OK")
        self.engine.static_collector.cancel()
        self.engine.static_objects.objects = [StaticObject(500, 300, 15, 700.0)]
        self.engine.set_manual_holes([(2000, 1000), (3000, 1000)])
        removed = self.engine.clear_static_objects()
        self.assertEqual(removed, 1)
        self.assertEqual(len(self.engine.static_objects.holes()), 2)
        self.assertEqual(load_settings()["static_objects"]["objects"], [])
        self.assertEqual(len(load_settings()["hole"]["positions_mm"]), 2)

    def test_hole_numbers_mm(self):
        # 위 줄 왼쪽부터, 같은 높이(50mm 이내)는 왼쪽 -> 오른쪽
        self.assertEqual(hole_numbers_mm([(3000, 1500), (1000, 1520), (2000, 300)]), [3, 2, 1])


class MagnifierCrossTests(unittest.TestCase):
    def test_thick_red_lines_with_dark_edge_and_open_center(self):
        image = np.full((240, 240, 3), 200, np.uint8)
        _draw_magnifier_cross(image)
        red, dark, plain = [0, 0, 255], [0, 0, 0], [200, 200, 200]
        want = [plain, dark, red, red, red, dark, plain]
        for near, far in ((0, 111), (129, 239)):
            for at in (near, far):
                self.assertEqual(image[at, 117:124].tolist(), want)  # 세로선을 가로로 자른 모습
                self.assertEqual(image[117:124, at].tolist(), want)  # 가로선을 세로로 자른 모습
        self.assertTrue((image[114:127, 114:127] == 200).all())  # 가운데는 예전처럼 비어 있다


class WindowTests(EngineTestCase):
    def setUp(self):
        super().setUp()
        self.window = MainWindow(self.engine)
        self.window.resize(1300, 850)
        self.window.show()
        self.window._set_view_mode(VIEW_CAMERA)

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        qt_app.processEvents()
        super().tearDown()

    def test_no_static_scan_button_and_menu_items(self):
        self.assertFalse(hasattr(self.window, "static_scan_button"))
        from PySide6.QtGui import QAction

        texts = [action.text() for action in self.window.findChildren(QAction)]
        self.assertIn("고정 물체 다시 찾기 (고급)", texts)
        self.assertIn("고정 물체 모두 지우기 (홀컵 제외)", texts)

    def test_rotate_button_toggles(self):
        self.window._open_settings_dialog()
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.window._on_rotate_button()
        self.assertEqual(self.engine.preprocessor.rotate, 180)
        self.assertEqual(load_settings()["camera"]["rotate"], 180)
        self.assertTrue(self.window.settings_dialog.rotate_checkbox.isChecked())  # 설정창도 맞춰짐
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.window._on_rotate_button()
        self.assertEqual(self.engine.preprocessor.rotate, 0)
        # '아니요'면 그대로
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            self.window._on_rotate_button()
        self.assertEqual(self.engine.preprocessor.rotate, 0)

    def test_rotate_button_works_without_settings_dialog(self):
        self.assertIsNone(self.window.settings_dialog)
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.window._on_rotate_button()
        self.assertEqual(self.engine.preprocessor.rotate, 180)

    def test_settings_dialog_scrolls(self):
        self.window._open_settings_dialog()
        dialog = self.window.settings_dialog
        self.assertIsInstance(dialog.scroll_area, QScrollArea)
        # 섹션들은 스크롤 안, '닫기'는 밖(항상 보임)
        self.assertTrue(dialog.scroll_area.widget().isAncestorOf(dialog.profile_list))
        self.assertTrue(dialog.scroll_area.widget().isAncestorOf(dialog.zone_size_input))

    def test_clean_view_averages_only_while_calibrating(self):
        window = self.window
        frame_a = np.zeros((10, 10, 3), dtype=np.uint8)
        frame_b = np.full((10, 10, 3), 200, dtype=np.uint8)
        self.assertIs(window._clean_view_frame(frame_a), frame_a)  # 평소에는 원본 그대로
        self.engine.tracker.state = TrackerState.CALIBRATING
        window._clean_view_frame(frame_a)
        mixed = window._clean_view_frame(frame_b)
        self.assertTrue(0 < int(mixed[0, 0, 0]) < 200)  # 여러 장이 섞인 값
        self.engine.tracker.state = TrackerState.IDLE
        window._clean_view_frame(frame_b)
        self.assertIsNone(window._clean_acc)

    def test_magnifier_enhance_size(self):
        crop = np.random.default_rng(0).integers(0, 255, (60, 60, 3), dtype=np.uint8)
        self.assertEqual(_enhance_for_magnifier(crop).shape, (MAGNIFIER_SIZE, MAGNIFIER_SIZE, 3))

    def test_calibration_frames_render(self):
        # 캘리브레이션 중 화면 그리기·돋보기가 오류 없이 된다
        self.step()
        self.engine.start_calibration()
        self.window._on_camera_hovered(300, 300)
        for _ in range(3):
            self.step()
            qt_app.processEvents()
        self.assertIsNotNone(self.window._clean_acc)


if __name__ == "__main__":
    unittest.main()
