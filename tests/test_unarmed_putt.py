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

    def test_ball_outside_circle_is_ignored(self):
        # 39단계(버그 수정): 원(+ 여유 50mm) 밖의 공은 검출하지 않는다 - 원 옆에 모아 둔 다른 공을 잡지 않게
        ball = self.px_at(200)
        for _ in range(15):
            self.step(ball=ball)
        self.assertIsNone(self.engine.last_detection)
        self.assertEqual(self.engine.tracker.state, TrackerState.READY)
        self.assertFalse(self.engine.auto.near_miss)
        # 그 공을 쳐도 퍼팅으로 기록하지 않는다
        self.step(ball=(ball[0] + 30, ball[1]))
        self.step(ball=(ball[0] + 60, ball[1]))
        self.assertEqual(self.engine.tracker.state, TrackerState.READY)

    def test_other_balls_near_zone_are_not_detected(self):
        # 원 안의 공만 잡고, 원 밖 (네모 검색 영역 모서리 쪽)에 놓인 다른 공은 버린다
        self.camera.decoys = [self.px_at(150, 150)]  # 대각선으로 약 212mm (원 반경 100 + 여유 50 밖)
        for _ in range(4):
            self.step()
        self.assertIsNone(self.engine.last_detection)
        for _ in range(4):
            self.step(ball=(300, 400))
        self.assertEqual((self.engine.last_detection.x, self.engine.last_detection.y), (300, 400))

    def test_no_zone_detects_nothing_while_waiting(self):
        # 시작 구역이 없으면 공을 기다릴 때 아무 데도 찾지 않는다 (예전에는 매트 전체 - 여기저기 공을 잡음)
        self.engine.set_start_zone(None)
        for _ in range(15):
            self.step(ball=(600, 400))
        self.assertIsNone(self.engine.last_detection)
        self.assertEqual(self.engine.tracker.state, TrackerState.READY)

    def test_ready_with_start_point_stays_in_zone(self):
        # 시작점이 남아 있는 READY에서 공을 오래 못 찾아도 매트 전체로 넓히지 않는다
        self.engine.tracker.register_start_position(300, 400)
        self.camera.ball = None
        self.camera.decoys = [(800, 400)]  # 멀리 놓인 다른 공
        for _ in range(20):
            self.step()
        self.assertIsNone(self.engine.last_detection)
