"""
28단계 시뮬레이터 테스트.

- 가상 공 물리 (src/sim_physics.py): 마찰로 멈추는 거리, 느리게 컵을 지나면 들어감, 빠르면 지나감, 매트 밖 이탈
- outcome 계산: HOLE_IN(지정한 컵) / STOP / LOST / CANCEL이 요청대로 나오는지
- 시뮬레이터 엔진 전체 흐름 (진짜 파이프라인: 가상 카메라 -> 검출 -> 추적 -> 자동 흐름 -> 홀인 -> 프로토콜)
    공 놓기 -> INIT AUTO -> ARMED -> SIM_PUTT -> TRACK START -> TRACK LAUNCH -> STATUS -> RESULT
- SIM_* 명령이 진짜 모드에서 NG not_sim
- 현장 값 보호: 시뮬레이터 실행 전후로 settings.json이 같고, 결과 DB에 시뮬레이터 결과가 섞이지 않음
- HELLO의 mat_w_mm / mat_h_mm / sim
- 가림(occlude) 옵션: STATUS에 x/y가 null, 카메라 끊김(camera_drop): CAMERA LOST -> OK
"""

import json
import math
import random
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import tests.base  # noqa: F401  (Qt 애플리케이션을 먼저 만든다)
import src.config
from src.engine import VisionEngine
from src.sim_physics import (
    BALL_HOLED,
    BALL_OUT,
    BALL_REST,
    DEFAULT_SIM_SETTINGS,
    OUTCOME_CANCEL,
    OUTCOME_HOLE_IN,
    OUTCOME_LOST,
    OUTCOME_STOP,
    SimBall,
    plan_putt,
    simulate_putt,
    stop_distance,
)
from src.simulator import Simulator, build_sim_settings, drag_to_putt, prepare_sim_settings
from src.tracker import TrackerState
from tests.base import EngineTestCase

REPO_DEFAULTS = Path(__file__).resolve().parent.parent / "config" / "settings.default.json"
MAT_W, MAT_H = 3000.0, 1000.0
FRAME_DT = 1 / 60  # 가상 카메라와 같은 60fps로 엔진을 돌린다


def physics_settings(**overrides) -> dict:
    settings = dict(DEFAULT_SIM_SETTINGS)
    settings.update(overrides)
    return settings


