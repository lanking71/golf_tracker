"""
42단계: 홀인 판정 - 공이 컵 옆에서 찍히지 않고 한 장 만에 컵으로 들어가도 홀인으로 본다.

현장 로그(2026-12-02): 공을 컵에 넣어도 홀인 판정이 0번. 처리 속도가 약 16fps라 빠른 공은 컵 둘레의 좁은 띠에서
찍히지 않고 사라져서 '화면 이탈'이 됐다. -> 공이 사라질 때 '가던 길'(마지막 속도 x 0.15초)이 컵을 지나면 홀인 후보.
(가짜 영상: 4500x2000mm 매트, 1mm ≈ 0.2px, 테스트 공 지름 165mm)
"""

from src.engine import _segment_hits_circle
from src.tracker import TrackerState
from tests.base import EngineTestCase
from tests.fake_camera import MAT_CORNERS

import unittest

HOLE_MM = (3000.0, 1000.0)


class SegmentTests(unittest.TestCase):
    def test_segment_hits_circle(self):
        self.assertAlmostEqual(_segment_hits_circle((0, 0), (100, 0), (60, 5), 10), 60.0)
        self.assertIsNone(_segment_hits_circle((0, 0), (100, 0), (60, 30), 10))  # 옆으로 지나감
        self.assertIsNone(_segment_hits_circle((0, 0), (100, 0), (200, 0), 10))  # 길이가 모자람
        self.assertIsNone(_segment_hits_circle((0, 0), (0, 0), (0, 0), 10))  # 움직이지 않음


class HolePathTests(EngineTestCase):
    def setUp(self):
        super().setUp()
        self.step()
        self.assertEqual(self.engine.align_corners([list(c) for c in MAT_CORNERS]), "OK")
        self.engine.static_collector.cancel()
        self.engine.add_manual_hole(*HOLE_MM)
        self.step()

    def px(self, x_mm, y_mm):
        point = self.engine.calibration.real_to_pixel(x_mm, y_mm)
        return (int(round(point[0])), int(round(point[1])))

    def roll(self, xs_mm, y_mm=HOLE_MM[1]):
        """시작점에서 추적 대기 후 xs_mm 위치들을 지나 굴러간다 (한 장에 200mm = 4m/s)."""
        start = self.px(xs_mm[0], y_mm)
        self.step(ball=start)
        self.assertEqual(self.engine.register_start(), "OK")
        self.assertTrue(self.engine.start_tracking())
        self.step(ball=start)
        for x in xs_mm[1:]:
            self.step(ball=self.px(x, y_mm))
        self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)

    def vanish(self, seconds):
        self.camera.ball = None
        for _ in range(int(seconds / 0.05) + 1):
            self.step()

    def test_fast_ball_into_cup_is_hole_in(self):
        # 마지막으로 본 곳은 컵 중심에서 400mm 앞 (예전 기준 '컵 근처'가 아님)
        self.roll([1400, 1600, 1800, 2000, 2200, 2400, 2600])
        with self.assertLogs("engine", level="INFO") as logs:
            self.vanish(0.7)
        self.assertEqual(self.engine.tracker.state, TrackerState.FINISHED)
        self.assertEqual(self.engine.tracker.finish_hole, 1)
        self.assertTrue(any("홀인 후보" in line for line in logs.output))
        # 끝 위치는 컵 중심
        stop = self.engine.calibration.pixel_to_real(*self.engine.tracker.stop_position)
        self.assertLess(abs(stop[0] - HOLE_MM[0]) + abs(stop[1] - HOLE_MM[1]), 30)

    def test_ball_passing_beside_cup_is_not_hole_in(self):
        # 컵에서 옆으로 400mm 떨어진 줄을 따라 가다 사라짐 -> 홀인 아님 (2초 뒤 화면 이탈)
        self.roll([1400, 1600, 1800, 2000, 2200, 2400, 2600], y_mm=HOLE_MM[1] + 400)
        self.vanish(0.7)
        self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)
        self.vanish(1.6)
        self.assertEqual(self.engine.tracker.state, TrackerState.FINISHED)
        self.assertIsNone(self.engine.tracker.finish_hole)

    def test_ball_reappearing_after_cup_keeps_tracking(self):
        """컵을 넘어(립 아웃) 다시 보이면 추적을 계속한다."""
        self.roll([1400, 1600, 1800, 2000, 2200, 2400, 2600])
        self.camera.ball = None
        self.step()
        self.step(ball=self.px(3300, HOLE_MM[1]))
        self.step(ball=self.px(3400, HOLE_MM[1]))
        self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)
        self.assertIsNone(self.engine.tracker.finish_hole)


