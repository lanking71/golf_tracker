"""
시뮬레이터 모드 (28단계): 카메라·매트 없이 가상 퍼팅으로 엔진을 돌린다.

왜 필요한가
-----------
게임(Godot·Flutter) 개발자는 카메라·매트가 없는 PC에서 개발한다. 엔진이 진짜 퍼팅 없이도 게임에
메시지(HELLO, INIT AUTO, TRACK START, STATUS, RESULT ...)를 보내 줘야 개발과 시험을 할 수 있다.

어떻게 동작하나 (진짜 파이프라인을 그대로 통과)
-------------------------------------------
    가상 공 물리(src/sim_physics.py) -> 가상 카메라(src/sim_camera.py)가 매트 그림을 그림
    -> 엔진이 진짜 카메라 영상처럼 처리: 공 검출 -> 추적 -> 자동 흐름 -> 홀인 판정 -> 프로토콜
게임이 받는 메시지는 진짜 모드와 형식이 완전히 같다. 그래서 게임 코드를 바꾸지 않고 현장에서 그대로 쓸 수 있다.

현장 값 보호 (매우 중요)
----------------------
시뮬레이터는 현장 파일 config/settings.json을 절대 고치지 않는다.
prepare_sim_settings()가 시뮬레이터 전용 파일 config/settings.sim.json을 만들고, 프로그램 전체(엔진·화면)가
그 파일만 읽고 쓰게 바꾼다 (src.config.SETTINGS_PATH를 바꿈). 그래서 시뮬레이터에서 캘리브레이션·시작 구역·
프로필 등을 바꿔도 현장 파일은 그대로다. 결과 DB도 따로 쓴다 (data/results_sim.db).
현장 파일에서 가져오는 값은 '매트 크기'와 '통신 포트'뿐이다 (읽기만 한다).

가상 퍼팅을 일으키는 방법
-----------------------
  1) 엔진 화면 버튼 (시뮬레이터일 때만 보임): 공 놓기 / 가상 퍼팅(홀인·정지·이탈·취소) / 공 치우기
  2) 마우스로 공을 끌었다 놓기 (당구 큐처럼, 끈 반대 방향으로)
  3) 게임이 보내는 명령: SIM_PUTT / SIM_PLACE / SIM_REMOVE (src/protocol_handler.py)

마커(흰 점) 캘리브레이션
----------------------
진짜 현장에서는 게임이 프로젝터로 매트에 점을 비춘다. 시뮬레이터에는 프로젝터가 없으므로, 게임이 '켰다'(SHOWN)고
답하면 그 점이 가상 매트의 그 자리에 비친 것으로 보고 그려 준다. 그래서 게임은 시뮬레이터용 코드를 따로 만들 필요가 없다.
점 하나가 안 켜지거나 180도 반대에 비치는 고장은 SIM_MARKERS 명령으로 흉내 낸다 (한 번 끝나면 저절로 풀린다).
"""

import json
import logging
import math
import random
import time
from pathlib import Path

import cv2
import numpy as np

import src.config
from src.config import deep_merge_defaults, load_default_settings
from src.sim_camera import SimCamera, SimLayout
from src.sim_physics import (
    BALL_REST,
    BALL_ROLLING,
    OUTCOME_CANCEL,
    OUTCOME_HOLE_IN,
    OUTCOMES,
    SimBall,
    plan_putt,
    sim_settings,
    simulate_putt,
)
from src.tracker import TrackerState

logger = logging.getLogger("simulator")