# ======================================================================
# 1) 가상 공 물리
# ======================================================================
class SimPhysicsTest(unittest.TestCase):
    def test_friction_stop_distance(self):
        """마찰(감속 600mm/s²)로 v²/(2a)만큼 굴러가서 멈춘다."""
        settings = physics_settings(decel_mm_s2=600.0, holes=[])
        plan = simulate_putt((500, 500), 1200.0, 0.0, 0.0, MAT_W, MAT_H, settings)
        self.assertEqual(plan.end_state, BALL_REST)
        self.assertAlmostEqual(stop_distance(1200.0, 600.0), 1200.0)
        self.assertAlmostEqual(plan.end_time, 2.0, places=6)  # v/a = 2초
        ball = SimBall(MAT_W, MAT_H, settings)
        ball.place(500, 500, 0.0)
        ball.putt(1200.0, 0.0, 0.0)
        x, y = ball.position_at(10.0)
        self.assertAlmostEqual(x, 1700.0, places=3)  # 500 + 1200
        self.assertAlmostEqual(y, 500.0, places=3)
        self.assertEqual(ball.state, BALL_REST)
        # 굴러가는 중간 (1초): s = v·t - a·t²/2 = 1200 - 300 = 900
        ball.place(500, 500, 0.0)
        ball.putt(1200.0, 0.0, 0.0)
        self.assertAlmostEqual(ball.position_at(1.0)[0], 1400.0, places=3)

    def test_angle_direction(self):
        """+x = 0도, +y(아래쪽)가 + 각도."""
        settings = physics_settings(holes=[])
        ball = SimBall(MAT_W, MAT_H, settings)
        ball.place(1000, 300, 0.0)
        ball.putt(math.sqrt(2 * 600 * 200), 90.0, 0.0)  # 아래쪽으로 200mm
        x, y = ball.position_at(10.0)
        self.assertAlmostEqual(x, 1000.0, places=3)
        self.assertAlmostEqual(y, 500.0, places=3)

    def test_slow_ball_over_cup_drops_in(self):
        """컵 위를 느리게(1.3m/s 이하) 지나가면 컵에 들어가서 안 보인다."""
        settings = physics_settings(holes=[[2000.0, 500.0]])
        # 컵 중심에 600mm/s로 도착하도록 친다
        distance = 1500.0
        speed = math.sqrt(600.0 ** 2 + 2 * 600.0 * distance)
        plan = simulate_putt((500, 500), speed, 0.0, 0.0, MAT_W, MAT_H, settings)
        self.assertEqual(plan.end_state, BALL_HOLED)
        self.assertEqual(plan.hole, 1)
        ball = SimBall(MAT_W, MAT_H, settings)
        ball.place(500, 500, 0.0)
        ball.putt(speed, 0.0, 0.0)
        self.assertIsNone(ball.position_at(plan.end_time + 0.01))
        self.assertEqual(ball.state, BALL_HOLED)

    def test_fast_ball_passes_over_cup(self):
        """빠르면(컵 위에서 1.3m/s 넘음) 컵을 지나간다."""
        settings = physics_settings(holes=[[1500.0, 500.0]])
        distance = 1000.0
        speed = math.sqrt(1800.0 ** 2 + 2 * 600.0 * distance)  # 컵 위 속도 1.8m/s
        plan = simulate_putt((500, 500), speed, 0.0, 0.0, MAT_W, MAT_H, settings)
        self.assertNotEqual(plan.end_state, BALL_HOLED)

    def test_ball_stopping_short_of_cup_stays(self):
        """컵에 닿기 전에 멈추면 들어가지 않는다."""
        settings = physics_settings(holes=[[2000.0, 500.0]])
        speed = math.sqrt(2 * 600.0 * 1300.0)  # 1300mm 굴러감 (컵 중심까지 1500mm)
        plan = simulate_putt((500, 500), speed, 0.0, 0.0, MAT_W, MAT_H, settings)
        self.assertEqual(plan.end_state, BALL_REST)

    def test_ball_leaves_mat(self):
        """매트 밖으로 나가면 그 순간부터 안 보인다."""
        settings = physics_settings(holes=[])
        plan = simulate_putt((1500, 500), 3000.0, -90.0, 0.0, MAT_W, MAT_H, settings)  # 위쪽으로 세게
        self.assertEqual(plan.end_state, BALL_OUT)
        ball = SimBall(MAT_W, MAT_H, settings)
        ball.place(1500, 500, 0.0)
        ball.putt(3000.0, -90.0, 0.0)
        self.assertIsNotNone(ball.position_at(plan.end_time - 0.01))
        self.assertIsNone(ball.position_at(plan.end_time + 0.01))

    def test_place_gap_and_remove(self):
        """공 놓기: 잠깐 안 보였다가 나타남. 치우기: 사라짐. 굴러가는 중이 아니면 칠 수 있음."""
        ball = SimBall(MAT_W, MAT_H, physics_settings())
        ball.place(340, 500, 0.0, gap=0.3)
        self.assertIsNone(ball.position_at(0.1))
        self.assertEqual(ball.position_at(0.4), (340.0, 500.0))
        ball.remove()
        self.assertIsNone(ball.position_at(0.5))
        self.assertIsNone(ball.putt(1000, 0, 0.6))  # 공이 없으면 못 친다


