"""
마커(흰 점) 캘리브레이션 계산 모듈 (docs/계획_마커캘리브레이션.md 1단계).

게임이 프로젝터로 매트 위에 흰 점 4개를 비춘다. 점마다 '매트 위 어디인지(mm)'는 게임이 알려 주고,
'카메라 화면 어디에 보이는지(픽셀)'는 엔진이 찾는다. 이 모듈은 그 두 가지로 매트 네 끝점의 픽셀 좌표를 계산한다.

- 카메라·화면(Qt)·통신을 모르는 순수 계산만 한다. 그래서 카메라 없이 시험할 수 있다.
- 점 번호(1~4)의 순서는 쓰지 않는다. 게임마다 번호의 뜻이 달라서, 항상 mm 위치로 계산한다.
- 점은 매트 끝에서 안쪽(기본 150mm)에 있으므로, 매트 끝점은 점보다 바깥쪽을 계산으로 늘려서 구한다.
- 사진에서 점을 찾는 일은 src/marker_finder.py가 한다. 그 결과의 크기·둥근 정도는 dot_warnings()로 검사한다.
"""

import math
from dataclasses import dataclass, field

import cv2
import numpy as np

from src.calibration import aspect_ratio_warning, check_corners

MARKER_COUNT = 4
# 점 세 개가 이루는 삼각형이 매트 넓이의 이 비율보다 작으면, 점들이 너무 가깝거나 한 줄에 있는 것으로 본다.
# (매트 네 귀퉁이 근처에 있으면 약 0.4~0.5다)
MIN_TRIANGLE_AREA_RATIO = 0.05
# 계산한 모서리를 소수 몇째 자리까지 남길지 (0.001px = 매트 위 약 0.003mm)
CORNER_DECIMALS = 3

# 문제 코드 (통신으로 게임에 그대로 알려 줄 이름)
BAD_MARKERS = "bad_markers"  # 게임이 보낸 점 정보가 잘못됨
ROTATED_180 = "rotated_180"  # 게임의 mm와 엔진 화면이 180도 반대
MIRRORED = "mirrored"  # 좌우 또는 상하가 뒤집힘
BAD_CORNERS = "bad_corners"  # 계산한 매트가 올바른 사각형이 아님
CORNERS_OUT_OF_FRAME = "corners_out_of_frame"  # 계산한 매트 끝이 화면 밖
# 경고 코드 (저장은 할 수 있다)
# 점과 홀컵이 겹치지는 않아도 이만큼(mm)보다 가까우면 알린다 (프로젝터 맞춤이나 컵 위치가 조금 틀어질 수 있어서)
HOLE_NEAR_MARGIN_MM = 50.0

ASPECT_MISMATCH = "aspect_mismatch"  # 매트 크기와 화면에 보이는 모양의 비율이 크게 다름
DOT_NOT_ROUND = "dot_not_round"  # 둥글지 않은 점이 있음 (일부가 잘렸을 수 있음)
DOT_SIZE_MISMATCH = "dot_size_mismatch"  # 점 크기를 mm로 바꿔 보니 게임이 알려 준 지름과 다름
# 점 지름이 알려 준 값의 이 비율 범위를 벗어나면 경고한다 (빛 번짐으로 조금 커 보이는 것은 허용)
DOT_SIZE_RANGE = (0.8, 1.25)


@dataclass
class MarkerResult:
    """계산 결과. problem이 None이어야 저장할 수 있다."""

    # 매트 네 끝점의 픽셀 좌표 (좌상, 우상, 우하, 좌하). 계산하지 못했으면 None.
    # 방향이 틀렸거나 화면 밖이어도, 화면에 보여줄 수 있게 계산한 값은 담아 둔다.
    corners: list[tuple[float, float]] | None = None
    problem: str | None = None
    warnings: list[str] = field(default_factory=list)


