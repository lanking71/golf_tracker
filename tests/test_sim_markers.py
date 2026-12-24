"""
마커 캘리브레이션 6단계 시험: 시뮬레이터의 가상 점 + 가짜 게임 (tools/fake_marker_game.py).

진짜 접속(TCP)으로 처음부터 끝까지 실행한다. 실패한 경우에는 모두 기존 캘리브레이션과 설정 파일이 그대로여야 한다.
"""

import math
import threading
import time
import unittest
from unittest import mock

import numpy as np

import src.config
from src.sim_camera import SimLayout
from src.tracker import TrackerState
from tests.base import qt_app
from tests.test_simulator import SITE_SETTINGS, SimEngineTestCase
from tools.fake_marker_game import FakeMarkerGame, GameError, marker_points, supports_markers


class FakeGameTests(SimEngineTestCase):
    port = 19378
    auto_replace = True  # 실제 run_sim.bat처럼 공이 놓여 있는 채로 시작한다

    def setUp(self):
        # 매트는 현장 크기로 한다 (3000x1000에서는 점이 오른쪽 끝의 흰 홀컵과 겹쳐서 찾을 수 없다)
        size = {"mat_width_mm": 4420, "mat_height_mm": 1920}
        with mock.patch.dict(SITE_SETTINGS["calibration"], size):
            super().setUp()
        settings = src.config.load_settings()
        settings["protocol"] = {**settings["protocol"], "enabled": True, "port": self.port}
        # 기다리는 시간만 줄인다 (시험이 오래 걸리지 않게)
        settings["marker"] = {"timeouts_s": {"show": 1.0, "settle": 0.1}}
        src.config.save_settings(settings)
        handler, server = self.engine.protocol_handler, self.engine.protocol_server
        handler._send, handler._send_to = server.send, server.send_to
        self.assertTrue(server.apply_settings(True, self.port))
        self.sim.camera.pace = True
        # 전에 맞춰 둔 값이 진짜와 조금 다른 것으로 한다 (바뀌었는지 알아볼 수 있게)
        self.truth = [tuple(c) for c in self.sim.layout.corners]
        moved = [(x + 3, y - 2) for x, y in self.truth]
        self.assertEqual(self.engine.align_corners(moved), "OK")
        self.engine.static_collector.cancel()
        self.sim.start(time.time())
        self.before = self.snapshot()

    def snapshot(self):
        cal = self.engine.calibration
        return list(cal.corners), cal.matrix.tolist(), src.config.SETTINGS_PATH.read_bytes()

    def play(self, seconds=40, **options):
        """가짜 게임을 다른 스레드에서 돌리고, 그동안 엔진을 진짜 시계로 움직인다."""
        game = FakeMarkerGame(port=self.port, out=lambda _text: None, **options)
        errors = []

        def run():
            try:
                game.run()
            except (GameError, OSError) as error:
                errors.append(error)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        end = time.time() + seconds
        while thread.is_alive() and time.time() < end:
            qt_app.processEvents()
            self.engine.process_frame()
        self.assertFalse(thread.is_alive(), "끝나지 않음")
        self.assertEqual(errors, [])
        self.assertFalse(self.engine.marker.active)
        return game

    def assertUntouched(self, game):
        self.assertEqual(self.snapshot(), self.before)
        self.assertIs(game.calibration_changed, False)
        self.assertNotEqual(self.engine.tracker.state, TrackerState.CALIBRATING)

    def test_save(self):
        game = self.play(choice="save")
        self.assertEqual((game.result["result"], game.result["warnings"]), ("OK", []))
        self.assertEqual((game.end["saved"], game.end["by"]), (True, "game"))
        self.assertIs(game.calibration_changed, True)
        for got, truth in zip(self.engine.calibration.corners, self.truth):
            self.assertLess(math.dist(got, truth), 1.0)
        # 끝난 뒤에는 다시 공을 준비한다
        end = time.time() + 8
        while self.engine.tracker.state != TrackerState.ARMED and time.time() < end:
            qt_app.processEvents()
            self.engine.process_frame()
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)
        self.assertEqual(self.site_path.read_bytes(), self.site_bytes)  # 현장 파일은 그대로

    def test_cancel_after_success(self):
        game = self.play(choice="cancel")
        self.assertEqual((game.result["result"], game.end["reason"]), ("OK", "cancelled"))
        self.assertUntouched(game)

    def test_one_dot_is_not_lit(self):
        game = self.play(choice="save", skip=[3])
        self.assertEqual(game.result["reason"], "marker_not_found")
        self.assertEqual([m["no"] for m in game.result["markers"] if m["result"] == "NG"], [3])
        self.assertUntouched(game)
        self.engine.process_frame()
        self.assertEqual(self.sim._dots_skip, set())  # 고장 흉내는 한 번만

    def test_no_answer(self):
        game = self.play(no_answer=4)
        self.assertEqual((game.end["by"], game.end["reason"]), ("engine", "show_timeout"))
        self.assertUntouched(game)

    def test_disconnect(self):
        game = self.play(disconnect=4)
        self.assertIsNone(game.end)
        self.assertUntouched(game)

    def test_engine_goes_silent(self):
        """찾는 중 엔진에서 소식이 없으면 게임이 취소하고 원래 화면으로 돌아간다."""
        marker = self.engine.marker
        with mock.patch("tools.fake_marker_game.SILENCE_S", 1.0), \
                mock.patch.object(marker, "tick"), mock.patch.object(marker, "add_frame"):
            game = self.play()
        self.assertIsNone(game.result)
        self.assertUntouched(game)

    def test_wrong_mm(self):
        game = self.play(choice="save", wrong_mm=True)
        self.assertEqual(game.result["reason"], "rotated_180")
        self.assertUntouched(game)


