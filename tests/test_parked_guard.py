"""
놓인 공으로 궤적이 넘어가지 않게 하는 보강 테스트 (현장 크기 1920x1080, 20FPS).

- 여러 장으로 기억하기, 방금 멈춘 공 넘기기, 나눠서 살펴보기 (추적 중에는 살펴보지 않음)
- 옆으로 튄 후보 미루기(tracking.side_jump_check), 퍼팅 직전 사진 비교(tracking.pre_putt_photo_check)
- 지금처럼 정상으로 남아야 하는 퍼팅: 놓인 공을 맞힘, 바로 옆에 멈춤, 벽에 맞고 꺾임·되돌아옴, 치운 자리에 멈춤
"""

import unittest
from unittest import mock

from src.engine import PARKED_SCAN_PARTS, VisionEngine
from src.parked_balls import FORGET_MISSES, ParkedBallMemory
from src.tracker import STOP_REASON, TrackerState
from tests.site_scene import FPS, START, SiteTestCase, path

PARKED = (3682.0, 896.0)
MAT_END = (4350.0, 1000.0)
BALL = 42.67
GAP = 25.0  # 이보다 가까이 붙으면 두 공이 한 덩어리로 보여 예전부터 정지로 끝나지 않는다


class MemoryTests(unittest.TestCase):
    """기억 규칙만 따로 (px 좌표를 직접 넣는다)."""

    def setUp(self):
        self.memory = ParkedBallMemory()

    def see(self, *found):
        return self.memory.update(found, lambda _pos: 8.0)

    def test_needs_two_sightings(self):
        self.see((100, 100))
        self.assertEqual(self.memory.positions(), [])
        self.see((101, 100), (300, 300))
        self.assertEqual(self.memory.positions(), [(101, 100)])
        self.see((101, 100))  # (300, 300)은 한 번뿐이라 잡티
        self.assertEqual(len(self.memory.spots), 1)

    def test_forgets_only_after_consecutive_misses(self):
        self.memory.remember((100, 100), 8.0)
        for _ in range(3):  # 몇 번 안 보여도, 한 번 다시 보이면 처음부터 센다
            for _ in range(FORGET_MISSES - 1):
                self.see()
            self.assertEqual(len(self.memory.positions()), 1)
            self.see((100, 100))
        for _ in range(FORGET_MISSES):
            self.assertEqual(len(self.memory.positions()), 1)
            self.see()
        self.assertEqual(self.memory.positions(), [])

    def test_neighbours_stay_separate(self):
        for _ in range(2):
            self.see((100, 100), (117, 100))  # 맞닿은 두 공
        self.assertEqual(len(self.memory.positions()), 2)


class GuardTestCase(SiteTestCase):
    def setUp(self):
        super().setUp()
        logs = self.assertLogs("engine", level="INFO")
        self.logs = logs.__enter__()
        self.addCleanup(logs.__exit__, None, None, None)

    def logged(self, text):
        return [line for line in self.logs.output if text in line]

    def assertStopped(self, spot, within=12):
        self.assertEqual(self.reason, STOP_REASON)
        self.assertNear(self.end_mm, spot, within)


class ScanTests(GuardTestCase):
    def test_one_missed_scan_does_not_forget(self):
        self.place_others(PARKED)
        self.ready()
        self.assertEqual(len(self.remembered()), 1)
        self.camera.decoys = []  # 1.5초 동안 가려짐 (사람·그림자)
        self.show(START, int(1.5 * FPS))
        self.assertEqual(len(self.remembered()), 1)
        self.assertTrue(self.logged("기억한 공이 안 보임"))
        self.show(START, 3 * FPS)  # 계속 없으면 치운 것이다
        self.assertEqual(self.remembered(), [])

    def test_ball_across_strip_edges(self):
        """매트를 나눠 보는 경계에 걸친 공도 빠뜨리거나 두 번 세지 않는다."""
        for shift in range(0, 60, 12):
            spots = [(560.0 * i + shift, 1500.0) for i in range(1, 8)]
            self.engine._parked_memory.clear()
            self.place_others(*spots)
            self.ready(1.5)
            self.assertEqual(len(self.remembered()), len(spots), shift)

    def test_scan_is_split_and_stops_while_tracking(self):
        self.place_others(PARKED)
        self.ready()
        original = VisionEngine._scan_parked_part
        calls = []

        def counted(engine, frame, now):
            calls.append((now, engine.tracker.state))
            return original(engine, frame, now)

        with mock.patch.object(VisionEngine, "_scan_parked_part", counted):
            self.show(START, 2 * FPS)
            self.assertEqual(len(calls), len({now for now, _state in calls}))  # 사진 한 장에 한 조각
            self.assertGreaterEqual(len(calls), PARKED_SCAN_PARTS * 3)
            calls.clear()
            self.show((330.0, 948.0))  # 움직이기 시작 (임시 추적)
            self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)
            calls.clear()
            self.roll(path((330.0, 948.0), (2500.0, 948.0), 2500))
            self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)
            self.assertEqual(calls, [])

    def test_reject_reason_is_logged_once(self):
        self.place_others(PARKED, (PARKED[0], PARKED[1] + 38))  # 붙어서 한 덩어리 = 공 두 개 크기
        self.ready(3)
        lines = self.logged("다른 공 찾기에서 뺀 후보")
        self.assertEqual(len(lines), 1, lines)
        self.assertRegex(lines[0], r"크기 x[12]\.\d\d|모양")

    def test_stopped_ball_is_handed_over_even_if_never_seen_again(self):
        self.ready()
        self.roll(path(START, PARKED, 2900))
        self.rest(PARKED)
        self.show(None, 5)  # 멈춘 뒤 그 공이 한동안 안 보여도
        self.assertEqual(len(self.remembered()), 1)
        self.assertNear(self.remembered()[0], PARKED, 6)


