"""
사진에서 마커(흰 점)를 찾는 모듈 (docs/계획_마커캘리브레이션.md 2단계).

두 가지 방법이 있다.
- 자동 find_marker(): 점을 켠 사진과 끈 사진을 비교해 '새로 밝아진 곳'에서 점을 찾는다.
  가만히 있는 흰 공·컵·글자는 두 사진에 똑같이 있어서 사라진다.
- 수동 snap_to_marker(): 사용자가 클릭한 곳 근처에서 흰 점을 찾아 그 중심에 붙인다.

가장 중요한 규칙: **확실하지 않으면 찾았다고 하지 않는다.** 틀린 점으로 캘리브레이션하는 것보다
'못 찾음'으로 다시 하는 것이 낫다. 그래서 크기·둥근 정도·밝기가 모두 점다운 덩어리가 딱 하나일 때만 성공이다.

카메라·화면(Qt)·통신을 모르는 순수 계산만 한다. 좌표는 모두 처리 프레임(회전·렌즈 보정 뒤)의 픽셀이다.
"""

import math
from dataclasses import dataclass

import cv2
import numpy as np

# 실패 이유 (통신으로 게임에 그대로 알려 줄 이름)
NOT_FOUND = "not_found"  # 점다운 밝은 곳이 없음 (모양이 점과 다른 것도 포함)
AMBIGUOUS = "ambiguous"  # 점처럼 보이는 곳이 여러 개
BAD_SIZE = "bad_size"  # 둥근 밝은 곳은 있지만 크기가 점과 다름
# 아래 둘은 find_candidates()로 자세히 볼 때만 쓴다 (게임에는 not_found로 알린다)
TOO_DIM = "too_dim"  # 주변과 밝기 차이가 너무 작음
BAD_SHAPE = "bad_shape"  # 둥글지 않음 (많이 잘린 점, 다리, 퍼터 등)

# 점이 주변보다 최소 이만큼(0~255) 밝아야 인정한다. 이보다 어두우면 잡티와 구분하기 어렵다.
MIN_CONTRAST = 10.0
# 그리고 사진의 잡티 크기(표준편차)의 이 배수보다도 밝아야 한다
NOISE_FACTOR = 6.0
# 둥근 정도 = 덩어리 넓이 / 덩어리를 감싸는 가장 작은 원의 넓이. 원이면 1, 반원·1/4원이면 0.5다.
MIN_ROUNDNESS = 0.80  # 이보다 작으면 점으로 인정하지 않는다 (이만큼 잘리면 중심이 약 5mm 틀어진다)
GOOD_ROUNDNESS = 0.86  # 이보다 작으면 찾기는 하되 "둥글지 않음" 경고를 낸다 (온전한 점도 원근 때문에 0.88~0.95다)
# 수동에서 점 둘레의 배경 밝기 차이가 점 밝기의 이 비율을 넘으면 믿지 않는다 (그림자 경계가 점 위를 지나는 경우).
# 한쪽 배경이 더 어두우면 점의 경계가 밀려서 중심이 틀어진다. 자동은 끈 사진을 빼므로 그림자가 사라져 해당 없다.
MAX_UNEVEN_BACKGROUND = 0.30
# 수동에서 경계 밝기를 35%·65%로 바꿔 다시 잰 중심이 이만큼(px) 넘게 움직이면 믿지 않는다 (주름·그림자가 점에 섞인 것)
MAX_CENTER_DRIFT_PX = 0.35
# 점 지름의 범위: 매트가 화면 가로를 꽉 채웠을 때 보일 지름의 몇 배까지 인정할지.
# 매트가 화면의 절반만 차지해도 되고(0.5), 원근 때문에 조금 크게 보여도 된다(1.1). 공(43mm)·컵(108mm)은 벗어난다.
DIAMETER_RANGE_RATIO = (0.5, 1.1)
# 이 밝기 이상이면 사진이 하얗게 타서 원래 밝기를 알 수 없다 -> 비교에서 뺀다
SATURATED = 250.0


@dataclass
class MarkerSpot:
    """찾은 점 하나."""

    x: float  # 중심 (소수 픽셀)
    y: float
    diameter_px: float  # 같은 넓이인 원의 지름
    roundness: float  # 1에 가까울수록 둥글다
    contrast: float  # 점이 주변(또는 끈 사진)보다 얼마나 밝은지 (0~255)

    @property
    def is_round(self) -> bool:
        return self.roundness >= GOOD_ROUNDNESS


@dataclass
class FindResult:
    """찾기 결과. spot이 None이면 못 찾은 것이고 reason에 이유가 있다."""

    spot: MarkerSpot | None = None
    reason: str | None = None


