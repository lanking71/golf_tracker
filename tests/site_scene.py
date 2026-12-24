"""
현장 크기(1920x1080, 매트 4420x1920mm, 실제 골프공 크기)로 퍼팅을 흉내 내는 공통 준비 코드.

다른 엔진 테스트의 가짜 영상은 공을 크게 그려서(1mm = 약 0.2px, 공 반지름 18px) 현장의 거리·속도를 그대로 시험할 수 없다.
여기서는 매트 위 mm 좌표로 공을 놓고 굴린다. 처리 속도도 현장처럼 20FPS(0.05초)다.
"""

import cv2
import numpy as np

from src.tracker import TrackerState
from tests.base import EngineTestCase
from tests.fake_camera import BALL_COLOR_BGR, MAT_COLOR_BGR, FakeCamera

SITE_SIZE = (1920, 1080)
SITE_CORNERS = [(182, 213), (1832, 192), (1849, 921), (152, 942)]  # 현장 로그(2026-12-22)의 캘리브레이션 모서리
START = (300.0, 948.0)  # 시작 구역 가운데 (mm)
BALL_RADIUS_PX = 8
FPS = 20

SITE_SETTINGS = {
    "detection": {
        "active_profile": "test",
        "profiles": {
            "test": {
                "name": "테스트 공", "hsv_lower": [140, 80, 80], "hsv_upper": [170, 255, 255],
                "min_area": 60, "max_area": 900, "min_circularity": 0.7,
            }
        },
    },
    "tracking": {
        "min_move_distance": 6, "max_jump_distance": 200, "arm_move_distance": 8, "min_move_distance_mm": 10,
        "max_jump_distance_mm": 500, "arm_move_distance_mm": 20, "max_consecutive_jumps": 10, "stop_threshold": 3,
        "stop_duration": 1.0, "lost_duration": 2.0,
    },
    "ball": {"diameter_mm": 42.67, "area_ratio_min": 0.6, "area_ratio_max": 1.3},
    "calibration": {"mat_width_mm": 4420, "mat_height_mm": 1920, "filter_outside_mat": True},
    "search": {"enabled": True, "idle_radius_mm": 150, "track_radius_mm": 120, "lost_frames_full": 10},
    "auto": {
        "enabled": True, "start_zone": {"x_mm": START[0], "y_mm": START[1]}, "start_zone_radius_mm": 150,
        "anywhere": False, "settle_duration": 0.5, "settle_tolerance_mm": 5, "min_putt_distance_mm": 100,
        "readdress_timeout": 1.5, "ball_gone_duration": 3.0, "save_results": True,
    },
}


class SiteCamera(FakeCamera):
    """매트 바탕은 한 번만 그려 두고 공만 다시 그리는 가짜 카메라 (큰 화면이라 매번 그리면 느리다)."""

    def __init__(self):
        super().__init__(ball=None)
        self.background = np.full((SITE_SIZE[1], SITE_SIZE[0], 3), 40, np.uint8)
        cv2.fillPoly(self.background, [np.array(SITE_CORNERS, np.int32)], MAT_COLOR_BGR)

    def read_frame(self):
        if not self._opened or not self.available:
            return None
        frame = self.background.copy()
        for x, y in ([self.ball] if self.ball is not None else []) + self.decoys:
            # shift=4: 좌표를 1/16px까지 살려 그린다
            center = (int(round(x * 16)), int(round(y * 16)))
            cv2.circle(frame, center, BALL_RADIUS_PX * 16, BALL_COLOR_BGR, -1, cv2.LINE_AA, 4)
        return frame


class SiteTestCase(EngineTestCase):
    """자동 흐름이 켜진 현장 크기 엔진. 위치는 모두 매트 mm."""

    settings_overrides = SITE_SETTINGS

    def setUp(self):
        super().setUp()
        self.camera = self.engine.camera = SiteCamera()
        self.step()
        self.assertEqual(self.engine.align_corners([list(c) for c in SITE_CORNERS]), "OK")
        self.engine.static_collector.cancel()

    # --- 좌표 바꾸기 ---
    def px(self, x, y):
        return tuple(self.engine.calibration.real_to_pixel(x, y))

    def mm(self, point):
        return tuple(self.engine.calibration.pixel_to_real(*point))

    # --- 장면 ---
    def place_others(self, *spots_mm):
        """매트에 가만히 놓인 다른 공들."""
        self.camera.decoys = [self.px(*spot) for spot in spots_mm]

    def show(self, ball_mm, frames=1):
        """공을 ball_mm(None이면 안 보임)에 두고 frames장 처리한다."""
        for _ in range(frames):
            self.camera.ball = self.px(*ball_mm) if ball_mm is not None else None
            self.step(dt=1 / FPS)

    def ready(self, seconds=2.0):
        """시작점에 공을 놓고 자동으로 추적 대기(ARMED)가 되게 한다."""
        self.show(START, int(seconds * FPS))
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)

    def roll(self, path_mm):
        """공을 한 장에 한 위치씩 옮긴다 (None은 그 장에서 공이 안 보임)."""
        for point in path_mm:
            self.show(point)

    def rest(self, spot_mm, seconds=1.5):
        self.show(spot_mm, int(seconds * FPS))

    # --- 결과 ---
    @property
    def end_mm(self):
        last = self.engine.tracker.trajectory[-1]
        return self.mm((last.x, last.y))

    @property
    def reason(self):
        return self.engine.tracker.finish_reason

    def remembered(self):
        """기억하고 있는 다른 공 위치(mm)."""
        return [self.mm(spot) for spot in self.engine._parked_balls]

    def assertNear(self, a, b, within):
        self.assertLess(((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5, within, f"{a} / {b}")


def path(start, end, speed, slow=0.965, hidden=None, fps=FPS):
    """start에서 end까지 직선으로 굴러가는 공 (speed mm/s, 한 장마다 slow배로 느려짐, 마지막 점은 end).

    hidden=(a, b): 출발점에서 a~b mm 사이를 지나는 동안에는 공이 안 보인다 (None을 넣는다).
    """
    length = ((end[0] - start[0]) ** 2 + (end[1] - start[1]) ** 2) ** 0.5
    ux, uy = (end[0] - start[0]) / length, (end[1] - start[1]) / length
    gone, points = 0.0, []
    while gone < length:
        gone = min(length, gone + max(speed, 60) / fps)
        speed *= slow
        visible = hidden is None or not hidden[0] < gone < hidden[1]
        points.append((start[0] + ux * gone, start[1] + uy * gone) if visible else None)
    return points