# ======================================================================
# 2) outcome 계산
# ======================================================================
class PlanPuttTest(unittest.TestCase):
    def setUp(self):
        self.settings = physics_settings()
        self.start = (340.0, 500.0)

    def end_of(self, speed, angle):
        return simulate_putt(self.start, speed, angle, 0.0, MAT_W, MAT_H, self.settings)

    def test_hole_in_requested_cup(self):
        rng = random.Random(7)
        for hole in (1, 2, 3):
            for _ in range(10):
                speed, angle = plan_putt(OUTCOME_HOLE_IN, self.start, MAT_W, MAT_H, self.settings, hole, rng)
                plan = self.end_of(speed, angle)
                self.assertEqual((plan.end_state, plan.hole), (BALL_HOLED, hole))

    def test_stop_lost_cancel(self):
        rng = random.Random(3)
        for _ in range(20):
            plan = self.end_of(*plan_putt(OUTCOME_STOP, self.start, MAT_W, MAT_H, self.settings, rng=rng))
            self.assertEqual(plan.end_state, BALL_REST)
            plan = self.end_of(*plan_putt(OUTCOME_LOST, self.start, MAT_W, MAT_H, self.settings, rng=rng))
            self.assertEqual(plan.end_state, BALL_OUT)
            speed, angle = plan_putt(OUTCOME_CANCEL, self.start, MAT_W, MAT_H, self.settings, rng=rng)
            self.assertLess(stop_distance(speed, 600.0), 100.0)  # 자리 고쳐 놓기 기준(100mm)보다 짧게
            self.assertGreaterEqual(stop_distance(speed, 600.0), 30.0)

    def test_bad_values(self):
        with self.assertRaises(ValueError):
            plan_putt("JUMP", self.start, MAT_W, MAT_H, self.settings)
        with self.assertRaises(ValueError):
            plan_putt(OUTCOME_HOLE_IN, self.start, MAT_W, MAT_H, self.settings, hole=9)

    def test_drag_to_putt(self):
        """당기기(기본): 끈 방향의 반대쪽으로, 끈 길이 x 배율(기본 x6) 속도 (최대 속도 제한)."""
        speed, angle = drag_to_putt((1000, 500), (800, 500), 4000)  # 왼쪽으로 200mm 끔 -> 오른쪽(0도)
        self.assertAlmostEqual(angle, 0.0)
        self.assertAlmostEqual(speed, 1200.0)
        speed, angle = drag_to_putt((1000, 500), (1000, 300), 4000)  # 위로 끔 -> 아래(90도)
        self.assertAlmostEqual(angle, 90.0)
        self.assertEqual(speed, 1200.0)
        self.assertEqual(drag_to_putt((1000, 500), (1000, -5000), 4000)[0], 4000)  # 최대 속도 제한

    def test_drag_speed_multiplier(self):
        """28단계 보완: 배율 x6에서 300mm 끌기 -> 1800mm/s, x3이면 900mm/s, 최대 속도 제한 유지."""
        self.assertEqual(drag_to_putt((340, 500), (40, 500), 4000, 6.0)[0], 1800.0)
        self.assertEqual(drag_to_putt((340, 500), (40, 500), 4000, 3.0)[0], 900.0)
        self.assertEqual(drag_to_putt((340, 500), (-1000, 500), 4000, 10.0)[0], 4000.0)

    def test_drag_push_mode(self):
        """28단계 보완: 밀기 방식은 끈 방향 그대로 친다 (컵 쪽으로 끌면 컵 쪽으로)."""
        speed, angle = drag_to_putt((340, 500), (640, 500), 4000, 6.0, "push")  # 오른쪽으로 300mm 끔
        self.assertAlmostEqual(angle, 0.0)
        self.assertEqual(speed, 1800.0)
        speed, angle = drag_to_putt((340, 500), (440, 600), 4000, 6.0, "push")  # 오른쪽 아래로 끔
        self.assertAlmostEqual(angle, 45.0)
        pull_angle = drag_to_putt((340, 500), (440, 600), 4000, 6.0, "pull")[1]
        self.assertAlmostEqual(pull_angle, -135.0)  # 당기기는 반대쪽


# ======================================================================
# 3) 시뮬레이터 엔진 (진짜 파이프라인)
# ======================================================================
SITE_SETTINGS = {
    # 현장 파일 흉내: 진짜 캘리브레이션·고정 물체·시작 구역·프로필이 들어 있다
    "camera": {"process_scale": 0.75, "undistort_k1": -0.57},
    "calibration": {
        "mat_width_mm": 3000,
        "mat_height_mm": 1000,
        "corners": [[123, 216], [1263, 221], [1259, 595], [128, 588]],
        "perspective_matrix": [[2.6, -0.03, -316.8], [-0.01, 2.6, -572.3], [0.0, 0.0, 1.0]],
        "frame_size": [1440, 810],
        "undistort_k1": -0.57,
    },
    "static_objects": {
        "objects": [{"x": 1207.9, "y": 549.8, "radius": 16.7, "area": 464.5, "hole": 1, "x_mm": 2867.0, "y_mm": 879.2}],
        "frame_size": [1440, 810],
        "undistort_k1": -0.57,
    },
    "auto": {"enabled": True, "start_zone": {"x_mm": 373.2, "y_mm": 512.1}},
    "detection": {"active_profile": "practice", "profiles": {"practice": {"name": "연습용", "hsv_lower": [0, 0, 180],
                                                                          "hsv_upper": [180, 60, 255]}}},
    "protocol": {"enabled": False, "port": 9000},
}


