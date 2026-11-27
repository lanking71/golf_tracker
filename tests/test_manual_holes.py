"""
31단계: 홀컵 직접 지정(마우스) · 시작 구역 끌어서 옮기기 · 화면 180도 회전 테스트.
"""

import unittest

from src.config import load_settings
from src.engine import VisionEngine
from src.static_objects import StaticObject, StaticObjectMap
from src.tracker import TrackerState
from src.ui.main_window import HOLE_EDIT_ACTIVE_TEXT, HOLE_EDIT_BUTTON_TEXT, VIEW_CAMERA, MainWindow
from tests.base import EngineTestCase, qt_app
from tests.fake_camera import MAT_CORNERS


class ManualHoleEngineTests(EngineTestCase):
    def calibrate(self):
        self.step()
        self.assertEqual(self.engine.align_corners([list(c) for c in MAT_CORNERS]), "OK")
        self.step()

    def test_holes_numbered_by_position_and_saved(self):
        self.calibrate()
        # 아래 줄(오른쪽 -> 왼쪽 순서로 추가), 위 줄 하나
        for point in [(3000, 1500), (1000, 1520), (2000, 300)]:
            self.engine.add_manual_hole(*point)
        holes = self.engine.static_objects.holes()
        self.assertEqual([(h.hole, h.x_mm, h.y_mm) for h in holes], [(1, 2000, 300), (2, 1000, 1520), (3, 3000, 1500)])
        self.assertTrue(all(h.manual for h in holes))
        self.assertEqual(load_settings()["hole"]["positions_mm"], [[3000, 1500], [1000, 1520], [2000, 300]])
        # 앱에 보내는 홀컵 목록도 같다
        self.assertEqual([h["id"] for h in self.engine.hole_list()], [1, 2, 3])
        # 화면 좌표 홀컵은 static_objects 설정에 따로 저장하지 않는다 (mm로만 저장)
        self.assertTrue(all(not obj.manual for obj in StaticObjectMap.from_settings(
            self.engine.static_objects.to_settings()).objects))

    def test_hole_in_uses_manual_hole(self):
        self.calibrate()
        self.engine.add_manual_hole(2000, 1000)
        center = self.engine.calibration.real_to_pixel(2000, 1000)
        found = self.engine._hole_at(center[0] + 2, center[1])
        self.assertIsNotNone(found)
        self.assertEqual(found[0], 1)

    def test_move_remove_and_nearest(self):
        self.calibrate()
        self.engine.add_manual_hole(1000, 1000)
        self.engine.add_manual_hole(3000, 1000)
        self.assertEqual(self.engine.nearest_manual_hole(3050, 1000, 90), 1)
        self.assertIsNone(self.engine.nearest_manual_hole(2000, 1000, 90))
        self.engine.move_manual_hole(1, 3500, 1200)
        self.assertEqual(self.engine.hole_positions_mm()[1], (3500, 1200))
        self.engine.remove_manual_hole(0)
        self.assertEqual(self.engine.hole_positions_mm(), [(3500, 1200)])
        self.assertEqual(len(self.engine.static_objects.holes()), 1)

    def test_auto_holes_become_plain_static_objects(self):
        self.calibrate()
        # 자동으로 찾은 홀컵 2개 (하나는 직접 지정할 컵 자리, 하나는 엉뚱한 흰 물체)
        cup = self.engine.calibration.real_to_pixel(2000, 1000)
        tape = self.engine.calibration.real_to_pixel(4000, 500)
        self.engine.static_objects.objects = [
            StaticObject(cup[0], cup[1], 20, 900.0, hole=1),
            StaticObject(tape[0], tape[1], 20, 800.0, hole=2),
        ]
        self.engine._sync_manual_holes(force=True)
        self.engine.add_manual_hole(2000, 1000)
        holes = self.engine.static_objects.holes()
        self.assertEqual(len(holes), 1)
        self.assertTrue(holes[0].manual)
        # 같은 자리에서 색으로 찾았던 컵의 면적을 컵 면적으로 쓴다 (컵에 붙은 공 판정용)
        self.assertEqual(holes[0].area, 900.0)
        # 자동 물체는 홀컵이 아니게 됐지만 걸러내기용으로 남아 있다
        plain = [obj for obj in self.engine.static_objects.objects if not obj.manual]
        self.assertEqual(len(plain), 2)
        self.assertTrue(all(obj.hole is None for obj in plain))

    def test_holes_survive_engine_restart_and_need_calibration(self):
        self.calibrate()
        self.engine.add_manual_hole(1500, 800)
        engine = VisionEngine(camera=self.camera)
        self.assertEqual(engine.hole_positions_mm(), [(1500, 800)])
        engine.camera_retry_interval = 0
        engine.process_frame(now=0.0)
        self.assertEqual(len(engine.static_objects.holes()), 1)
        # 캘리브레이션이 없으면 화면 좌표를 모르므로 홀컵을 만들지 않는다
        engine.calibration.invalidate()
        engine._sync_manual_holes(force=True)
        self.assertEqual(engine.static_objects.holes(), [])
        engine.shutdown()