def combine_frames(frames) -> np.ndarray:
    """같은 장면을 찍은 사진 여러 장을 흑백 한 장으로 합친다 (픽셀마다 가운데 값).

    가운데 값을 쓰면 잡티가 줄고, 몇 장에만 잠깐 찍힌 것(지나가는 다리·퍼터·공)이 사라진다.
    """
    grays = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) if f.ndim == 3 else f for f in frames]
    if not grays:
        raise ValueError("사진이 한 장도 없습니다")
    if len(grays) == 1:
        return grays[0].astype(np.float32)
    stack = np.stack(grays)
    middle = len(grays) // 2
    if len(grays) % 2:
        return np.partition(stack, middle, axis=0)[middle].astype(np.float32)
    part = np.partition(stack, (middle - 1, middle), axis=0)
    return (part[middle - 1].astype(np.float32) + part[middle]) / 2


def marker_diameter_range(frame_width: int, mat_width_mm: float, diameter_mm: float = 80.0) -> tuple[float, float]:
    """화면에서 점 지름이 될 수 있는 범위(픽셀). 아직 캘리브레이션 전이라 넉넉하게 잡는다."""
    full = frame_width * diameter_mm / mat_width_mm
    return full * DIAMETER_RANGE_RATIO[0], full * DIAMETER_RANGE_RATIO[1]


def _brighter_than(on: np.ndarray, off: np.ndarray) -> np.ndarray:
    """켠 사진이 끈 사진보다 얼마나 밝아졌는지. 화면 전체의 밝기 변화(카메라 자동 노출)는 빼고 계산한다."""
    sample_on, sample_off = on[::4, ::4], off[::4, ::4]
    usable = (sample_off > 10) & (sample_off < SATURATED) & (sample_on < SATURATED)
    gain = 1.0
    if np.count_nonzero(usable) > usable.size * 0.2:
        # 점은 화면의 아주 작은 부분이라, 비율의 가운데 값은 점이 아닌 배경의 변화다
        gain = float(np.median(sample_on[usable] / sample_off[usable]))
    difference = on - off * gain
    difference -= float(np.median(difference[::4, ::4]))
    difference[off >= SATURATED] = 0  # 하얗게 탄 곳은 노출이 변하면 거짓으로 밝아 보인다
    return difference


def _noise_level(image: np.ndarray) -> float:
    """사진의 잡티 크기 (표준편차 추정). 가운데 값으로 재서 점이나 사람 때문에 커지지 않는다."""
    sample = image[::4, ::4]
    return 1.4826 * float(np.median(np.abs(sample - np.median(sample))))


def _background_spread(patch: np.ndarray, mask: np.ndarray) -> float:
    """점 둘레를 8방향으로 나눠 잰 배경 밝기의 차이. 가장 튀는 방향 하나씩은 뺀다 (옆에 붙은 글자·공)."""
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    ring = (cv2.dilate(mask, kernel, iterations=8) > 0) & (cv2.dilate(mask, kernel, iterations=3) == 0)
    ys, xs = np.nonzero(ring)
    center = np.argwhere(mask > 0).mean(axis=0)
    sector = ((np.arctan2(ys - center[0], xs - center[1]) + math.pi) / (2 * math.pi) * 8).astype(int) % 8
    values = patch[ys, xs]
    levels = sorted(float(np.median(values[sector == i])) for i in range(8) if np.any(sector == i))
    return levels[-2] - levels[1] if len(levels) >= 4 else math.inf


def _center_drift(smooth: np.ndarray, background: float, contrast: float, inside: tuple[int, int]) -> float:
    """경계 밝기를 35%와 65%로 잡았을 때 덩어리 중심이 서로 얼마나(px) 다른지. 깨끗한 점은 거의 0이다."""
    centers = []
    for ratio in (0.35, 0.65):
        labels = cv2.connectedComponents((smooth > background + contrast * ratio).astype(np.uint8), connectivity=4)[1]
        label = labels[inside]
        if label == 0:
            return math.inf
        ys, xs = np.nonzero(labels == label)
        centers.append((xs.mean(), ys.mean()))
    return math.hypot(centers[0][0] - centers[1][0], centers[0][1] - centers[1][1])


