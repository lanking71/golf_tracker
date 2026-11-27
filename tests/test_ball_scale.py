"""
32단계: 공 크기 보정 배율(ball.area_scale) 테스트.

현장 문제: 흰 공이 빛 번짐 때문에 계산한 크기(42.67mm)의 약 1.7배로 잡혀서 '크기가 안 맞다'며 걸러졌다.
가짜 카메라에서는 '공 지름 설정'을 일부러 작게 잡아(120mm) 같은 상황(공이 계산보다 약 1.9배 크게 보임)을 만든다.
"""

import unittest
from types import SimpleNamespace

from src.config import load_settings
from src.ui.main_window import MainWindow
from tests.base import EngineTestCase, qt_app
from tests.fake_camera import MAT_CORNERS


class BallScaleEngineTests(EngineTestCase):
    # 가짜 공(반지름 18px)은 지름 165mm로 잡아야 예상 면적과 맞는다. 120mm로 두면 공이 약 1.9배 크게 보인다
    settings_overrides = {"ball": {"diameter_mm": 120, "area_ratio_min": 0.6, "area_ratio_max": 1.3}}

    def calibrate(self):
        self.step()
        self.assertEqual(self.engine.align_corners([list(c) for c in MAT_CORNERS]), "OK")
        self.step()

    def test_big_looking_ball_is_rejected_then_found_with_scale(self):
        self.calibrate()
        self.step(ball=(500, 400))
        self.assertIsNone(self.engine.last_detection)  # 크기가 안 맞아 걸러짐 (현장 증상)
        applied = self.engine.set_ball_area_scale(1.9)
        self.assertEqual(applied, 1.9)
        self.step(ball=(500, 400))
        self.assertIsNotNone(self.engine.last_detection)
        self.assertEqual(load_settings()["ball"]["area_scale"], 1.9)

    def test_scale_is_clamped(self):
        self.assertEqual(self.engine.set_ball_area_scale(10), 3.0)
        self.assertEqual(self.engine.set_ball_area_scale(0.1), 0.5)

    def test_expected_area_uses_scale(self):
        self.calibrate()
        base = self.engine._expected_ball_area(500, 400)
        self.engine.set_ball_area_scale(2.0)
        self.assertAlmostEqual(self.engine._expected_ball_area(500, 400), base * 2.0, places=6)


class ColorPickSizeTests(EngineTestCase):
    def setUp(self):
        super().setUp()
        self.window = MainWindow(self.engine)

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        qt_app.processEvents()
        super().tearDown()

    @staticmethod
    def pick(ratio, circularity=0.9, found=True):
        return SimpleNamespace(area_ratio=ratio, ball_found=found, ball_circularity=circularity)

    def test_pick_sets_scale_for_that_profile_only(self):
        # 35단계: 색 잡기에서 잰 배율은 '지금 고치는 프로필'에 저장된다 (공용 배율은 그대로)
        self.window._open_tuning_dialog()
        key = self.window.tuning_dialog.current_key()
        self.window._adjust_ball_size(self.pick(1.71))
        self.assertAlmostEqual(self.window._pending_area_scale, 1.71, places=2)
        self.assertEqual(self.engine.ball.get("area_scale", 1.0), 1.0)
        self.window.tuning_dialog._on_save_clicked()  # '저장'
        saved = load_settings()["detection"]["profiles"][key]
        self.assertAlmostEqual(saved["area_scale"], 1.71, places=2)
        self.assertIsNone(self.window._pending_area_scale)
        self.assertEqual(self.engine.ball.get("area_scale", 1.0), 1.0)
        # 그 배율 기준으로 다시 찍으면(이제 x1.0 근처) 바꾸지 않는다
        self.window._adjust_ball_size(self.pick(1.02))
        self.assertIsNone(self.window._pending_area_scale)
        # 조금 어긋나 있으면 그 프로필 배율에 곱한다
        self.window._adjust_ball_size(self.pick(1.3))
        self.assertAlmostEqual(self.window._pending_area_scale, 1.71 * 1.3, places=2)

    def test_pick_ignored_when_ball_not_clear(self):
        self.window._adjust_ball_size(self.pick(1.8, circularity=0.5))
        self.window._adjust_ball_size(self.pick(1.8, found=False))
        self.window._adjust_ball_size(self.pick(None))
        self.assertIsNone(self.window._pending_area_scale)
        self.assertEqual(self.engine.ball.get("area_scale", 1.0), 1.0)


if __name__ == "__main__":
    unittest.main()
