"""
시뮬레이터용 가상 카메라 (28단계).

진짜 카메라(src/camera.py의 Camera)와 같은 메서드(open / is_opened / read_frame / release)를 가진다.
엔진은 이것이 가상 카메라인지 모르고 진짜 카메라처럼 다룬다. 그래서
    공 검출 -> 추적 -> 자동 흐름 -> 홀인 판정 -> 프로토콜
이 모두 진짜 모드와 '같은 코드'로 동작한다 (시뮬레이터로 엔진 자체도 함께 시험할 수 있다).

매 프레임 위에서 내려다본 매트 그림을 새로 그린다:
    짙은 회색 바닥 + 녹색 매트(직사각형) + 흰 홀컵 3개 + 흰 공 (공 위치는 src/sim_physics.py가 계산)

화면 크기와 매트 위치 (SimLayout)
--------------------------------
- 프레임은 1280x720. 매트는 가운데에 가로세로 비율을 지켜서 그린다 (3000x1000mm -> 1200x400px).
- 매트 모서리 위치를 정확히 알기 때문에 시뮬레이터용 캘리브레이션을 자동으로 만들 수 있다
  (src/simulator.py가 설정 파일에 넣는다).
- 공 지름은 실제 골프공(42.67mm), 컵은 현장 카메라에 보이는 크기(면적이 공의 약 2.1배)로 그린다.
  진짜 컵(지름 108mm)을 그대로 그리면 공보다 6배 넘게 커서 현장 영상과 달라지기 때문이다.
  공이 컵에 '들어가는지'는 그림 크기가 아니라 sim_physics의 cup_radius_mm(54mm)로 정한다.

테스트용 가짜 카메라(tests/fake_camera.py)도 이 파일의 draw_scene()으로 그린다 (같은 그리기 코드).
"""

import time

import cv2
import numpy as np

FRAME_SIZE = (1280, 720)  # (너비, 높이)
MAT_MARGIN_PX = 40  # 매트 둘레의 바닥 여백 (px)
BACKGROUND_BGR = (40, 40, 40)  # 바닥: 짙은 회색 (흰 공 색 범위에 안 들어간다)
MAT_COLOR_BGR = (55, 135, 55)  # 매트: 녹색 (채도가 높아서 흰 공 색 범위에 안 들어간다)
BALL_COLOR_BGR = (245, 245, 245)  # 공: 흰색
CUP_COLOR_BGR = (235, 235, 235)  # 컵: 흰색 (현장의 흰 홀컵처럼 공과 같은 색)
# 마커 캘리브레이션: 프로젝터의 흰 점이 비친 곳이 얼마나 밝아지는지 (BGR). 녹색 매트에서는 초록이 더 많이 밝아진다
DOT_LIGHT_BGR = (82, 110, 88)
CUP_AREA_RATIO = 2.1  # 그림 속 컵 면적 = 공 면적의 이 배수 (현장 영상과 비슷하게)
DEFAULT_BALL_DIAMETER_MM = 42.67


def draw_scene(size, mat_corners, mat_color, background, circles, smooth: bool = True) -> np.ndarray:
    """바닥 + 매트(다각형) + 원들을 그린 프레임을 돌려준다 (가상 카메라와 테스트용 가짜 카메라가 함께 쓴다).

    size: (너비, 높이). mat_corners: 매트 모서리 점 목록 (None이면 매트를 안 그림).
    circles: [(중심 (x, y), 반지름 px, 색 BGR), ...] - 앞에서부터 차례로 그린다 (뒤에 그린 것이 위).
    smooth: True면 소수점 위치·반지름을 살려 매끄럽게 그린다 (가상 카메라: 공이 1px씩 툭툭 움직이지 않게).
            False면 정수 픽셀로 그린다 (테스트용 가짜 카메라: 예전 테스트들이 기대하는 그림 그대로).
    """
    width, height = size
    frame = np.full((height, width, 3), background, np.uint8)
    if mat_corners is not None:
        cv2.fillPoly(frame, [np.array(mat_corners, np.int32)], mat_color)
    for center, radius, color in circles:
        cx, cy = center
        if radius <= 0:
            continue
        if smooth:
            # 4배 정밀도(shift=2) + 안티앨리어싱: 좌표를 1/4px 단위로 그린다
            cv2.circle(
                frame, (int(round(cx * 4)), int(round(cy * 4))), int(round(radius * 4)), color, -1, cv2.LINE_AA, 2
            )
        else:
            cv2.circle(frame, (int(cx), int(cy)), int(radius), color, -1)
    return frame


