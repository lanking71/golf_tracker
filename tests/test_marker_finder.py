"""
마커 캘리브레이션 2단계 테스트: 사진에서 흰 점 찾기 (자동: 켬/끔 비교, 수동: 클릭한 곳에 붙이기).

정답 중심을 아는 그림(tests/marker_scene.py)으로 시험한다. 가장 중요한 것은 확실하지 않을 때
틀린 점을 고르지 않는 것이다. 그래서 애매한 장면은 '정답이거나 못 찾음'만 통과시킨다.
"""

import unittest

import cv2
import numpy as np

from src.lens import FramePreprocessor, new_camera_matrix_for, undistort_points
from src.marker_calibration import compute_mat_corners, dot_warnings
from src.marker_finder import combine_frames, find_marker, marker_diameter_range, snap_to_marker
from tests.marker_scene import FRAME, MAT_MM, SITE, Scene, W, H

RANGE = marker_diameter_range(FRAME[0], W)
ENDS = [(150, 150), (W - 150, 150), (W - 150, H - 150), (150, H - 150)]
SITE_TO_PX = cv2.getPerspectiveTransform(np.array(MAT_MM, np.float32), np.array(SITE, np.float32))
WHITE = (238, 242, 242)


def close_up(index, size=(300, 240)):
    """현장 화면에서 점 하나 둘레만 잘라낸 장면과 점 위치(mm). index마다 위치·잡티가 달라진다."""
    rng = np.random.default_rng(1000 + index)
    end = ENDS[index % 4]
    x, y = end[0] + rng.uniform(-30, 30), end[1] + rng.uniform(-30, 30)
    center = cv2.perspectiveTransform(np.array([[[x, y]]], np.float64), SITE_TO_PX)[0][0]
    origin = np.round(center - np.array(size) / 2 + rng.uniform(-20, 20, 2))
    return Scene(size, origin, seed=index), x, y, rng


def measure(count, method="auto", prepare=None, **shoot):
    """점 count개를 찾아 정답과의 거리를 잰다. method: "auto", "click"(끈 사진 없이), "click_off"(끈 사진 사용). 반환: (px 오차 목록, mm 오차 목록, 못 찾은 이유 목록)."""
    errors_px, errors_mm, reasons = [], [], []
    for index in range(count):
        scene, x, y, rng = close_up(index)
        if prepare:
            prepare(scene)
        truth = scene.px(x, y)
        on = combine_frames(scene.shoot(scene.light(x, y), **shoot))
        if method == "auto":
            offs = [combine_frames(scene.shoot()) for _ in range(2)]
            result = find_marker(on, offs, RANGE)
        else:
            off = combine_frames(scene.shoot()) if method == "click_off" else None
            result = snap_to_marker(on, np.array(truth) + rng.uniform(-12, 12, 2), RANGE, off=off)
        if result.spot is None:
            reasons.append(result.reason)
            continue
        found = (result.spot.x, result.spot.y)
        mm = cv2.perspectiveTransform(np.array([[found]], np.float64), scene.to_mm)[0][0]
        errors_px.append(float(np.hypot(found[0] - truth[0], found[1] - truth[1])))
        errors_mm.append(float(np.hypot(mm[0] - x, mm[1] - y)))
    return errors_px, errors_mm, reasons


