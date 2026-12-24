"""
매트에 비춘 그림(핀 등) 때문에 놓인 공이 크게 보여도 엉뚱한 판단을 하지 않는지 (현장 2026-12-24 id 2496).

그림의 모양이나 밝기에 맞춘 시험이 아니다. '공 색 덩어리가 공보다 크게 보인다'는 결과만 흉내 낸다.
"""

import cv2

from src.engine import PARKED_OVERLAP_RATIO
from src.parked_balls import FORGET_MISSES, ParkedBallMemory
from src.tracker import LOST_REASON, STOP_REASON
from tests.fake_camera import BALL_COLOR_BGR
from tests.field_points import POINTS
from tests.site_scene import BALL_RADIUS_PX, FPS, START, SiteCamera, path
from tests.test_parked_guard import PARKED, GuardTestCase

FIELD_FPS = 34


class LightCamera(SiteCamera):
    """공 색 덩어리(blobs)를 원하는 크기로 더 그릴 수 있는 카메라. blobs = [(px, 공 면적의 몇 배)]"""

    blobs = ()

    def read_frame(self):
        frame = super().read_frame()
        if frame is not None:
            for (x, y), scale in self.blobs:
                center = (int(round(x * 16)), int(round(y * 16)))
                cv2.circle(frame, center, int(BALL_RADIUS_PX * 16 * scale**0.5), BALL_COLOR_BGR, -1, cv2.LINE_AA, 4)
        return frame


class LightTestCase(GuardTestCase):
    def setUp(self):
        super().setUp()
        self.camera.__class__ = LightCamera
        self.camera.blobs = ()

    def play(self, points, fps=FIELD_FPS):
        for point in points:
            self.camera.ball = self.px(*point) if point is not None else None
            self.step(dt=1 / fps)

    def blobs(self, *items):
        """items = [(위치 mm, 공 면적의 몇 배), ...]"""
        self.camera.blobs = [(self.px(*spot), scale) for spot, scale in items]


class FieldReplay2496(LightTestCase):
    """놓인 공이 그림 빛 때문에 x2로 보이는 동안 친 공을 놓치고, 그 뒤 놓인 공이 다시 보통 크기로 보인다."""

    PARKED_A, PARKED_B = (3681.0, 899.0), (4183.0, 934.0)

    def replay(self, seen_after):
        points = POINTS[2496]
        self.blobs()  # 앞 시험에서 그린 것을 지운다
        self.place_others(self.PARKED_A, self.PARKED_B)
        self.play([points[0]] * (2 * FIELD_FPS))
        self.assertEqual(len(self.remembered()), 2)
        self.camera.decoys = []
        self.blobs((self.PARKED_A, 2.05), (self.PARKED_B, 1.0))
        self.play(points[1:-4])
        self.blobs((self.PARKED_A, 2.05), (self.PARKED_B, 1.9))
        self.play(points[-4:-1] + [points[-2]] * seen_after)
        self.blobs((self.PARKED_A, 1.0), (self.PARKED_B, 1.9))
        self.play([None] * int(3.5 * FIELD_FPS))

    def test_does_not_jump_back(self):
        for seen_after in (0, 5, 20):
            with self.subTest(seen_after=seen_after):
                self.engine._parked_memory.clear()
                self.replay(seen_after)
                self.assertEqual(self.reason, LOST_REASON)
                self.assertNear(self.end_mm, POINTS[2496][-2], 12)
                self.assertEqual(self.logged("이미 치워져 있음"), [])
                self.assertEqual(self.logged("다른 공을 맞힘"), [])


