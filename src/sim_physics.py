"""
시뮬레이터용 가상 공 물리 (28단계).

카메라·매트가 없는 PC에서도 게임을 개발·시험할 수 있도록, 엔진은 '가상 카메라'
(src/sim_camera.py)가 그린 매트 그림을 진짜 카메라 영상처럼 처리한다. 이 모듈은 그 그림 속
공이 '언제 어디에 있는지'만 계산한다. 화면(Qt)·OpenCV와 상관없는 순수 파이썬이라 따로 테스트할 수 있다.

좌표: 매트 mm 좌표 (원점 = 매트 좌상단, +x = 오른쪽(컵 방향), +y = 아래쪽)
방향(각도): +x = 0도, +y(아래쪽)로 휘면 + 각도. 예) 90도 = 정확히 아래쪽으로.
속도: mm/초

움직임 모델 (퍼팅 그린처럼 서서히 멈춤)
---------------------------------------
- 공은 친 방향으로 똑바로 굴러간다 (휘는 그린·경사는 흉내 내지 않는다).
- 굴림 마찰 때문에 일정하게 느려진다: 감속 a (mm/초², 기본 600 = 0.6m/s²).
    t초 뒤 이동 거리  s(t) = v0·t - a·t²/2      (t <= v0/a)
    멈출 때까지 거리   D = v0² / (2a)
    거리 s 지점 속도   v(s) = √(v0² - 2a·s)
- 홀컵: 공 중심이 컵 중심에서 cup_radius_mm(기본 54mm = 지름 108mm 컵) 안을 지나가고,
  그 순간 속도가 hole_max_speed(기본 1300mm/s) 이하이면 컵에 들어간다 -> 그 뒤로는 그림에서 사라진다.
  빠르면 컵 위를 그냥 지나간다. (들어가는 순간은 '컵 중심에 가장 가까워지는 점'까지 굴러간 뒤로 잡는다:
  그래야 공이 컵 가운데에서 사라지는 것처럼 보인다)
- 매트 밖: 공 중심이 매트 밖으로 나가면 그 순간부터 그림에서 사라진다.

그래서 '홀인'·'화면 이탈' 판정은 이 모듈이 아니라 엔진의 기존 로직(진짜 모드와 같은 코드)이 내린다.
이 모듈은 공을 그리거나 안 그릴 뿐이다.

outcome(원하는 결과)으로 속도·방향 계산하기: plan_putt()
    HOLE_IN  고른 컵(없으면 무작위)의 중심을 향해, 컵에 도착할 때 속도가 0.3~0.8m/s가 되게
    STOP     매트 안 무작위 위치(컵·시작 구역에서 떨어진 곳)에서 멈추게
    LOST     매트 위·아래·오른쪽 가장자리 밖으로 나가게 세게
    CANCEL   퍼터로 살짝 건드린 것처럼 30~60mm만 굴러가게 (엔진이 '자리 고쳐 놓기'로 취소한다)
"""

import math
import random
from dataclasses import dataclass, field

# 원하는 결과 코드 (프로토콜 SIM_PUTT의 outcome, RESULT.reason과 같은 글자)
OUTCOME_HOLE_IN = "HOLE_IN"
OUTCOME_STOP = "STOP"
OUTCOME_LOST = "LOST"
OUTCOME_CANCEL = "CANCEL"
OUTCOMES = (OUTCOME_HOLE_IN, OUTCOME_STOP, OUTCOME_LOST, OUTCOME_CANCEL)

# 공 상태
BALL_NONE = "none"  # 매트 위에 공이 없음 (치움 / 아직 안 놓음)
BALL_REST = "rest"  # 가만히 놓여 있음
BALL_ROLLING = "rolling"  # 굴러가는 중
BALL_HOLED = "holed"  # 컵에 들어감 (안 보임)
BALL_OUT = "out"  # 매트 밖으로 나감 (안 보임)