def _measure(image: np.ndarray, box, use_ring: bool) -> MarkerSpot | None:
    """덩어리 하나(box = x, y, 폭, 높이)를 자세히 잰다. 화면 끝에 걸렸거나 잴 수 없으면 None.

    점의 밝기와 배경 밝기의 '중간'을 경계로 삼는다. 빛이 번져도 중간 밝기의 위치는 거의 그대로라 중심이 안 흔들린다.
    use_ring: True면 배경 밝기를 덩어리 둘레에서 잰다(수동). False면 배경은 0이다(자동: 이미 끈 사진을 뺀 값).
    """
    x, y, w, h = box
    pad = max(4, int(max(w, h) * 0.4))
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(image.shape[1], x + w + pad), min(image.shape[0], y + h + pad)
    patch = image[y0:y1, x0:x1]
    inner = patch[y - y0:y - y0 + h, x - x0:x - x0 + w]
    smooth = cv2.GaussianBlur(patch, (3, 3), 0)

    background = 0.0
    if use_ring:
        ring = np.ones(patch.shape, bool)
        ring[y - y0:y - y0 + h, x - x0:x - x0 + w] = False
        if np.count_nonzero(ring) < 20:
            return None
        background = float(np.median(patch[ring]))
    bright = float(np.percentile(inner, 90))
    if bright - background < MIN_CONTRAST / 2:
        return None
    level = (float(np.median(inner[inner >= (bright + background) / 2])) + background) / 2

    # 경계보다 밝은 곳 중 덩어리 상자 안에서 가장 넓은 것
    count, labels, stats, _ = cv2.connectedComponentsWithStats((smooth > level).astype(np.uint8), connectivity=4)
    if count < 2:
        return None
    index = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    mask = (labels == index).astype(np.uint8)
    mx, my, mw, mh, _area = stats[index]
    if x0 + mx <= 0 or y0 + my <= 0 or x0 + mx + mw >= image.shape[1] or y0 + my + mh >= image.shape[0]:
        return None  # 화면 끝에 닿았다 -> 잘린 점이라 중심을 믿을 수 없다

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    contour = max(contours, key=cv2.contourArea)
    contrast = float(np.median(patch[mask > 0])) - background
    if contrast <= 0:
        return None
    if use_ring and _background_spread(patch, mask) > MAX_UNEVEN_BACKGROUND * contrast:
        return None

    # 중심·넓이: 경계 픽셀을 0~1로 부드럽게 세어서 소수점까지 구한다 (배경 0, 점 1, 중간은 비율)
    near = cv2.dilate(mask, np.ones((3, 3), np.uint8)) > 0
    weight = np.clip((patch - background) / contrast * 2 - 0.5, 0, 1) * near  # 밝기 25%~75%를 0~1로
    total = float(weight.sum())
    if total <= 0:
        return None
    ys, xs = np.nonzero(near)
    values = weight[ys, xs]
    cx, cy = float((xs * values).sum() / total), float((ys * values).sum() / total)

    if use_ring:
        middle = (min(mask.shape[0] - 1, int(round(cy))), min(mask.shape[1] - 1, int(round(cx))))
        if _center_drift(smooth, background, contrast, middle) > MAX_CENTER_DRIFT_PX:
            return None

    # 감싸는 원: 픽셀의 가운데를 이은 외곽선이라 반지름에 반 픽셀을 더한다
    _, radius = cv2.minEnclosingCircle(contour)
    filled = np.zeros(mask.shape, np.uint8)
    cv2.drawContours(filled, [contour], -1, 1, -1)
    hole_free = float(np.count_nonzero(mask)) / max(1, np.count_nonzero(filled))  # 도넛 모양이면 작아진다
    roundness = min(1.0, float(np.count_nonzero(filled)) / (math.pi * (radius + 0.5) ** 2)) * hole_free
    return MarkerSpot(x0 + cx, y0 + cy, 2 * math.sqrt(total / math.pi), roundness, contrast)


def _boxes(mask: np.ndarray, min_size: float):
    """마스크의 덩어리들을 감싸는 상자 (x, y, 폭, 높이). 너무 작은 것은 뺀다."""
    count, _labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=4)
    return [tuple(int(v) for v in stats[i, :4]) for i in range(1, count) if max(stats[i, 2:4]) >= min_size]


@dataclass
class Candidate:
    """켠 사진에서 새로 밝아진 곳 하나. reason이 None이면 점으로 인정, 아니면 인정하지 않은 이유."""

    spot: MarkerSpot
    reason: str | None = None


def find_candidates(on: np.ndarray, offs, diameter_range: tuple[float, float]) -> list[Candidate]:
    """새로 밝아진 곳을 모두 재서, 점으로 인정한 것과 인정하지 않은 것(이유 포함)을 돌려준다.

    on: 점을 켠 사진, offs: 끈 사진 목록 (켜기 바로 앞과 뒤). 모두 combine_frames()로 합친 흑백 사진.
        앞·뒤 사진 모두보다 밝아진 곳만 본다. 도중에 들어와서 계속 있는 물체(공·사람)가 걸러진다.
    diameter_range: 점 지름의 범위(px). marker_diameter_range() 참고.
    """
    difference = np.minimum.reduce([_brighter_than(on, off) for off in offs])
    smooth = cv2.GaussianBlur(difference, (5, 5), 0)
    needed = max(MIN_CONTRAST, NOISE_FACTOR * _noise_level(difference))
    low, high = diameter_range

    candidates = []
    for box in _boxes(smooth > needed / 2, low / 2):
        if max(box[2:]) > high * 3:
            continue  # 사람 몸·다리처럼 아주 큰 것
        spot = _measure(difference, box, use_ring=False)
        if spot is None:
            continue
        if spot.contrast < needed:
            reason = TOO_DIM
        elif spot.roundness < MIN_ROUNDNESS:
            reason = BAD_SHAPE
        elif not low <= spot.diameter_px <= high:
            reason = BAD_SIZE
        else:
            reason = None
        candidates.append(Candidate(spot, reason))
    return candidates


