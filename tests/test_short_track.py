"""
짧은 궤적 거르기 테스트 (현장 로그 2026-12-24: 점 2~4개짜리 결과 35건이 저장·전송됨).

- 정지: 점 4개 이하면 버린다
- 화면 이탈: 점 4개 이하이고 시작점에서 300mm 미만이면 버린다
- 홀인: 점 4개 이하이고 출발 속도가 5500mm/s를 넘을 때만 버린다 (그 밖의 홀인은 살린다)
- 버린 뒤에도 자동 흐름이 멈추지 않고 다음 퍼팅을 정상으로 받는다
- 화면 이탈 로그에 사라지기 직전 위치가 남는다
(가짜 영상: 4500x2000mm 매트, 1mm ≈ 0.2px)
"""

import unittest

from src.tracker import HOLE_REASON, LOST_REASON, STOP_REASON, Tracker, TrackerState
from tests.base import EngineTestCase
from tests.fake_camera import MAT_CORNERS
from tests.test_auto_flow import START, AutoEngineTestCase


class ShortTrackSettingsTests(unittest.TestCase):
    def test_defaults(self):
        tracker = Tracker({})
        self.assertEqual(tracker.short_track_max_points, 4)
        self.assertEqual(tracker.short_track_min_distance_mm, 300)

    def test_values_from_settings(self):
        tracker = Tracker({"short_track_max_points": 6, "short_track_min_distance_mm": 150})
        self.assertEqual(tracker.short_track_max_points, 6)
        self.assertEqual(tracker.short_track_min_distance_mm, 150)

    def test_wrong_values_fall_back_to_defaults(self):
        for wrong in ("abc", None, -1, True):
            tracker = Tracker({"short_track_max_points": wrong, "short_track_min_distance_mm": wrong})
            self.assertEqual(tracker.short_track_max_points, 4)
            self.assertEqual(tracker.short_track_min_distance_mm, 300)


class AutoFlowAfterDiscardTests(AutoEngineTestCase):
    """버린 뒤 자동 흐름이 이어지는지 (사람이 버튼을 누르지 않아도 다음 퍼팅을 받아야 한다)."""

    def setUp(self):
        super().setUp()
        # 원을 현장 크기(반경 150mm)로 줄여서 약 158mm 움직인 공도 '원 밖 = 퍼팅 확정'이 되게 한다 (짧은 궤적 규칙은 확정된 퍼팅에만 쓴다)
        self.engine.auto.zone_radius_mm = 150
        self.register_zone()
        self.wait(1.2)
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)
        self.sent.clear()

    def assert_discarded(self):
        self.assertEqual(self.events("RESULT"), [])  # 앱에 전송 안 함
        self.assertEqual(self.engine.storage.list_results(), [])  # 저장 안 함
        self.assertEqual(self.finished, [])
        self.assertEqual([m["reason"] for m in self.events("TRACK", "CANCEL")], ["SHORT_TRACK"])

    def putt_and_check_result(self):
        """다음 퍼팅: 시작 구역에 공을 놓고 -> 자동 준비 -> 굴러가서 멈춤 -> 결과 1번 저장·전송."""
        self.camera.ball = START
        self.wait(1.2)
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)
        for x in range(START[0] + 40, START[0] + 401, 40):
            self.step(ball=(x, START[1]))
        self.wait(1.0)
        self.assertEqual(self.engine.tracker.state, TrackerState.FINISHED)
        self.assertEqual([m["reason"] for m in self.events("RESULT")], ["STOP"])
        self.assertEqual(len(self.engine.storage.list_results()), 1)

    def test_next_putt_after_short_stop(self):
        self.step(ball=(START[0] + 100, START[1]))  # 점 2개로 끝나는 '정지'
        with self.assertLogs("engine", level="INFO") as logs:
            self.wait(1.0)
        self.assertTrue(any("짧은 궤적을 버림 (정지 감지) - 기록된 점 2개" in line for line in logs.output))
        self.assert_discarded()
        self.assertEqual(self.engine.tracker.state, TrackerState.READY)
        self.putt_and_check_result()

    def test_next_putt_after_short_lost(self):
        self.step(ball=(START[0] + 30, START[1]))  # 약 150mm 움직인 뒤 사라짐
        self.camera.ball = None
        with self.assertLogs("engine", level="INFO") as logs:
            self.wait(2.3)
        self.assertTrue(any("짧은 궤적을 버림 (화면 이탈)" in line for line in logs.output))
        self.assert_discarded()
        self.assertEqual(self.engine.tracker.state, TrackerState.READY)
        self.putt_and_check_result()

    def test_ball_still_in_zone_is_armed_again(self):
        """버린 뒤 공이 시작 구역에 그대로 있으면, 집었다 놓지 않아도 다시 준비된다."""
        self.step(ball=(START[0] + 30, START[1]))
        self.wait(2.0)
        self.assert_discarded()
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)
        self.assertEqual(self.engine.tracker.start_position, (START[0] + 30, START[1]))

    def test_two_discards_in_a_row(self):
        for _ in range(2):
            self.camera.ball = START
            self.wait(1.2)
            self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)
            self.step(ball=(START[0] + 30, START[1]))
            self.camera.ball = None
            self.wait(2.3)
            self.assertEqual(self.engine.tracker.state, TrackerState.READY)
        self.assertEqual(len(self.events("TRACK", "CANCEL")), 2)
        self.putt_and_check_result()

    def test_camera_lost_during_short_track(self):
        """추적 중 카메라가 끊겨 짧게 끝나도 버리고, 카메라가 돌아오면 다음 퍼팅을 받는다."""
        self.step(ball=(START[0] + 30, START[1]))
        self.camera.available = False
        self.camera.release()
        self.wait(2.3)
        self.assert_discarded()
        self.assertEqual(self.events("STATUS")[-1]["state"], "READY")  # 끊긴 동안에도 앱이 상태를 안다
        self.camera.available = True
        self.putt_and_check_result()