# config/settings.sim.json의 "sim" 항목에 값이 없을 때 쓰는 기본값
DEFAULT_SIM_SETTINGS = {
    "decel_mm_s2": 600.0,  # 굴림 마찰 감속 (mm/초²). 0.5~0.7m/s²가 퍼팅 그린과 비슷하다
    "cup_radius_mm": 54.0,  # 컵 반경 (지름 108mm 컵). 공 중심이 이 안을 지나가면 들어갈 수 있다
    "hole_max_speed": 1300.0,  # 이 속도(mm/s) 이하로 컵을 지나가야 들어간다. 빠르면 지나간다
    # 홀컵 위치 [x_mm, y_mm] (현재 현장과 같은 배치: 오른쪽 끝에 세로로 3개. H1이 위)
    "holes": [[2868.0, 107.0], [2868.0, 493.0], [2868.0, 880.0]],
    "start_zone": [340.0, 500.0],  # 시작 구역(공을 놓는 곳) 중심
    "max_speed": 4000.0,  # 마우스로 칠 때 최대 속도 (mm/s)
    # 28단계 보완: 마우스로 끌어 칠 때 세기 배율. 속도(mm/s) = 끈 길이(mm) x 이 값. 300mm 끌면 x6 = 1800mm/s
    "drag_speed_per_mm": 6.0,
    # 끄는 방식: "pull"(당기기 - 끈 반대 방향으로, 당구 큐처럼) / "push"(밀기 - 끈 방향 그대로)
    "drag_mode": "pull",
    "auto_replace": True,  # 결과가 나오고 2초 뒤 공을 시작 구역에 자동으로 다시 놓을지
    "auto_replace_delay": 2.0,
    "place_gap": 0.3,  # '공 놓기': 공을 집어 든 것처럼 이 시간(초) 동안 안 보였다가 놓인다
    "fps": 60,  # 가상 카메라 프레임 속도
}

# outcome 계산에 쓰는 값
HOLE_ARRIVE_SPEED = (300.0, 800.0)  # 홀인: 컵 중심에 도착할 때 속도 범위 (mm/s)
HOLE_AIM_JITTER_MM = 15.0  # 홀인: 컵 중심에서 이 거리 안을 무작위로 겨냥 (매번 같은 선이 아니게)
STOP_MARGIN_MM = 150.0  # 정지: 매트 가장자리에서 이만큼 안쪽에서 멈추게
STOP_CUP_CLEARANCE_MM = 250.0  # 정지: 컵 중심에서 이만큼 떨어진 곳에서 멈추게
STOP_MIN_DISTANCE_MM = 600.0  # 정지: 시작점에서 적어도 이만큼은 굴러가게 (시작 구역 밖)
LOST_EXIT_SPEED = (1500.0, 2200.0)  # 이탈: 매트 가장자리를 지날 때 속도 범위 (컵보다 충분히 빠르게)
CANCEL_DISTANCE_MM = (30.0, 60.0)  # 취소: 굴러가는 거리 (자리 고쳐 놓기 기준 100mm보다 짧게)


def sim_settings(loaded: dict | None) -> dict:
    """설정의 "sim" 항목에 기본값을 채운 dict."""
    merged = dict(DEFAULT_SIM_SETTINGS)
    if loaded:
        merged.update({k: v for k, v in loaded.items() if v is not None})
    return merged


@dataclass
class PuttPlan:
    """친 공 한 번의 계산 결과 (언제 어디서 멈추는지/사라지는지)."""

    start: tuple[float, float]  # 친 자리 (mm)
    speed: float  # 출발 속도 (mm/s)
    angle: float  # 방향 (도)
    t0: float  # 친 시각 (초)
    end_time: float  # 굴러가기가 끝나는 시각 (멈춤·컵·매트 밖)
    end_state: str  # 끝난 뒤 상태 (BALL_REST / BALL_HOLED / BALL_OUT)
    hole: int | None = None  # 컵에 들어가면 홀 번호 (1부터)

    @property
    def direction(self) -> tuple[float, float]:
        rad = math.radians(self.angle)
        return math.cos(rad), math.sin(rad)


