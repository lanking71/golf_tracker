"""
렌즈 왜곡 자동 맞추기 (30단계).

무엇을 하나
- 보정 전 카메라 원본에서 녹색 매트의 테두리를 찾고,
  "매트 테두리 4변이 곧은 직선이 되는" 왜곡 값(k1, k2)을 컴퓨터가 찾는다.
- 예전(22단계)에는 사람이 격자선을 보며 k1 슬라이더 하나로 맞췄다. 이 카메라는 k1 하나로는
  위·아래 테두리가 끝까지 곧게 펴지지 않았고(현장 사진: 테두리 휨 약 6.5mm),
  눈으로 두 값을 함께 맞추기는 어렵다.

어떻게 하나 (순서)
1) 녹색 매트 찾기: HSV 녹색 범위(calibration.mat_hsv_lower/upper)로 가장 큰 녹색 덩어리를 찾는다.
2) 네 모서리 찾기: 덩어리 테두리에서 (x+y)가 가장 작은 점 = 왼쪽 위, (x-y)가 가장 큰 점 = 오른쪽 위,
   (x+y)가 가장 큰 점 = 오른쪽 아래, (x-y)가 가장 작은 점 = 왼쪽 아래.
3) 네 변 나누기: 테두리를 모서리에서 모서리까지 잘라 위·오른쪽·아래·왼쪽 변의 점들로 나눈다.
   모서리 근처(각 끝 6%)는 둥글게 깎여 있을 수 있어서 뺀다.
4) 값 찾기 (반복):
   a) 지금 값으로 점들의 왜곡을 펴고, 각 변에서 '직선에서 많이 벗어난 점'을 뺀다 (RANSAC).
      매트 위에 사람·물건이 테두리를 가리면 그 부분 테두리가 안쪽으로 패이는데, 그런 점이 빠진다.
   b) 남은 점들이 가장 곧게 펴지는 k1, k2를 찾는다 (레벤버그-마쿼트 방법: 조금씩 값을 바꿔 가며
      '직선에서 벗어난 정도'가 줄어드는 쪽으로 움직인다).
   a)와 b)를 몇 번 되풀이한다.
5) 결과 확인: 찾은 값이 매트 모서리까지 성립하는지(접힘이 없는지) 확인한다.

휨(bend) 단위
- 각 변에서 '직선에서 벗어난 거리'의 평균(제곱평균)을 변 길이 1000 기준으로 잰 값.
  예) 4420mm 변에서 1.0이면 약 4.4mm 휘어 있다는 뜻.

추가 라이브러리 없이(scipy 없이) numpy만 쓴다 (exe 크기가 커지지 않게).
"""

from dataclasses import dataclass, field

import cv2
import numpy as np

from src.lens import distorted_radius, fold_radius, undistort_points

# 변 이름 (결과 표시 순서)
SIDE_NAMES = ("위", "오른쪽", "아래", "왼쪽")
# 녹색 덩어리가 화면의 이 비율보다 작으면 매트가 아닌 것으로 본다
MIN_MAT_AREA_RATIO = 0.2
# 모서리 근처에서 빼는 비율 (각 변의 양 끝)
CORNER_TRIM = 0.06
# 변마다 계산에 쓸 최대 점 수 (많으면 느려지기만 한다)
MAX_POINTS_PER_SIDE = 400
# 변마다 최소로 남아야 하는 점 수 (가려진 부분을 빼고 나서)
MIN_POINTS_PER_SIDE = 25
# 직선에서 이 거리(변 길이 대비)보다 멀면 테두리가 아닌 점(가림 등)으로 본다
RANSAC_THRESHOLD = 0.004
RANSAC_TRIALS = 200
FIT_ROUNDS = 6
# 찾는 값의 범위 (이 밖은 이 카메라에서 의미가 없다)
K1_RANGE = (-1.5, 0.5)
K2_RANGE = (-1.0, 2.0)


@dataclass
class LensFitResult:
    """자동 맞추기 결과."""

    ok: bool
    reason: str = ""  # 실패했을 때 이유 (화면에 그대로 보여준다)
    k1: float = 0.0
    k2: float = 0.0
    # 매트 네 모서리 (왼쪽 위, 오른쪽 위, 오른쪽 아래, 왼쪽 아래). 원본 화면 크기 대비 비율(0~1)
    corners: list = field(default_factory=list)
    # 변별 휨 (위, 오른쪽, 아래, 왼쪽). 변 길이 1000 기준
    bend_before: list = field(default_factory=list)
    bend_after: list = field(default_factory=list)
    points_used: list = field(default_factory=list)

    def bend_mm(self, bends, mat_w_mm: float, mat_h_mm: float) -> list[float]:
        """변별 휨을 mm로 바꾼다 (위·아래는 매트 가로, 왼쪽·오른쪽은 매트 세로 길이 기준)."""
        lengths = (mat_w_mm, mat_h_mm, mat_w_mm, mat_h_mm)
        return [bend / 1000.0 * length for bend, length in zip(bends, lengths)]

    def summary_text(self, mat_w_mm: float, mat_h_mm: float) -> str:
        """화면·로그에 보여줄 한 줄 설명."""
        if not self.ok:
            return self.reason
        before = self.bend_mm(self.bend_before, mat_w_mm, mat_h_mm)
        after = self.bend_mm(self.bend_after, mat_w_mm, mat_h_mm)
        sides = ", ".join(f"{name} {b:.1f}→{a:.1f}" for name, b, a in zip(SIDE_NAMES, before, after))
        return f"k1 {self.k1:+.3f}, k2 {self.k2:+.3f} / 테두리 휨(mm, 전→후): {sides}"