class AutoFindTests(unittest.TestCase):
    def assertAccurate(self, max_px, **kwargs):
        errors, _mm, reasons = measure(12, **kwargs)
        self.assertEqual(reasons, [])
        self.assertLess(max(errors), max_px)

    def test_normal_dot(self):
        self.assertAccurate(0.06)

    def test_result_has_size_roundness_and_contrast(self):
        scene, x, y, _ = close_up(0)
        spot = find_marker(
            combine_frames(scene.shoot(scene.light(x, y), power=110)), [combine_frames(scene.shoot())], RANGE
        ).spot
        true_diameter = 2 * np.sqrt(scene.light(x, y).sum() / np.pi)
        self.assertAlmostEqual(spot.diameter_px, true_diameter, delta=1.0)
        self.assertTrue(spot.is_round)
        self.assertGreater(spot.contrast, 80)
        self.assertLess(spot.contrast, 115)

    def test_dim_dot(self):
        self.assertAccurate(0.15, power=25)

    def test_too_dim_dot_is_not_found(self):
        self.assertEqual(measure(8, power=6)[2], ["not_found"] * 8)

    def test_whole_picture_brightness_changes(self):
        """카메라 자동 노출로 화면 전체가 밝아지거나 어두워져도 찾는다."""
        self.assertAccurate(0.08, gain=1.25)
        self.assertAccurate(0.08, gain=0.75)

    def test_glowing_overexposed_dot(self):
        self.assertAccurate(0.1, power=260, blur=3.0)

    def test_noisy_picture(self):
        self.assertAccurate(0.25, prepare=lambda s: setattr(s, "noise", 9.0), power=60)

    def test_wrinkles_and_shadow_on_green_mat(self):
        self.assertAccurate(0.3, prepare=lambda s: s.add_wrinkles())
        self.assertAccurate(0.1, prepare=lambda s: s.add_shadow())
        self.assertAccurate(0.4, prepare=lambda s: (s.add_wrinkles(), s.add_shadow()), power=30)

    def test_missing_dot_is_not_found(self):
        for gain in (1.0, 0.75, 1.25):
            scene, *_ = close_up(3)
            scene.add_circle(*[v + 60 for v in ENDS[3]], 43, WHITE)  # 가만히 있는 공
            scene.add_shadow()
            offs = [combine_frames(scene.shoot()), combine_frames(scene.shoot())]
            result = find_marker(combine_frames(scene.shoot(gain=gain)), offs, RANGE)
            self.assertIsNone(result.spot)
            self.assertEqual(result.reason, "not_found")

    def test_white_ball_cup_and_digits_are_ignored(self):
        for index in range(8):
            scene, x, y, _ = close_up(index)
            scene.add_circle(x + 75, y, 43, WHITE)
            scene.add_circle(x - 110, y + 30, 108, WHITE)
            text = np.zeros((scene.height, scene.width, 3), np.uint8)
            cv2.putText(text, "8", (20, 90), cv2.FONT_HERSHEY_SIMPLEX, 3, WHITE, 9, cv2.LINE_AA)
            scene.base = np.maximum(scene.base, text.astype(np.float32))
            offs = [combine_frames(scene.shoot()) for _ in range(2)]
            spot = find_marker(combine_frames(scene.shoot(scene.light(x, y))), offs, RANGE).spot
            truth = scene.px(x, y)
            self.assertLess(np.hypot(spot.x - truth[0], spot.y - truth[1]), 0.2)

    def test_ball_that_arrives_and_stays_is_not_a_dot(self):
        """켠 사진을 찍는 동안 공이 와서 멈췄다: 뒤에 찍은 끈 사진에도 있으므로 걸러진다."""
        scene, x, y, _ = close_up(1)
        before = combine_frames(scene.shoot())
        scene.add_circle(x, y, 80, WHITE)  # 크기까지 점과 같은 경우
        on, after = combine_frames(scene.shoot()), combine_frames(scene.shoot())
        self.assertIsNone(find_marker(on, [before, after], RANGE).spot)

    def test_partly_cut_dot(self):
        """조금 잘리면 '둥글지 않음' 표시, 많이 잘리면 못 찾음. 1/4·절반만 보이는 점은 절대 받지 않는다."""
        cases = {0.7: "warn", 0.3: None, 0.0: None, "quarter": None}
        for cut, expected in cases.items():
            for index in range(4):
                with self.subTest(cut=cut, index=index):
                    scene, x, y, _ = close_up(index)
                    if cut == "quarter":
                        light = scene.light(x, y, keep=lambda mx, my: (mx > x) & (my > y))
                    else:
                        light = scene.light(x, y, keep=lambda mx, my: mx < x + cut * 40)
                    result = find_marker(combine_frames(scene.shoot(light)), [combine_frames(scene.shoot())], RANGE)
                    if expected == "warn":
                        # 못 찾음도 괜찮지만, 찾았다면 둥글지 않다고 알려야 한다
                        self.assertTrue(result.spot is None or not result.spot.is_round)
                    else:
                        self.assertIsNone(result.spot)

    def test_dot_cut_by_the_picture_edge_is_not_found(self):
        scene, x, y, _ = close_up(0)
        cx = scene.px(x, y)[0]
        left = int(cx) + 5  # 점의 왼쪽 절반이 화면 밖
        on, off = combine_frames(scene.shoot(scene.light(x, y))), combine_frames(scene.shoot())
        self.assertIsNone(find_marker(on[:, left:], [off[:, left:]], RANGE).spot)

    def test_two_dots_are_ambiguous(self):
        scene, x, y, _ = close_up(0)
        light = np.maximum(scene.light(x, y), scene.light(x + 160, y + 40))
        result = find_marker(combine_frames(scene.shoot(light)), [combine_frames(scene.shoot())], RANGE)
        self.assertEqual((result.spot, result.reason), (None, "ambiguous"))

    def test_wrong_size(self):
        for diameter in (38, 125):
            scene, x, y, _ = close_up(0)
            on = combine_frames(scene.shoot(scene.light(x, y, diameter)))
            result = find_marker(on, [combine_frames(scene.shoot())], RANGE)
            self.assertEqual((result.spot, result.reason), (None, "bad_size"), diameter)