@dataclass
class SimBall:
    """가상 공 하나. 시각(초)을 주면 그때 공이 어디에 있는지(또는 안 보이는지) 알려 준다.

    시각은 엔진이 프레임을 처리하는 시각(time.time() 또는 테스트의 가짜 시계)을 그대로 쓴다.
    """

    mat_w: float
    mat_h: float
    settings: dict = field(default_factory=lambda: dict(DEFAULT_SIM_SETTINGS))
    state: str = BALL_NONE
    position: tuple[float, float] | None = None  # 가만히 있을 때 위치 (mm)
    plan: PuttPlan | None = None  # 굴러가는 중이면 그 계산
    hidden_until: float | None = None  # '공 놓기' 직후 잠깐 안 보이는 시간 (초)

    @property
    def decel(self) -> float:
        return max(1.0, float(self.settings["decel_mm_s2"]))

    @property
    def holes(self) -> list[tuple[float, float]]:
        return [(float(h[0]), float(h[1])) for h in self.settings["holes"]]

    # ------------------------------------------------------------------
    # 놓기 · 치우기 · 치기
    # ------------------------------------------------------------------
    def place(self, x: float, y: float, now: float, gap: float = 0.0) -> None:
        """공을 (x, y)mm에 가만히 놓는다. gap초 동안은 안 보인다 (손으로 집어 와서 놓는 시간)."""
        self.state = BALL_REST
        self.position = (float(x), float(y))
        self.plan = None
        self.hidden_until = now + gap if gap > 0 else None

    def remove(self) -> None:
        """공을 매트에서 치운다 (공을 집어 감)."""
        self.state = BALL_NONE
        self.position = None
        self.plan = None
        self.hidden_until = None

    def putt(self, speed: float, angle: float, now: float) -> PuttPlan | None:
        """가만히 있는 공을 speed(mm/s), angle(도)로 친다. 공이 없거나 굴러가는 중이면 None."""
        self.update(now)
        if self.state != BALL_REST or self.position is None:
            return None
        self.plan = simulate_putt(self.position, speed, angle, now, self.mat_w, self.mat_h, self.settings)
        self.state = BALL_ROLLING
        self.hidden_until = None
        return self.plan

    # ------------------------------------------------------------------
    # 지금 위치
    # ------------------------------------------------------------------
    def update(self, now: float) -> None:
        """굴러가기가 끝났으면 상태를 멈춤/컵/매트 밖으로 바꾼다."""
        if self.state != BALL_ROLLING or self.plan is None:
            return
        if now >= self.plan.end_time:
            plan = self.plan
            self.state = plan.end_state
            self.position = position_on_plan(plan, plan.end_time, self.decel) if plan.end_state == BALL_REST else None
            self.plan = None

    def position_at(self, now: float) -> tuple[float, float] | None:
        """now초에 그림에 그릴 공 위치(mm). 안 보이면(없음·컵·매트 밖·놓는 중) None."""
        self.update(now)
        if self.hidden_until is not None:
            if now < self.hidden_until:
                return None
            self.hidden_until = None
        if self.state == BALL_REST:
            return self.position
        if self.state == BALL_ROLLING and self.plan is not None:
            return position_on_plan(self.plan, now, self.decel)
        return None

    def speed_at(self, now: float) -> float:
        """now초의 공 속도 (mm/s). 굴러가는 중이 아니면 0."""
        if self.state != BALL_ROLLING or self.plan is None:
            return 0.0
        t = max(0.0, now - self.plan.t0)
        return max(0.0, self.plan.speed - self.decel * t)


def stop_distance(speed: float, decel: float) -> float:
    """speed(mm/s)로 출발한 공이 멈출 때까지 굴러가는 거리 (mm)."""
    return speed * speed / (2.0 * decel)


def speed_for_distance(distance: float, decel: float, arrive_speed: float = 0.0) -> float:
    """distance(mm)를 굴러간 지점에서 속도가 arrive_speed가 되려면 필요한 출발 속도 (mm/s)."""
    return math.sqrt(arrive_speed * arrive_speed + 2.0 * decel * max(0.0, distance))


def _time_for_distance(speed: float, decel: float, s: float) -> float:
    """출발 속도 speed로 s(mm)를 굴러가는 데 걸리는 시간 (초). s가 멈추는 거리보다 길면 멈추는 시각."""
    disc = speed * speed - 2.0 * decel * s
    if disc <= 0:
        return speed / decel
    return (speed - math.sqrt(disc)) / decel


def position_on_plan(plan: PuttPlan, now: float, decel: float) -> tuple[float, float]:
    """계산(plan)대로 굴러가는 공의 now초 위치 (mm)."""
    t = min(max(0.0, now - plan.t0), max(0.0, plan.end_time - plan.t0))
    t = min(t, plan.speed / decel)
    s = plan.speed * t - 0.5 * decel * t * t
    dx, dy = plan.direction
    return plan.start[0] + dx * s, plan.start[1] + dy * s