# ----------------------------------------------------------------------
# 1)~3) 매트 테두리 찾기
# ----------------------------------------------------------------------
def find_mat_sides(frame: np.ndarray, hsv_lower, hsv_upper):
    """원본에서 매트 테두리를 찾아 (모서리 4개, [위, 오른쪽, 아래, 왼쪽 변의 점들]) 또는 (None, 실패 이유)."""
    height, width = frame.shape[:2]
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, np.array(hsv_lower, dtype=np.uint8), np.array(hsv_upper, dtype=np.uint8))
    # 잔디의 작은 구멍·얼룩을 메우고(CLOSE), 매트 밖의 작은 녹색 점들은 지운다(OPEN)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        return None, "녹색 매트를 찾지 못했습니다"
    contour = max(contours, key=cv2.contourArea)
    if cv2.contourArea(contour) < MIN_MAT_AREA_RATIO * width * height:
        return None, "녹색 매트가 너무 작게 보입니다 (화면의 20% 미만)"
    points = contour.reshape(-1, 2).astype(np.float64)

    sums = points[:, 0] + points[:, 1]
    diffs = points[:, 0] - points[:, 1]
    # 왼쪽 위, 오른쪽 위, 오른쪽 아래, 왼쪽 아래
    corner_index = [int(np.argmin(sums)), int(np.argmax(diffs)), int(np.argmax(sums)), int(np.argmin(diffs))]
    corners = points[corner_index]

    # 테두리는 한 바퀴 도는 점 목록이다. 모서리 번호 순서대로 잘라 네 조각(변)으로 나눈다.
    order = sorted(range(4), key=lambda i: corner_index[i])
    sides: list = [None] * 4
    total = len(points)
    for k in range(4):
        a, b = order[k], order[(k + 1) % 4]
        start, end = corner_index[a], corner_index[b]
        arc = points[start:end] if end > start else np.vstack([points[start:], points[:end]])
        pair = {a, b}
        # 이웃한 두 모서리를 잇는 조각이어야 한다. (0,1)=위, (1,2)=오른쪽, (2,3)=아래, (3,0)=왼쪽
        side = {frozenset((0, 1)): 0, frozenset((1, 2)): 1, frozenset((2, 3)): 2, frozenset((3, 0)): 3}.get(
            frozenset(pair)
        )
        if side is None or len(arc) < 10 or total < 40:
            return None, "매트 네 모서리를 찾지 못했습니다 (매트 모서리가 가려져 있지 않은지 확인하세요)"
        trim = int(len(arc) * CORNER_TRIM)
        arc = arc[trim : len(arc) - trim]
        if len(arc) > MAX_POINTS_PER_SIDE:
            arc = arc[np.linspace(0, len(arc) - 1, MAX_POINTS_PER_SIDE).astype(int)]
        sides[side] = arc
    return corners, sides


# ----------------------------------------------------------------------
# 4) 값 찾기
# ----------------------------------------------------------------------
def _line_residuals(undistorted: np.ndarray) -> np.ndarray:
    """점들에 가장 잘 맞는 직선을 구하고, 각 점이 직선에서 벗어난 거리(변 길이 1000 기준)."""
    center = undistorted.mean(axis=0)
    _, _, vt = np.linalg.svd(undistorted - center)
    along = (undistorted - center) @ vt[0]
    length = max(float(np.ptp(along)), 1e-12)
    return (undistorted - center) @ vt[1] / length * 1000.0


def _all_residuals(params, sides, size) -> np.ndarray:
    k1, k2 = params
    return np.concatenate([_line_residuals(undistort_points(s, size[0], size[1], k1, k2)) for s in sides])


def side_bends(params, sides, size) -> list[float]:
    """변별 휨 (직선에서 벗어난 거리의 제곱평균, 변 길이 1000 기준)."""
    k1, k2 = params
    return [
        float(np.sqrt(np.mean(_line_residuals(undistort_points(s, size[0], size[1], k1, k2)) ** 2)))
        for s in sides
    ]


