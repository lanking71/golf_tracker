"""
비춘 그림 위의 공 찾기 시험 (src/picture_ball.py, 엔진의 _find_on_picture).

그림은 현장 핀을 본뜨지 않고 무작위로 만든다. 어떤 그림이어도 통해야 하기 때문이다.
빛의 세기는 흉내 낸 값이다. 실제 밝기는 현장 사진으로 따로 확인해야 한다.
"""

import math
import unittest
from unittest import mock

import cv2
import numpy as np

from src.engine import VisionEngine
from src.picture_ball import CHANGED, FOUND, find_new_balls
from src.tracker import STOP_REASON
from tests.fake_camera import BALL_COLOR_BGR, MAT_COLOR_BGR
from tests.field_points import POINTS
from tests.site_scene import FPS, START, path
from tests.test_parked_guard import PARKED
from tests.test_picture_light import FIELD_FPS, LightCamera, LightTestCase

SIZE = 120  # 조각 사진 한 변 (px)
RADIUS = 8.0
AREA = math.pi * RADIUS**2
KINDS = ("원", "글자", "줄", "공만 한 점", "얼룩")


def random_picture(rng, kind):
    """비춘 빛의 세기 (1 = 그림 없음)."""
    big = SIZE * 4
    if kind == "얼룩":
        noise = cv2.GaussianBlur(rng.random((big, big)).astype(np.float32), (0, 0), 30)
        return 1 + 2 * cv2.normalize(noise, None, 0, 1, cv2.NORM_MINMAX)
    light = np.full((big, big), 40, np.uint8)
    for _ in range(4):
        x, y = (int(v) for v in rng.integers(0, big, 2))
        level = int(rng.integers(60, 120))
        if kind == "원":
            cv2.circle(light, (x, y), int(rng.integers(40, 200)), level, -1, cv2.LINE_AA)
        elif kind == "글자":
            cv2.putText(light, str(rng.integers(0, 99)), (x - 80, y + 60), 0, float(rng.uniform(2, 6)), level, 12, cv2.LINE_AA)
        elif kind == "줄":
            cv2.line(light, (x, y), tuple(int(v) for v in rng.integers(0, big, 2)), level, int(rng.integers(10, 60)), cv2.LINE_AA)
        else:
            cv2.circle(light, (x, y), int(RADIUS * 4), level, -1, cv2.LINE_AA)
    return light.astype(np.float32) / 40


def photo(rng, light, ball=None, brightness=1.6):
    """그림이 비친 매트 사진 한 장 (잡음 포함). ball이 있으면 매트보다 brightness배 밝은 공을 놓는다."""
    surface = np.ones(light.shape, np.float32)
    if ball is not None:
        cv2.circle(surface, (int(ball[0] * 4), int(ball[1] * 4)), int(RADIUS * 4), brightness, -1, cv2.LINE_AA)
    image = cv2.resize(60 * light * surface, (SIZE, SIZE), interpolation=cv2.INTER_AREA)
    image = cv2.GaussianBlur(image, (0, 0), 1.0)[..., None] + rng.normal(0, 3, (SIZE, SIZE, 3))
    return np.clip(image, 0, 255).astype(np.uint8)


class ComparePhotosTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(3)

    def look(self, now, before):
        return find_new_balls(now, before, AREA, (0.6, 1.3))

    def test_any_picture(self):
        for kind in KINDS:
            for k in range(12):
                with self.subTest(kind=kind, k=k):
                    light = random_picture(self.rng, kind)
                    ball = tuple(self.rng.uniform(35, 85, 2))
                    before = photo(self.rng, light)
                    code, balls = self.look(photo(self.rng, light, ball, self.rng.uniform(1.35, 2.2)), before)
                    self.assertEqual((code, len(balls)), (FOUND, 1))
                    self.assertLess(math.hypot(balls[0].x - ball[0], balls[0].y - ball[1]), 3)
                    self.assertEqual(self.look(photo(self.rng, light), before)[1], [])  # 공이 없으면 찾지 않는다

    def test_big_change_is_not_used(self):
        """넓은 그림이 나타난 순간에는 비교하지 않는다."""
        dark = np.ones((SIZE * 4, SIZE * 4), np.float32)
        light = dark.copy()
        cv2.circle(light, (240, 240), 134, 2.5, -1)
        self.assertEqual(self.look(photo(self.rng, light, (60, 60)), photo(self.rng, dark)), (CHANGED, []))

    def test_place_the_ball_left_is_not_a_ball(self):
        """색이 있는 공이 떠난 자리: 녹색 매트가 드러나 녹색 값만 커지지만, 공이 새로 온 것은 아니다."""
        mat = np.full((SIZE, SIZE, 3), MAT_COLOR_BGR, np.uint8)
        with_ball = cv2.circle(mat.copy(), (60, 60), int(RADIUS), BALL_COLOR_BGR, -1, cv2.LINE_AA)
        self.assertEqual(self.look(mat, with_ball)[1], [])
        self.assertEqual(self.look(with_ball, mat)[0], FOUND)

    def test_two_touching_balls_are_not_one(self):
        light = random_picture(self.rng, "원")
        both = photo(self.rng, light, (50, 60))
        other = photo(self.rng, light, (67, 60))
        for ball in self.look(np.maximum(both, other), photo(self.rng, light))[1]:
            self.assertLess(min(abs(ball.x - 50), abs(ball.x - 67)), 3)