class SimEngineTestCase(unittest.TestCase):
    """임시 폴더의 '현장 파일'로 시작해서 시뮬레이터 엔진을 만든다 (진짜 config/settings.json은 건드리지 않음)."""

    auto_replace = False

    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()
        self.site_path = Path(self.tmp_dir) / "settings.json"
        site = json.loads(json.dumps(SITE_SETTINGS))
        site["storage"] = {"db_path": str(Path(self.tmp_dir) / "results.db")}
        self.site_path.write_text(json.dumps(site, ensure_ascii=False, indent=4), encoding="utf-8")
        self.site_bytes = self.site_path.read_bytes()
        # 기본값 파일은 저장소의 진짜 기본값을 쓴다 (시뮬레이터는 기본값 + 가상 매트 값으로 동작)
        self.patch = mock.patch.multiple(src.config, SETTINGS_PATH=self.site_path, DEFAULT_SETTINGS_PATH=REPO_DEFAULTS)
        self.patch.start()
        prepare_sim_settings()
        self.sim = Simulator(src.config.load_settings(), pace=False, rng=random.Random(11))
        self.sim.auto_replace = self.auto_replace
        self.engine = VisionEngine(simulator=self.sim)
        self.engine.camera_retry_interval = 0
        self.messages = []
        self.engine.protocol_handler._send = self.messages.append
        self.engine.protocol_handler._send_to = lambda _client, message: self.messages.append(message)
        self.clock = 1000.0
        # 첫 프레임을 한 번 처리해서 시뮬레이터 시계를 테스트의 가짜 시계에 맞춘다
        self.run_for(FRAME_DT)

    def tearDown(self):
        self.engine.shutdown()
        self.patch.stop()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def run_for(self, seconds: float, until=None) -> None:
        """가짜 시계를 60fps로 흘리며 프레임을 처리한다. until()이 True가 되면 일찍 멈춘다."""
        for _ in range(int(round(seconds / FRAME_DT))):
            self.clock += FRAME_DT
            self.engine.process_frame(now=self.clock)
            if until is not None and until():
                return

    def ask(self, message: dict) -> dict:
        """명령을 보내고 응답(같은 cmd 이름의 마지막 메시지)을 돌려준다."""
        start = len(self.messages)
        self.engine.protocol_handler.handle(message, "game")
        replies = self.messages[start:]
        self.assertTrue(replies, f"응답 없음: {message}")
        return replies[-1]

    def wait_armed(self) -> None:
        self.run_for(4.0, until=lambda: self.engine.tracker.state == TrackerState.ARMED)
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)
        # ARMED가 된 프레임에는 INIT AUTO가 나가고, STATUS(ARMED)는 다음 프레임에 나간다
        self.run_for(FRAME_DT)

    def events(self, start: int = 0) -> list:
        """STATUS(TRACKING 중 반복)를 뺀 메시지 흐름 (cmd, event/state/reason)."""
        flow = []
        for m in self.messages[start:]:
            if m["cmd"] == "STATUS" and m["state"] == "TRACKING":
                if flow and flow[-1] == ("STATUS", "TRACKING"):
                    continue
            flow.append((m["cmd"], m.get("event") or m.get("state") or m.get("reason") or m.get("result")))
        return flow

    def finished(self):
        return any(m["cmd"] in ("RESULT",) or (m["cmd"] == "TRACK" and m.get("event") == "CANCEL") for m in self.messages)