class SimMarkersCommandTests(SimEngineTestCase):
    def test_values(self):
        reply = self.ask({"cmd": "SIM_MARKERS", "skip": [3, 1], "rotated": True})
        self.assertEqual(reply, {"cmd": "SIM_MARKERS", "result": "OK", "skip": [1, 3], "rotated": True})
        for bad in ({"skip": 3}, {"skip": [5]}, {"skip": ["1"]}, {"rotated": 1}):
            self.assertEqual(self.ask({"cmd": "SIM_MARKERS", **bad})["reason"], "bad_value")
        self.assertEqual(self.sim._dots_skip, {1, 3})
        self.ask({"cmd": "SIM_MARKERS"})
        self.assertEqual((self.sim._dots_skip, self.sim._dots_rotated), (set(), False))

    def test_not_sim(self):
        self.engine.simulator = None
        try:
            self.assertEqual(self.ask({"cmd": "SIM_MARKERS"})["reason"], "not_sim")
        finally:
            self.engine.simulator = self.sim


class PictureTests(unittest.TestCase):
    def test_no_dots_draws_the_same_picture(self):
        layout = SimLayout(4420, 1920, [(2868, 107)])
        plain = layout.render((340, 500))
        self.assertTrue(np.array_equal(plain, layout.render((340, 500), [])))
        lit = layout.render((340, 500), [(2000, 1000, 80)])
        x, y = (int(round(v)) for v in layout.mm_to_px(2000, 1000))
        self.assertGreater(int(lit[y, x, 1]), int(plain[y, x, 1]) + 80)


class GameRuleTests(unittest.TestCase):
    def test_version(self):
        self.assertTrue(supports_markers("2.8") and supports_markers("2.10"))
        for old in ("2.7", "1.9", "3.0", None, "x"):
            self.assertFalse(supports_markers(old))

    def test_points(self):
        self.assertEqual([(m["no"], m["x_mm"], m["y_mm"]) for m in marker_points(4420, 1920)],
                         [(1, 4020, 1770), (2, 400, 1770), (3, 400, 150), (4, 4020, 150)])


if __name__ == "__main__":
    unittest.main()