class PictureCamera(LightCamera):
    """매트에 그림을 비춘 카메라. 그림의 색을 공 색과 비슷하게 해서, 평소 방법으로는 공과 한 덩어리로 보이게 한다."""

    picture = None  # 화면 전체 크기의 빛 (0~1). 공 색 x 이 값이 매트에 비친다
    halo = 0.0  # 공 둘레 빛 번짐의 밝기 (0이면 없음)

    def read_frame(self):
        clean, balls = self.background, ([self.ball] if self.ball is not None else [])
        if self.picture is not None:
            self.background = self.picture
        try:
            frame = super().read_frame()
        finally:
            self.background = clean
        if frame is not None and self.halo:
            for x, y in balls:
                glow = tuple(c * self.halo for c in BALL_COLOR_BGR)
                center = (int(round(x * 16)), int(round(y * 16)))
                cv2.circle(frame, center, int(8 * 16 * 1.42**0.5), glow, -1, cv2.LINE_AA, 4)
                cv2.circle(frame, center, 8 * 16, BALL_COLOR_BGR, -1, cv2.LINE_AA, 4)
        return frame


class PictureTestCase(LightTestCase):
    check = True

    def setUp(self):
        super().setUp()
        self.camera.__class__ = PictureCamera
        self.camera.picture, self.camera.halo = None, 0.0
        self.engine.tracker.picture_ball_check = self.check

    def shine(self, *shapes, color=BALL_COLOR_BGR):
        """shapes = [(중심 mm, 반지름 mm, 밝기), ...]를 매트에 비춘다. 비우면 그림을 끈다.

        color가 공 색이면 평소 검출도 그림을 공 색으로 본다. 다른 색이면 새 방법(사진 비교)만 그림에 반응한다.
        """
        image = self.camera.background.copy()
        for spot, radius, level in shapes:
            x, y = self.px(*spot)
            shade = tuple(min(255, c * level) for c in color)
            cv2.circle(image, (int(x), int(y)), max(2, int(radius * 0.373)), shade, -1, cv2.LINE_AA)
        self.camera.picture = image if shapes else None

    def longest_gap(self):
        points = [self.mm((p.x, p.y)) for p in self.engine.tracker.trajectory]
        return max(math.dist(a, b) for a, b in zip(points, points[1:]))

    def turn(self, on):
        self.engine.tracker.picture_ball_check = on


class FieldReplayTests(PictureTestCase):
    def test_id_2490_long_gap(self):
        """그림이 있는 577mm 구간에서 공을 못 봤다. 그림이 그대로면 그 사이에서도 공을 찾는다."""
        points = POINTS[2490]
        gaps = [math.dist(a, b) for a, b in zip(points, points[1:])]
        k = max(range(20, len(gaps)), key=gaps.__getitem__)
        self.assertGreater(gaps[k], 570)
        steps = round(gaps[k] / gaps[k - 1])
        (ax, ay), (bx, by) = points[k], points[k + 1]
        between = [(ax + (bx - ax) * i / steps, ay + (by - ay) * i / steps) for i in range(1, steps)]
        pictures = [((3600 + 200 * i, 960 + 230 * (j - i / 2)), 90, 0.6) for i in range(3) for j in range(i + 1)]
        result = {}
        for on in (False, True):
            self.turn(on)
            self.shine(*pictures)
            self.play([points[0]] * (2 * FIELD_FPS))
            self.play(points[1 : k + 1] + between + points[k + 1 :])
            self.play([points[-1]] * (2 * FIELD_FPS))
            result[on] = self.longest_gap()
        print(f"\n[id 2490] 가장 긴 빈 구간: 끔 {result[False]:.0f}mm -> 켬 {result[True]:.0f}mm")
        self.assertGreater(result[False], 200)
        self.assertLess(result[True], 120)

    def replay_2495(self):
        """친 공이 맞은 공의 자리 바로 앞에 멈췄고, 빛 번짐 때문에 x1.4로 보인다 (멈춘 자리는 id 2499의 기록으로 짐작)."""
        points, hit, end = POINTS[2495], (3130.0, 1102.0), (3089.0, 1049.0)
        self.camera.halo = 0.0
        self.place_others(hit)
        self.play([points[0]] * (2 * FIELD_FPS))
        self.play(points[1:])
        self.camera.halo = 0.5
        (x, y), count = points[-1], 14
        for k in range(1, count + 1):
            a = 1 - (1 - k / count) ** 2
            self.place_others((hit[0] + 300 * a, hit[1] + 60 * a))
            self.play([(x + (end[0] - x) * a, y + (end[1] - y) * a)])
        self.play([end] * (3 * FIELD_FPS))
        self.assertTrue(self.logged("다른 공을 맞힘"))
        return end

    def test_id_2495_ends_with_stop(self):
        self.assertStopped(self.replay_2495(), 10)

    def test_id_2495_without_check(self):
        """검사를 끄면 현장처럼 화면 이탈로 끝난다 (이 시험이 현장 문제를 재현하고 있다는 확인)."""
        self.turn(False)
        self.replay_2495()
        self.assertNotEqual(self.reason, STOP_REASON)