class KeepTrackTests(GuardTestCase):
    """놓인 공 옆을 지나가도 진짜 공을 끝까지 따라간다."""

    def test_fast_pass_next_to_parked_ball(self):
        """앞 공 바로 옆(중심 사이 55~60mm)을 20FPS로 빠르게 지나간다. 지나는 순간 한두 장 안 보여도 같다."""
        for speed, hidden in ((4000, None), (5000, None), (4000, (3250, 3450)), (5000, (3150, 3500))):
            with self.subTest(speed=speed, hidden=hidden):
                self.place_others(PARKED)
                self.ready()
                goal = (4350.0, 955.0)
                self.roll(path(START, goal, speed, slow=0.985, hidden=hidden))
                self.rest(goal)
                self.assertStopped(goal)
                self.assertEqual(self.logged("다른 공을 맞힘"), [])

    def test_many_parked_balls(self):
        others = [PARKED, (3500.0, 1060.0), (3900.0, 1090.0), (2600.0, 850.0), (3100.0, 1040.0), (4000.0, 890.0), (1500.0, 1040.0)]
        self.place_others(*others)
        self.ready()
        self.assertEqual(len(self.remembered()), len(others))
        for hidden in ((1100, 1300), (2200, 2400), (3100, 3400)):
            with self.subTest(hidden=hidden):
                self.ready()
                goal = (4350.0, 980.0)
                self.roll(path(START, goal, 3000, hidden=hidden))
                self.rest(goal)
                self.assertStopped(goal)

    def test_stop_right_next_to_parked_ball(self):
        self.place_others(PARKED)
        self.ready()
        goal = (PARKED[0] - BALL - GAP, PARKED[1])
        self.roll(path(START, goal, 2900))
        self.rest(goal)
        self.assertStopped(goal, 10)

    def test_real_collision(self):
        """놓인 공을 실제로 맞힘: 맞은 공이 아니라 친 공의 자리에서 끝난다."""
        self.place_others(PARKED)
        self.ready()
        contact = (PARKED[0] - BALL - 4, PARKED[1])
        self.roll(path(START, contact, 2900))
        for i in range(1, 9):
            self.place_others((PARKED[0] + 60 * i, PARKED[1]))
            self.show(contact)
        self.rest(contact)
        self.assertTrue(self.logged("다른 공을 맞힘"))
        self.assertStopped(contact, 6)

    def test_hitter_rolls_on_into_the_place_of_the_struck_ball(self):
        """맞힌 공이 앞으로 더 굴러가 놓인 공이 있던 바로 그 자리에 멈춰도 정상 기록된다."""
        self.place_others(PARKED)
        self.ready()
        contact = (PARKED[0] - BALL - 4, PARKED[1])
        self.roll(path(START, contact, 2900))
        for i in range(1, 9):
            self.place_others((PARKED[0] + 70 * i, PARKED[1]))
            self.show((min(PARKED[0], contact[0] + 8 * i), PARKED[1]))
        self.rest(PARKED)
        self.assertStopped(PARKED, 8)