class RotationTests(EngineTestCase):
    def test_rotate_180_moves_positions_and_keeps_calibration(self):
        corners = [[0.1, 0.2], [0.9, 0.2], [0.9, 0.8], [0.1, 0.8]]
        self.engine.set_lens(0.0, 0.0, True, corners)  # 매트 맞춤 모서리도 함께 돌아가는지 본다
        self.step()
        self.assertEqual(self.engine.align_corners([list(c) for c in MAT_CORNERS]), "OK")
        self.engine.set_start_zone((400, 500))
        self.engine.add_manual_hole(4000, 300)
        self.step()
        self.assertTrue(self.engine.calibration.is_calibrated())
        # 회전 전: 어떤 화면 점 p가 매트의 m(mm)
        frame_w, frame_h = self.engine.frame_size
        p = (300, 400)
        m = self.engine.calibration.pixel_to_real(*p)

        self.assertTrue(self.engine.set_rotation(180))
        self.assertFalse(self.engine.set_rotation(180))  # 같은 값이면 아무것도 안 한다
        width, height = 4500, 2000  # 테스트 설정의 매트 크기
        self.assertEqual(self.engine.auto.start_zone, (width - 400, height - 500))
        self.assertEqual(self.engine.hole_positions_mm(), [(width - 4000, height - 300)])
        settings = load_settings()
        self.assertEqual(settings["camera"]["rotate"], 180)
        self.assertAlmostEqual(settings["camera"]["mat_fit_corners"][0][0], 0.9)
        self.assertEqual(settings["auto"]["start_zone"], {"x_mm": width - 400, "y_mm": height - 500})
        self.assertIn("rot=180", self.engine.preprocessor.lens_signature)

        # 캘리브레이션 모서리도 함께 돌렸으므로 다시 할 필요가 없다
        self.step()
        self.assertTrue(self.engine.calibration.is_calibrated())
        self.assertIsNone(self.engine.calibration_warning)
        self.assertEqual(load_settings()["calibration"]["lens_signature"], self.engine.preprocessor.lens_signature)
        # 같은 매트 지점은 이제 화면 반대편(180도)에 있고, mm도 반대편 기준이 된다
        turned = self.engine.calibration.pixel_to_real(frame_w - 1 - p[0], frame_h - 1 - p[1])
        self.assertAlmostEqual(turned[0], width - m[0], delta=10)
        self.assertAlmostEqual(turned[1], height - m[1], delta=10)
        # 홀컵도 새 캘리브레이션으로 화면 좌표가 다시 만들어진다
        hole = self.engine.static_objects.holes()[0]
        self.assertAlmostEqual(hole.x_mm, width - 4000)

        # 되돌리면 위치도 원래대로
        self.engine.set_rotation(0)
        self.step()
        self.assertEqual(self.engine.auto.start_zone, (400, 500))
        self.assertTrue(self.engine.calibration.is_calibrated())
        again = self.engine.calibration.pixel_to_real(*p)
        self.assertAlmostEqual(again[0], m[0], delta=10)

    def test_rotate_without_calibration_needs_new_calibration(self):
        self.step()
        self.assertTrue(self.engine.set_rotation(180))
        self.step()
        self.assertFalse(self.engine.calibration.is_calibrated())