def simulate_putt(start, speed: float, angle: float, t0: float, mat_w: float, mat_h: float, settings: dict) -> PuttPlan:
    """출발점·속도·방향으로 굴러가기가 언제 어떻게 끝나는지 계산한다 (멈춤 / 컵 / 매트 밖 중 먼저 일어나는 것)."""
    decel = max(1.0, float(settings["decel_mm_s2"]))
    speed = max(0.0, float(speed))
    rad = math.radians(angle)
    dx, dy = math.cos(rad), math.sin(rad)
    sx, sy = float(start[0]), float(start[1])
    total = stop_distance(speed, decel)  # 멈추는 거리

    # 후보 사건들: (굴러간 거리 s, 끝난 뒤 상태, 홀 번호)
    events = [(total, BALL_REST, None)]

    # 1) 매트 밖으로 나가는 거리 (공 중심이 가장자리를 지나는 곳)
    exit_s = _exit_distance(sx, sy, dx, dy, mat_w, mat_h)
    if exit_s is not None and exit_s < total:
        events.append((exit_s, BALL_OUT, None))

    # 2) 컵에 들어가는 거리
    cup_r = float(settings["cup_radius_mm"])
    max_speed = float(settings["hole_max_speed"])
    for number, (hx, hy) in enumerate(settings["holes"], start=1):
        fall = _fall_distance(sx, sy, dx, dy, float(hx), float(hy), speed, decel, total, cup_r, max_speed)
        if fall is not None:
            events.append((fall, BALL_HOLED, number))

    s_end, end_state, hole = min(events, key=lambda e: e[0])
    end_time = t0 + _time_for_distance(speed, decel, s_end)
    return PuttPlan((sx, sy), speed, float(angle), t0, end_time, end_state, hole)


def _exit_distance(sx, sy, dx, dy, mat_w, mat_h) -> float | None:
    """(sx, sy)에서 (dx, dy) 방향으로 갈 때 매트 가장자리를 지나는 거리. 시작점이 이미 밖이면 0."""
    if not (0 <= sx <= mat_w and 0 <= sy <= mat_h):
        return 0.0
    best = None
    for value, d, limit in ((sx, dx, mat_w), (sy, dy, mat_h)):
        if d > 1e-12:
            s = (limit - value) / d
        elif d < -1e-12:
            s = -value / d
        else:
            continue
        if best is None or s < best:
            best = s
    return best


def _fall_distance(sx, sy, dx, dy, hx, hy, speed, decel, total, cup_r, max_speed) -> float | None:
    """이 컵에 들어간다면 '사라지는' 거리(mm), 안 들어가면 None.

    공 중심이 컵 원(반경 cup_r) 안을 지나는 구간 [s_in, s_out] 중, 속도가 max_speed 이하인 첫 지점에서
    들어갈 수 있다. 사라지는 거리는 '컵 중심에 가장 가까운 점'(그 전에 멈추면 멈추는 점)까지로 늦춰서,
    공이 컵 가장자리가 아니라 가운데에서 사라지게 한다.
    """
    along = (hx - sx) * dx + (hy - sy) * dy  # 컵 중심에 가장 가까워지는 거리
    perp2 = (hx - sx) ** 2 + (hy - sy) ** 2 - along * along
    if perp2 > cup_r * cup_r:
        return None  # 컵 원을 지나가지 않는다
    half = math.sqrt(max(0.0, cup_r * cup_r - perp2))
    s_in, s_out = along - half, along + half
    s_slow = (speed * speed - max_speed * max_speed) / (2.0 * decel)  # 이 거리부터 충분히 느리다
    first = max(s_in, s_slow, 0.0)
    last = min(s_out, total)
    if first > last:
        return None  # 컵 위를 지날 때 너무 빠르거나, 컵에 닿기 전에 멈춘다
    return min(max(first, min(along, total)), last)


