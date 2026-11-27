"""
30단계: 렌즈 왜곡 보강(k1·k2, 매트에 맞춰 확대)과 왜곡 자동 맞추기 테스트.

자동 맞추기는 '정답을 아는 가짜 사진'으로 시험한다:
1) 곧은 직사각형 녹색 매트를 그린 '펴진 세상'을 정하고,
2) 알고 있는 k1·k2로 일부러 휘게 찍은 사진(원본)을 만든 뒤,
3) 자동 맞추기가 그 k1·k2를 다시 찾아내는지 본다.
"""

import unittest

import cv2
import numpy as np

from src.calibration import Calibration
from src.config import load_settings
from src.lens import (
    FramePreprocessor,
    distorted_radius,
    fold_radius,
    mat_fit_camera_matrix,
    undistort_points,
    undistorted_radius,
)
from src.lens_fit import fit_lens_from_mat
from src.static_objects import StaticObjectMap
from tests.base import EngineTestCase

MAT_HSV_LOWER = [35, 40, 40]
MAT_HSV_UPPER = [85, 255, 255]
TRUE_K1 = -0.65
TRUE_K2 = 0.35


def make_distorted_mat(width=960, height=540, k1=TRUE_K1, k2=TRUE_K2, occlude=False):
    """곧은 녹색 매트를 (k1, k2) 렌즈로 휘게 찍은 가짜 원본 사진을 만든다.

    원본의 각 픽셀이 '펴진 세상'의 어디를 찍은 것인지(undistort_points) 계산해서,
    그 자리가 매트 안이면 녹색으로 칠한다. 매트는 펴진 세상에서 곧은 직사각형이다.
    """
    ys, xs = np.mgrid[0:height, 0:width]
    pixels = np.stack([xs.ravel(), ys.ravel()], axis=1).astype(np.float64)
    world = undistort_points(pixels, width, height, k1, k2).reshape(height, width, 2)
    inside = (np.abs(world[..., 0]) < 0.52) & (world[..., 1] > -0.20) & (world[..., 1] < 0.24)
    image = np.full((height, width, 3), (90, 90, 90), dtype=np.uint8)
    image[inside] = (40, 140, 60)  # 녹색 (HSV 색상 약 60)
    if occlude:
        # 매트 위쪽 테두리를 사람이 가린 것처럼 어두운 덩어리를 그린다
        cv2.circle(image, (int(width * 0.62), int(height * 0.22)), int(height * 0.12), (30, 30, 30), -1)
    return image


class LensMathTests(unittest.TestCase):
    def test_undistorted_radius_inverts_k1_k2_model(self):
        r_u = np.linspace(0, 0.7, 50)
        for k1, k2 in [(-0.7, 0.42), (-0.3, 0.0), (0.1, -0.05)]:
            with self.subTest(k1=k1, k2=k2):
                r_d = distorted_radius(r_u, k1, k2)
                np.testing.assert_allclose(undistorted_radius(r_d, k1, k2), r_u, atol=1e-6)
        # 숫자 하나를 넣으면 숫자 하나가 나온다
        self.assertIsInstance(undistorted_radius(0.3, -0.5, 0.2), float)

    def test_fold_radius(self):
        self.assertIsNone(fold_radius(-0.7, 0.42))  # k2(+)가 있으면 접히지 않는다
        self.assertAlmostEqual(fold_radius(-0.5, 0.0), 1 / np.sqrt(1.5))
        self.assertIsNone(fold_radius(0.2, 0.0))

    def test_mat_fit_fills_frame(self):
        corners = [[0.06, 0.18], [0.95, 0.15], [0.96, 0.84], [0.07, 0.86]]
        width, height = 1920, 1080
        matrix = mat_fit_camera_matrix(width, height, -0.7, 0.42, corners, margin=0.03)
        undistorted = undistort_points(np.array(corners) * [width, height], width, height, -0.7, 0.42)
        mapped = undistorted * matrix[0, 0] + matrix[:2, 2]
        # 여백 3% 안쪽에 들어오고, 가로(이 매트는 가로로 길다)를 꽉 채운다
        self.assertGreaterEqual(mapped[:, 0].min(), width * 0.03 - 1)
        self.assertLessEqual(mapped[:, 0].max(), width * 0.97 + 1)
        self.assertAlmostEqual(np.ptp(mapped[:, 0]), width * 0.94, delta=1)
        self.assertGreaterEqual(mapped[:, 1].min(), 0)
        self.assertLessEqual(mapped[:, 1].max(), height)