class MouseEditTests(EngineTestCase):
    """메인 창에서 마우스로 홀컵 지정·시작 구역 끌기 (offscreen)."""

    settings_overrides = {"auto": {"enabled": True}}

    def setUp(self):
        super().setUp()
        self.window = MainWindow(self.engine)
        self.window.resize(1300, 850)
        self.window.show()
        self.window._set_view_mode(VIEW_CAMERA)
        self.step()
        self.assertEqual(self.engine.align_corners([list(c) for c in MAT_CORNERS]), "OK")
        self.engine.tracker.state = TrackerState.READY
        self.step()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        qt_app.processEvents()
        super().tearDown()

    def step(self, ball=None, dt=0.05):
        super().step(ball, dt)
        qt_app.processEvents()

    def frame_point(self, x_mm, y_mm):
        x, y = self.engine.calibration.real_to_pixel(x_mm, y_mm)
        return int(round(x)), int(round(y))

    def test_hole_edit_add_move_remove(self):
        window = self.window
        window._toggle_hole_edit()
        self.assertEqual(window.hole_edit_button.text(), HOLE_EDIT_ACTIVE_TEXT)
        window._on_camera_clicked(*self.frame_point(2000, 1000))  # 추가
        self.assertEqual(len(self.engine.hole_positions_mm()), 1)
        # 잡고 끌어서 놓기 = 옮기기 (새로 추가되지 않는다)
        window._on_camera_clicked(*self.frame_point(2020, 1000))
        window._on_camera_dragged(*self.frame_point(2500, 1200))
        self.step()  # 끄는 중에도 그리기가 오류 없이 된다
        window._on_camera_released(*self.frame_point(2500, 1200))
        x, y = self.engine.hole_positions_mm()[0]
        self.assertEqual(len(self.engine.hole_positions_mm()), 1)
        self.assertAlmostEqual(x, 2500, delta=15)
        self.assertAlmostEqual(y, 1200, delta=15)
        # 홀컵 위에서 오른쪽 클릭 = 지우기
        window._on_camera_hovered(*self.frame_point(2500, 1200))
        window._on_camera_right_clicked()
        self.assertEqual(self.engine.hole_positions_mm(), [])
        window._toggle_hole_edit()
        self.assertEqual(window.hole_edit_button.text(), HOLE_EDIT_BUTTON_TEXT)

    def test_hole_edit_needs_calibration(self):
        self.engine.calibration.invalidate()
        self.window._toggle_hole_edit()
        self.assertFalse(self.window._hole_edit)

    def test_drag_start_zone(self):
        self.engine.set_start_zone((800, 1000))
        window = self.window
        window._on_camera_clicked(*self.frame_point(850, 1000))  # 원 안을 누름
        window._on_camera_dragged(*self.frame_point(1500, 900))
        self.step()
        self.assertIsNotNone(window._zone_drag_mm)
        window._on_camera_released(*self.frame_point(1500, 900))
        zone = self.engine.auto.start_zone
        self.assertAlmostEqual(zone[0], 1500, delta=15)
        self.assertAlmostEqual(zone[1], 900, delta=15)
        saved = load_settings()["auto"]["start_zone"]
        self.assertAlmostEqual(saved["x_mm"], zone[0], delta=0.5)

    def test_click_creates_zone_when_none(self):
        self.engine.set_start_zone(None)
        window = self.window
        window._on_camera_clicked(*self.frame_point(600, 1000))
        self.assertIsNotNone(window._zone_drag_mm)
        window._on_camera_dragged(*self.frame_point(700, 950))
        window._on_camera_released(*self.frame_point(700, 950))
        zone = self.engine.auto.start_zone
        self.assertAlmostEqual(zone[0], 700, delta=15)
        self.assertAlmostEqual(zone[1], 950, delta=15)

    def test_click_outside_zone_does_not_drag(self):
        self.engine.set_start_zone((800, 1000))
        self.window._on_camera_clicked(*self.frame_point(3000, 1000))
        self.assertIsNone(self.window._zone_drag_mm)

    def test_zone_locked_while_armed(self):
        self.engine.set_start_zone((800, 1000))
        self.engine.tracker.state = TrackerState.ARMED
        self.window._on_camera_clicked(*self.frame_point(800, 1000))
        self.assertIsNone(self.window._zone_drag_mm)


if __name__ == "__main__":
    unittest.main()
