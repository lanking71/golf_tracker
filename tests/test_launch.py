"""
28단계: 출발 속도·방향 (TRACK event=LAUNCH, RESULT.launch_speed / launch_angle) 테스트.

- 알려진 속도·방향의 가짜 궤적에서 계산값이 오차 범위 안인지
- 시간이 다 차기 전에는 계산하지 않고(None), 추적이 끝나면(final) 있는 점으로 계산하는지
- 진짜 모드(가짜 카메라)에서 TRACK START 다음에 TRACK LAUNCH가 1번 나가고, RESULT에도 같은 값이 들어가는지
"""

import math
import unittest

from src.stats import compute_launch
from src.tracker import TrackerState, TrajectoryPoint
from tests.base import EngineTestCase


def make_trajectory(speed, angle_deg, decel=0.0, duration=0.5, fps=60.0, start=(300.0, 500.0)):
    """speed(mm/s), angle(도)로 출발해 decel(mm/s²)로 느려지는 가짜 궤적. 첫 점은 '가만히 있던' 출발점."""
    rad = math.radians(angle_deg)
    points = [TrajectoryPoint(start[0], start[1], 0.0)]
    t = 1.0 / fps
    while t <= duration:
        s = speed * t - 0.5 * decel * t * t
        points.append(TrajectoryPoint(start[0] + math.cos(rad) * s, start[1] + math.sin(rad) * s, t))
        t += 1.0 / fps
    return points


class ComputeLaunchTest(unittest.TestCase):
    def test_constant_speed_exact(self):
        launch = compute_launch(make_trajectory(1500.0, 2.0), 0.12)
        self.assertAlmostEqual(launch.speed, 1500.0, delta=0.5)
        self.assertAlmostEqual(launch.angle, 2.0, delta=0.01)

    def test_angle_sign(self):
        """+y(아래쪽)로 가면 + 각도, 위쪽이면 - 각도."""
        self.assertGreater(compute_launch(make_trajectory(1000.0, 10.0), 0.12).angle, 0)
        self.assertLess(compute_launch(make_trajectory(1000.0, -10.0), 0.12).angle, 0)

    def test_with_friction_within_tolerance(self):
        """마찰(600mm/s²)로 느려져도 출발 속도와 5% 안 (구간 가운데 속도라 조금 낮게 나온다)."""
        for speed in (800.0, 1500.0, 2500.0):
            launch = compute_launch(make_trajectory(speed, -3.0, decel=600.0), 0.12)
            self.assertLess(abs(launch.speed - speed) / speed, 0.05)
            self.assertAlmostEqual(launch.angle, -3.0, delta=0.05)

    def test_with_pixel_noise(self):
        """검출 흔들림(±1.5mm)이 있어도 속도 3%, 방향 1도 안."""
        points = make_trajectory(1500.0, 1.0)
        noisy = [TrajectoryPoint(p.x + (1.5 if i % 2 else -1.5), p.y + (-1.5 if i % 3 else 1.5), p.timestamp)
                 for i, p in enumerate(points)]
        launch = compute_launch(noisy, 0.12)
        self.assertLess(abs(launch.speed - 1500.0) / 1500.0, 0.03)
        self.assertLess(abs(launch.angle - 1.0), 1.0)

    def test_waits_for_window_then_final(self):
        short = make_trajectory(1000.0, 0.0, duration=0.06)
        self.assertIsNone(compute_launch(short, 0.12))  # 아직 0.12초가 안 됨
        self.assertIsNotNone(compute_launch(short, 0.12, final=True))  # 끝났으면 있는 점으로
        self.assertIsNone(compute_launch(short[:1], 0.12, final=True))  # 점 하나로는 못 구함


class RealModeLaunchTest(EngineTestCase):
    """진짜 모드(가짜 카메라)에서 TRACK LAUNCH와 RESULT.launch_* 가 나오는지."""

    def setUp(self):
        super().setUp()
        self.messages = []
        self.engine.protocol_handler._send = self.messages.append
        self.engine.protocol_handler._send_to = lambda _client, message: self.messages.append(message)

    def test_launch_event_and_result(self):
        handler = self.engine.protocol_handler
        self.step()
        handler.handle({"cmd": "ALIGN"}, "app")
        handler.handle({"cmd": "INIT", "type": "BALL"}, "app")
        handler.handle({"cmd": "ADD", "type": "BALL"}, "app")
        for _ in range(5):
            self.step()
        # 오른쪽으로 프레임(0.05초)마다 20px씩 굴린 뒤 멈춘다
        for i in range(1, 13):
            self.step(ball=(500 + i * 20, 400))
        for _ in range(20):
            self.step()
        self.assertEqual(self.engine.tracker.state, TrackerState.FINISHED)

        names = [(m["cmd"], m.get("event")) for m in self.messages if m["cmd"] in ("TRACK", "RESULT")]
        self.assertEqual(names, [("TRACK", "START"), ("TRACK", "LAUNCH"), ("RESULT", None)])
        launch = [m for m in self.messages if m.get("event") == "LAUNCH"][0]
        result = [m for m in self.messages if m["cmd"] == "RESULT"][0]
        self.assertEqual((result["launch_speed"], result["launch_angle"]), (launch["speed"], launch["angle"]))
        self.assertGreater(launch["speed"], 0)
        # 가짜 매트는 원근이 있어서 정확히 0도는 아니지만, 오른쪽(컵 방향)으로 굴렸으므로 0도 근처
        self.assertLess(abs(launch["angle"]), 10.0)
        # 출발 속도 ≈ 궤적 점들로 잰 평균 속도 (등속으로 굴렸으므로)
        self.assertLess(abs(launch["speed"] - result["avg_speed"]) / result["avg_speed"], 0.25)


if __name__ == "__main__":
    unittest.main()