def _ransac_inliers(undistorted: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """직선 하나에 가장 많은 점이 붙는 경우를 찾아, 그 직선 가까이에 있는 점만 True."""
    span = float(np.ptp(undistorted[:, 0]) + np.ptp(undistorted[:, 1]))
    threshold = span * RANSAC_THRESHOLD
    best = np.ones(len(undistorted), dtype=bool)
    best_count = -1
    for _ in range(RANSAC_TRIALS):
        i, j = rng.choice(len(undistorted), 2, replace=False)
        a, b = undistorted[i], undistorted[j]
        direction = b - a
        norm = float(np.hypot(*direction))
        if norm < 1e-12:
            continue
        rel = undistorted - a
        distance = np.abs(direction[0] * rel[:, 1] - direction[1] * rel[:, 0]) / norm
        inliers = distance < threshold
        count = int(inliers.sum())
        if count > best_count:
            best, best_count = inliers, count
    return best


def _clip(params: np.ndarray) -> np.ndarray:
    return np.array([np.clip(params[0], *K1_RANGE), np.clip(params[1], *K2_RANGE)])


def _levenberg_marquardt(params, sides, size) -> np.ndarray:
    """잔차(직선에서 벗어난 거리)의 제곱합이 가장 작아지는 (k1, k2)를 찾는다."""
    p = np.array(params, dtype=np.float64)
    damping = 1e-2
    residual = _all_residuals(p, sides, size)
    cost = float(np.sum(residual**2))
    for _ in range(60):
        # 값을 아주 조금 바꿨을 때 잔차가 얼마나 바뀌는지(기울기)를 숫자로 잰다
        jacobian = np.zeros((len(residual), 2))
        for j in range(2):
            delta = np.zeros(2)
            delta[j] = 1e-4
            jacobian[:, j] = (_all_residuals(p + delta, sides, size) - residual) / 1e-4
        a = jacobian.T @ jacobian
        g = jacobian.T @ residual
        step = np.linalg.solve(a + damping * np.diag(np.diag(a) + 1e-12), -g)
        candidate = _clip(p + step)
        candidate_residual = _all_residuals(candidate, sides, size)
        candidate_cost = float(np.sum(candidate_residual**2))
        if candidate_cost < cost:
            p, residual, cost = candidate, candidate_residual, candidate_cost
            damping *= 0.3
            if np.linalg.norm(step) < 1e-7:
                break
        else:
            damping *= 10
            if damping > 1e8:
                break
    return p


def fit_lens_from_mat(
    frame: np.ndarray, hsv_lower, hsv_upper, current_k1: float = 0.0, current_k2: float = 0.0
) -> LensFitResult:
    """원본 프레임(회전까지만 한 것)에서 매트 테두리를 곧게 펴는 k1, k2를 찾는다."""
    height, width = frame.shape[:2]
    size = (width, height)
    corners, sides = find_mat_sides(frame, hsv_lower, hsv_upper)
    if corners is None:
        return LensFitResult(ok=False, reason=sides)

    rng = np.random.default_rng(0)  # 매번 같은 결과가 나오게 난수 씨앗을 고정한다
    start = np.array([current_k1, current_k2]) if (current_k1 or current_k2) else np.array([-0.4, 0.0])
    params = _clip(start)
    used = sides
    for _ in range(FIT_ROUNDS):
        used = []
        for s in sides:
            undistorted = undistort_points(s, width, height, params[0], params[1])
            used.append(s[_ransac_inliers(undistorted, rng)])
        if any(len(s) < MIN_POINTS_PER_SIDE for s in used):
            return LensFitResult(
                ok=False,
                reason="매트 테두리가 너무 많이 가려져 있습니다 - 매트 위를 비우고 다시 해 주세요",
            )
        params = _levenberg_marquardt(params, used, size)

    k1, k2 = float(params[0]), float(params[1])
    # 5) 매트 모서리까지 모델이 성립하는지 (접히는 곳보다 안쪽인지)
    fold = fold_radius(k1, k2)
    if fold is not None:
        normalized = (corners - [width / 2.0, height / 2.0]) / float(width)
        corner_r = float(np.hypot(normalized[:, 0], normalized[:, 1]).max())
        if corner_r >= 0.98 * distorted_radius(fold, k1, k2):
            return LensFitResult(ok=False, reason="찾은 값이 매트 모서리에서 성립하지 않습니다 - 다시 시도해 주세요")

    return LensFitResult(
        ok=True,
        k1=k1,
        k2=k2,
        corners=[[float(x) / width, float(y) / height] for x, y in corners],
        bend_before=side_bends((current_k1, current_k2), used, size),
        bend_after=side_bends((k1, k2), used, size),
        points_used=[len(s) for s in used],
    )