class HoleInDisplayTests(HolePathTests):
    """42단계 표시: 홀인이면 컵 옆 흰 점 없음, 들어간 컵은 골드로 채움, 선이 컵 중심까지."""

    def setUp(self):
        super().setUp()
        from src.ui.main_window import VIEW_CAMERA, MainWindow

        self.window = MainWindow(self.engine)
        self.window.resize(1300, 850)
        self.window.show()
        self.window._set_view_mode(VIEW_CAMERA)

    def tearDown(self):
        from tests.base import qt_app

        self.window.close()
        self.window.deleteLater()
        qt_app.processEvents()
        super().tearDown()

    def step(self, ball=None, dt=0.05):
        from tests.base import qt_app

        super().step(ball, dt)
        qt_app.processEvents()

    @staticmethod
    def near(pixel, color, tolerance=40):
        return all(abs(int(a) - int(b)) <= tolerance for a, b in zip(pixel, color))

    def test_hole_in_highlights_cup_without_white_dot(self):
        from src.ui.main_window import START_POINT_COLOR_BGR, TRAJECTORY_CURRENT_COLOR_BGR

        self.roll([1400, 1600, 1800, 2000, 2200, 2400, 2600])
        last = self.engine.tracker.trajectory[-1]
        self.vanish(0.7)
        self.assertEqual(self.engine.tracker.finish_hole, 1)
        self.step()
        frame = self.window._last_view_frame
        cup = self.px(HOLE_MM[0] + 30, HOLE_MM[1] + 30)  # 컵 안쪽 (중심은 선이 지나가므로 조금 옆)
        self.assertTrue(self.near(frame[cup[1], cup[0]], START_POINT_COLOR_BGR))
        # 마지막으로 본 자리(컵 앞 400mm)에 흰 점이 없다
        self.assertFalse(self.near(frame[last.y, last.x], TRAJECTORY_CURRENT_COLOR_BGR, tolerance=20))

    def test_stop_has_no_white_dot(self):
        from src.ui.main_window import TRAJECTORY_CURRENT_COLOR_BGR

        self.roll([1400, 1500, 1600, 1700, 1800, 1900, 2000], y_mm=HOLE_MM[1] + 500)
        for _ in range(15):
            self.step()  # 2000mm에서 멈춤
        self.assertEqual(self.engine.tracker.state, TrackerState.FINISHED)
        self.camera.ball = None
        self.step()
        frame = self.window._last_view_frame
        last = self.engine.tracker.trajectory[-1]
        self.assertFalse(self.near(frame[last.y, last.x], TRAJECTORY_CURRENT_COLOR_BGR, tolerance=20))


class StopInCupTests(HolePathTests):
    """43단계: 컵 안의 공이 카메라에 보여서 '정지'로 끝나도, 멈춘 자리가 컵 안이면 홀인."""

    def test_stop_inside_cup_becomes_hole_in(self):
        # 컵 중심에서 30mm 떨어진 컵 안쪽에서 멈춘 공 (고정 물체 걸러내기는 끄고, 컵 안 공이 보이는 상황을 만든다)
        self.engine.static_objects.is_static_candidate = lambda *args: False
        self.roll([2400, 2600, 2800, 2950])
        inside = self.px(HOLE_MM[0] - 30, HOLE_MM[1])
        with self.assertLogs("engine", level="INFO") as logs:
            for _ in range(20):
                self.step(ball=inside)
        self.assertEqual(self.engine.tracker.state, TrackerState.FINISHED)
        self.assertEqual(self.engine.tracker.finish_reason, "홀인")
        self.assertEqual(self.engine.tracker.finish_hole, 1)
        self.assertTrue(any("컵 안에서 멈춘 공" in line for line in logs.output))

    def test_stop_outside_cup_stays_stop(self):
        self.roll([1400, 1600, 1800, 2000, 2200, 2400])
        for _ in range(20):
            self.step()
        self.assertEqual(self.engine.tracker.finish_reason, "정지 감지")
        self.assertIsNone(self.engine.tracker.finish_hole)