class FakeHoleTests(AutoEngineTestCase):
    """현장 2026-12-22 20:38:18의 가짜 홀인을 같은 좌표로 다시 만든다."""

    def px(self, x_mm, y_mm):
        point = self.engine.calibration.real_to_pixel(x_mm, y_mm)
        return (int(round(point[0])), int(round(point[1])))

    def assert_next_putt_is_recorded(self, start_mm, gone_s=0.5, new_init=True):
        """gone_s초 뒤 공을 다시 놓고 진짜로 친다: 준비 -> START -> LAUNCH -> 정지 결과 1번 전송·저장.

        new_init: 새로 준비해서 INIT AUTO가 나가야 하는지. 추적 대기 중에 공이 3초(ball_gone_duration) 안에
        돌아오면 대기가 풀리지 않으므로 INIT을 다시 보내지 않는다.
        """
        self.camera.ball = None
        self.wait(gone_s)
        self.sent.clear()
        self.finished.clear()
        self.camera.ball = self.px(*start_mm)
        self.wait(1.2)
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)
        # 오른쪽 아래로 비스듬히 (컵을 지나지 않게) 약 1100mm 굴러가서 멈춘다
        for i in range(1, 11):
            self.step(ball=self.px(start_mm[0] + 100 * i, start_mm[1] + 50 * i))
        self.wait(1.0)
        self.assertEqual(self.engine.tracker.state, TrackerState.FINISHED)
        flow = [(m["cmd"], m.get("event") or m.get("reason")) for m in self.sent if m["cmd"] in ("INIT", "TRACK", "RESULT")]
        init = [("INIT", "AUTO")] if new_init else []
        self.assertEqual(flow, init + [("TRACK", "START"), ("TRACK", "LAUNCH"), ("RESULT", "STOP")])
        result = self.events("RESULT")[0]
        self.assertAlmostEqual(result["start"][0], start_mm[0], delta=8)
        self.assertAlmostEqual(result["start"][1], start_mm[1], delta=8)
        self.assertAlmostEqual(result["stop"][0], start_mm[0] + 1000, delta=8)
        self.assertAlmostEqual(result["stop"][1], start_mm[1] + 500, delta=8)
        self.assertEqual(self.finished, [STOP_REASON])
        self.assertEqual(len(self.engine.storage.list_results()), 1)  # 가짜는 저장되지 않고 이 퍼팅만 남는다

    def test_too_fast_hole_is_discarded_and_next_putt_is_recorded(self):
        """추적까지 시작된 가짜 홀인(점 3개, 6000mm/s)을 버린 뒤에도 자동 흐름이 이어진다."""
        start_mm = (700.0, 800.0)
        self.engine.add_manual_hole(1450.0, 800.0)
        self.engine.set_start_zone(start_mm)
        self.camera.ball = self.px(*start_mm)
        self.wait(1.2)
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)
        self.sent.clear()
        for x in (1000, 1300):
            self.step(ball=self.px(x, 800))
        self.camera.ball = None
        with self.assertLogs("engine", level="INFO") as logs:
            self.wait(1.0)
        self.assertTrue(any("짧은 궤적을 버림 (홀인) - 기록된 점 3개" in line for line in logs.output))
        self.assertEqual([(m["event"], m.get("reason")) for m in self.events("TRACK")][-1], ("CANCEL", "SHORT_TRACK"))
        self.assertEqual(self.events("RESULT"), [])
        self.assertEqual(self.engine.storage.list_results(), [])
        self.assertEqual(self.engine.tracker.state, TrackerState.READY)
        self.assert_next_putt_is_recorded(start_mm)

    def show_field_fake_hole(self):
        """추적 대기 중 공을 집어 가고, 놓여 있던 다른 공 두 개를 굴러가는 공으로 착각할 뻔한 장면 (약 1.4초)."""
        self.engine.add_manual_hole(2854.0, 104.0)
        self.engine.set_start_zone((231.0, 793.0))
        self.camera.ball = self.px(231, 793)
        self.wait(1.2)
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)
        self.sent.clear()
        # 공을 집어 가고, 매트에 놓인 서로 다른 공 두 개가 한 장씩 번갈아 보인다 (예전에는 '빠른 출발'로 착각했다)
        self.camera.ball = None
        self.camera.decoys = [self.px(2693, 1235)]
        self.step(dt=0.339)
        self.camera.decoys = [self.px(2745, 753)]
        self.step(dt=0.058)
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)  # 8363mm/s: 있을 수 없는 속도라 받아들이지 않는다
        self.camera.decoys = []
        self.wait(1.0)
        self.assertEqual(self.events("TRACK"), [])
        self.assertEqual(self.events("RESULT"), [])
        self.assertEqual(self.engine.storage.list_results(), [])
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)

    def test_field_fake_hole_then_ball_back_within_3s(self):
        """3초 안에 같은 자리에 다시 놓음: 대기가 이어지고(INIT 없음) 다음 퍼팅이 끝까지 기록된다."""
        self.show_field_fake_hole()
        self.assert_next_putt_is_recorded((231.0, 793.0), new_init=False)

    def test_field_fake_hole_then_ball_back_elsewhere_within_3s(self):
        """3초 안에 원 안의 다른 자리(80mm 옆)에 놓음: 결과의 시작점은 새로 놓은 자리다."""
        for dx, dy in ((80.0, 0.0), (0.0, -80.0)):
            with self.subTest(dx=dx, dy=dy):
                if dy:  # 두 번째 경우는 처음 상태에서 다시 시작한다
                    self.tearDown()
                    self.setUp()
                self.show_field_fake_hole()
                self.assert_next_putt_is_recorded((231.0 + dx, 793.0 + dy), new_init=False)

    def test_field_fake_hole_then_ball_back_after_3s(self):
        """3초 넘게 지나 다시 놓음: 대기가 풀렸다가 새로 준비된다(INIT AUTO)."""
        self.show_field_fake_hole()
        self.assert_next_putt_is_recorded((231.0, 793.0), gone_s=2.5)