def _is_number(value) -> bool:
    """쓸 수 있는 숫자인지 (True/False, 글자, 무한대, NaN은 아님)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _triangle_area(a, b, c) -> float:
    return abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) / 2


def _smallest_triangle(points) -> float:
    """점 4개 중 3개씩 골라 만든 삼각형 네 개 중 가장 작은 넓이 (0에 가까우면 세 점이 한 줄에 있다)."""
    return min(_triangle_area(*(points[i] for i in range(4) if i != skip)) for skip in range(4))


def check_markers(markers, mat_width_mm: float, mat_height_mm: float) -> str | None:
    """게임이 보낸 점 4개의 정보가 쓸 수 있는 값인지 검사한다. 문제가 없으면 None, 있으면 "bad_markers".

    markers: [{"no": 1, "x_mm": 4270, "y_mm": 1770}, ...]
    확인하는 것: 점이 4개인지, 번호가 1~4 한 번씩인지, 위치가 숫자이고 매트 안인지, 서로 충분히 떨어져 있는지.
    """
    if not isinstance(markers, (list, tuple)) or len(markers) != MARKER_COUNT:
        return BAD_MARKERS
    numbers, points = set(), []
    for marker in markers:
        if not isinstance(marker, dict):
            return BAD_MARKERS
        no, x, y = marker.get("no"), marker.get("x_mm"), marker.get("y_mm")
        if not (_is_number(no) and _is_number(x) and _is_number(y)):
            return BAD_MARKERS
        if not (0 <= x <= mat_width_mm and 0 <= y <= mat_height_mm):
            return BAD_MARKERS
        numbers.add(no)
        points.append((x, y))
    if numbers != {1, 2, 3, 4}:
        return BAD_MARKERS
    if _smallest_triangle(points) < MIN_TRIANGLE_AREA_RATIO * mat_width_mm * mat_height_mm:
        return BAD_MARKERS
    return None


@dataclass
class HoleNear:
    """홀컵과 겹치거나 가까운 점 하나."""

    no: int  # 점 번호
    hole: int  # 홀컵 번호 (엔진 화면의 H번호, RESULT.hole과 같다)
    distance_mm: float  # 점 중심과 컵 중심 사이
    overlap: bool  # True = 겹침, False = 겹치지는 않지만 가까움


def markers_near_holes(markers, holes, diameter_mm: float, cup_radius_mm: float) -> list[HoleNear]:
    """홀컵과 겹치거나 가까운 점을 찾는다. 경고용이다 (시작을 막지 않는다).

    holes: [{"id": 4, "x_mm": 4298.0, "y_mm": 105.5}, ...] (mm를 모르는 컵은 건너뛴다)
    흰 컵은 이미 하얘서 점을 비춰도 밝아지지 않는다. 가짜 사진으로 재 보면, 두 원이 겹치는 거리
    (점 반지름 + 컵 반지름)보다 가까우면 점을 못 찾거나 위치가 틀어지고, 그보다 멀면 정상이다.
    """
    touching = diameter_mm / 2 + cup_radius_mm
    found = []
    for marker in sorted(markers, key=lambda m: m["no"]):
        for hole in holes:
            if hole.get("x_mm") is None or hole.get("y_mm") is None:
                continue
            distance = math.hypot(marker["x_mm"] - hole["x_mm"], marker["y_mm"] - hole["y_mm"])
            if distance < touching + HOLE_NEAR_MARGIN_MM:
                found.append(HoleNear(marker["no"], hole["id"], distance, distance < touching))
    return found


def _project_corners(points_mm, points_px, mat_width_mm, mat_height_mm):
    """점 4개의 mm -> 픽셀 변환표를 만들어 매트 네 끝점의 픽셀 좌표를 구한다. 구할 수 없으면 None."""
    if _smallest_triangle(points_px) < 1.0:
        return None  # 화면에서 세 점이 한 줄에 있으면 변환표를 만들 수 없다
    # 원근 변환: 픽셀 = (변환표 x mm)을 마지막 값 w로 나눈 것
    matrix = cv2.getPerspectiveTransform(np.array(points_mm, np.float32), np.array(points_px, np.float32))
    ends_mm = [(0, 0), (mat_width_mm, 0), (mat_width_mm, mat_height_mm), (0, mat_height_mm)]
    projected = matrix @ np.array([(x, y, 1.0) for x, y in [*ends_mm, *points_mm]], dtype=np.float64).T
    w = projected[2]
    # 카메라 앞에 있는 평평한 매트라면 w의 부호가 모두 같다. 다르면 점의 짝이 뒤섞인 것이다.
    if not np.all(np.isfinite(projected)) or not (np.all(w > 1e-9) or np.all(w < -1e-9)):
        return None
    pixels = (projected[:2] / w).T[:4]
    return [(round(float(x), CORNER_DECIMALS), round(float(y), CORNER_DECIMALS)) for x, y in pixels]


def _direction_problem(corners) -> str | None:
    """모서리의 방향·모양 검사. 틀렸으면 180도 반대인지, 거울처럼 뒤집혔는지까지 구분해 이유 코드를 돌려준다.

    엔진의 mm는 화면 기준((0,0)이 화면 왼쪽 위)이라, 순서를 바꿔 봤을 때 올바른 모양이 되면 그렇게 뒤집힌 것이다.
    """
    if check_corners(corners) is None:
        return None
    top_left, top_right, bottom_right, bottom_left = corners
    if check_corners([bottom_right, bottom_left, top_left, top_right]) is None:
        return ROTATED_180
    if check_corners([top_right, top_left, bottom_left, bottom_right]) is None:  # 좌우 뒤집힘
        return MIRRORED
    if check_corners([bottom_left, bottom_right, top_right, top_left]) is None:  # 상하 뒤집힘
        return MIRRORED
    return BAD_CORNERS


def compute_mat_corners(
    markers, pixels: dict, mat_width_mm: float, mat_height_mm: float, frame_size: tuple[int, int] | None = None
) -> MarkerResult:
    """점 4개(mm + 픽셀)로 매트 네 끝점을 계산하고 검사한다. 저장은 하지 않는다.

    markers: 게임이 보낸 점 목록 (check_markers 참고)
    pixels: {점 번호: (x, y)} 카메라 화면(회전·렌즈 보정 뒤)에서 찾은 점 중심
    frame_size: (폭, 높이). 알면 매트 끝이 화면 안인지도 검사한다.

    결과를 저장할 때는 Calibration.set_corners(result.corners, exact=True)를 쓴다 (소수를 자르지 않게).
    방향이 틀린 mm는 엔진이 몰래 고치지 않고 알린다: 고치면 게임이 공을 반대쪽에 그리는 문제가 숨겨진다.
    """
    problem = check_markers(markers, mat_width_mm, mat_height_mm)
    if problem is not None:
        return MarkerResult(problem=problem)
    points_mm = [(float(m["x_mm"]), float(m["y_mm"])) for m in markers]
    points_px = []
    for marker in markers:
        point = pixels.get(marker["no"])
        if point is None or len(point) != 2 or not all(_is_number(value) for value in point):
            return MarkerResult(problem=BAD_MARKERS)
        points_px.append((float(point[0]), float(point[1])))

    corners = _project_corners(points_mm, points_px, mat_width_mm, mat_height_mm)
    if corners is None:
        return MarkerResult(problem=BAD_CORNERS)
    problem = _direction_problem(corners)
    if problem is None:
        problem = check_corners(corners, frame_size)  # 방향은 맞으니 여기서는 화면 밖인지만 걸린다
    warnings = []
    if problem is None and aspect_ratio_warning(corners, mat_width_mm, mat_height_mm) is not None:
        warnings.append(ASPECT_MISMATCH)
    return MarkerResult(corners=corners, problem=problem, warnings=warnings)


def dot_warnings(
    markers, spots: dict, corners, mat_width_mm: float, mat_height_mm: float, diameter_mm: float = 80.0
) -> list[str]:
    """찾은 점들의 모양과 크기를 검사해 경고 코드 목록을 돌려준다 (저장은 막지 않는다).

    spots: {점 번호: MarkerSpot} (클릭 위치를 그대로 쓴 점은 잰 값이 없으므로 빼고 준다), corners: compute_mat_corners()가 계산한 매트 끝점.
    점 4개로 만든 변환표는 언제나 딱 맞아서, 엉뚱한 것을 점으로 골라도 계산으로는 알 수 없다.
    그래서 계산한 매트 위에 지름 80mm 원을 그렸을 때의 크기와 실제로 찾은 크기를 비교한다.
    """
    warnings = []
    markers = [m for m in markers if m["no"] in spots]
    if any(not spots[m["no"]].is_round for m in markers):
        warnings.append(DOT_NOT_ROUND)
    ends_mm = [(0, 0), (mat_width_mm, 0), (mat_width_mm, mat_height_mm), (0, mat_height_mm)]
    to_px = cv2.getPerspectiveTransform(np.array(ends_mm, np.float32), np.array(corners, np.float32))
    angles = np.linspace(0, 2 * np.pi, 32, endpoint=False)
    for marker in markers:
        circle = np.stack([
            marker["x_mm"] + diameter_mm / 2 * np.cos(angles), marker["y_mm"] + diameter_mm / 2 * np.sin(angles)
        ], axis=1)
        outline = cv2.perspectiveTransform(circle.reshape(1, -1, 2), to_px)[0]
        expected = 2 * math.sqrt(cv2.contourArea(outline.astype(np.float32)) / math.pi)
        if not DOT_SIZE_RANGE[0] <= spots[marker["no"]].diameter_px / expected <= DOT_SIZE_RANGE[1]:
            warnings.append(DOT_SIZE_MISMATCH)
            break
    return warnings