SIM_SETTINGS_FILENAME = "settings.sim.json"
# 시뮬레이터용 공 검출 프로필 (흰 공). 가상 매트는 녹색(채도 높음), 바닥은 짙은 회색이라 흰색만 잡힌다.
SIM_PROFILE_KEY = "sim"
SIM_PROFILE = {
    "name": "시뮬레이터 (흰 공)",
    "hsv_lower": [0, 0, 180],
    "hsv_upper": [180, 60, 255],
    "min_area": 40,
    "max_area": 2000,
    "min_circularity": 0.7,
}
# 시뮬레이터에서 '컵 근처에서 사라짐'으로 보는 반경 (mm). 진짜 모드 기본값은 60mm.
# 가상 영상은 60fps라 빠르게 들어가는 공은 컵에 닿기 직전 한 프레임에 약 20mm씩 움직인다. 그래서 공이
# 컵 그림과 붙어 안 보이기 시작하는 위치가 컵 중심에서 60mm보다 멀 수 있어 시뮬레이터에서만 넓힌다.
SIM_HOLE_CAPTURE_RADIUS_MM = 90
# SIM_PUTT을 공이 준비(ARMED)되기 전에 받으면 기다렸다가 친다. 이 시간(초) 넘게 준비가 안 되면 버린다.
PENDING_TIMEOUT_S = 10.0
# 기다리는 동안 이 시간(초)이 지나도 준비가 안 되면 공을 시작 구역에 한 번 다시 놓는다
PENDING_REPLACE_S = 4.0
# '가림'·'카메라 끊김' 재현: 친 뒤 이 시각(초)부터 시작
EFFECT_START_S = 0.3
OCCLUDE_DURATION_S = (0.2, 0.5)
CAMERA_DROP_DURATION_S = 0.4
# 마우스로 칠 때: 끈 길이(mm) x 배율 = 속도(mm/s). 배율은 설정 sim.drag_speed_per_mm (기본 6, 조작판 슬라이더)
# 28단계 보완: 처음에는 3으로 고정이라, 시작 구역 왼쪽 공간(약 340mm)만큼만 당길 수 있어서 약 1000mm/s가 최대였다.
DRAG_SPEED_PER_MM = 6.0
DRAG_SPEED_MIN = 2.0  # 슬라이더 범위 (x2 ~ x10)
DRAG_SPEED_MAX = 10.0
DRAG_PULL = "pull"  # 당기기: 끈 반대 방향으로 친다 (당구 큐)
DRAG_PUSH = "push"  # 밀기: 끈 방향 그대로 친다 (공 왼쪽 공간이 좁을 때 편하다)


class SimError(ValueError):
    """가상 퍼팅을 할 수 없을 때 (프로토콜 NG reason으로 그대로 쓴다)."""


# ----------------------------------------------------------------------
# 시뮬레이터 전용 설정 파일
# ----------------------------------------------------------------------
def sim_settings_path() -> Path:
    """시뮬레이터 설정 파일 위치: 현장 파일(config/settings.json)과 같은 폴더의 settings.sim.json."""
    return Path(src.config.SETTINGS_PATH).with_name(SIM_SETTINGS_FILENAME)


