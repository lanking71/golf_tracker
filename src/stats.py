"""
궤적 요약 통계 계산 모듈.

기록된 궤적에서 총 이동 거리·소요 시간·평균/최고 속도·직진성을
계산한다. 좌표의 단위는 신경 쓰지 않는다 - 호출하는 쪽이 픽셀 좌표를
넘기면 px 단위 통계가 나오고, 캘리브레이션된 실제 좌표(mm)를 넘기면
mm 단위 통계가 나온다 (10단계부터 MainWindow는 캘리브레이션이 됐으면
mm 좌표를 넘기고, 그 결과를 다시 cm로 바꿔서 화면에 보여준다).
"""

import math
from dataclasses import dataclass

from src.tracker import TrajectoryPoint


@dataclass
class TrajectoryStats:
    """궤적 요약 통계. 거리·속도 단위는 입력으로 넘긴 좌표의 단위를 그대로 따른다."""

    total_distance: float
    duration: float
    average_speed: float
    max_speed: float
    straightness: float  # 0~1, 1에 가까울수록 직선에 가깝게 굴러간 것


def compute_point_series(trajectory: list[TrajectoryPoint]) -> list[tuple]:
    """궤적의 점마다 (x, y, 경과 시간, 누적 거리, 순간 속도)를 계산한다.

    - 경과 시간: 첫 점을 0으로 센 시간(초)
    - 누적 거리: 첫 점부터 그 점까지 이동한 거리 (compute_trajectory_stats의
      총 거리와 같은 방식이라, 마지막 점의 누적 거리 = 총 거리)
    - 순간 속도: 직전 점에서 그 점까지의 거리 / 걸린 시간 (첫 점은 0)
    좌표 단위는 입력 그대로이고(mm를 넣으면 mm, mm/초), 점이 없으면 빈 목록이다.
    """
    if not trajectory:
        return []

    start_time = trajectory[0].timestamp
    series = []
    total = 0.0
    previous = None
    for point in trajectory:
        speed = 0.0
        if previous is not None:
            segment = ((point.x - previous.x) ** 2 + (point.y - previous.y) ** 2) ** 0.5
            elapsed = point.timestamp - previous.timestamp
            total += segment
            if elapsed > 0:
                speed = segment / elapsed
        series.append((point.x, point.y, point.timestamp - start_time, total, speed))
        previous = point
    return series


def compute_trajectory_stats(
    trajectory: list[TrajectoryPoint],
    start_position: tuple[float, float] | None,
    stop_position: tuple[float, float] | None,
) -> TrajectoryStats | None:
    """궤적 데이터로 요약 통계를 계산한다.

    기록된 점이 2개 미만이면(거리를 계산할 수 없음) None을 반환한다.
    """
    if len(trajectory) < 2:
        return None

    total_distance = 0.0
    max_speed = 0.0
    for prev, curr in zip(trajectory, trajectory[1:]):
        segment_distance = ((curr.x - prev.x) ** 2 + (curr.y - prev.y) ** 2) ** 0.5
        segment_time = curr.timestamp - prev.timestamp
        total_distance += segment_distance
        if segment_time > 0:
            max_speed = max(max_speed, segment_distance / segment_time)

    duration = trajectory[-1].timestamp - trajectory[0].timestamp
    average_speed = total_distance / duration if duration > 0 else 0.0

    # 직진성: 시작점 -> 정지점 직선 거리 / 실제로 이동한 총 거리.
    # 시작점/정지점이 따로 없으면(예: 화면 이탈) 궤적의 첫 점/마지막 점으로 대신한다.
    start = start_position if start_position is not None else (trajectory[0].x, trajectory[0].y)
    end = stop_position if stop_position is not None else (trajectory[-1].x, trajectory[-1].y)
    straight_line = ((end[0] - start[0]) ** 2 + (end[1] - start[1]) ** 2) ** 0.5
    if total_distance > 0:
        # 부동소수 오차로 1을 살짝 넘는 것을 방지
        straightness = min(straight_line / total_distance, 1.0)
    else:
        straightness = 0.0

    return TrajectoryStats(
        total_distance=total_distance,
        duration=duration,
        average_speed=average_speed,
        max_speed=max_speed,
        straightness=straightness,
    )


# ----------------------------------------------------------------------
# 28단계: 출발 속도·방향 (프로토콜 TRACK LAUNCH, RESULT.launch_speed / launch_angle)
# ----------------------------------------------------------------------
# 출발 직후 이 시간(초) 동안의 점으로 계산한다 (config/settings.json의 protocol.launch_window_s)
DEFAULT_LAUNCH_WINDOW_S = 0.12
# 계산에 필요한 최소 점 개수
LAUNCH_MIN_POINTS = 2
# 마찰 보정에 쓰는 감속 값의 범위 (mm/s²). 퍼팅 그린·매트는 보통 400~800이다.
# 점이 4개 미만이면 감속을 구하지 않는다 (보정 없음).
LAUNCH_MAX_DECEL = 1500.0
LAUNCH_DECEL_MIN_POINTS = 4


@dataclass
class LaunchInfo:
    """출발 속도·방향. 속도 단위는 입력 좌표 단위/초 (mm를 넣으면 mm/s)."""

    speed: float
    angle: float  # 도. +x = 0도, +y(아래쪽)로 휘면 + 값
    points: int  # 계산에 쓴 점 개수
    window: float  # 계산에 쓴 점들의 시간 폭 (초)


