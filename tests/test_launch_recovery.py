"""
33단계: 연속 퍼팅 때 가끔 퍼팅을 놓치던 문제 테스트.

1) 빠른 출발 놓침 보완: 추적 대기(ARMED) 중 공이 한 프레임 만에 시작점 검색 반경(테스트 설정 600mm ≈ 120px)
   밖으로 나가도, 넓게 찾아서 굴러가는 공이면 추적을 시작한다. 가만히 놓인 다른 공은 퍼팅으로 보지 않는다.
2) 시작 구역 크기 설정
3) '가만히 있음' 기본 시간 0.5초
"""

import unittest

from src.auto_flow import AutoFlow
from src.config import load_settings
from src.tracker import TrackerState
from tests.base import EngineTestCase
from tests.fake_camera import MAT_CORNERS


class LaunchRecoveryTests(EngineTestCase):
    def arm_at(self, start=(300, 400)):
        self.step()
        self.assertEqual(self.engine.align_corners([list(c) for c in MAT_CORNERS]), "OK")
        self.step(ball=start)
        self.assertEqual(self.engine.register_start(), "OK")
        self.assertTrue(self.engine.start_tracking())
        self.step(ball=start)  # 추적 대기 중 공을 본다
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)

    def test_fast_ball_outside_start_area_starts_tracking(self):
        self.arm_at()
        # 0.14초 만에 140px(약 700mm = 5000mm/s) -> 시작점 검색 영역(약 120px) 밖. 다음 프레임 280px
        self.step(ball=(440, 400), dt=0.14)
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)  # 첫 위치만으로는 아직 모름
        with self.assertLogs("engine", level="INFO") as logs:
            self.step(ball=(580, 400), dt=0.14)
        self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)
        self.assertTrue(any("빠른 출발을 다시 찾음" in line for line in logs.output))
        xs = [p.x for p in self.engine.tracker.trajectory]
        self.assertEqual(xs, [300, 440, 580])  # 시작점 -> 첫 위치 -> 둘째 위치
        # 이어서 평소처럼 추적된다
        self.step(ball=(700, 400), dt=0.1)
        self.assertEqual(self.engine.tracker.trajectory[-1].x, 700)

    def test_too_fast_pair_is_dropped_but_real_ball_is_still_found(self):
        """5500mm/s보다 빠른 짝만 버린다. 같은 순간에 굴러가는 진짜 공은 그대로 찾는다."""
        self.arm_at()
        self.camera.decoys = [(480, 300)]  # 놓여 있던 다른 공 (한 장씩 번갈아 보임)
        self.step(ball=(430, 400), dt=0.14)
        self.camera.decoys = [(760, 180)]  # 앞의 것과 짝지으면 약 10000mm/s
        self.step(ball=(560, 400), dt=0.14)
        self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)
        self.assertEqual([p.x for p in self.engine.tracker.trajectory], [300, 430, 560])

    def test_speed_limit_comes_from_settings(self):
        """약 7000mm/s: 기본(5500)에서는 버리고, 0(검사 끔)이면 예전처럼 받아들인다."""
        for limit, expected in ((5500.0, TrackerState.ARMED), (0.0, TrackerState.TRACKING)):
            self.engine.tracker.reset_trajectory()
            self.arm_at()
            self.engine.tracker.max_launch_speed_mm_s = limit
            self.step(ball=(440, 400), dt=0.1)
            self.step(ball=(580, 400), dt=0.1)
            self.assertEqual(self.engine.tracker.state, expected, limit)

    def test_still_ball_elsewhere_is_not_a_putt(self):
        self.arm_at()
        self.camera.decoys = [(600, 300)]  # 매트 위에 가만히 놓인 다른 공
        self.camera.ball = None  # 시작점의 공이 사라짐 (집어 감)
        for _ in range(6):
            self.step(dt=0.05)
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)

    def test_ball_going_back_and_forth_is_not_a_putt(self):
        self.arm_at()
        # 두 위치가 시작점에서 서로 다른 방향 (한 줄로 굴러가지 않음)
        self.step(ball=(440, 400), dt=0.1)
        self.step(ball=(300, 560), dt=0.1)
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)

    def test_too_late_is_ignored(self):
        self.arm_at()
        self.camera.ball = None
        self.step(dt=0.5)  # 0.4초가 지나면 넓게 찾지 않는다
        self.step(ball=(440, 400), dt=0.05)
        self.step(ball=(500, 400), dt=0.05)
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)


class ZoneSizeTests(EngineTestCase):
    def test_set_zone_radius_saved_and_clamped(self):
        self.engine.set_zone_radius(50)
        self.assertEqual(self.engine.auto.zone_radius_mm, 50)
        self.assertEqual(load_settings()["auto"]["start_zone_radius_mm"], 50)
        self.engine.set_zone_radius(5)
        self.assertEqual(self.engine.auto.zone_radius_mm, 30)


class SettleDefaultTests(unittest.TestCase):
    def test_default_settle_is_half_second(self):
        self.assertEqual(AutoFlow(None).settle_duration, 0.5)


if __name__ == "__main__":
    unittest.main()
