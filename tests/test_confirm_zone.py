"""
임시 추적 테스트: 공이 시작 구역 원 밖으로 나가야 퍼팅으로 확정한다 (auto.confirm_outside_zone).

- 확정 전: 앱·화면·음성에는 계속 추적 대기(ARMED)로 보이고 아무 신호도 가지 않는다
- 확정: 원 밖 + 시작점에서 100mm 이상. 궤적·출발 시각·속도는 처음 움직인 순간부터
- 확정 전에 멈추거나 사라지면 결과·취소 신호 없이 다시 추적 대기

현장과 비슷하게 원 반경 150mm, 여유 50mm, 시작점 검색 반경 150mm로 시험한다.
(가짜 영상: 4500x2000mm 매트, 1mm ≈ 0.2px)
"""

import math

from src.tracker import TrackerState
from tests.test_auto_flow import AutoEngineTestCase

ZONE = (700.0, 1000.0)  # 시작 구역 중심 (mm)


class ConfirmZoneTestCase(AutoEngineTestCase):
    def setUp(self):
        super().setUp()
        self.engine.auto.zone_radius_mm = 150.0
        self.engine.auto.settle_duration = 0.5
        self.engine.search.idle_radius_mm = 150.0
        # 이동 기준도 현장 값(mm)으로 (다른 테스트는 px 기준을 쓴다)
        self.engine.tracker._arm_move_distance_mm = 20
        self.engine.tracker._min_move_distance_mm = 10
        self.engine.tracker._max_jump_distance_mm = 500
        self.signals = []  # 화면·음성이 받는 신호
        self.engine.armed.connect(lambda: self.signals.append("armed"))
        self.engine.tracking_started.connect(lambda: self.signals.append("started"))
        self.engine.set_start_zone(ZONE)

    def px(self, x_mm, y_mm):
        point = self.engine.calibration.real_to_pixel(x_mm, y_mm)
        return (int(round(point[0])), int(round(point[1])))

    def move(self, x_mm, y_mm=ZONE[1], dt=0.05):
        self.step(ball=self.px(x_mm, y_mm), dt=dt)

    def arm(self, x_mm=ZONE[0], y_mm=ZONE[1]):
        """공을 집었다가 놓고 자동으로 준비될 때까지 기다린다."""
        self.camera.ball = None
        self.wait(0.5)
        self.camera.ball = self.px(x_mm, y_mm)
        self.wait(0.8)
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)
        self.clear()

    def clear(self):
        self.sent.clear()
        self.signals.clear()
        self.finished.clear()

    def assert_silent(self):
        """앱에는 ARMED 말고 아무것도 안 갔고, 화면·음성 신호도 없고, 저장도 안 됐다."""
        self.assertEqual([m for m in self.sent if m["cmd"] in ("TRACK", "RESULT", "INIT")], [])
        self.assertEqual({m["state"] for m in self.events("STATUS")} - {"ARMED"}, set())
        self.assertEqual(self.signals, [])
        self.assertEqual(self.finished, [])
        self.assertEqual(self.engine.storage.list_results(), [])

    def start_mm(self):
        return self.engine.calibration.pixel_to_real(*self.engine.tracker.start_position)

    def roll_and_stop(self, xs_mm):
        for x in xs_mm:
            self.move(x)
        self.wait(1.0)

    def assert_next_putt_works(self):
        """그다음 퍼팅은 START -> LAUNCH -> RESULT 한 번씩."""
        self.clear()
        x0 = self.start_mm()[0]
        self.roll_and_stop([x0 + d for d in (90, 180, 270, 360, 440, 510, 570, 620, 660, 690)])
        self.assertEqual([m["event"] for m in self.events("TRACK")], ["START", "LAUNCH"])
        self.assertEqual([m["reason"] for m in self.events("RESULT")], ["STOP"])
        self.assertEqual(self.signals, ["started"])