def _read_json(path: Path) -> dict:
    """JSON 파일을 읽는다 (없거나 깨져 있으면 빈 dict). 파일을 만들거나 고치지 않는다."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _sim_db_path(site_db_path: str) -> str:
    """현장 결과 DB 경로 -> 시뮬레이터 결과 DB 경로 (data/results.db -> data/results_sim.db)."""
    path = Path(site_db_path or "data/results.db")
    return str(path.with_name(path.stem + "_sim" + (path.suffix or ".db")))


def build_sim_settings(site: dict, defaults: dict, existing: dict) -> dict:
    """시뮬레이터 설정 dict를 만든다 (파일 읽고 쓰기 없이 계산만. 테스트하기 쉽게 나눴다).

    site: 현장 설정 (매트 크기·통신 포트만 가져온다), defaults: 기본값, existing: 지난번 시뮬레이터 설정.
    가상 매트에 맞춰야 하는 값(카메라 전처리·캘리브레이션·고정 물체·검출 프로필·시작 구역·DB)은 매번 새로 넣는다.
    """
    settings = deep_merge_defaults(existing, defaults)
    sim = sim_settings(settings.get("sim"))
    # 홀 번호는 엔진 규칙(위 -> 아래, 같은 줄이면 왼쪽 -> 오른쪽)과 같은 순서가 되게 정렬해 둔다
    sim["holes"] = sorted(([float(h[0]), float(h[1])] for h in sim["holes"]), key=lambda h: (h[1], h[0]))
    settings["sim"] = sim

    site_cal = site.get("calibration") or {}
    default_cal = defaults.get("calibration") or {}
    mat_w = float(site_cal.get("mat_width_mm") or default_cal.get("mat_width_mm") or 3000)
    mat_h = float(site_cal.get("mat_height_mm") or default_cal.get("mat_height_mm") or 1000)
    ball_diameter = float((settings.get("ball") or {}).get("diameter_mm") or 42.67)
    layout = SimLayout(mat_w, mat_h, sim["holes"], ball_diameter)
    width, height = layout.frame_size

    # 1) 가상 카메라는 줄이거나 왜곡 보정할 것이 없다
    settings["camera"] = {
        **(settings.get("camera") or {}),
        "width": width,
        "height": height,
        "rotate": 0,
        "process_scale": 1.0,
        "undistort_k1": 0.0,
    }

    # 2) 캘리브레이션: 가상 매트 모서리를 정확히 알기 때문에 자동으로 넣는다
    corners = layout.corners
    matrix = cv2.getPerspectiveTransform(
        np.array(corners, dtype=np.float32),
        np.array([[0, 0], [mat_w, 0], [mat_w, mat_h], [0, mat_h]], dtype=np.float32),
    )
    settings["calibration"] = {
        **(settings.get("calibration") or {}),
        "mat_width_mm": mat_w,
        "mat_height_mm": mat_h,
        "filter_outside_mat": True,
        "auto_detect": False,
        "corners": corners,
        "perspective_matrix": matrix.tolist(),
        "frame_size": [width, height],
        "undistort_k1": 0.0,
    }

    # 3) 흰 공 검출 프로필
    detection = settings.setdefault("detection", {})
    detection.setdefault("profiles", {})[SIM_PROFILE_KEY] = dict(SIM_PROFILE)
    detection["active_profile"] = SIM_PROFILE_KEY

    # 4) 고정 물체(컵): 그림 속 컵 위치를 정확히 알기 때문에 '고정 물체 찾기' 없이 바로 넣는다
    objects = []
    for number, (hx, hy) in enumerate(sim["holes"], start=1):
        px, py = layout.mm_to_px(hx, hy)
        radius = layout.cup_radius_px + 1.0  # 검출 덩어리는 블러 때문에 그림보다 1px쯤 크게 잡힌다
        objects.append({
            "x": round(px, 1),
            "y": round(py, 1),
            "radius": round(radius, 1),
            "area": round(math.pi * radius * radius, 1),
            "hole": number,
            "x_mm": round(hx, 1),
            "y_mm": round(hy, 1),
        })
    settings["static_objects"] = {"objects": objects, "frame_size": [width, height], "undistort_k1": 0.0}

    # 5) 자동 흐름: 켜고, 시작 구역은 시뮬레이터 설정의 위치
    zone = sim["start_zone"]
    settings["auto"] = {
        **(settings.get("auto") or {}),
        "enabled": True,
        "start_zone": {"x_mm": float(zone[0]), "y_mm": float(zone[1])},
    }

    # 6) 홀인 판정 반경 (SIM_HOLE_CAPTURE_RADIUS_MM 설명 참고)
    settings["hole"] = {**(settings.get("hole") or {}), "capture_radius_mm": SIM_HOLE_CAPTURE_RADIUS_MM}

    # 7) 통신 포트는 현장과 같게 (게임이 같은 주소로 접속하게)
    site_protocol = site.get("protocol") or {}
    protocol = settings.setdefault("protocol", {})
    for key in ("enabled", "port"):
        if key in site_protocol:
            protocol[key] = site_protocol[key]

    # 8) 결과 DB는 따로 (진짜 결과와 섞이지 않게)
    site_db = (site.get("storage") or {}).get("db_path") or (defaults.get("storage") or {}).get("db_path")
    settings["storage"] = {**(settings.get("storage") or {}), "db_path": _sim_db_path(site_db)}

    # 화면 없는 PC에서 쓰는 일이 많으니 기본 보기는 '전체 보기'
    settings.setdefault("ui", {}).setdefault("view_mode", "mat")
    return settings


def prepare_sim_settings() -> Path:
    """시뮬레이터 설정 파일을 만들고, 프로그램 전체가 그 파일을 쓰게 바꾼다. 파일 경로를 돌려준다.

    반드시 엔진(VisionEngine)을 만들기 전에 불러야 한다. 현장 파일(settings.json)은 읽기만 한다
    (없으면 만들지도 않는다).
    """
    site_path = Path(src.config.SETTINGS_PATH)
    sim_path = sim_settings_path()
    settings = build_sim_settings(_read_json(site_path), load_default_settings(), _read_json(sim_path))
    sim_path.parent.mkdir(parents=True, exist_ok=True)
    with open(sim_path, "w", encoding="utf-8") as f:
        json.dump(settings, f, ensure_ascii=False, indent=4)
        f.write("\n")
    # 이제부터 load_settings()/save_settings()는 모두 시뮬레이터 파일을 읽고 쓴다
    src.config.SETTINGS_PATH = sim_path
    logger.info("시뮬레이터 설정 파일 사용: %s (현장 파일 %s는 건드리지 않습니다)", sim_path, site_path)
    return sim_path


# ----------------------------------------------------------------------
# 시뮬레이터 본체
# ----------------------------------------------------------------------
class Simulator:
    """가상 공 + 가상 카메라 + 가상 퍼팅 명령. 엔진이 매 프레임 step(now)을 부른다.

    엔진과의 관계:
      - engine.camera = simulator.camera (가상 카메라)
      - 엔진이 프레임을 처리하기 전에 step(now)을 불러 '지금 시각'을 알려 준다. 가상 카메라는 그 시각의
        공 위치를 그린다 (그래서 테스트에서 가짜 시계를 써도 물리와 엔진의 시각이 맞는다).
      - 추적이 끝나면(tracking_finished) '결과 후 자동으로 공 다시 놓기'를 예약한다.
    """

    def __init__(self, settings: dict, pace: bool = True, rng: random.Random | None = None):
        self.config = sim_settings(settings.get("sim"))
        calibration = settings.get("calibration") or {}
        self.mat_w = float(calibration.get("mat_width_mm") or 3000)
        self.mat_h = float(calibration.get("mat_height_mm") or 1000)
        ball_diameter = float((settings.get("ball") or {}).get("diameter_mm") or 42.67)
        self.layout = SimLayout(self.mat_w, self.mat_h, self.config["holes"], ball_diameter)
        self.ball = SimBall(self.mat_w, self.mat_h, self.config)
        self.camera = SimCamera(self.layout, self, fps=self.config["fps"], pace=pace)
        self.rng = rng or random.Random()
        self.now = time.time()
        self.engine = None

        # 화면 체크박스·SIM_PUTT 선택 필드로 켜는 옵션
        self.auto_replace = bool(self.config.get("auto_replace", True))
        self.occlude = False  # 굴러가는 중 0.2~0.5초 공이 안 보이게 (퍼터·사람에 가림)
        self.camera_drop = False  # 굴러가는 중 카메라 끊김 흉내

        self._pending: dict | None = None  # 공이 준비되면 칠 가상 퍼팅
        self._replace_at: float | None = None  # 이 시각에 공을 시작 구역에 다시 놓는다
        self._occlusion: tuple[float, float] | None = None  # 공이 안 보이는 구간 (시작, 끝)
        self._drop: tuple[float, float] | None = None  # 카메라가 끊긴 구간 (시작, 끝)
        self.last_putt: dict | None = None  # 마지막으로 친 값 (화면 안내용)

        # 마커 캘리브레이션의 고장 흉내 (SIM_MARKERS)
        self._dots_skip: set[int] = set()  # 켰다고 해도 비치지 않는 점 번호
        self._dots_rotated = False  # 게임이 말한 mm의 180도 반대 자리에 비친다 (게임이 틀린 mm를 보낸 것과 같다)
        self._dots_used = False  # 이 흉내를 쓴 마커 캘리브레이션이 진행 중인지

    # ------------------------------------------------------------------
    # 엔진 연결
    # ------------------------------------------------------------------
    def attach(self, engine) -> None:
        """엔진에 연결한다 (VisionEngine이 만들어질 때 부른다)."""
        self.engine = engine
        engine.tracking_finished.connect(self._on_tracking_finished)

    def start(self, now: float | None = None) -> None:
        """시작할 때: '결과 후 자동으로 공 다시 놓기'가 켜져 있으면 공을 시작 구역에 놓고 시작한다."""
        if now is None:
            now = time.time()
        self.now = now
        if self.auto_replace:
            self.place(now)

    def _on_tracking_finished(self, *_reason) -> None:
        if self.auto_replace and self._pending is None:
            self._replace_at = self.now + float(self.config["auto_replace_delay"])

    def step(self, now: float) -> None:
        """매 프레임 (엔진이 프레임을 읽기 전에) 부른다: 시각을 맞추고 예약된 일을 한다."""
        self.now = now
        self.ball.update(now)
        if self._replace_at is not None and now >= self._replace_at:
            self._replace_at = None
            logger.info("시뮬레이터: 결과 후 자동으로 공을 시작 구역에 다시 놓음")
            self.place(now)
        self._run_pending(now)
        self._clear_dot_faults()

    # 가상 카메라가 묻는 것 -------------------------------------------------
    def frame_ball_mm(self):
        """이번 프레임에 그릴 공 위치(mm). 안 보이면 None."""
        position = self.ball.position_at(self.now)
        if self._occlusion is not None:
            start, end = self._occlusion
            if start <= self.now < end:
                return None
            if self.now >= end:
                self._occlusion = None
        return position

    def frame_dots(self) -> list[tuple[float, float, float]]:
        """이번 프레임에 매트에 비친 흰 점들 [(x_mm, y_mm, 지름_mm)]. 마커 캘리브레이션 중이 아니면 빈 목록."""
        session = self.engine.marker.session if self.engine is not None else None
        if session is None:
            return []
        dots = []
        for marker in session.markers:
            if marker["no"] not in session.lit or marker["no"] in self._dots_skip:
                continue
            x, y = float(marker["x_mm"]), float(marker["y_mm"])
            if self._dots_rotated:
                x, y = self.mat_w - x, self.mat_h - y
            dots.append((x, y, float(session.diameter_mm)))
        return dots

    def set_dot_faults(self, skip=(), rotated: bool = False) -> None:
        """마커 캘리브레이션의 고장을 흉내 낸다 (SIM_MARKERS). 아무것도 주지 않으면 정상으로 돌아간다."""
        self._dots_skip, self._dots_rotated = set(skip), rotated
        if skip or rotated:
            logger.info("시뮬레이터: 마커 고장 흉내 - 안 켜지는 점 %s, 180도 반대 %s", sorted(skip) or "없음", rotated)

    def _clear_dot_faults(self) -> None:
        """흉내를 쓴 마커 캘리브레이션이 끝났으면 푼다 (다음 시험이 이유 없이 실패하지 않게)."""
        active = self.engine is not None and self.engine.marker.active
        if self._dots_used and not active:
            self.set_dot_faults()
        self._dots_used = active

    def camera_blocked(self) -> bool:
        """'카메라 끊김' 재현 중인지."""
        if self._drop is None:
            return False
        start, end = self._drop
        if self.now >= end:
            self._drop = None
            logger.info("시뮬레이터: 카메라 끊김 재현 끝")
            return False
        return self.now >= start

    # ------------------------------------------------------------------
    # 공 놓기 · 치우기
    # ------------------------------------------------------------------
    def zone_mm(self) -> tuple[float, float]:
        """공을 놓을 자리: 엔진의 시작 구역(앱이 SET_ADDR로 정했으면 그 자리), 없으면 시뮬레이터 기본 위치."""
        if self.engine is not None:
            zone = self.engine.auto_zone_mm()
            if zone is not None:
                return float(zone[0]), float(zone[1])
        start = self.config["start_zone"]
        return float(start[0]), float(start[1])

    def place(self, now: float | None = None) -> tuple[float, float]:
        """'공 놓기': 공을 시작 구역에 놓는다. 손으로 집어 와서 놓는 것처럼 잠깐(0.3초) 안 보였다가 나타난다.

        굴러가는 중이면 SimError("busy").
        """
        now = self.now if now is None else now
        self.ball.update(now)
        if self.ball.state == BALL_ROLLING:
            raise SimError("busy")
        x, y = self.zone_mm()
        self.ball.place(x, y, now, gap=float(self.config["place_gap"]))
        self._replace_at = None
        self._occlusion = None
        logger.info("시뮬레이터: 공 놓기 (%.0f, %.0f)mm", x, y)
        return x, y

    def remove(self, now: float | None = None) -> None:
        """'공 치우기': 공을 매트에서 없앤다 (공을 집어 감). 굴러가는 중이면 SimError("busy")."""
        now = self.now if now is None else now
        self.ball.update(now)
        if self.ball.state == BALL_ROLLING:
            raise SimError("busy")
        self.ball.remove()
        self._replace_at = None
        self._pending = None
        logger.info("시뮬레이터: 공 치우기")

    # ------------------------------------------------------------------
    # 가상 퍼팅
    # ------------------------------------------------------------------
    def request_putt(self, speed=None, angle=None, outcome=None, hole=None, occlude=None, camera_drop=None) -> dict:
        """가상 퍼팅 요청 (화면 버튼·SIM_PUTT 명령이 함께 쓴다).

        speed(mm/s)·angle(도)를 주면 그대로 치고, outcome(HOLE_IN/STOP/LOST/CANCEL)을 주면 그 결과가 나오게
        속도·방향을 계산한다. 공이 준비(ARMED)되지 않았으면 먼저 시작 구역에 놓고, 준비되는 순간 친다.
        돌려주는 값: {"speed", "angle", "outcome", "hole", "pending"} (pending=True면 준비를 기다렸다가 친다)
        잘못된 값·지금 칠 수 없으면 SimError(이유 코드).
        """
        now = self.now
        self.ball.update(now)
        if self.ball.state == BALL_ROLLING or (
            self.engine is not None and self.engine.tracker.state == TrackerState.TRACKING
        ):
            raise SimError("busy")

        ready = self._ball_ready()
        if not ready and not self._ball_resting_in_zone():
            self.place(now)
        start = self.ball.position  # 칠 자리 (놓았으면 놓은 자리)

        if outcome is not None:
            outcome = str(outcome).upper()
            if outcome not in OUTCOMES:
                raise SimError("bad_outcome")
            try:
                speed, angle = plan_putt(outcome, start, self.mat_w, self.mat_h, self.config, hole, self.rng)
            except ValueError as error:
                raise SimError(str(error)) from None
            if outcome == OUTCOME_HOLE_IN and hole is None:
                # 컵을 무작위로 골랐으면 어느 컵인지 응답에 알려 준다 (같은 계산으로 다시 확인)
                hole = simulate_putt(start, speed, angle, 0.0, self.mat_w, self.mat_h, self.config).hole
        else:
            if not (_is_number(speed) and _is_number(angle)) or speed <= 0:
                raise SimError("bad_value")
            speed = min(float(speed), float(self.config["max_speed"]) * 2)
            angle = float(angle)

        putt = {
            "speed": float(speed),
            "angle": float(angle),
            "outcome": outcome,
            "hole": hole if outcome == OUTCOME_HOLE_IN else None,
            "occlude": self.occlude if occlude is None else bool(occlude),
            "camera_drop": self.camera_drop if camera_drop is None else bool(camera_drop),
            "requested_at": now,
            "replaced": False,
        }
        self._replace_at = None
        if ready:
            self._hit(putt, now)
            return {**_public(putt), "pending": False}
        self._pending = putt
        logger.info("시뮬레이터: 공이 준비(ARMED)되면 칩니다 - %.0fmm/s, %.1f도", putt["speed"], putt["angle"])
        return {**_public(putt), "pending": True}

    def putt_from_drag(self, ball_mm, release_mm) -> dict | None:
        """마우스로 공을 끌었다 놓았을 때: 끈 반대 방향으로, 끈 길이에 비례한 속도로 친다 (당구 큐처럼)."""
        speed, angle = self.drag_values(ball_mm, release_mm)
        if speed <= 0:
            return None
        return self.request_putt(speed=speed, angle=angle)

    def drag_values(self, ball_mm, mouse_mm) -> tuple[float, float]:
        """지금 설정(세기 배율·끄는 방식)으로 끌기 -> (속도, 각도). 끄는 동안 화면 표시에도 쓴다."""
        return drag_to_putt(
            ball_mm,
            mouse_mm,
            float(self.config["max_speed"]),
            float(self.config.get("drag_speed_per_mm", DRAG_SPEED_PER_MM)),
            str(self.config.get("drag_mode", DRAG_PULL)),
        )

    def set_drag_options(self, speed_per_mm: float | None = None, mode: str | None = None) -> None:
        """끌기 세기 배율·끄는 방식을 바꾸고 시뮬레이터 설정 파일(settings.sim.json의 sim)에 저장한다.

        시뮬레이터 모드에서는 load_settings/save_settings가 settings.sim.json을 읽고 쓰므로 현장 파일은 그대로다.
        """
        if speed_per_mm is not None:
            self.config["drag_speed_per_mm"] = min(max(float(speed_per_mm), DRAG_SPEED_MIN), DRAG_SPEED_MAX)
        if mode is not None:
            if mode not in (DRAG_PULL, DRAG_PUSH):
                raise SimError("bad_mode")
            self.config["drag_mode"] = mode
        settings = src.config.load_settings()
        sim = settings.setdefault("sim", {})
        sim["drag_speed_per_mm"] = self.config["drag_speed_per_mm"]
        sim["drag_mode"] = self.config["drag_mode"]
        src.config.save_settings(settings)
        logger.info(
            "시뮬레이터: 끌기 세기 x%.1f, 방식 %s",
            self.config["drag_speed_per_mm"],
            "밀기" if self.config["drag_mode"] == DRAG_PUSH else "당기기",
        )

    def _ball_ready(self) -> bool:
        """공이 가만히 놓여 있고 엔진이 추적 대기(ARMED)인지 = 지금 바로 칠 수 있는지."""
        if self.ball.state != BALL_REST or self.ball.position_at(self.now) is None:
            return False
        if self.engine is None:
            return True
        return self.engine.tracker.state == TrackerState.ARMED

    def _ball_resting_in_zone(self) -> bool:
        """공이 시작 구역 안에 가만히 놓여 있는지 (곧 자동으로 준비될 상태)."""
        if self.ball.state != BALL_REST or self.ball.position is None:
            return False
        zone = self.zone_mm()
        radius = self.engine.auto.zone_radius_mm if self.engine is not None else 300.0
        return math.hypot(self.ball.position[0] - zone[0], self.ball.position[1] - zone[1]) <= radius

    def _run_pending(self, now: float) -> None:
        """기다리던 가상 퍼팅: 공이 준비되면 친다. 너무 오래 준비가 안 되면 다시 놓거나 버린다."""
        putt = self._pending
        if putt is None:
            return
        waited = now - putt["requested_at"]
        if self._ball_ready():
            self._pending = None
            self._hit(putt, now)
            return
        if waited > PENDING_TIMEOUT_S:
            self._pending = None
            logger.warning("시뮬레이터: %.0f초 동안 공이 준비(ARMED)되지 않아 가상 퍼팅을 취소합니다", PENDING_TIMEOUT_S)
            return
        if waited > PENDING_REPLACE_S and not putt["replaced"] and self.ball.state != BALL_ROLLING:
            putt["replaced"] = True
            logger.info("시뮬레이터: 공이 준비되지 않아 시작 구역에 다시 놓습니다")
            self.ball.place(*self.zone_mm(), now, gap=float(self.config["place_gap"]))

    def _hit(self, putt: dict, now: float) -> None:
        """공을 실제로 친다 (가상 공 물리 시작) + 가림·카메라 끊김 재현 구간을 정한다."""
        plan = self.ball.putt(putt["speed"], putt["angle"], now)
        if plan is None:
            logger.warning("시뮬레이터: 공이 놓여 있지 않아 칠 수 없습니다")
            return
        self.last_putt = _public(putt)
        logger.info(
            "시뮬레이터: 가상 퍼팅 %.0fmm/s, %.1f도%s -> 예상 %s%s",
            putt["speed"],
            putt["angle"],
            f" ({putt['outcome']})" if putt["outcome"] else "",
            {"rest": "정지", "holed": "홀인", "out": "매트 밖"}.get(plan.end_state, plan.end_state),
            f" {plan.hole}번 컵" if plan.hole else "",
        )
        self._occlusion = None
        self._drop = None
        travel = plan.end_time - now
        if putt["occlude"]:
            duration = self.rng.uniform(*OCCLUDE_DURATION_S)
            start = now + EFFECT_START_S
            if start + duration + 0.3 < plan.end_time:
                self._occlusion = (start, start + duration)
                logger.info("시뮬레이터: 가림 재현 - %.2f초 동안 공이 안 보입니다", duration)
            else:
                logger.info("시뮬레이터: 굴러가는 시간(%.1f초)이 짧아 가림 재현을 건너뜁니다", travel)
        if putt["camera_drop"]:
            start = now + EFFECT_START_S
            if start < plan.end_time:
                self._drop = (start, start + CAMERA_DROP_DURATION_S)
                logger.info("시뮬레이터: 카메라 끊김 재현 - %.1f초 뒤", EFFECT_START_S)

    # 화면 안내용 -----------------------------------------------------------
    @property
    def pending(self) -> bool:
        return self._pending is not None

    def ball_mm(self):
        """지금 공이 보이는 위치(mm). 마우스로 칠 때 공을 잡았는지 확인하는 데 쓴다."""
        return self.ball.position_at(self.now)


def drag_to_putt(ball_mm, release_mm, max_speed: float, speed_per_mm: float = DRAG_SPEED_PER_MM,
                 mode: str = DRAG_PULL) -> tuple[float, float]:
    """마우스로 끈 것 -> (속도 mm/s, 각도 도).

    속도 = 끈 길이(mm) x speed_per_mm (최대 max_speed).
    방향: mode가 "pull"(당기기)이면 끈 반대쪽 (공을 왼쪽으로 당기면 오른쪽으로 굴러감, 당구 큐처럼),
          "push"(밀기)이면 끈 방향 그대로 (공에서 컵 쪽으로 끌면 컵 쪽으로 굴러감).
    """
    dx = ball_mm[0] - release_mm[0]
    dy = ball_mm[1] - release_mm[1]
    if mode == DRAG_PUSH:
        dx, dy = -dx, -dy
    length = math.hypot(dx, dy)
    if length < 1.0:
        return 0.0, 0.0
    speed = min(length * speed_per_mm, max_speed)
    return round(speed, 1), round(math.degrees(math.atan2(dy, dx)), 2)


def _public(putt: dict) -> dict:
    return {"speed": round(putt["speed"], 1), "angle": round(putt["angle"], 2), "outcome": putt["outcome"],
            "hole": putt["hole"]}


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# CANCEL은 OUTCOMES 안에 있다 (외부에서 import할 때 쓰기 쉽게 다시 내보낸다)
__all__ = ["Simulator", "SimError", "prepare_sim_settings", "build_sim_settings", "drag_to_putt", "OUTCOME_CANCEL"]