class SimLayout:
    """가상 매트의 화면 배치: 매트 mm 좌표 <-> 가상 카메라 픽셀 좌표."""

    def __init__(self, mat_w_mm: float, mat_h_mm: float, holes_mm, ball_diameter_mm: float = DEFAULT_BALL_DIAMETER_MM,
                 frame_size=FRAME_SIZE):
        self.mat_w = float(mat_w_mm)
        self.mat_h = float(mat_h_mm)
        self.frame_size = (int(frame_size[0]), int(frame_size[1]))
        width, height = self.frame_size
        # 매트가 여백 안에 꽉 차도록 1mm = 몇 px인지 정한다 (가로·세로 같은 배율)
        scale = min((width - 2 * MAT_MARGIN_PX) / self.mat_w, (height - 2 * MAT_MARGIN_PX) / self.mat_h)
        mat_px_w = int(round(self.mat_w * scale))
        mat_px_h = int(round(self.mat_h * scale))
        x0 = (width - mat_px_w) // 2
        y0 = (height - mat_px_h) // 2
        # 캘리브레이션 모서리는 정수 픽셀이라, 정수로 맞춘 모서리 기준으로 배율을 다시 계산한다
        # (그래야 캘리브레이션 행렬과 이 배치가 정확히 같은 변환이 된다)
        self.x0, self.y0 = x0, y0
        self.x1, self.y1 = x0 + mat_px_w, y0 + mat_px_h
        self.sx = mat_px_w / self.mat_w
        self.sy = mat_px_h / self.mat_h
        self.holes_mm = [(float(h[0]), float(h[1])) for h in holes_mm]
        self.ball_radius_px = ball_diameter_mm / 2 * self.sx
        self.cup_radius_px = self.ball_radius_px * CUP_AREA_RATIO ** 0.5

    @property
    def corners(self) -> list[list[int]]:
        """매트 네 모서리 (좌상, 우상, 우하, 좌하) 픽셀 좌표 = 시뮬레이터용 캘리브레이션 모서리."""
        return [[self.x0, self.y0], [self.x1, self.y0], [self.x1, self.y1], [self.x0, self.y1]]

    def mm_to_px(self, x_mm: float, y_mm: float) -> tuple[float, float]:
        return self.x0 + x_mm * self.sx, self.y0 + y_mm * self.sy

    def px_to_mm(self, x: float, y: float) -> tuple[float, float]:
        return (x - self.x0) / self.sx, (y - self.y0) / self.sy

    def render(self, ball_mm, dots=()) -> np.ndarray:
        """공이 ball_mm(없으면 None)에 있는 매트 그림 한 장. dots: 프로젝터로 비춘 흰 점 [(x_mm, y_mm, 지름_mm), ...]"""
        circles = [(self.mm_to_px(*hole), self.cup_radius_px, CUP_COLOR_BGR) for hole in self.holes_mm]
        if ball_mm is not None:
            circles.append((self.mm_to_px(*ball_mm), self.ball_radius_px, BALL_COLOR_BGR))
        frame = draw_scene(self.frame_size, self.corners, MAT_COLOR_BGR, BACKGROUND_BGR, circles)
        if dots:
            # 빛은 물건을 가리지 않고 그 자리를 밝게만 한다 -> 덮어 그리지 않고 밝기를 더한다 (255를 넘으면 255)
            spots = [(self.mm_to_px(x, y), diameter / 2 * self.sx, DOT_LIGHT_BGR) for x, y, diameter in dots]
            frame = cv2.add(frame, draw_scene(self.frame_size, None, None, (0, 0, 0), spots))
        return frame


class SimCamera:
    """가상 카메라. Camera와 같은 메서드를 가진다.

    world: 지금 그릴 장면을 알려 주는 객체 (src/simulator.py의 Simulator). 다음을 쓴다:
        world.frame_ball_mm()  이번 프레임에 그릴 공 위치 (mm, 안 보이면 None)
        world.frame_dots()     마커 캘리브레이션 중 매트에 비친 흰 점들 (평소에는 빈 목록)
        world.camera_blocked() True면 카메라가 끊긴 것처럼 동작한다 ('카메라 끊김' 재현)
    pace: True면 실제 카메라처럼 fps에 맞춰 기다렸다가 프레임을 준다 (화면·통신과 함께 실행할 때).
          테스트에서는 False로 꺼서 기다리지 않는다.
    """

    def __init__(self, layout: SimLayout, world, fps: float = 60, pace: bool = True):
        self.layout = layout
        self.world = world
        self.fps = float(fps) if fps and fps > 0 else 60.0
        self.pace = pace
        self._opened = False
        self._next_frame_at = 0.0
        self.open_calls = 0
        # 엔진이 전처리기를 만들 때 읽는 camera 설정 (가상 카메라는 줄이거나 왜곡 보정할 것이 없다)
        self.settings = {
            "width": layout.frame_size[0],
            "height": layout.frame_size[1],
            "fps": self.fps,
            "use_mjpg": False,
            "rotate": 0,
            "process_scale": 1.0,
            "undistort_k1": 0.0,
        }

    def open(self) -> bool:
        self.open_calls += 1
        if self.world.camera_blocked():
            self._opened = False
            return False
        self._opened = True
        return True

    def is_opened(self) -> bool:
        return self._opened

    def read_frame(self):
        if not self._opened:
            return None
        if self.world.camera_blocked():
            return None  # 엔진이 '카메라 끊김'으로 보고 장치를 닫은 뒤 1초마다 다시 연다
        if self.pace:
            # 진짜 카메라는 다음 프레임이 올 때까지 read()가 기다린다. 가상 카메라도 그만큼 기다려서
            # 엔진이 쓸데없이 빨리(CPU를 많이 쓰며) 돌지 않게 한다.
            now = time.perf_counter()
            wait = self._next_frame_at - now
            if wait > 0:
                time.sleep(wait)
                now = time.perf_counter()
            self._next_frame_at = max(self._next_frame_at + 1.0 / self.fps, now)
        return self.layout.render(self.world.frame_ball_mm(), self.world.frame_dots())

    def release(self) -> None:
        self._opened = False
