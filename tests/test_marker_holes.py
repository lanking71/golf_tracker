"""
마커 점과 홀컵이 겹치는지 알려 주는 기능 + 현장 홀컵 9개가 있는 가상 매트에서 새 권장 위치(가로 400, 세로 150)로 성공하는지.

홀컵 위치는 현장 설정(2026-12-24)의 값이고, 컵 번호는 엔진이 붙이는 번호(화면의 H번호)다.
"""

import copy
import math
import unittest
from unittest import mock

from src.config import load_default_settings
from src.marker_calibration import markers_near_holes
from tests import marker_scene
from tests.marker_case import MARKERS, TRUTH, MarkerCamera, MarkerEngineCase
from tests.test_sim_markers import FakeGameTests
from tools.fake_marker_game import marker_points

SITE_HOLES = [
    (2116.3, 86.8), (2850.3, 86.9), (3589.0, 97.7), (4298.0, 105.5), (4314.7, 941.2),
    (4295.7, 1799.1), (3598.2, 1813.3), (2863.8, 1829.3), (2124.8, 1824.0),
]
OLD_POINTS = marker_points(4420, 1920, 150, 150)  # 예전 권장 위치
WHITE_CUP = (235, 235, 235)


class NearTests(unittest.TestCase):
    def test_distances(self):
        hole = [{"id": 7, "x_mm": 1000.0, "y_mm": 500.0}]

        def check(distance):
            near = markers_near_holes([{"no": 2, "x_mm": 1000 + distance, "y_mm": 500}], hole, 80, 54)
            return [(n.no, n.hole, n.overlap) for n in near]

        self.assertEqual(check(93), [(2, 7, True)])  # 40 + 54 = 94mm보다 가까우면 겹침
        self.assertEqual(check(94), [(2, 7, False)])
        self.assertEqual(check(143), [(2, 7, False)])
        self.assertEqual(check(144), [])

    def test_hole_without_position(self):
        self.assertEqual(markers_near_holes(MARKERS, [{"id": 1, "x_mm": None, "y_mm": None}], 80, 54), [])


class CupCamera(MarkerCamera):
    """MarkerCamera와 같은 매트에 진짜 크기(지름 108mm)의 흰 컵 9개가 있다. points에 점을 비춘다."""

    pictures: dict = {}

    def __init__(self, points):
        super().__init__()
        self.points = points

    def read_frame(self):
        key = (self.points[0]["x_mm"], *self.on)
        if key not in self.pictures:
            scene = marker_scene.Scene(seed=len(self.pictures))
            for x, y in SITE_HOLES:
                scene.add_circle(x, y, 108, WHITE_CUP)
            light = sum((scene.light(m["x_mm"], m["y_mm"]) for m in self.points if m["no"] in self.on), 0 * scene.reflect)
            self.pictures[key] = scene.shoot(light, count=1)[0]
        return self.pictures[key].copy()


class SiteHoleTests(MarkerEngineCase):
    """현장과 같은 원근의 사진."""

    def setUp(self):
        super().setUp()
        self.engine.set_manual_holes(SITE_HOLES)
        self.before = self.snapshot()

    def run_with(self, points):
        self.camera = self.engine.camera = CupCamera(points)
        self.camera.open()
        with self.assertLogs("engine", "INFO") as logs:
            number = self.engine.marker.start(copy.deepcopy(points), client=self.game, now=self.clock)
            self.assertIsInstance(number, int)  # 겹쳐도 거절하지 않는다
            self.engine.marker.flush()
        self.warned = [r.getMessage() for r in logs.records if r.levelname == "WARNING"]
        self.near = list(self.engine.marker.hole_warnings)
        self.play_game()
        return self.events("RESULT")[-1]

    def test_new_place_works(self):
        result = self.run_with(marker_points(4420, 1920))
        self.assertEqual((self.warned, self.near), ([], []))
        self.assertEqual((result["result"], result["warnings"]), ("OK", []), result)
        for got, truth in zip(result["corners"], TRUTH):
            self.assertLess(math.dist(got, truth), 1.5)
        self.assertIsNone(self.tell("SAVE"))

    def test_old_place_is_warned_and_fails(self):
        result = self.run_with(OLD_POINTS)
        self.assertEqual([(n.no, n.hole, n.overlap) for n in self.near], [(1, 9, True), (4, 4, True)])
        self.assertIn("1번 점이 9번 홀컵과 겹칩니다 (중심 거리 39mm)", self.warned[0])
        self.assertIn("4번 점이 4번 홀컵과 겹칩니다 (중심 거리 53mm)", self.warned[1])
        self.assertEqual([m["no"] for m in result["markers"] if m["result"] == "NG"], [1, 4])
        self.assertIsNone(self.tell("CANCEL"))
        self.assertEqual(self.engine.marker.hole_warnings, [])
        self.assertUntouched()


class SimSiteHoleTests(FakeGameTests):
    """시뮬레이터 + 가짜 게임으로 처음부터 끝까지 (컵은 진짜 크기로 그린다). FakeGameTests의 시험도 모두 이 매트에서 돈다."""

    port = 19379

    def setUp(self):
        def defaults_with_site_holes():
            defaults = load_default_settings()
            defaults["sim"] = {**(defaults.get("sim") or {}), "holes": [list(hole) for hole in SITE_HOLES]}
            return defaults

        with mock.patch("src.simulator.load_default_settings", defaults_with_site_holes):
            super().setUp()
        self.sim.layout.cup_radius_px = 54 * self.sim.layout.sx
        self.assertEqual(len(self.engine.hole_list()), 9)

    def test_old_place_fails(self):
        with mock.patch("tools.fake_marker_game.marker_points", lambda w, h: marker_points(w, h, 150, 150)):
            game = self.play(choice="save")
        self.assertEqual([m["no"] for m in game.result["markers"] if m["result"] == "NG"], [1, 4])
        self.assertUntouched(game)


del MarkerEngineCase, FakeGameTests

if __name__ == "__main__":
    unittest.main()
