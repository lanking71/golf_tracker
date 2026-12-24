"""
마커 캘리브레이션 1단계 테스트: 흰 점 4개(mm + 픽셀)로 매트 네 끝점 계산, 방향·비율 검사, 소수 모서리 저장.

정답을 아는 가상 매트를 쓴다: 현장에서 저장된 모서리(2026-12-22)를 정답으로 두고, 그 매트 위의 점이
화면 어디에 보이는지 계산해서 넣은 뒤, 정답 모서리가 다시 나오는지 본다.
"""

import json
import unittest

import cv2
import numpy as np

import src.config
from src.calibration import Calibration
from src.engine import VisionEngine
from src.marker_calibration import check_markers, compute_mat_corners
from src.tracker import TrackerState
from src.ui.main_window import MainWindow
from tests.base import EngineTestCase
from tests.fake_camera import MAT_CORNERS, FakeCamera

W, H = 4420, 1920
FRAME = (1920, 1080)
SITE = [(182, 213), (1832, 192), (1849, 921), (152, 942)]  # 현장 모서리 (정수)
SITE_EXACT = [(182.37, 213.81), (1832.64, 192.45), (1849.12, 921.73), (152.58, 942.29)]


def make_markers(inset=150, order=(2, 3, 0, 1), width=W, height=H):
    """점 4개. order: 게임의 1~4번이 각각 매트의 어느 끝(0 좌상, 1 우상, 2 우하, 3 좌하)인지.

    기본값은 게임이 180도 돌아간 경우(지침서 A-2 표)다.
    """
    ends = [
        (inset, inset), (width - inset, inset), (width - inset, height - inset), (inset, height - inset),
    ]
    return [{"no": no, "x_mm": ends[i][0], "y_mm": ends[i][1]} for no, i in enumerate(order, start=1)]


def look(markers, corners, width=W, height=H):
    """매트 모서리가 corners에 보일 때 각 점이 보이는 픽셀 {번호: (x, y)}."""
    mat = np.array([(0, 0), (width, 0), (width, height), (0, height)], np.float32)
    matrix = cv2.getPerspectiveTransform(mat, np.array(corners, np.float32))
    points = np.array([[(m["x_mm"], m["y_mm"]) for m in markers]], np.float64)
    seen = cv2.perspectiveTransform(points, matrix)[0]
    return {m["no"]: (float(x), float(y)) for m, (x, y) in zip(markers, seen)}


class ComputeCornersTests(unittest.TestCase):
    def assertCorners(self, result, expected, delta=0.01):
        self.assertIsNone(result.problem)
        for got, want in zip(result.corners, expected):
            self.assertAlmostEqual(got[0], want[0], delta=delta)
            self.assertAlmostEqual(got[1], want[1], delta=delta)

    def test_mat_corners_are_found_for_inset_0_and_150(self):
        for inset in (0, 150):
            for site in (SITE, SITE_EXACT):
                with self.subTest(inset=inset, site=site):
                    markers = make_markers(inset)
                    result = compute_mat_corners(markers, look(markers, site), W, H, FRAME)
                    self.assertCorners(result, site)
                    self.assertEqual(result.warnings, [])

    def test_marker_numbers_do_not_matter_only_mm(self):
        # 게임마다 번호의 뜻이 다르다: 180도 켬(A-2 표), 예전 방식(1번 = 0,0), 그 밖의 순서
        for order in ((2, 3, 0, 1), (0, 1, 2, 3), (1, 0, 3, 2), (3, 1, 0, 2)):
            with self.subTest(order=order):
                markers = make_markers(order=order)
                self.assertCorners(compute_mat_corners(markers, look(markers, SITE), W, H, FRAME), SITE)

    def _wrong_direction(self, order):
        """점은 제자리에 보이는데 게임이 mm를 틀리게(order만큼 뒤집어) 보낸 경우."""
        true_markers = make_markers(order=(0, 1, 2, 3))
        return compute_mat_corners(make_markers(order=order), look(true_markers, SITE), W, H, FRAME)

    def test_mm_rotated_180_is_refused(self):
        result = self._wrong_direction((2, 3, 0, 1))
        self.assertEqual(result.problem, "rotated_180")
        self.assertIsNotNone(result.corners)  # 화면에 보여줄 수 있게 계산값은 남는다

    def test_mirrored_mm_is_refused(self):
        self.assertEqual(self._wrong_direction((1, 0, 3, 2)).problem, "mirrored")  # 좌우
        self.assertEqual(self._wrong_direction((3, 2, 1, 0)).problem, "mirrored")  # 상하

    def test_quarter_turn_and_two_swapped_markers_are_refused(self):
        self.assertEqual(self._wrong_direction((1, 2, 3, 0)).problem, "bad_corners")  # 90도
        self.assertEqual(self._wrong_direction((1, 0, 2, 3)).problem, "bad_corners")  # 두 점만 바뀜

    def test_pixels_in_a_line_are_refused(self):
        line = {1: (100, 100), 2: (200, 200), 3: (300, 300), 4: (900, 200)}
        self.assertEqual(compute_mat_corners(make_markers(), line, W, H, FRAME).problem, "bad_corners")

    def test_missing_or_broken_pixel_is_refused(self):
        markers = make_markers()
        for broken in (None, (float("nan"), 10), ("a", 10), (10,)):
            pixels = look(markers, SITE)
            pixels[3] = broken
            self.assertEqual(compute_mat_corners(markers, pixels, W, H, FRAME).problem, "bad_markers", broken)

    def test_mat_end_outside_the_frame_is_refused(self):
        # 점은 화면 안이지만, 계산한 매트 왼쪽 끝이 화면 밖인 경우
        outside = [(-20, 213), (1832, 192), (1849, 921), (-25, 942)]
        markers = make_markers()
        pixels = look(markers, outside)
        self.assertTrue(all(x > 0 for x, _ in pixels.values()))
        self.assertEqual(compute_mat_corners(markers, pixels, W, H, FRAME).problem, "corners_out_of_frame")
        self.assertIsNone(compute_mat_corners(markers, pixels, W, H).problem)  # 화면 크기를 모르면 검사하지 않는다

    def test_wrong_mat_ratio_is_only_a_warning(self):
        square = [(400, 100), (1200, 100), (1200, 900), (400, 900)]
        markers = make_markers()
        result = compute_mat_corners(markers, look(markers, square), W, H, FRAME)
        self.assertCorners(result, square)
        self.assertEqual(result.warnings, ["aspect_mismatch"])