def find_marker(on: np.ndarray, offs, diameter_range: tuple[float, float]) -> FindResult:
    """켠 사진과 끈 사진을 비교해 점 하나를 찾는다 (자동). 점다운 곳이 딱 하나일 때만 성공이다.

    넣는 값은 find_candidates()와 같다.
    """
    candidates = find_candidates(on, offs, diameter_range)
    good = [c.spot for c in candidates if c.reason is None]
    if len(good) == 1:
        return FindResult(spot=good[0])
    if good:
        return FindResult(reason=AMBIGUOUS)
    # 어둡거나 둥글지 않은 것은 점이 아니라 잡티·사람일 때가 많아서 '못 찾음'으로 알린다
    wrong_size = any(c.reason == BAD_SIZE for c in candidates)
    return FindResult(reason=BAD_SIZE if wrong_size else NOT_FOUND)


def snap_to_marker(
    image: np.ndarray, click, diameter_range: tuple[float, float], search_radius: float | None = None,
    off: np.ndarray | None = None,
) -> FindResult:
    """클릭한 곳 근처의 흰 점을 찾는다. 못 찾으면 부르는 쪽이 클릭한 위치를 그대로 쓴다.

    image: 점이 켜진 사진 (combine_frames()로 합친 흑백). click: (x, y).
    search_radius: 점 중심이 클릭에서 이 거리(px) 안에 있어야 한다. 생략하면 점 지름 범위의 최댓값.
    off: 점을 끈 사진. 주면 켠 사진에서 빼서 그림자·주름·공을 지우고 찾는다 (훨씬 정확하므로 되도록 준다).
    점처럼 보이는 것이 여러 개면, 클릭한 곳이 그중 하나의 안쪽일 때만 그 점으로 정한다.
    """
    low, high = diameter_range
    reach = high if search_radius is None else search_radius
    cx, cy = float(click[0]), float(click[1])
    margin = reach + high * 1.5
    x0, y0 = max(0, int(cx - margin)), max(0, int(cy - margin))
    x1, y1 = min(image.shape[1], int(cx + margin) + 1), min(image.shape[0], int(cy + margin) + 1)
    if x1 - x0 < low or y1 - y0 < low:
        return FindResult(reason=NOT_FOUND)
    if off is not None:
        image = _brighter_than(image, off)
    patch = image[y0:y1, x0:x1]
    smooth = cv2.GaussianBlur(patch, (5, 5), 0)
    base, top = float(np.median(smooth)), float(smooth.max())

    # 점의 밝기를 모르므로 경계 밝기를 여러 단계로 바꿔 가며 덩어리를 찾는다 (옆의 글자·공과 붙지 않는 단계가 있다)
    spots, wrong_size = [], False
    needed = max(MIN_CONTRAST, NOISE_FACTOR * _noise_level(patch - smooth))
    for level in np.linspace(base, top, 12)[1:-1]:
        for box in _boxes(smooth > level, low / 2):
            if max(box[2:]) > high * 1.5:
                continue
            spot = _measure(patch, box, use_ring=off is None)
            # 끈 사진이 없으면 덜 확실하므로 더 둥글어야 한다 (못 찾으면 사용자가 클릭한 위치를 쓰면 된다)
            least_round = GOOD_ROUNDNESS if off is None else MIN_ROUNDNESS
            if spot is None or spot.contrast < needed or spot.roundness < least_round:
                continue
            spot.x += x0
            spot.y += y0
            if math.hypot(spot.x - cx, spot.y - cy) > reach:
                continue
            if not low <= spot.diameter_px <= high:
                wrong_size = True
                continue
            # 같은 점이 여러 단계에서 나온다 -> 가장 둥근 것만 남긴다
            same = next((i for i, s in enumerate(spots) if math.hypot(s.x - spot.x, s.y - spot.y) < low / 2), None)
            if same is None:
                spots.append(spot)
            elif spot.roundness > spots[same].roundness:
                spots[same] = spot
    if len(spots) > 1:
        spots = [s for s in spots if math.hypot(s.x - cx, s.y - cy) <= s.diameter_px / 2]
        if len(spots) != 1:
            return FindResult(reason=AMBIGUOUS)
    if spots:
        return FindResult(spot=spots[0])
    return FindResult(reason=BAD_SIZE if wrong_size else NOT_FOUND)