class PictureOnMatTests(PictureTestCase):
    def test_stop_on_a_picture(self):
        for level in (0.45, 0.6, 0.7):
            with self.subTest(level=level):
                goal = (3300.0, 985.0)
                self.shine((goal, 90, level), ((2600.0, 970.0), 70, level))
                self.ready()
                self.roll(path(START, goal, 2900))
                self.rest(goal)
                self.assertStopped(goal)

    def test_removed_ball_spot_stays_unsure_under_a_picture(self):
        """공은 치웠는데 그림 때문에 '모름'으로 남은 자리. 그림이 켜진 채로 새 공이 와서 멈춰도 기록된다."""
        self.shine()
        self.place_others(PARKED)
        self.ready()
        self.camera.decoys = []
        self.shine((PARKED, 40, 0.6))
        self.show(START, 5 * FPS)
        self.assertEqual(len(self.remembered()), 1)
        self.roll(path(START, PARKED, 2900))
        self.rest(PARKED)
        self.assertStopped(PARKED, 10)

    def test_changing_pictures_do_not_steal_the_track(self):
        """공을 놓친 동안 그림이 계속 바뀌어도, 그림을 공으로 따라가지 않는다."""
        rng = np.random.default_rng(5)
        for k in range(8):
            with self.subTest(k=k):
                self.shine()
                self.show(None, 4 * FPS)  # 앞 시험의 공은 집어 갔다
                self.ready()
                points = path(START, (3400.0, 960.0), 2600)
                cut = len(points) // 2
                self.roll(points[:cut])
                x, y = points[cut - 1]
                for _ in range(int(2.6 * FPS)):
                    shapes = [
                        ((x + rng.uniform(-200, 900), y + rng.uniform(-250, 250)), rng.uniform(15, 120), rng.uniform(1.2, 1.6))
                        for _ in range(5)
                    ]
                    self.shine(*shapes, color=MAT_COLOR_BGR)
                    self.show(None)
                self.assertNear(self.end_mm, (x, y), 160)

    def test_new_dot_ahead_is_not_a_ball(self):
        """공만 한 밝은 점이 멀리 앞에 새로 생겨 가만히 있으면 굴러온 공이 아니다."""
        self.ready()
        points = path(START, (3400.0, 960.0), 2600)
        self.roll(points[:12])
        x, y = points[11]
        self.shine(((x + 320, y), 21.3, 1.5), color=MAT_COLOR_BGR)
        self.show(None, int(2.6 * FPS))
        self.assertNear(self.end_mm, (x, y), 12)


class SwitchOffTests(PictureTestCase):
    check = False

    def test_never_runs_when_off(self):
        goal = (3300.0, 985.0)
        self.shine((goal, 90, 0.6))
        with mock.patch.object(VisionEngine, "_find_on_picture", side_effect=AssertionError("꺼져 있으면 부르지 않는다")):
            self.ready()
            self.roll(path(START, goal, 2900))
            self.show(None, 3 * FPS)
        self.assertEqual(self.engine._picture_frames, [])
        self.assertEqual(self.logged("그림 위의 공 찾기"), [])

    def test_not_used_while_the_ball_is_visible(self):
        """평소 방법으로 공이 보이는 사진에서는 비교하지 않는다."""
        self.turn(True)
        with mock.patch.object(VisionEngine, "_search_on_picture", side_effect=AssertionError("공이 보인다")):
            self.ready()
            self.roll(path(START, (3300.0, 985.0), 2900))
            self.rest((3300.0, 985.0))
        self.assertEqual(self.reason, STOP_REASON)


del LightTestCase

if __name__ == "__main__":
    unittest.main()