class PreprocessorLensTests(unittest.TestCase):
    def test_signature_empty_for_old_settings(self):
        # 22~29단계 설정(k1만)은 빈 글자 -> 예전 캘리브레이션을 그대로 쓸 수 있다
        self.assertEqual(FramePreprocessor({"undistort_k1": -0.5}).lens_signature, "")

    def test_signature_changes_with_k2_and_fit(self):
        corners = [[0.1, 0.2], [0.9, 0.2], [0.9, 0.8], [0.1, 0.8]]
        base = FramePreprocessor({"undistort_k1": -0.5, "undistort_k2": 0.2})
        fitted = FramePreprocessor(
            {"undistort_k1": -0.5, "undistort_k2": 0.2, "fit_to_mat": True, "mat_fit_corners": corners}
        )
        self.assertIn("k2=", base.lens_signature)
        self.assertNotEqual(base.lens_signature, fitted.lens_signature)
        self.assertIn("매트 맞춤", fitted.lens_text())

    def test_fit_without_corners_is_off(self):
        pre = FramePreprocessor({"undistort_k1": -0.5, "fit_to_mat": True, "mat_fit_corners": "틀린 값"})
        self.assertFalse(pre.fit_to_mat)

    def test_fit_to_mat_keeps_size_and_rebuilds_map_on_change(self):
        frame = make_distorted_mat()
        pre = FramePreprocessor({"process_scale": 1.0, "undistort_k1": TRUE_K1, "undistort_k2": TRUE_K2})
        self.assertEqual(pre.process(frame).shape, frame.shape)
        corners = [[0.1, 0.2], [0.9, 0.2], [0.9, 0.8], [0.1, 0.8]]
        pre.set_lens(TRUE_K1, TRUE_K2, True, corners)
        self.assertEqual(pre.process(frame).shape, frame.shape)
        pre.process(frame)  # 같은 값이면 지도를 다시 만들지 않는다
        self.assertEqual(pre.map_build_count, 2)
        # k2만 있어도(k1 = 0) 보정한다
        only_k2 = FramePreprocessor({"undistort_k2": 0.1})
        only_k2.process(frame)
        self.assertEqual(only_k2.map_build_count, 1)


class AutoFitTests(unittest.TestCase):
    def test_recovers_known_lens(self):
        result = fit_lens_from_mat(make_distorted_mat(), MAT_HSV_LOWER, MAT_HSV_UPPER, -0.5, 0.0)
        self.assertTrue(result.ok, result.reason)
        # 정답 값을 다시 찾아낸다
        self.assertAlmostEqual(result.k1, TRUE_K1, delta=0.03)
        self.assertAlmostEqual(result.k2, TRUE_K2, delta=0.1)
        # 긴 변(위·아래)이 곧게 펴졌다 (변 길이 1000당 0.5 미만) - 시작 값(-0.5)보다 훨씬 곧다.
        # 짧은 변(왼쪽·오른쪽)은 가짜 사진의 픽셀 계단 때문에 정답 값에서도 약 1.4가 나와서 느슨하게 본다
        for side in (0, 2):
            self.assertLess(result.bend_after[side], 0.5)
            self.assertGreater(result.bend_before[side], result.bend_after[side] * 3)
        for side in (1, 3):
            self.assertLess(result.bend_after[side], 2.0)
        self.assertEqual(len(result.corners), 4)
        for x, y in result.corners:
            self.assertTrue(0 <= x <= 1 and 0 <= y <= 1)
        self.assertIn("테두리 휨", result.summary_text(4420, 1920))

    def test_works_when_edge_is_partly_covered(self):
        result = fit_lens_from_mat(make_distorted_mat(occlude=True), MAT_HSV_LOWER, MAT_HSV_UPPER)
        self.assertTrue(result.ok, result.reason)
        # 가려진 부분(테두리가 안쪽으로 패인 곳)을 빼고 계산해서 정답 근처를 찾는다
        self.assertAlmostEqual(result.k1, TRUE_K1, delta=0.05)
        self.assertLess(result.bend_after[0], 0.6)

    def test_no_mat(self):
        blank = np.full((540, 960, 3), (90, 90, 90), dtype=np.uint8)
        result = fit_lens_from_mat(blank, MAT_HSV_LOWER, MAT_HSV_UPPER)
        self.assertFalse(result.ok)
        self.assertIn("매트", result.reason)


class LensSignatureStampTests(unittest.TestCase):
    def test_static_objects_compare_signature(self):
        data = {"objects": [], "frame_size": [1280, 720], "undistort_k1": -0.5}
        old = StaticObjectMap.from_settings(data)  # 예전 기록: 렌즈 조건 없음
        self.assertTrue(old.matches_processing((1280, 720), -0.5, ""))
        self.assertFalse(old.matches_processing((1280, 720), -0.5, "k2=0.2000"))
        data["lens_signature"] = "k2=0.2000"
        new = StaticObjectMap.from_settings(data)
        self.assertTrue(new.matches_processing((1280, 720), -0.5, "k2=0.2000"))
        self.assertEqual(new.to_settings()["lens_signature"], "k2=0.2000")