class InsideZoneTests(ConfirmZoneTestCase):
    def test_small_moves_inside_zone_are_silent(self):
        """원 안에서 30mm·120mm 움직이고 멈춤 -> 신호 없이 멈춘 자리에서 다시 준비, 다음 퍼팅은 정상."""
        for distance in (30, 120):
            with self.subTest(distance=distance):
                self.arm()
                steps = distance // 15
                for i in range(1, steps + 1):
                    self.move(ZONE[0] + i * 15)
                    self.assertEqual(self.engine.tracker.shown_state, TrackerState.ARMED)
                    self.assertEqual(self.engine.auto_guide_text(self.clock), "준비 완료 - 퍼팅하세요")
                self.assertTrue(self.engine.tracker.provisional)
                self.wait(1.0)
                self.assert_silent()
                self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)
                self.assertAlmostEqual(self.start_mm()[0], ZONE[0] + distance, delta=8)
                self.wait(0.5)  # 그대로 두면 계속 추적 대기 (임시 추적을 되풀이하지 않는다)
                self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)
        self.assert_next_putt_works()

    def test_slow_drift_longer_than_readdress_timeout(self):
        """시간 제한 없음: 원 안에서 4초 동안 천천히 움직여도 퍼팅이 아니다."""
        self.arm()
        for i in range(80):
            self.move(ZONE[0] + 100 * math.sin(i / 8))
        self.wait(1.0)
        self.assert_silent()
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)

    def test_ball_picked_up_inside_zone(self):
        """원 안에서 조금 움직인 뒤 집어 감 -> 결과 없음, 사라진 지 3초 뒤 READY."""
        self.arm()
        for x in (720, 750, 780):
            self.move(x)
        self.camera.ball = None
        self.wait(2.7)
        self.assert_silent()
        self.assertEqual(self.engine.tracker.shown_state, TrackerState.ARMED)
        self.wait(0.5)
        self.assertEqual(self.engine.tracker.state, TrackerState.READY)
        self.assertEqual([m for m in self.sent if m["cmd"] in ("TRACK", "RESULT")], [])
        self.arm()
        self.assert_next_putt_works()

    def test_camera_lost_before_confirm(self):
        """확정 전에 카메라가 끊겨도 결과·취소 신호가 없다."""
        self.arm()
        for x in (720, 750, 780):
            self.move(x)
        self.camera.available = False
        self.camera.release()
        self.wait(2.5)
        self.assertEqual([m for m in self.sent if m["cmd"] in ("TRACK", "RESULT")], [])
        self.assertFalse(self.engine.tracker.provisional)
        self.camera.available = True
        self.arm()
        self.assert_next_putt_works()

    def test_previous_putt_stays_on_screen(self):
        """확정 전에는 이전 퍼팅의 궤적·결과가 화면에 남고, 확정되면 새 궤적으로 바뀐다."""
        self.arm()
        self.assert_next_putt_works()
        tracker = self.engine.tracker
        old = list(tracker.trajectory)
        self.arm()
        for x in (720, 750, 780):
            self.move(x)
        self.assertTrue(tracker.provisional)
        self.assertEqual(tracker.shown_trajectory, old)
        self.assertEqual(len(self.engine.trajectory_to_real()), len(old))
        self.wait(1.0)  # 멈춤 -> 되돌아감
        self.assertEqual(tracker.trajectory, old)
        self.assertEqual(tracker.finish_reason, "정지 감지")

    def test_putter_waggle_over_still_ball(self):
        """공은 그대로인데 퍼터(공 색 물체)가 원 밖까지 나감 -> 확정하지 않는다."""
        self.arm()
        ball = self.camera.ball
        self.camera.ball = None  # 퍼터가 공을 가림
        for x in (740, 790, 840):
            self.camera.decoys = [self.px(x, ZONE[1])]
            self.step()
        self.camera.ball = ball  # 퍼터가 지나가고 공이 다시 보임
        for x in (890, 940, 990, 1040, 1090):
            self.camera.decoys = [self.px(x, ZONE[1])]
            self.step()
        self.camera.decoys = []
        self.wait(1.0)
        self.assert_silent()
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)
        self.assert_next_putt_works()