def draw_person(rng, near):
    """다리·신발·퍼터 머리·퍼터 막대 중 하나를 near 근처에 그리는 함수를 만든다 (크기는 현장 화면 기준 px)."""
    kind = rng.choice(["leg", "shoe", "head", "shaft"])
    color = [float(rng.uniform(140, 250))] * 3
    start = np.array(near) + rng.normal(0, 45, 2)
    angle = float(rng.uniform(0, 180))
    far = 600 * np.array([np.cos(np.radians(angle)), np.sin(np.radians(angle))])
    leg, length, thick = int(rng.uniform(34, 50)), float(rng.uniform(34, 46)), float(rng.uniform(9, 16))

    def draw(picture, shift=(0.0, 0.0)):
        p = start + np.array(shift)
        a, b = tuple(int(v) for v in p), tuple(int(v) for v in p + far)
        if kind == "leg":
            cv2.line(picture, a, b, color, leg)
        elif kind == "shoe":
            cv2.ellipse(picture, a, (52, 19), angle, 0, 360, color, -1, cv2.LINE_AA)
        elif kind == "head":
            cv2.fillPoly(picture, [np.int32(cv2.boxPoints((a, (length, thick), angle)))], color)
        else:
            cv2.line(picture, a, b, color, 5)

    return draw


class PersonPassingTests(unittest.TestCase):
    """켠 사진을 찍을 때만 다리·퍼터가 들어와 다른 곳도 밝아진 경우."""

    def _run(self, with_dot, moving, count=30):
        found = 0
        for index in range(count):
            scene, x, y, rng = close_up(index, size=(420, 340))
            truth = scene.px(x, y)
            draw = draw_person(rng, truth)
            speed = rng.uniform(15, 50) * np.array([1.0, 0.3]) if moving else np.zeros(2)
            off = combine_frames(scene.shoot(count=3))
            light = scene.light(x, y) if with_dot else None
            on = combine_frames(scene.shoot(light, over=lambda p, i: draw(p, speed * (i - 2))))
            spot = find_marker(on, [off, off], RANGE).spot
            if spot is None:
                continue
            self.assertTrue(with_dot, f"점이 없는데 찾았다고 함 (장면 {index})")
            self.assertLess(np.hypot(spot.x - truth[0], spot.y - truth[1]), 0.5, f"틀린 점을 고름 (장면 {index})")
            found += 1
        return found

    def test_moving_person(self):
        self.assertGreaterEqual(self._run(True, moving=True), 20)  # 점을 가리지 않았으면 대부분 찾는다

    def test_person_standing_still(self):
        self.assertGreaterEqual(self._run(True, moving=False), 12)

    def test_no_dot_but_person(self):
        self.assertEqual(self._run(False, moving=True, count=20), 0)
        self.assertEqual(self._run(False, moving=False, count=20), 0)