class UnsureSpotTests(LightTestCase):
    """놓인 공 자리에 공 색 덩어리가 있지만 크기·모양이 공과 다를 때 = 모름."""

    def test_not_forgotten_while_unsure(self):
        self.place_others(PARKED)
        self.ready()
        self.camera.decoys = []
        self.blobs((PARKED, 2.0))
        self.show(START, 5 * FPS)  # 빈자리였다면 지워졌을 시간
        self.assertEqual(len(self.remembered()), 1)
        self.blobs()
        self.show(START, 4 * FPS)  # 덩어리까지 없어지면 정말 치운 것이다
        self.assertEqual(self.remembered(), [])

    def remove_but_unsure(self):
        """공은 치웠는데 그 자리에 공 색 덩어리가 계속 남아 있다."""
        self.engine._parked_memory.clear()
        self.blobs()
        self.place_others(PARKED)
        self.ready()
        self.camera.decoys = []
        self.blobs((PARKED, 2.0))
        self.show(START, 5 * FPS)
        self.assertEqual(len(self.remembered()), 1)

    def test_new_ball_stops_on_the_unsure_spot(self):
        """치운 자리가 '모름'으로 남아 있어도, 새 공이 굴러와 멈추면 정상 기록된다 (굴러오는 중에 잠깐 놓쳐도)."""
        for hidden in (None, (3150, 3300), (3250, 3370)):
            with self.subTest(hidden=hidden):
                self.remove_but_unsure()
                points = path(START, PARKED, 2900, hidden=hidden)
                self.roll(points[:-12])
                self.blobs()
                self.roll(points[-12:])
                self.rest(PARKED)
                self.assertStopped(PARKED, 8)

    def test_next_putt_after_that_is_normal(self):
        self.remove_but_unsure()
        self.blobs()
        for _ in range(2):
            self.ready()
            goal = (3300.0, 985.0)
            self.roll(path(START, goal, 2900))
            self.rest(goal)
            self.assertStopped(goal)

    def test_real_hit_is_still_a_hit(self):
        """맞기 직전까지 공으로 보이다가 정말 떠난 자리는 '맞힘'이다."""
        self.place_others(PARKED)
        self.ready()
        contact = (PARKED[0] - 47, PARKED[1])
        self.roll(path(START, contact, 2900))
        for i in range(1, 12):
            self.place_others((PARKED[0] + 50 * i, PARKED[1]))
            self.show(contact)
        self.rest(contact)
        self.assertTrue(self.logged("다른 공을 맞힘"))
        self.assertStopped(contact, 6)

    def test_unreachable_check_after_a_hit(self):
        """공을 맞힌 뒤 멈춰 가던 공을 놓쳐도, 멀리 있는 모르는 공으로 넘어가지 않는다."""
        far = (2900.0, 1300.0)
        self.engine.tracker.pre_putt_photo_check = False
        self.place_others(PARKED)
        self.ready()
        contact = (PARKED[0] - 47, PARKED[1])
        self.roll(path(START, contact, 2900))
        for i in range(1, 9):
            self.place_others((PARKED[0] + 60 * i, PARKED[1]))
            self.show(contact)
        self.assertTrue(self.logged("다른 공을 맞힘"))
        self.place_others((PARKED[0] + 480, PARKED[1]), far)
        self.show(None, 3 * FPS)
        self.assertNear(self.end_mm, contact, 12)


class MemoryPlaceTests(LightTestCase):
    def test_same_ball_is_remembered_once(self):
        memory = ParkedBallMemory()
        for _ in range(4):  # 검출 색 두 개가 같은 공을 두 번 돌려준다
            memory.update([(100, 100), (101, 100), (300, 50)], lambda _pos: 8.0)
        self.assertEqual(len(memory.positions()), 2)
        memory.remember((104, 101), 8.0)
        self.assertEqual(len(memory.positions()), 2)
        self.assertLess(8.0 * 2 * PARKED_OVERLAP_RATIO, 15)  # 맞닿은 두 공(지름 16px)은 합치지 않는다

    def test_two_profiles_find_one_ball(self):
        profiles = self.engine.detector._settings["profiles"]
        profiles["again"] = dict(profiles["test"])
        self.engine.detector.profile_keys = ["test", "again"]
        self.place_others(PARKED, (3200.0, 1100.0))
        self.ready(4)
        self.assertEqual(len(self.remembered()), 2)

    def test_outside_mat_and_cup_are_not_remembered(self):
        from src.static_objects import StaticObject

        self.ready()
        cup = (3588.0, 82.0)
        x, y = self.px(*cup)
        self.engine.static_objects.objects = [StaticObject(x=x, y=y, radius=20.0, area=1200.0, hole=1)]
        self.place_others((-60.0, 730.0), cup)
        self.show(START, FPS)
        self.roll(path(START, (2000.0, 960.0), 2500))
        for spot in ((-60.0, 730.0), cup):
            self.engine._was_there_before_putt(*self.px(*spot))
        self.assertEqual(self.remembered(), [])

    def test_forget_rule_unchanged_without_unsure(self):
        memory = ParkedBallMemory()
        memory.remember((100, 100), 8.0)
        for _ in range(FORGET_MISSES):
            memory.update([], lambda _pos: 8.0)
        self.assertEqual(memory.spots, [])


del GuardTestCase  # 가져온 시험 묶음이 여기서 한 번 더 돌지 않게

if __name__ == "__main__":
    import unittest

    unittest.main()