class DiscardRuleTests(EngineTestCase):
    """자동 흐름 없이(앱이 직접 준비) 종료 이유별 규칙을 본다."""

    HOLE_MM = (3000.0, 1000.0)

    def setUp(self):
        super().setUp()
        self.sent = []
        self.engine.protocol_handler._send = self.sent.append
        self.step()
        self.assertEqual(self.engine.align_corners([list(c) for c in MAT_CORNERS]), "OK")
        self.engine.static_collector.cancel()

    def px(self, x_mm, y_mm):
        point = self.engine.calibration.real_to_pixel(x_mm, y_mm)
        return (int(round(point[0])), int(round(point[1])))

    def roll(self, xs_mm, y_mm=1000.0):
        start = self.px(xs_mm[0], y_mm)
        self.step(ball=start)
        self.assertEqual(self.engine.register_start(), "OK")
        self.assertTrue(self.engine.start_tracking())
        self.step(ball=start)
        for x in xs_mm[1:]:
            self.step(ball=self.px(x, y_mm))
        self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)

    def wait(self, seconds):
        for _ in range(int(round(seconds / 0.05))):
            self.step()

    def results(self):
        return [m["reason"] for m in self.sent if m["cmd"] == "RESULT"]

    def test_real_hole_with_three_points_is_kept(self):
        self.engine.add_manual_hole(*self.HOLE_MM)
        self.roll([2400, 2600, 2800])  # 4000mm/s
        self.assertEqual(len(self.engine.tracker.trajectory), 3)
        self.camera.ball = None
        self.wait(0.8)
        self.assertEqual(self.finished, [HOLE_REASON])
        self.assertEqual(self.results(), ["HOLE_IN"])

    def test_too_fast_hole_with_three_points_is_discarded(self):
        self.engine.add_manual_hole(*self.HOLE_MM)
        self.roll([2250, 2550, 2850])  # 6000mm/s: 예전 기준(7000)은 통과, 새 기준(5500)은 넘는다
        self.camera.ball = None
        with self.assertLogs("engine", level="INFO") as logs:
            self.wait(0.8)
        self.assertTrue(any("짧은 궤적을 버림 (홀인) - 기록된 점 3개" in line for line in logs.output))
        self.assertEqual(self.results(), [])

    def test_lost_far_from_start_is_kept_and_logged(self):
        self.roll([1000, 1200, 1400])  # 400mm 이동
        self.camera.ball = None
        with self.assertLogs("engine", level="INFO") as logs:
            self.wait(2.3)
        self.assertEqual(self.finished, [LOST_REASON])
        self.assertEqual(self.results(), ["LOST"])
        line = next(line for line in logs.output if "추적 종료 (화면 이탈)" in line)
        self.assertNotIn("끝 위치 -", line)
        self.assertRegex(line, r"끝 위치 \((139\d|140\d), (99\d|100\d)\)mm \(사라지기 직전 위치, 매트 가장자리까지 (99\d|1000)mm\)")

    def test_five_point_stop_is_kept(self):
        self.roll([1000, 1100, 1200, 1300, 1400])
        self.wait(1.0)
        self.assertEqual(self.finished, [STOP_REASON])
        self.assertEqual(self.results(), ["STOP"])

    def test_discard_keeps_start_for_manual_flow(self):
        """앱이 직접 준비하는 방식: 버린 뒤 시작점이 남아 있어 '추적 준비'만 다시 하면 된다."""
        self.roll([1000, 1400])
        start = self.engine.tracker.start_position
        self.wait(1.0)
        self.assertEqual(self.results(), [])
        self.assertEqual(self.engine.tracker.state, TrackerState.READY)
        self.assertEqual(self.engine.tracker.start_position, start)
        self.assertTrue(self.engine.start_tracking())

    def test_zero_turns_the_rule_off(self):
        self.engine.tracker.short_track_max_points = 0
        self.roll([1000, 1400])
        self.wait(1.0)
        self.assertEqual(self.results(), ["STOP"])


if __name__ == "__main__":
    unittest.main()