def compute_launch(trajectory: list[TrajectoryPoint], window_s: float = DEFAULT_LAUNCH_WINDOW_S,
                   final: bool = False) -> LaunchInfo | None:
    """출발 직후 window_s초 동안의 점으로 출발 속도·방향을 계산한다. 아직(또는 점이 모자라) 못 구하면 None.

    궤적의 첫 점(trajectory[0])은 '공이 마지막으로 가만히 있던 자리'라서 (src/tracker.py 참고) 실제로
    움직이기 시작한 시각과 조금 다를 수 있다. 그래서 움직이는 점(두 번째 점부터)만 쓴다.

    계산 방법: 그 점들의 x(시간), y(시간)에 각각 직선을 맞춰서(최소제곱법) 기울기 = 속도 성분(vx, vy)을 구한다.
        속도 = √(vx² + vy²),  방향 = atan2(vy, vx) (도)
    점 하나하나의 검출 흔들림(1~2px)이 평균되어 두 점만 쓰는 것보다 안정적이다.
    (마찰로 조금씩 느려지므로 이 값은 '구간 가운데쯤의 속도'다. 0.12초 동안 줄어드는 속도는 몇 % 정도다)

    final=False (추적 중): 움직이는 점들이 window_s초를 다 채웠을 때만 계산한다 (그 전에는 None).
    final=True (추적이 끝남): 시간을 다 못 채웠어도 있는 점으로 계산한다 (아주 짧게 굴러간 경우).
        움직이는 점이 모자라면 첫 점까지 넣어서 계산한다. 그래도 2개가 안 되면 None.
    """
    moving = trajectory[1:]
    if not moving:
        return None
    t_first = moving[0].timestamp
    if not final and moving[-1].timestamp - t_first < window_s:
        return None  # 아직 시간이 다 안 됐다
    points = [p for p in moving if p.timestamp - t_first <= window_s + 1e-9]
    if len(points) < LAUNCH_MIN_POINTS and final:
        points = [p for p in trajectory if p.timestamp - trajectory[0].timestamp <= window_s + 1e-9]
        if len(points) < LAUNCH_MIN_POINTS:
            points = list(trajectory[:LAUNCH_MIN_POINTS])
    if len(points) < LAUNCH_MIN_POINTS:
        return None

    t_mean = sum(p.timestamp for p in points) / len(points)
    x_mean = sum(p.x for p in points) / len(points)
    y_mean = sum(p.y for p in points) / len(points)
    tt = sum((p.timestamp - t_mean) ** 2 for p in points)
    if tt <= 0:
        return None  # 점들의 시각이 모두 같다 (속도를 알 수 없음)
    vx = sum((p.timestamp - t_mean) * (p.x - x_mean) for p in points) / tt
    vy = sum((p.timestamp - t_mean) * (p.y - y_mean) for p in points) / tt
    speed = math.hypot(vx, vy)
    if speed <= 0:
        return None
    # 마찰 보정: 직선 맞추기로 구한 속도는 '구간 가운데 시각'의 속도라서 출발 속도보다 조금 낮다
    # (느린 퍼팅일수록 차이가 크다: 0.8m/s면 약 5%). 굴러간 거리를 시간의 2차식 s = c0 + c1·τ + c2·τ²로
    # 맞춰서 감속(= -2·c2)을 구하고, '가운데 시각 -> 첫 점 시각'만큼 거꾸로 더해 준다.
    # 점 흔들림 때문에 감속 값이 튈 수 있어서 0 ~ LAUNCH_MAX_DECEL 범위로 자른다.
    speed += _decel_estimate(points, vx / speed, vy / speed) * (t_mean - points[0].timestamp)
    return LaunchInfo(
        speed=speed,
        angle=math.degrees(math.atan2(vy, vx)),
        points=len(points),
        window=points[-1].timestamp - points[0].timestamp,
    )


def _decel_estimate(points: list[TrajectoryPoint], ux: float, uy: float) -> float:
    """점들을 진행 방향(ux, uy)으로 잰 거리 s(τ)에 2차식을 맞춰 감속(mm/s², 0 이상)을 구한다.

    τ = 첫 점부터 지난 시간. s = c0 + c1·τ + c2·τ² 이면 가속도 = 2·c2, 감속 = -2·c2.
    점이 모자라거나 계산이 안 되면 0 (보정 안 함). 결과는 0 ~ LAUNCH_MAX_DECEL로 자른다.
    """
    if len(points) < LAUNCH_DECEL_MIN_POINTS:
        return 0.0
    t0 = points[0].timestamp
    taus = [p.timestamp - t0 for p in points]
    dists = [(p.x - points[0].x) * ux + (p.y - points[0].y) * uy for p in points]
    # 정규방정식 (3x3)을 직접 푼다: [Σ1 Στ Στ²; Στ Στ² Στ³; Στ² Στ³ Στ⁴] · [c0 c1 c2] = [Σs Στs Στ²s]
    sums = [sum(t ** k for t in taus) for k in range(5)]
    rhs = [sum(s * t ** k for s, t in zip(dists, taus)) for k in range(3)]
    matrix = [[sums[i + j] for j in range(3)] for i in range(3)]
    det = _det3(matrix)
    if abs(det) < 1e-12:
        return 0.0
    # 크라머 공식으로 c2만 구한다 (세 번째 열을 rhs로 바꾼 행렬식 / 원래 행렬식)
    replaced = [[matrix[i][0], matrix[i][1], rhs[i]] for i in range(3)]
    c2 = _det3(replaced) / det
    return min(max(-2.0 * c2, 0.0), LAUNCH_MAX_DECEL)


def _det3(m) -> float:
    """3x3 행렬식."""
    return (
        m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
        - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
        + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
    )