class ConfirmTests(ConfirmZoneTestCase):
    def test_slow_putt_is_confirmed_outside_zone_with_real_start_time(self):
        """느린 퍼팅(400mm/s): 원을 나가는 순간 START, ts·속도·궤적은 처음 움직인 때부터."""
        self.arm()
        still_at = self.clock
        confirmed_x = None
        for i in range(1, 26):
            self.move(ZONE[0] + 20 * i)
            if confirmed_x is None and self.events("TRACK", "START"):
                confirmed_x = ZONE[0] + 20 * i
        self.assertAlmostEqual(confirmed_x, ZONE[0] + 160, delta=20)
        start = self.events("TRACK", "START")[0]
        self.assertAlmostEqual(start["ts"], still_at * 1000, delta=60)
        self.assertAlmostEqual(self.events("TRACK", "LAUNCH")[0]["speed"], 400, delta=80)
        self.wait(1.0)
        result = self.events("RESULT")[0]
        self.assertEqual(result["reason"], "STOP")
        self.assertAlmostEqual(result["start"][0], ZONE[0], delta=8)
        # 상태는 ARMED -> TRACKING -> FINISHED 순서로만 바뀐다
        states = [m["state"] for m in self.events("STATUS")]
        self.assertEqual(sorted(set(states), key=states.index), ["TRACKING", "FINISHED"])

    def test_ball_on_edge_margin_needs_100mm(self):
        """원 가장자리 여유(중심에서 185mm)에 놓인 공: 60mm로는 확정 안 되고, 100mm를 넘으면 확정된다."""
        self.arm(ZONE[0] + 185)
        for x in (900, 915, 930, 945):
            self.move(x)
        self.assert_silent()
        self.assertTrue(self.engine.tracker.provisional)
        self.wait(1.0)  # 여유(200mm)를 벗어나 멈춤 -> 신호 없이 시작점을 지우고 준비 상태
        self.assertEqual([m for m in self.sent if m["cmd"] in ("TRACK", "RESULT")], [])
        self.assertEqual(self.engine.tracker.state, TrackerState.READY)
        self.arm(ZONE[0] + 185)
        for x in (905, 930, 955, 975):
            self.move(x)
        self.assertEqual(self.events("TRACK"), [])
        self.move(1000)
        self.assertEqual(self.events("TRACK", "START")[0]["event"], "START")

    def test_ball_rolls_back_into_zone(self):
        """원 밖으로 나갔다가 경사 때문에 원 안(또는 시작점 바로 그 자리)으로 돌아와 멈춰도 퍼팅으로 기록한다."""
        for end in (ZONE[0] + 80, ZONE[0]):
            with self.subTest(end=end):
                self.arm()
                saved = len(self.engine.storage.list_results())
                out = [ZONE[0] + d for d in (60, 120, 180, 230, 270, 300, 320, 330)]
                back = list(range(int(out[-1]) - 15, int(end), -20)) + [end]
                self.roll_and_stop(out + back)
                self.assertEqual(self.events("TRACK", "CANCEL"), [])
                self.assertEqual([m["reason"] for m in self.events("RESULT")], ["STOP"])
                self.assertEqual(len(self.engine.storage.list_results()), saved + 1)

    def test_putt_back_in_zone_does_not_rearm_until_ball_is_replaced(self):
        """원 밖에 나갔다가 원 안에 돌아와 멈춘 퍼팅: 결과는 1번, 공을 집었다 놓아야 다음 준비가 된다."""
        self.assertTrue(self.engine.auto.confirm_outside_zone)  # 기본 설정 그대로
        for end in (ZONE[0] + 80, ZONE[0]):
            with self.subTest(end=end):
                self.arm()
                saved = len(self.engine.storage.list_results())
                out = [ZONE[0] + d for d in (60, 120, 180, 230, 270, 300, 320, 330)]
                self.roll_and_stop(out + list(range(int(out[-1]) - 15, int(end), -20)) + [end])
                self.assertEqual(self.engine.tracker.state, TrackerState.FINISHED)
                # 공을 건드리지 않고 3초: 그대로 결과 상태, 결과도 더 나가지 않는다
                self.wait(3.0)
                self.assertEqual(self.engine.tracker.state, TrackerState.FINISHED)
                self.assertEqual(self.signals, ["started"])  # '준비' 음성 신호 없음
                self.assertEqual(self.events("INIT"), [])
                self.assertEqual([m["event"] for m in self.events("TRACK")], ["START", "LAUNCH"])
                self.assertEqual([m["reason"] for m in self.events("RESULT")], ["STOP"])
                self.assertEqual(len(self.finished), 1)
                self.assertEqual(len(self.engine.storage.list_results()), saved + 1)
                # 공을 집었다가 다시 놓으면 준비되고, 다음 퍼팅도 정상
                self.clear()
                self.camera.ball = None
                self.wait(0.5)
                self.camera.ball = self.px(*ZONE)
                self.wait(0.8)
                self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)
                self.assertEqual(len(self.events("INIT", "AUTO")), 1)
                self.assertEqual(self.signals, ["armed"])
                self.assert_next_putt_works()

    def test_putt_before_armed(self):
        """준비 전에 친 퍼팅: 원 밖에서 확정되고 INIT -> START 순서로 알린다."""
        self.arm()
        self.engine.tracker.reset_trajectory()
        self.engine.auto.reset()
        self.camera.ball = None
        self.wait(0.5)
        self.camera.ball = self.px(*ZONE)
        self.wait(0.3)  # 0.5초가 안 돼 아직 준비 전
        self.assertEqual(self.engine.tracker.state, TrackerState.READY)
        self.clear()
        for d in (60, 120, 180, 240, 300, 360, 420, 470, 510, 540):
            self.move(ZONE[0] + d)
        self.wait(1.0)
        flow = [(m["cmd"], m.get("event")) for m in self.sent if m["cmd"] in ("INIT", "TRACK", "RESULT")]
        self.assertEqual(flow, [("INIT", "AUTO"), ("TRACK", "START"), ("TRACK", "LAUNCH"), ("RESULT", None)])


class UnchangedTests(ConfirmZoneTestCase):
    """예전 동작을 유지해야 하는 경우: 조금만 움직여도 바로 TRACK START."""

    def nudge(self):
        self.clear()
        for x in (720, 750, 780):
            self.move(x)

    def assert_started_at_once(self):
        self.assertEqual(len(self.events("TRACK", "START")), 1)
        self.assertEqual(self.engine.tracker.shown_state, TrackerState.TRACKING)

    def test_setting_off(self):
        self.engine.auto.confirm_outside_zone = False
        self.arm()
        self.nudge()
        self.assert_started_at_once()

    def test_auto_flow_off(self):
        self.engine.set_auto_enabled(False)
        self.camera.ball = self.px(*ZONE)
        self.step()
        self.assertEqual(self.engine.register_start(), "OK")
        self.assertTrue(self.engine.start_tracking())
        self.step()
        self.nudge()
        self.assert_started_at_once()

    def test_no_start_zone(self):
        self.engine.set_start_zone(None)
        self.engine.auto.anywhere = True
        self.arm()
        self.nudge()
        self.assert_started_at_once()

    def test_setting_is_saved_and_defaults_on(self):
        self.engine.set_start_zone(ZONE)
        self.assertIs(self.saved_auto()["confirm_outside_zone"], True)