class SimEngineFlowTest(SimEngineTestCase):
    def test_full_flow_hole_in(self):
        """공 놓기 -> INIT AUTO -> ARMED -> SIM_PUTT -> TRACK START -> LAUNCH -> STATUS -> RESULT(HOLE_IN, 지정한 컵)."""
        reply = self.ask({"cmd": "SIM_PLACE"})
        self.assertEqual(reply["result"], "OK")
        self.wait_armed()
        flow = self.events()
        self.assertIn(("INIT", "AUTO"), flow)
        self.assertEqual(flow[-1], ("STATUS", "ARMED"))

        start = len(self.messages)
        reply = self.ask({"cmd": "SIM_PUTT", "outcome": "HOLE_IN", "hole": 3})
        self.assertEqual(reply["cmd"], "SIM_PUTT")
        self.assertEqual(reply["result"], "OK")
        self.assertFalse(reply["pending"])
        self.assertGreater(reply["speed"], 0)
        self.run_for(8.0, until=self.finished)

        flow = self.events(start)
        names = [f for f in flow if f[0] != "SIM_PUTT"]
        self.assertEqual(
            names,
            [("TRACK", "START"), ("STATUS", "TRACKING"), ("TRACK", "LAUNCH"), ("STATUS", "TRACKING"),
             ("STATUS", "FINISHED"), ("RESULT", "HOLE_IN")],
        )
        result = [m for m in self.messages if m["cmd"] == "RESULT"][-1]
        self.assertEqual(result["hole"], 3)
        self.assertIsNotNone(result["launch_speed"])
        # 출발 속도·방향은 친 값과 비슷하다 (출발 직후 0.12초 평균이라 마찰만큼 조금 낮게 나온다)
        self.assertLess(abs(result["launch_speed"] - reply["speed"]) / reply["speed"], 0.08)
        self.assertLess(abs(result["launch_angle"] - reply["angle"]), 1.5)
        launch = [m for m in self.messages if m.get("event") == "LAUNCH"][-1]
        self.assertEqual((launch["speed"], launch["angle"]), (result["launch_speed"], result["launch_angle"]))

    def test_outcomes_stop_lost_cancel(self):
        """STOP / LOST는 RESULT의 reason으로, CANCEL은 (시작 구역 원 안에서만 움직였으므로) 아무 신호도 없다."""
        self.ask({"cmd": "SIM_PLACE"})
        self.wait_armed()
        for outcome, expected in (("STOP", ("RESULT", "STOP")), ("LOST", ("RESULT", "LOST")),
                                  ("CANCEL", None)):
            self.messages.clear()
            reply = self.ask({"cmd": "SIM_PUTT", "outcome": outcome})
            self.assertEqual(reply["result"], "OK", reply)
            self.run_for(3.0 if expected is None else 8.0, until=self.finished)
            flow = self.events()
            if outcome == "CANCEL":
                self.assertEqual([f for f in flow if f[0] in ("TRACK", "RESULT", "INIT")], [])
                # 자리 고쳐 놓기: 그 자리에서 다시 추적 대기
                self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)
            else:
                self.assertIn(expected, flow, f"{outcome}: {flow}")
                result = [m for m in self.messages if m["cmd"] == "RESULT"][-1]
                self.assertIsNone(result["hole"])
                self.ask({"cmd": "SIM_PLACE"})
                self.wait_armed()

    def test_putt_without_ball_places_first(self):
        """공이 없을 때 SIM_PUTT: 먼저 놓고(pending), 준비(ARMED)되면 친다."""
        reply = self.ask({"cmd": "SIM_PUTT", "speed": 1500, "angle": 2.0})
        self.assertEqual(reply["result"], "OK")
        self.assertTrue(reply["pending"])
        self.assertEqual((reply["speed"], reply["angle"]), (1500.0, 2.0))
        self.run_for(10.0, until=self.finished)
        flow = self.events()
        self.assertLess(flow.index(("INIT", "AUTO")), flow.index(("TRACK", "START")))
        self.assertIn(("RESULT", "STOP"), flow)

    def test_bad_sim_commands(self):
        self.assertEqual(self.ask({"cmd": "SIM_PUTT"})["reason"], "bad_value")
        self.assertEqual(self.ask({"cmd": "SIM_PUTT", "outcome": "FLY"})["reason"], "bad_outcome")
        self.assertEqual(self.ask({"cmd": "SIM_PUTT", "outcome": "HOLE_IN", "hole": 7})["reason"], "bad_hole")
        self.assertEqual(self.ask({"cmd": "SIM_PUTT", "outcome": "STOP", "occlude": "yes"})["reason"], "bad_option")
        self.assertEqual(self.ask({"cmd": "SIM_REMOVE"})["result"], "OK")

    def test_hello_fields(self):
        self.messages.clear()
        self.engine.protocol_handler.on_client_connected(None)
        hello = self.messages[0]
        self.assertEqual(hello["cmd"], "HELLO")
        self.assertEqual(hello["version"], "2.7")
        self.assertIs(hello["sim"], True)
        self.assertEqual((hello["mat_w_mm"], hello["mat_h_mm"]), (3000.0, 1000.0))
        self.assertTrue(hello["calibrated"])
        self.assertEqual([h["id"] for h in hello["holes"]], [1, 2, 3])

    def test_occlude_sends_null_position(self):
        """가림 재현: 굴러가는 중 STATUS의 x/y가 null인 메시지가 나오고, 결과는 정상으로 나온다."""
        self.ask({"cmd": "SIM_PLACE"})
        self.wait_armed()
        self.messages.clear()
        self.assertEqual(self.ask({"cmd": "SIM_PUTT", "outcome": "STOP", "occlude": True})["result"], "OK")
        self.run_for(8.0, until=self.finished)
        tracking = [m for m in self.messages if m["cmd"] == "STATUS" and m["state"] == "TRACKING"]
        self.assertTrue(any(m["x"] is None and m["y"] is None for m in tracking))
        self.assertTrue(any(m["x"] is not None for m in tracking))
        self.assertTrue(any(m["cmd"] == "RESULT" for m in self.messages))

    def test_camera_drop(self):
        """카메라 끊김 재현: CAMERA LOST 다음에 CAMERA OK가 온다."""
        self.ask({"cmd": "SIM_PLACE"})
        self.wait_armed()
        self.messages.clear()
        self.ask({"cmd": "SIM_PUTT", "outcome": "STOP", "camera_drop": True})
        self.run_for(8.0, until=self.finished)
        camera = [m["event"] for m in self.messages if m["cmd"] == "CAMERA"]
        self.assertEqual(camera[:2], ["LOST", "OK"])