class CheckMarkersTests(unittest.TestCase):
    def test_good_markers(self):
        for inset in (0, 150):
            self.assertIsNone(check_markers(make_markers(inset), W, H))

    def test_wrong_count_or_shape(self):
        good = make_markers()
        for value in (None, "abcd", {}, [], good[:3], good + [good[0]], [1, 2, 3, 4]):
            self.assertEqual(check_markers(value, W, H), "bad_markers", value)

    def test_wrong_values(self):
        for change in (
            {"no": 2}, {"no": 0}, {"no": 5}, {"no": "1"}, {"no": True}, {"no": None}, {"no": [1]},
            {"x_mm": "10"}, {"x_mm": None}, {"y_mm": True}, {"x_mm": float("nan")}, {"y_mm": float("inf")},
            {"x_mm": -1}, {"x_mm": W + 1}, {"y_mm": -0.5}, {"y_mm": H + 1},
        ):
            markers = make_markers()
            markers[0].update(change)
            self.assertEqual(check_markers(markers, W, H), "bad_markers", change)

    def test_markers_in_a_line_or_too_close(self):
        for points in (
            [(100, 100), (1000, 100), (2000, 100), (4000, 100)],  # 한 줄
            [(100, 100), (2000, 100), (4000, 100), (4000, 1800)],  # 세 점이 한 줄
            [(100, 100), (200, 100), (200, 200), (100, 200)],  # 너무 가까움
        ):
            markers = [{"no": n, "x_mm": x, "y_mm": y} for n, (x, y) in enumerate(points, start=1)]
            self.assertEqual(check_markers(markers, W, H), "bad_markers", points)


def site_settings(corners, matrix):
    """현장 설정 파일과 같은 모양의 calibration 항목 (JSON으로 저장했다가 읽은 것)."""
    return json.loads(json.dumps({
        "mat_width_mm": W, "mat_height_mm": H, "filter_outside_mat": True, "auto_detect": False,
        "mat_hsv_lower": [35, 40, 40], "mat_hsv_upper": [85, 255, 255],
        "corners": [list(c) for c in corners], "perspective_matrix": matrix.tolist(),
        "frame_size": [1920, 1080], "undistort_k1": -0.7, "lens_signature": "",
    }))


def old_matrix(corners):
    """예전 코드가 정수 모서리로 만들던 변환 행렬."""
    mat = np.array([(0, 0), (W, 0), (W, H), (0, H)], np.float32)
    return cv2.getPerspectiveTransform(np.array(corners, np.float32), mat)