class SnapTests(unittest.TestCase):
    """수동: 클릭한 곳 근처의 점 중심에 붙이기."""

    def test_click_near_the_dot_snaps_to_its_center(self):
        errors, _mm, reasons = measure(12, method="click")
        self.assertEqual(reasons, [])
        self.assertLess(max(errors), 0.1)

    def test_dot_next_to_ball_and_digit(self):
        found = 0
        for index in range(12):
            scene, x, y, rng = close_up(index)
            scene.add_circle(x - 75, y + 20, 43, WHITE)
            truth = scene.px(x, y)
            digit = np.zeros((scene.height, scene.width), np.uint8)
            place = (int(truth[0]) + 32, int(truth[1]) + 40)
            cv2.putText(digit, str(index % 4 + 1), place, cv2.FONT_HERSHEY_SIMPLEX, 3.4, 255, 9, cv2.LINE_AA)
            light = np.maximum(scene.light(x, y), digit.astype(np.float32) / 255)
            image = combine_frames(scene.shoot(light))
            spot = snap_to_marker(image, np.array(truth) + rng.uniform(-10, 10, 2), RANGE).spot
            if spot is not None:
                found += 1
                self.assertLess(np.hypot(spot.x - truth[0], spot.y - truth[1]), 0.2)
        self.assertGreaterEqual(found, 10)

    def test_nothing_there(self):
        for index in range(4):
            scene, x, y, _ = close_up(index)
            scene.add_shadow()
            result = snap_to_marker(combine_frames(scene.shoot()), scene.px(x, y), RANGE)
            self.assertEqual((result.spot, result.reason), (None, "not_found"))

    def test_ball_is_not_a_dot(self):
        scene, x, y, _ = close_up(2)
        scene.add_circle(x, y, 43, WHITE)
        result = snap_to_marker(combine_frames(scene.shoot()), scene.px(x, y), RANGE)
        self.assertEqual((result.spot, result.reason), (None, "bad_size"))

    def test_dot_too_far_from_the_click(self):
        scene, x, y, _ = close_up(0)
        px, py = scene.px(x, y)
        image = combine_frames(scene.shoot(scene.light(x, y)))
        self.assertIsNone(snap_to_marker(image, (px + 50, py), RANGE).spot)
        self.assertIsNotNone(snap_to_marker(image, (px + 50, py), RANGE, search_radius=60).spot)

    def test_two_dots(self):
        scene, x, y, _ = close_up(0)
        light = np.maximum(scene.light(x, y), scene.light(x + 110, y))
        image = combine_frames(scene.shoot(light))
        a, b = np.array(scene.px(x, y)), np.array(scene.px(x + 110, y))
        self.assertEqual(snap_to_marker(image, (a + b) / 2, RANGE).reason, "ambiguous")  # 가운데 클릭
        spot = snap_to_marker(image, b + 3, RANGE).spot  # 한 점의 안쪽을 클릭
        self.assertLess(np.hypot(spot.x - b[0], spot.y - b[1]), 0.2)

    def test_wrinkles_or_shadow_never_give_a_far_off_center(self):
        """끈 사진이 없어 주름·그림자에 약하다: 못 찾는 것은 괜찮지만, 찾았으면 1.5px(약 4mm) 안이어야 한다."""
        for prepare in (lambda s: s.add_wrinkles(), lambda s: s.add_shadow()):
            for power in (40, 110):
                errors, _mm, _reasons = measure(15, method="click", prepare=prepare, power=power)
                self.assertLess(max(errors, default=0), 1.5)

    def test_off_picture_makes_clicks_safe_near_shadows_and_wrinkles(self):
        """끈 사진을 함께 주면 그림자 경계·주름·어두운 점도 모두 정확히 찾는다 (3단계: 수동도 끈 사진부터 찍는다)."""
        for limit, options in (
            (0.06, {"prepare": lambda s: s.add_shadow()}),
            (0.08, {"prepare": lambda s: s.add_shadow(), "gain": 0.75}),
            (0.3, {"prepare": lambda s: s.add_wrinkles()}),
        ):
            errors, _mm, reasons = measure(12, method="click_off", **options)
            self.assertEqual(reasons, [])
            self.assertLess(max(errors), limit)

    def test_off_picture_removes_a_ball_under_the_click(self):
        scene, x, y, _ = close_up(2)
        scene.add_circle(x, y, 80, WHITE)  # 점과 크기까지 같은 흰 물체
        on, off = combine_frames(scene.shoot()), combine_frames(scene.shoot())
        self.assertIsNone(snap_to_marker(on, scene.px(x, y), RANGE, off=off).spot)

    def test_click_outside_the_picture(self):
        image = np.zeros((100, 100), np.float32)
        for click in ((-500, 50), (50, 900), (0, 0), (99, 99)):
            self.assertIsNone(snap_to_marker(image, click, RANGE).spot)