class RemovedBallTests(GuardTestCase):
    """앞 공을 치우자마자 퍼팅해서 같은 자리에 멈춘다."""

    def putt_after_removal(self, wait_s):
        self.ready()
        self.roll(path(START, PARKED, 2900))
        self.rest(PARKED)
        self.place_others(PARKED)
        self.ready()
        self.assertEqual(len(self.remembered()), 1)
        self.camera.decoys = []  # 공을 치운다
        self.show(START, int(wait_s * FPS))
        self.assertEqual(len(self.remembered()), 1)  # 아직 기억하고 있다 (연속 5번이 안 됐다)
        self.roll(path(START, PARKED, 2900))
        self.rest(PARKED)
        self.assertStopped(PARKED, 6)
        self.assertEqual(self.logged("다른 공을 맞힘"), [])

    def test_within_one_second(self):
        self.putt_after_removal(0.8)

    def test_almost_at_once(self):
        self.putt_after_removal(0.1)

    def test_ball_near_the_start_removed_just_before(self):
        """출발하자마자 지나가는 자리의 공을 치우고 바로 쳐도 '다른 공을 맞힘'으로 보지 않는다."""
        for wait_s in (0.1, 0.8):
            for near in ((560.0, 950.0), (800.0, 955.0)):
                with self.subTest(wait_s=wait_s, near=near):
                    self.place_others(near)
                    self.ready()
                    self.assertEqual(len(self.remembered()), 1)
                    self.camera.decoys = []
                    self.show(START, int(wait_s * FPS))
                    goal = (3000.0, 990.0)
                    self.roll(path(START, goal, 2900))
                    self.rest(goal)
                    self.assertStopped(goal)
                    self.assertEqual(self.logged("다른 공을 맞힘"), [])
                    self.engine._parked_memory.clear()

    def test_removed_after_the_ball_started(self):
        """퍼팅 직전 사진에는 공이 있었는데, 공이 굴러가는 동안 치웠다."""
        self.place_others(PARKED)
        self.ready()
        points = path(START, PARKED, 2900)
        self.roll(points[:5])
        self.camera.decoys = []
        self.roll(points[5:])
        self.rest(PARKED)
        self.assertStopped(PARKED, 6)


class BounceTests(GuardTestCase):
    """벽에 맞은 공: 방향이 갑자기 바뀌지만 계속 굴러가므로 그대로 따라간다."""

    def bounce(self, wall, goal, speed, others=()):
        self.place_others(*others)
        self.ready()
        self.roll(path(START, wall, speed, slow=0.98))
        self.roll(path(wall, goal, speed * 0.45, slow=0.93))
        self.rest(goal)
        self.assertStopped(goal)
        far = max(self.mm((p.x, p.y))[0] for p in self.engine.tracker.trajectory)
        self.assertGreater(far, wall[0] - 200)  # 벽까지 간 길도 남아 있다

    def test_comes_straight_back(self):
        for speed in (2500, 3300, 4000):
            with self.subTest(speed=speed):
                self.bounce((4390.0, 1000.0), (3700.0, 1010.0), speed)

    def test_back_past_a_parked_ball(self):
        self.bounce((4390.0, 1000.0), (3550.0, 960.0), 4000, others=[PARKED])

    def test_glances_off_the_side(self):
        self.bounce((3300.0, 40.0), (4200.0, 400.0), 4500)

    def test_right_angle(self):
        self.bounce((4390.0, 1000.0), (4300.0, 1600.0), 4500)


class UnknownBallTests(GuardTestCase):
    """기억이 놓인 공을 통째로 놓쳤을 때, 5번·6번 규칙이 각각 혼자서도 막는지 (끄면 예전처럼 넘어간다)."""

    def putt_past_unknown_ball(self, parked, hidden, side, photo):
        self.engine.tracker.side_jump_check = side
        self.engine.tracker.pre_putt_photo_check = photo
        self.place_others(parked)
        with mock.patch.object(ParkedBallMemory, "update", lambda *_a: []):
            self.ready()
            self.assertEqual(self.remembered(), [])
            self.roll(path(START, MAT_END, 2910, hidden=hidden))
            self.rest(MAT_END)

    def test_both_off_reproduces_the_bug(self):
        self.putt_past_unknown_ball(PARKED, (3260, 3400), side=False, photo=False)
        self.assertStopped(PARKED)

    def test_side_jump_check_alone(self):
        self.putt_past_unknown_ball(PARKED, (3260, 3400), side=True, photo=False)
        self.assertStopped(MAT_END)
        self.assertTrue(self.logged("옆으로 튄 후보"))

    def test_pre_putt_photo_alone(self):
        self.putt_past_unknown_ball(PARKED, (3260, 3400), side=False, photo=True)
        self.assertStopped(MAT_END)
        self.assertTrue(self.logged("퍼팅 직전 사진에도 있던 공이라 거름"))

    def test_photo_catches_a_ball_straight_ahead(self):
        """가던 길 바로 앞의 공은 옆으로 튄 것이 아니라서 사진 비교만 막을 수 있다."""
        self.putt_past_unknown_ball((3682.0, 960.0), (3200, 3400), side=True, photo=True)
        self.assertStopped(MAT_END)

    def test_settings_switch_them_off(self):
        from src.tracker import Tracker

        self.assertTrue(Tracker({}).side_jump_check and Tracker({}).pre_putt_photo_check)
        off = Tracker({"side_jump_check": False, "pre_putt_photo_check": False})
        self.assertFalse(off.side_jump_check or off.pre_putt_photo_check)


if __name__ == "__main__":
    unittest.main()