class IntegerCornersUnchangedTests(EngineTestCase):
    """기존 settings.json(정수 모서리)이 그대로 읽히고, 다시 저장해도 값이 바뀌지 않는지."""

    def test_loading_and_saving_keeps_every_value(self):
        saved = site_settings(SITE, old_matrix(SITE))
        calibration = Calibration(saved)
        self.assertEqual(calibration.corners, SITE)
        self.assertTrue(all(type(v) is int for corner in calibration.corners for v in corner))
        np.testing.assert_array_equal(calibration.matrix, np.array(saved["perspective_matrix"]))
        calibration.save()
        text = src.config.SETTINGS_PATH.read_text(encoding="utf-8")
        # 값뿐 아니라 글자까지 같은지 (182가 182.0으로 바뀌지 않는지)
        self.assertEqual(json.dumps(json.loads(text)["calibration"]), json.dumps(saved))

    def test_recomputed_matrix_and_inside_check_are_the_same_as_before(self):
        calibration = Calibration(site_settings(SITE, old_matrix(SITE)))
        calibration.set_mat_size(W, H)  # 저장된 모서리로 행렬을 다시 계산
        np.testing.assert_array_equal(calibration.matrix, old_matrix(SITE))
        contour = np.array(SITE, np.int32)
        for x in range(140, 1860, 43):
            for y in (191, 192, 200, 213, 500, 921, 930, 942, 943):
                before = cv2.pointPolygonTest(contour, (float(x), float(y)), False) >= 0
                self.assertEqual(calibration.is_inside(x, y), before, (x, y))

    def test_existing_ways_still_cut_to_whole_pixels(self):
        calibration = Calibration({})
        calibration.set_corners(SITE_EXACT)  # 앱의 ALIGN corners, 자동 검출이 쓰는 기존 방식
        self.assertEqual(calibration.corners, SITE)

    def test_broken_corners_do_not_crash(self):
        for corners in ([[float("nan"), 1]] * 4, [[float("inf"), 1]] * 4, [["a", 1]] * 4, [1, 2]):
            self.assertEqual(Calibration({"corners": corners}).corners, [], corners)


class ExactCornersTests(EngineTestCase):
    """소수 모서리: 저장한 뒤 엔진을 다시 켜도 그대로이고, 다른 기능이 소수를 잘라 버리지 않는지."""

    EXACT = [(x + dx, y + dy) for (x, y), (dx, dy) in zip(MAT_CORNERS, ((0.375, 0.5), (-0.25, 0.625), (-0.5, -0.125), (0.75, -0.375)))]

    def _calibrate(self):
        self.step()
        self.engine.calibration.set_mat_size(W, H)
        self.engine.calibration.set_corners(self.EXACT, exact=True)
        self.engine._save_calibration()

    def _restart(self):
        engine = VisionEngine(camera=FakeCamera())
        self.addCleanup(engine.shutdown)
        engine.process_frame(now=1.0)
        return engine

    def test_exact_corners_survive_a_restart(self):
        self._calibrate()
        matrix = self.engine.calibration.matrix.copy()
        engine = self._restart()
        self.assertTrue(engine.calibration.is_calibrated())
        self.assertIsNone(engine.calibration_warning)
        self.assertEqual(engine.calibration.corners, self.EXACT)
        np.testing.assert_array_equal(engine.calibration.matrix, matrix)

    def test_corner_ends_map_to_mat_ends(self):
        self._calibrate()
        for corner, want in zip(self.EXACT, ((0, 0), (W, 0), (W, H), (0, H))):
            got = self.engine.calibration.pixel_to_real(*corner)
            self.assertAlmostEqual(got[0], want[0], delta=0.05)
            self.assertAlmostEqual(got[1], want[1], delta=0.05)

    def test_inside_check_uses_the_decimals(self):
        calibration = Calibration({})
        calibration.set_corners([(10.5, 10.5), (100.5, 10.5), (100.5, 60.5), (10.5, 60.5)], exact=True)
        self.assertFalse(calibration.is_inside(10, 30))  # 정수로 자르면 안쪽이 되어 버린다
        self.assertTrue(calibration.is_inside(11, 30))
        self.assertTrue(calibration.is_inside(100, 30))
        self.assertFalse(calibration.is_inside(101, 30))

    def test_rotating_the_screen_twice_keeps_the_decimals(self):
        self._calibrate()
        self.assertTrue(self.engine.set_rotation(180))
        self.step()
        first = self.engine.calibration.corners[0]
        width, height = self.engine.frame_size
        self.assertEqual(first, (width - 1 - self.EXACT[2][0], height - 1 - self.EXACT[2][1]))
        self.assertTrue(self.engine.set_rotation(0))
        self.step()
        self.assertEqual(self.engine.calibration.corners, self.EXACT)

    def test_dragging_one_corner_keeps_the_others(self):
        self._calibrate()
        self.assertTrue(self.engine.tracker.calibrate())
        x, y = MAT_CORNERS[0]
        self.assertIsNone(self.engine.move_calibration_corner(0, x + 5, y + 5))
        self.assertEqual(self.engine.calibration.corners, [(x + 5, y + 5), *self.EXACT[1:]])

    def test_window_draws_exact_corners(self):
        self._calibrate()
        window = MainWindow(self.engine)
        self.addCleanup(window.close)
        errors = self.engine.error_count
        self.step()
        self.assertTrue(self.engine.tracker.calibrate())
        self.assertEqual(self.engine.tracker.state, TrackerState.CALIBRATING)
        self.step()
        window._draw_calibration_corners(self.camera.read_frame().copy(), self.engine.calibration.corners)
        self.assertEqual(self.engine.error_count, errors)


if __name__ == "__main__":
    unittest.main()