class CombineFramesTests(unittest.TestCase):
    def test_middle_value_removes_things_seen_only_briefly(self):
        frames = [np.full((4, 4, 3), 50, np.uint8) for _ in range(5)]
        frames[1][:] = 250
        frames[3][:] = 0
        np.testing.assert_array_equal(combine_frames(frames), np.full((4, 4), 50, np.float32))
        np.testing.assert_array_equal(combine_frames(frames[:2]), np.full((4, 4), 150, np.float32))

    def test_no_frames(self):
        with self.assertRaises(ValueError):
            combine_frames([])


class WholePictureTests(unittest.TestCase):
    """1920x1080 사진 전체에서 점 4개를 찾아 매트 모서리까지 계산한다."""

    def _markers(self):
        order = (2, 3, 0, 1)  # 게임이 180도 돌아간 경우 (지침서 A-2)
        return [{"no": n, "x_mm": ENDS[i][0], "y_mm": ENDS[i][1]} for n, i in enumerate(order, start=1)]

    def _find_all(self, take):
        """take(점 또는 None) -> 합친 사진. 점마다 찾아서 {번호: MarkerSpot}."""
        off = take(None)
        spots = {}
        for marker in self._markers():
            result = find_marker(take(marker), [off], RANGE)
            self.assertIsNotNone(result.spot, (marker, result.reason))
            spots[marker["no"]] = result.spot
        return spots

    def _corners(self, spots):
        pixels = {no: (spot.x, spot.y) for no, spot in spots.items()}
        return compute_mat_corners(self._markers(), pixels, W, H, FRAME)

    def test_four_dots_to_mat_corners(self):
        scene = Scene(seed=1)
        scene.add_circle(400, 950, 43, WHITE)
        spots = self._find_all(
            lambda m: combine_frames(scene.shoot(scene.light(m["x_mm"], m["y_mm"]) if m else None, count=1))
        )
        result = self._corners(spots)
        self.assertIsNone(result.problem)
        for got, want in zip(result.corners, SITE):
            self.assertLess(np.hypot(got[0] - want[0], got[1] - want[1]), 0.5)
        self.assertEqual(dot_warnings(self._markers(), spots, result.corners, W, H), [])
        # 점 하나가 공 크기였다면 알려 준다
        spots[1].diameter_px *= 0.55
        spots[2].roundness = 0.82
        self.assertEqual(
            dot_warnings(self._markers(), spots, result.corners, W, H), ["dot_not_round", "dot_size_mismatch"]
        )

    def test_screen_rotated_180_with_lens_correction(self):
        """카메라 원본은 뒤집히고 휘어 있다. 엔진의 전처리(회전 + 렌즈 보정)를 거친 사진에서도 제자리를 찾는다."""
        k1, k2 = -0.3, 0.08
        width, height = FRAME
        pre = FramePreprocessor({"rotate": 180, "process_scale": 1.0, "undistort_k1": k1, "undistort_k2": k2})
        # 카메라가 찍었을 휘어진 사진 만들기: 휘어진 사진의 각 픽셀이, 편 사진의 어디에서 오는지 계산한다
        xs, ys = np.meshgrid(np.arange(width, dtype=np.float64), np.arange(height, dtype=np.float64))
        points = undistort_points(np.stack([xs.ravel(), ys.ravel()], axis=1), width, height, k1, k2)
        flat = new_camera_matrix_for(width, height, k1, k2)
        map_x = (points[:, 0] * flat[0, 0] + flat[0, 2]).reshape(height, width).astype(np.float32)
        map_y = (points[:, 1] * flat[1, 1] + flat[1, 2]).reshape(height, width).astype(np.float32)
        scene = Scene(seed=2)

        def take(marker):
            light = scene.light(marker["x_mm"], marker["y_mm"]) if marker else None
            straight = scene.shoot(light, count=1)[0]
            raw = cv2.rotate(cv2.remap(straight, map_x, map_y, cv2.INTER_LINEAR), cv2.ROTATE_180)
            return combine_frames([pre.process(raw)])

        spots = self._find_all(take)
        for marker in self._markers():
            want, got = scene.px(marker["x_mm"], marker["y_mm"]), spots[marker["no"]]
            self.assertLess(np.hypot(got.x - want[0], got.y - want[1]), 0.3)
        self.assertIsNone(self._corners(spots).problem)


if __name__ == "__main__":
    unittest.main()