class SimAutoReplaceTest(SimEngineTestCase):
    auto_replace = True

    def test_auto_replace_after_result(self):
        """결과 후 자동으로 공 다시 놓기: RESULT 뒤 INIT AUTO -> ARMED가 다시 온다."""
        self.sim.start(self.clock)
        self.wait_armed()
        self.ask({"cmd": "SIM_PUTT", "outcome": "STOP"})
        self.run_for(8.0, until=self.finished)
        self.messages.clear()
        self.run_for(5.0, until=lambda: self.engine.tracker.state == TrackerState.ARMED)
        self.assertIn(("INIT", "AUTO"), self.events())


class SiteProtectionTest(SimEngineTestCase):
    def test_site_file_and_db_untouched(self):
        """시뮬레이터에서 저장하는 동작을 해도 현장 파일(settings.json)과 현장 결과 DB는 그대로다."""
        self.assertEqual(Path(src.config.SETTINGS_PATH).name, "settings.sim.json")
        self.ask({"cmd": "SIM_PLACE"})
        self.wait_armed()
        reply = self.ask({"cmd": "SIM_PUTT", "outcome": "HOLE_IN"})
        self.run_for(8.0, until=self.finished)  # 자동 흐름이 결과를 저장한다 (시뮬레이터 DB에)
        # 컵을 고르지 않으면 엔진이 무작위로 고르고, 고른 컵 번호를 응답에 알려 준다
        result = [m for m in self.messages if m["cmd"] == "RESULT"][-1]
        self.assertEqual((result["reason"], result["hole"]), ("HOLE_IN", reply["hole"]))
        self.engine.set_start_zone((500.0, 500.0))
        self.engine.set_auto_enabled(True)
        self.assertEqual(self.engine.select_profile("practice"), "OK")
        self.engine.rescan_static_objects()
        self.run_for(4.0)
        self.engine.align_saved()

        self.assertEqual(self.site_path.read_bytes(), self.site_bytes)  # 현장 파일은 한 글자도 안 바뀜
        self.assertFalse((Path(self.tmp_dir) / "results.db").exists())  # 현장 DB에는 아무것도 안 생김
        sim_db = Path(self.tmp_dir) / "results_sim.db"
        with sqlite3.connect(sim_db) as conn:
            self.assertGreaterEqual(conn.execute("SELECT COUNT(*) FROM results").fetchone()[0], 1)

    def test_real_mode_after_sim_keeps_site_values(self):
        """시뮬레이터를 끄고 진짜 모드로 켜면 현장 캘리브레이션·고정 물체·시작 구역·프로필이 그대로다."""
        self.ask({"cmd": "SIM_PLACE"})
        self.wait_armed()
        self.engine.shutdown()
        # 진짜 모드로 다시 켜기: 설정 파일 경로를 현장 파일로 되돌린다 (프로그램을 다시 시작한 것과 같음)
        src.config.SETTINGS_PATH = self.site_path
        settings = src.config.load_settings()
        self.assertEqual(settings["calibration"]["corners"], SITE_SETTINGS["calibration"]["corners"])
        self.assertEqual(settings["calibration"]["undistort_k1"], -0.57)
        self.assertEqual(settings["static_objects"], SITE_SETTINGS["static_objects"])
        self.assertEqual(settings["auto"]["start_zone"], SITE_SETTINGS["auto"]["start_zone"])
        self.assertEqual(settings["detection"]["active_profile"], "practice")
        self.assertNotIn("sim", settings["detection"]["profiles"])

    def test_build_sim_settings_uses_site_mat_size_only(self):
        site = json.loads(json.dumps(SITE_SETTINGS))
        site["calibration"]["mat_width_mm"] = 3003
        built = build_sim_settings(site, json.loads(REPO_DEFAULTS.read_text(encoding="utf-8")), {})
        self.assertEqual(built["calibration"]["mat_width_mm"], 3003.0)
        self.assertNotEqual(built["calibration"]["corners"], site["calibration"]["corners"])
        self.assertEqual(built["camera"]["undistort_k1"], 0.0)
        self.assertTrue(built["storage"]["db_path"].endswith("results_sim.db"))