class EngineLensTests(EngineTestCase):
    def calibrate(self):
        self.engine.process_frame(now=0.0)
        self.engine.start_calibration()
        for x, y in [(100, 150), (1000, 100), (1020, 620), (90, 600)]:
            self.engine.add_calibration_corner(x, y)
        self.assertTrue(self.engine.calibration.is_calibrated())

    def test_autofit_without_frame(self):
        result = self.engine.auto_fit_lens()
        self.assertFalse(result.ok)
        self.assertIn("카메라", result.reason)

    def test_autofit_uses_raw_camera_frame(self):
        self.engine.process_frame(now=0.0)
        self.assertIsNotNone(self.engine.last_camera_frame)
        # 가짜 카메라 영상(원근이 강한 매트)에서도 실패하지 않고 결과를 돌려준다
        result = self.engine.auto_fit_lens()
        self.assertTrue(result.ok, result.reason)

    def test_set_lens_invalidates_and_restores_calibration(self):
        self.calibrate()
        self.engine.set_lens(0.0, 0.1)  # k2가 바뀌면 화면 좌표가 달라진다
        self.engine.process_frame(now=0.1)
        self.assertFalse(self.engine.calibration.is_calibrated())
        self.assertIsNotNone(self.engine.calibration_warning)
        self.engine.set_lens(0.0, 0.0)  # 되돌리면 저장돼 있던 캘리브레이션이 다시 살아난다
        self.engine.process_frame(now=0.2)
        self.assertTrue(self.engine.calibration.is_calibrated())

    def test_calibration_saved_with_lens_signature(self):
        corners = [[0.1, 0.2], [0.9, 0.2], [0.9, 0.8], [0.1, 0.8]]
        self.engine.set_lens(-0.1, 0.05, True, corners)
        self.engine.process_frame(now=0.0)
        self.calibrate()
        saved = load_settings()["calibration"]
        self.assertEqual(saved["lens_signature"], self.engine.preprocessor.lens_signature)
        self.assertTrue(
            Calibration().matches_processing((1280, 720), -0.1, self.engine.preprocessor.lens_signature)
        )


class SettingsDialogLensTests(EngineTestCase):
    def setUp(self):
        super().setUp()
        from src.ui.settings_dialog import SettingsDialog

        self.dialog = SettingsDialog()
        self.dialog.reload_from_settings()
        self.previews = []
        self.dialog.lens_preview.connect(self.previews.append)

    def tearDown(self):
        self.dialog.deleteLater()
        super().tearDown()

    def test_autofit_result_previews_and_saves(self):
        result = fit_lens_from_mat(make_distorted_mat(), MAT_HSV_LOWER, MAT_HSV_UPPER)
        self.dialog.show_autofit_result(result, 4420, 1920)
        self.assertTrue(self.dialog.fit_checkbox.isEnabled())
        self.assertTrue(self.dialog.fit_checkbox.isChecked())
        lens = self.previews[-1]
        self.assertAlmostEqual(lens["k1"], result.k1, delta=0.001)  # 0.001 단위라 거의 그대로
        self.assertTrue(lens["fit_to_mat"])
        self.dialog._on_save_lens()
        camera = load_settings()["camera"]
        self.assertAlmostEqual(camera["undistort_k2"], result.k2, delta=0.001)
        self.assertTrue(camera["fit_to_mat"])
        self.assertEqual(len(camera["mat_fit_corners"]), 4)

    def test_failed_autofit_changes_nothing(self):
        before = self.dialog._current_lens()
        blank = np.full((540, 960, 3), (90, 90, 90), dtype=np.uint8)
        self.dialog.show_autofit_result(fit_lens_from_mat(blank, MAT_HSV_LOWER, MAT_HSV_UPPER), 4420, 1920)
        self.assertIn("실패", self.dialog.autofit_result_label.text())
        self.assertEqual(self.dialog._current_lens(), before)
        self.assertEqual(self.previews, [])

    def test_cancel_restores_saved_lens(self):
        self.dialog.k2_slider.setValue(300)  # 손으로 k2를 0.3으로
        self.assertAlmostEqual(self.previews[-1]["k2"], 0.3)
        self.dialog._on_cancel_lens()
        self.assertAlmostEqual(self.previews[-1]["k2"], 0.0)
        self.assertFalse(self.dialog._has_unsaved_lens())


if __name__ == "__main__":
    unittest.main()