# ----------------------------------------------------------------------
# outcome(원하는 결과) -> 속도·방향 계산
# ----------------------------------------------------------------------
def plan_putt(outcome: str, start, mat_w: float, mat_h: float, settings: dict,
              hole: int | None = None, rng: random.Random | None = None) -> tuple[float, float]:
    """원하는 결과(outcome)가 나오도록 출발 속도(mm/s)와 방향(도)을 계산해 돌려준다.

    start: 공이 놓인 자리 (mm). hole: HOLE_IN일 때 들어갈 컵 번호 (None이면 무작위).
    계산 결과는 simulate_putt로 다시 확인해서, 요청한 결과가 실제로 나오는 값만 돌려준다.
    잘못된 outcome·홀 번호는 ValueError.
    """
    rng = rng or random.Random()
    outcome = str(outcome).upper()
    if outcome not in OUTCOMES:
        raise ValueError("bad_outcome")
    holes = [(float(h[0]), float(h[1])) for h in settings["holes"]]
    if outcome == OUTCOME_HOLE_IN:
        if not holes:
            raise ValueError("no_hole")
        if hole is not None and not (1 <= int(hole) <= len(holes)):
            raise ValueError("bad_hole")
    decel = max(1.0, float(settings["decel_mm_s2"]))
    sx, sy = float(start[0]), float(start[1])

    def ends_as(speed, angle, wanted_state, wanted_hole=None) -> bool:
        plan = simulate_putt((sx, sy), speed, angle, 0.0, mat_w, mat_h, settings)
        if plan.end_state != wanted_state:
            return False
        return wanted_hole is None or plan.hole == wanted_hole

    for _ in range(200):  # 무작위로 고른 값이 조건에 안 맞으면 다시 고른다
        if outcome == OUTCOME_HOLE_IN:
            number = int(hole) if hole is not None else rng.randint(1, len(holes))
            hx, hy = holes[number - 1]
            tx = hx + rng.uniform(-HOLE_AIM_JITTER_MM, HOLE_AIM_JITTER_MM) * 0.3
            ty = hy + rng.uniform(-HOLE_AIM_JITTER_MM, HOLE_AIM_JITTER_MM)
            distance = math.hypot(tx - sx, ty - sy)
            angle = math.degrees(math.atan2(ty - sy, tx - sx))
            speed = speed_for_distance(distance, decel, rng.uniform(*HOLE_ARRIVE_SPEED))
            if ends_as(speed, angle, BALL_HOLED, number):
                return round(speed, 1), round(angle, 2)
        elif outcome == OUTCOME_STOP:
            tx = rng.uniform(STOP_MARGIN_MM, mat_w - STOP_MARGIN_MM)
            ty = rng.uniform(STOP_MARGIN_MM, mat_h - STOP_MARGIN_MM)
            if math.hypot(tx - sx, ty - sy) < STOP_MIN_DISTANCE_MM:
                continue
            if any(math.hypot(tx - hx, ty - hy) < STOP_CUP_CLEARANCE_MM for hx, hy in holes):
                continue
            distance = math.hypot(tx - sx, ty - sy)
            angle = math.degrees(math.atan2(ty - sy, tx - sx))
            speed = speed_for_distance(distance, decel)
            if ends_as(speed, angle, BALL_REST):
                return round(speed, 1), round(angle, 2)
        elif outcome == OUTCOME_LOST:
            side = rng.choice(("top", "bottom", "right"))
            if side == "top":
                tx, ty = rng.uniform(mat_w * 0.35, mat_w * 0.75), 0.0
            elif side == "bottom":
                tx, ty = rng.uniform(mat_w * 0.35, mat_w * 0.75), mat_h
            else:
                # 오른쪽 끝: 컵과 컵 사이 (컵 근처를 지나도 빠르게 지나가므로 들어가지 않는다)
                gaps = _gaps_between(sorted(hy for _hx, hy in holes), mat_h)
                ty = rng.choice(gaps) if gaps else mat_h / 2
                tx = mat_w
            distance = math.hypot(tx - sx, ty - sy)
            angle = math.degrees(math.atan2(ty - sy, tx - sx))
            speed = speed_for_distance(distance, decel, rng.uniform(*LOST_EXIT_SPEED))
            if ends_as(speed, angle, BALL_OUT):
                return round(speed, 1), round(angle, 2)
        else:  # CANCEL
            distance = rng.uniform(*CANCEL_DISTANCE_MM)
            angle = rng.uniform(-30.0, 30.0)
            speed = speed_for_distance(distance, decel)
            if ends_as(speed, angle, BALL_REST):
                return round(speed, 1), round(angle, 2)
    raise ValueError("no_solution")


def _gaps_between(ys: list[float], mat_h: float) -> list[float]:
    """세로로 늘어선 컵들 사이(그리고 위·아래 끝과의 사이)의 가운데 y 목록."""
    edges = [0.0] + list(ys) + [mat_h]
    return [(a + b) / 2 for a, b in zip(edges, edges[1:]) if b - a > 200.0]