class SimWindowTest(SimEngineTestCase):
    """시뮬레이터 화면: 배지·조작판이 보이고, 마우스로 공을 끌었다 놓으면 반대 방향으로 친다."""

    def setUp(self):
        super().setUp()
        from src.ui.main_window import MainWindow

        self.window = MainWindow(self.engine)
        self.ask({"cmd": "SIM_PLACE"})
        self.wait_armed()

    def tearDown(self):
        self.window.close()
        super().tearDown()

    def test_badge_and_panel(self):
        self.assertIsNotNone(self.window.sim_badge)
        self.assertEqual(self.window.sim_badge.text(), "시뮬레이터")
        self.assertIsNotNone(self.window.sim_panel)
        self.assertTrue(self.window.sim_mode_action.isChecked())
        self.assertIn("시뮬레이터", self.window.windowTitle())

    def test_mouse_drag_putt_camera_view(self):
        """카메라 보기: 공을 왼쪽으로 50px(= 125mm) 끌었다 놓으면 오른쪽(0도)으로 125 x 6 = 750mm/s."""
        from src.ui.main_window import VIEW_CAMERA

        self.window._last_view = VIEW_CAMERA
        bx, by = self.sim.layout.mm_to_px(*self.sim.ball_mm())
        self.window._on_camera_clicked(int(round(bx)), int(round(by)))
        self.assertIsNotNone(self.window._sim_aim)
        self.window._on_camera_dragged(int(round(bx)) - 50, int(round(by)))
        self.window._on_camera_released(int(round(bx)) - 50, int(round(by)))
        self.assertIsNone(self.window._sim_aim)
        putt = self.sim.last_putt
        self.assertIsNotNone(putt)
        self.assertAlmostEqual(putt["angle"], 0.0, delta=1.0)
        self.assertAlmostEqual(putt["speed"], 750.0, delta=30.0)
        self.assertFalse(self.window.camera_label.free_drag)  # 놓으면 '영상 밖까지 따라가기'가 꺼진다
        self.run_for(6.0, until=self.finished)
        self.assertTrue(self.finished())

    def _mouse(self, kind, label_point, buttons):
        """카메라 라벨에 마우스 이벤트를 직접 보낸다 (label_point: 라벨 안 좌표, 밖이어도 됨)."""
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtGui import QMouseEvent

        label = self.window.camera_label
        local = QPointF(*label_point)
        event = QMouseEvent(kind, local, label.mapToGlobal(local), Qt.LeftButton, buttons, Qt.NoModifier)
        handler = {
            QMouseEvent.Type.MouseButtonPress: label.mousePressEvent,
            QMouseEvent.Type.MouseMove: label.mouseMoveEvent,
            QMouseEvent.Type.MouseButtonRelease: label.mouseReleaseEvent,
        }[kind]
        handler(event)

    def _show_frame(self, view):
        """창을 띄우고 지정한 보기로 한 프레임 그려서 라벨에 그림(pixmap)이 있게 한다."""
        self.window.resize(1400, 760)
        self.window.show()
        self.window._view_mode = view
        self.run_for(FRAME_DT * 2)
        self.assertEqual(self.window._last_view, view)

    def test_drag_beyond_image_and_window(self):
        """28단계 보완: 끄는 중 마우스가 영상 여백·창 밖으로 나가도 끈 길이가 계속 늘어난다 (전체 보기)."""
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QMouseEvent
        from src.ui.main_window import VIEW_MAT

        self._show_frame(VIEW_MAT)
        label = self.window.camera_label
        ball = self.sim.ball_mm()
        width, height = self.window._frame_size
        ball_label = label.to_label_point((ball[0] / 3000 * width, ball[1] / 1000 * height))
        Type = QMouseEvent.Type
        self._mouse(Type.MouseButtonPress, ball_label, Qt.LeftButton)
        self.assertIsNotNone(self.window._sim_aim)
        self.assertTrue(label.free_drag)
        speeds = []
        # 왼쪽으로 점점 멀리: 영상 왼쪽 끝 -> 라벨(창) 왼쪽 밖 -100, -400px
        for x in (ball_label[0] - 20, 2, -100, -400):
            self._mouse(Type.MouseMove, (x, ball_label[1]), Qt.LeftButton)
            speeds.append(self.window._sim_aim_values()[0])
        self.assertEqual(speeds, sorted(speeds))  # 계속 늘어남
        self.assertGreater(speeds[-1], speeds[1] + 500)  # 영상 가장자리에서 멈추지 않음
        self.assertLess(self.window._sim_aim["mouse"][0], -500)  # 매트 왼쪽 끝(0mm)보다 훨씬 밖까지 계산 (자르지 않음)
        self._mouse(Type.MouseButtonRelease, (-400, ball_label[1]), Qt.NoButton)
        putt = self.sim.last_putt
        self.assertAlmostEqual(putt["angle"], 0.0, delta=1.0)
        self.assertAlmostEqual(putt["speed"], speeds[-1], delta=1.0)
        self.assertFalse(label.free_drag)

    def test_calibration_drag_still_inside_only(self):
        """캘리브레이션 모서리 끌기 등 다른 기능은 예전처럼 영상 안만 받는다 (영상 밖이면 dragged 안 보냄)."""
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QMouseEvent
        from src.ui.main_window import VIEW_CAMERA

        self._show_frame(VIEW_CAMERA)
        label = self.window.camera_label
        self.assertFalse(label.free_drag)
        dragged, left = [], []
        label.dragged.connect(lambda x, y: dragged.append((x, y)))
        label.left.connect(lambda: left.append(1))
        self._mouse(QMouseEvent.Type.MouseMove, (-50, 10), Qt.LeftButton)
        self.assertEqual(dragged, [])
        self.assertEqual(left, [1])

    def test_label_to_frame_unclamped(self):
        from src.ui.camera_label import label_to_frame

        # 라벨 200x100, 그림 200x100, 프레임 400x200 (2배)
        self.assertIsNone(label_to_frame((-10, 50), (200, 100), (200, 100), (400, 200)))
        self.assertEqual(label_to_frame((-10, 50), (200, 100), (200, 100), (400, 200), clamp=False), (-20, 100))
        self.assertEqual(label_to_frame((250, 50), (200, 100), (200, 100), (400, 200), clamp=False), (500, 100))

    def test_drag_options_saved_to_sim_file(self):
        """세기 배율·끄는 방식은 시뮬레이터 파일(settings.sim.json)에 저장되고 현장 파일은 그대로."""
        panel = self.window.sim_panel
        panel.drag_speed_slider.setValue(80)  # x8.0 (끌지 않고 바꿈 -> 바로 저장)
        panel.drag_mode_combo.setCurrentIndex(1)  # 밀기
        saved = json.loads(Path(src.config.SETTINGS_PATH).read_text(encoding="utf-8"))["sim"]
        self.assertEqual((saved["drag_speed_per_mm"], saved["drag_mode"]), (8.0, "push"))
        self.assertEqual(self.site_path.read_bytes(), self.site_bytes)
        self.assertEqual(self.sim.drag_values((340, 500), (440, 500)), (800.0, 0.0))  # 밀기 x8: 100mm -> 800
        # 다음 시뮬레이터 실행에도 유지된다 (설정 파일을 다시 만들어도 sim 값은 남음)
        prepare_sim_settings()
        again = json.loads(Path(src.config.SETTINGS_PATH).read_text(encoding="utf-8"))["sim"]
        self.assertEqual((again["drag_speed_per_mm"], again["drag_mode"]), (8.0, "push"))

    def test_mouse_point_in_mat_view(self):
        """전체 보기: 화면 비율(0~1) = 매트 위 비율. 공에서 먼 곳을 누르면 잡지 않는다."""
        from src.ui.main_window import VIEW_MAT

        self.window._last_view = VIEW_MAT
        width, height = self.window._frame_size
        x_mm, y_mm = self.window._view_point_to_mm(width // 2, height // 2)
        self.assertAlmostEqual(x_mm, 1500.0, delta=5.0)
        self.assertAlmostEqual(y_mm, 500.0, delta=5.0)
        self.assertFalse(self.window._sim_try_grab(width // 2, height // 2))
        ball = self.sim.ball_mm()
        self.assertTrue(self.window._sim_try_grab(int(ball[0] / 3000 * width), int(ball[1] / 1000 * height)))


class RealModeSimCommandTest(EngineTestCase):
    """진짜 모드(가짜 카메라 = 시뮬레이터 아님)에서는 SIM_* 명령을 거절하고, HELLO.sim은 false."""

    def setUp(self):
        super().setUp()
        self.messages = []
        self.engine.protocol_handler._send = self.messages.append
        self.engine.protocol_handler._send_to = lambda _client, message: self.messages.append(message)

    def test_not_sim(self):
        for cmd in ("SIM_PUTT", "SIM_PLACE", "SIM_REMOVE"):
            self.messages.clear()
            self.engine.protocol_handler.handle({"cmd": cmd, "outcome": "STOP"}, "game")
            self.assertEqual(self.messages, [{"cmd": cmd, "result": "NG", "reason": "not_sim"}])

    def test_window_has_no_sim_parts(self):
        from src.ui.main_window import MainWindow

        window = MainWindow(self.engine)
        self.assertIsNone(window.sim_badge)
        self.assertIsNone(window.sim_panel)
        self.assertFalse(window.sim_mode_action.isChecked())
        window.close()

    def test_hello_real_mode(self):
        self.engine.protocol_handler.on_client_connected(None)
        hello = self.messages[0]
        self.assertIs(hello["sim"], False)
        self.assertEqual((hello["mat_w_mm"], hello["mat_h_mm"]), (4500, 2000))


if __name__ == "__main__":
    unittest.main()
