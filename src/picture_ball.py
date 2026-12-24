"""
비춘 그림(핀 등) 위에 있는 공 찾기: 지금 사진을 앞서 찍은 사진으로 나눈다.

왜 필요한가 (현장 2026-12-24): 매트에 비춘 그림이 밝으면 공과 그림이 한 덩어리로 보여 '너무 큼'으로 걸러졌다.
크기 한도를 늘리면 그림을 공으로 잡으므로 늘리지 않는다.

방법: 같은 자리의 밝기를 '지금 / 앞서'로 나누면, 그대로 있는 그림은 어디나 1이 되어 사라지고 새로 온 공만 1보다 크다.
그림의 모양이나 밝기는 쓰지 않으므로 어떤 그림이어도 같다. 다만 그림이 바뀌는 순간에는 바뀐 그림도 1보다 크게
나오므로, 공보다 훨씬 넓은 곳이 함께 밝아졌으면 그 사진은 쓰지 않는다 (CHANGED).

이 모듈은 사진 두 장의 비교만 한다. 언제 쓰고 무엇을 믿을지는 src/engine.py의 _find_on_picture가 정한다.
"""

import math
from dataclasses import dataclass

import cv2
import numpy as np

MIN_GAIN = 9  # 이만큼도 밝아지지 않은 곳은 자세히 보지 않는다 (0~255 밝기)
BASE = 10.0  # 어두운 곳에서 잡음이 크게 부풀지 않게 양쪽에 더하는 값
MIN_CONTRAST = 1.2  # 공은 둘레보다 이 배수 이상 밝아야 한다 (나눈 값 기준)
LEVELS = 9  # 공의 테두리를 찾으려고 기준을 바꿔 가며 잘라 보는 횟수
MAX_LEVEL = 4.0
MIN_CIRCULARITY = 0.7
CHANGED_BALLS = 4.0  # 밝아진 곳이 공 넓이의 이 배수를 넘으면 그림이 바뀐 것 (친 공 + 맞은 공 + 번짐까지는 넘지 않는다)

FOUND, NOTHING, CHANGED = "found", "nothing", "changed"


@dataclass
class PictureBall:
    """찾은 공 하나 (넘겨받은 조각 사진 안의 px)."""

    x: float
    y: float
    area: float
    contrast: float  # 둘레보다 몇 배 밝아졌는지


def find_new_balls(now: np.ndarray, before: np.ndarray, ball_area: float, size_range) -> tuple[str, list[PictureBall]]:
    """before에는 없고 now에만 있는 공들을 찾는다.

    now, before: 같은 곳을 자른 컬러 사진. ball_area: 공의 넓이(px², 번짐 보정 배율을 곱하지 않은 값)
    size_range: 공 넓이의 몇 배까지 공으로 볼지 (작은 쪽, 큰 쪽) - 평소 검출과 같은 한도
    반환: (결과 코드, 공 목록)
    """
    # 밝기 = 세 색 중 가장 밝은 값. 색마다 따로 비교하면, 공이 떠난 자리에 드러난 매트(녹색만 밝아짐)를 공으로 잘못 본다
    now, before = (cv2.GaussianBlur(_brightness(image), (5, 5), 0) for image in (now, before))
    # 먼저 '10 넘게 밝아진 곳'만 빠르게 찾아, 그 둘레만 자세히 본다 (대부분의 사진은 여기서 끝난다)
    # (나눈 값이 1.2배 이상이고 매트가 40 이상으로 보이면 차이는 항상 10 이상이다)
    mask = cv2.threshold(cv2.subtract(now, before), MIN_GAIN, 255, cv2.THRESH_BINARY)[1]  # (어두워진 곳은 0)
    gained_px = cv2.countNonZero(mask)
    if gained_px < ball_area * size_range[0] * 0.5:
        return NOTHING, []
    if gained_px > ball_area * CHANGED_BALLS * 3:
        return CHANGED, []  # 아주 넓게 바뀌었다 -> 자세히 볼 것도 없다
    x0, y0, width, height = cv2.boundingRect(mask)
    pad = int(math.sqrt(ball_area / math.pi) * 2) + 3
    x1, y1 = min(now.shape[1], x0 + width + pad), min(now.shape[0], y0 + height + pad)
    x0, y0 = max(0, x0 - pad), max(0, y0 - pad)
    ratio = (now[y0:y1, x0:x1].astype(np.float32) + BASE) / (before[y0:y1, x0:x1].astype(np.float32) + BASE)
    code, balls = _balls_in(ratio, ball_area, size_range)
    for ball in balls:
        ball.x, ball.y = ball.x + x0, ball.y + y0
    return code, balls


def _brightness(image: np.ndarray) -> np.ndarray:
    b, g, r = cv2.split(image)
    return cv2.max(cv2.max(b, g), r)


def _balls_in(ratio: np.ndarray, ball_area: float, size_range) -> tuple[str, list[PictureBall]]:
    """'몇 배 밝아졌는지' 사진에서, 공 크기의 둥글고 둘레보다 뚜렷이 밝은 것들을 찾는다."""
    bright = int(np.count_nonzero(ratio >= MIN_CONTRAST))
    if bright < ball_area * size_range[0] * 0.5:
        return NOTHING, []
    if bright > ball_area * CHANGED_BALLS:
        return CHANGED, []

    radius = math.sqrt(ball_area / math.pi)
    balls: list[PictureBall] = []
    top = min(MAX_LEVEL, float(ratio.max()))
    for level in np.linspace(1.12, 1.0 + (top - 1.0) * 0.85, LEVELS):
        mask = (ratio >= level).astype(np.uint8)
        for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]:
            area = cv2.contourArea(contour)
            if not size_range[0] <= area / ball_area <= size_range[1]:
                continue
            if 4 * math.pi * area / cv2.arcLength(contour, True) ** 2 < MIN_CIRCULARITY:
                continue
            (x, y), _r = cv2.minEnclosingCircle(contour)
            contrast = _contrast(ratio, x, y, radius)
            if contrast < MIN_CONTRAST:
                continue
            same = next((b for b in balls if math.hypot(b.x - x, b.y - y) < radius * 1.5), None)
            if same is None:
                balls.append(PictureBall(x, y, area, contrast))
            elif contrast > same.contrast:
                same.x, same.y, same.area, same.contrast = x, y, area, contrast
    return (FOUND if balls else NOTHING), balls


def _contrast(ratio: np.ndarray, x: float, y: float, radius: float) -> float:
    """공 안쪽의 가운데 값이 둘레(공 바로 바깥 고리)의 밝은 쪽보다 몇 배인지."""
    reach = int(radius * 2) + 2
    x0, y0 = max(0, int(x) - reach), max(0, int(y) - reach)
    patch = ratio[y0 : int(y) + reach + 1, x0 : int(x) + reach + 1]
    ys, xs = np.ogrid[: patch.shape[0], : patch.shape[1]]
    distance = np.hypot(xs + x0 - x, ys + y0 - y)
    inside, ring = patch[distance < radius * 0.6], patch[(distance > radius * 1.45) & (distance < radius * 2.0)]
    if inside.size == 0 or ring.size == 0:
        return 0.0
    # 바로 옆에 다른 공이 붙어 있으면 고리의 약 1/6이 밝다 -> 위에서 25% 자리의 값과 비교한다
    # (np.partition: 전체를 줄 세우지 않고 필요한 순서의 값만 찾아 빠르다)
    middle = np.partition(inside, inside.size // 2)[inside.size // 2]
    outside = np.partition(ring, ring.size * 3 // 4)[ring.size * 3 // 4]
    return float(middle / max(0.1, outside))
