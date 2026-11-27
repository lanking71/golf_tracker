"""
34단계: 준비(ARMED) 전에 친 퍼팅 잡기 · 원 가장자리 여유 · '원 밖' 안내 테스트.
"""

from src.tracker import TrackerState
from tests.test_auto_flow import AUTO_ON, AutoEngineTestCase


class UnarmedPuttTests(AutoEngineTestCase):
    # 저장된 캘리브레이션으로 다시 켠 자동 흐름 엔진 (READY). 준비 시간은 34단계 기본값 0.5초
    settings_overrides = {"auto": {**AUTO_ON, "settle_duration": 0.5}}

    def setUp(self):
        super().setUp()
        self.camera.ball = None
        self.step()
        self.zone = self.engine.calibration.pixel_to_real(300, 400)
        self.engine.set_start_zone(self.zone)
        self.engine.set_zone_radius(100)
        self.step()
        self.assertEqual(self.engine.tracker.state, TrackerState.READY)

    def px_at(self, dx_mm, dy_mm=0.0):
        x, y = self.engine.calibration.real_to_pixel(self.zone[0] + dx_mm, self.zone[1] + dy_mm)
        return int(round(x)), int(round(y))

    def test_putt_before_ready_is_tracked(self):
        for _ in range(5):  # 0.2초 가만히 (준비 0.5초 전)
            self.step(ball=(300, 400))
        self.assertEqual(self.engine.tracker.state, TrackerState.READY)
        with self.assertLogs("engine", level="INFO") as logs:
            self.step(ball=(330, 400))
            self.step(ball=(360, 400))
        self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)
        self.assertTrue(any("준비 전에 친 퍼팅" in line for line in logs.output))
        self.assertEqual(self.engine.tracker.start_position, (300, 400))
        self.assertEqual([p.x for p in self.engine.tracker.trajectory], [300, 330, 360])
        for x in range(390, 600, 30):
            self.step(ball=(x, 400))
        self.assertGreater(self.engine.tracker.trajectory[-1].x, 500)

    def test_putt_right_after_previous_result_is_tracked(self):
        # 퍼팅 하나를 끝낸다 (FINISHED)
        for _ in range(12):
            self.step(ball=(300, 400))
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)
        for x in range(320, 700, 30):
            self.step(ball=(x, 400))
        self.camera.ball = None
        for _ in range(45):
            self.step()
        self.assertEqual(self.engine.tracker.state, TrackerState.FINISHED)
        # 다음 공을 놓자마자(0.25초) 친다
        for _ in range(5):
            self.step(ball=(302, 402))
        self.step(ball=(332, 402))
        self.step(ball=(362, 402))
        self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)

    def test_picking_up_ball_is_not_a_putt(self):
        for _ in range(5):
            self.step(ball=(300, 400))
        self.camera.ball = None
        for _ in range(10):
            self.step()
        self.assertEqual(self.engine.tracker.state, TrackerState.READY)

    def test_ball_on_circle_edge_is_accepted(self):
        ball = self.px_at(125)  # 반경 100mm + 여유 50mm 안
        for _ in range(15):
            self.step(ball=ball)
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)

    def test_ball_outside_circle_shows_notice_but_putt_still_counts(self):
        ball = self.px_at(200)  # 여유보다 밖 (검색 범위 반경 + 150mm 안이라 보이기는 한다)
        for _ in range(15):
            self.step(ball=ball)
        self.assertEqual(self.engine.tracker.state, TrackerState.READY)
        self.assertTrue(self.engine.auto.near_miss)
        self.assertIn("원 밖", self.engine.auto_guide_text())
        # 그대로 쳐도 기록된다
        self.step(ball=(ball[0] + 30, ball[1]))
        self.step(ball=(ball[0] + 60, ball[1]))
        self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)
        self.assertFalse(self.engine.auto.near_miss)
