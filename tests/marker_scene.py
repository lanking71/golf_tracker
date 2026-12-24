"""
마커 찾기 시험용 그림 (정답을 아는 가상 매트). 테스트 파일이 아니라 도우미다.

현장에서 저장된 매트 모서리로 원근을 만들고, 매트 위 mm 위치에 흰 점의 빛을 비춘 사진을 그린다.
점의 가장자리는 픽셀을 5x5로 잘게 나눠 계산해서, 정답 중심이 소수점까지 정확하다.
"""

import cv2
import numpy as np

W, H = 4420, 1920
FRAME = (1920, 1080)
SITE = [(182, 213), (1832, 192), (1849, 921), (152, 942)]  # 현장 모서리 (2026-12-22)
MAT_MM = [(0, 0), (W, 0), (W, H), (0, H)]
GREEN = (62, 128, 58)  # 매트 색 (BGR)
FLOOR = (70, 72, 75)
SUB = 5  # 픽셀 하나를 가로·세로 몇 칸으로 나눠 계산할지


class Scene:
    """매트 사진 한 장면. origin·size로 화면의 일부만 잘라 그릴 수 있다 (빠르게 많이 재려고)."""

    def __init__(self, size=FRAME, origin=(0, 0), seed=0, noise=3.0, corners=SITE):
        self.width, self.height = size
        self.origin = np.array(origin, float)
        self.rng = np.random.default_rng(seed)
        self.noise = noise  # 잡티 크기 (밝기 0~255 기준 표준편차)
        shifted = np.array(corners, np.float64) - self.origin
        self.to_px = cv2.getPerspectiveTransform(np.array(MAT_MM, np.float32), shifted.astype(np.float32))
        self.to_mm = np.linalg.inv(self.to_px)
        base = np.full((self.height, self.width, 3), FLOOR, np.float32)
        mask = np.zeros((self.height, self.width), np.uint8)
        cv2.fillPoly(mask, [np.round(shifted).astype(np.int32)], 1)
        base[mask > 0] = GREEN
        self.base = base  # 점을 끈 장면
        # 빛을 얼마나 되비추는지 (바닥·매트 1, 주름은 어둡게)
        self.reflect = np.ones((self.height, self.width), np.float32)

    def px(self, x_mm, y_mm):
        """매트 위 mm -> 이 그림의 픽셀 (정답 중심)."""
        point = cv2.perspectiveTransform(np.array([[[x_mm, y_mm]]], np.float64), self.to_px)[0][0]
        return float(point[0]), float(point[1])

    def _grid(self):
        xs, ys = np.meshgrid(np.arange(self.width, dtype=np.float32), np.arange(self.height, dtype=np.float32))
        return xs, ys

    def add_circle(self, x_mm, y_mm, diameter_mm, color):
        """가만히 있는 원 (공 43mm, 컵 108mm)."""
        spot = self.light(x_mm, y_mm, diameter_mm)[..., None]
        self.base = self.base * (1 - spot) + np.array(color, np.float32) * spot

    def add_shadow(self, slope=0.4, darkness=0.5, offset=0.5):
        """비스듬한 그림자. 원래 있던 빛만 어두워지고, 프로젝터 빛은 그대로 비친다."""
        xs, ys = self._grid()
        edge = (xs - self.width * offset) + slope * (ys - self.height / 2)
        self.base *= (1 - darkness / (1 + np.exp(np.clip(-edge / 4, -50, 50))))[..., None]

    def add_wrinkles(self, period_px=45, depth=0.2):
        """매트 주름: 물결 모양으로 밝기와 되비추는 정도가 함께 변한다."""
        xs, ys = self._grid()
        wave = 1 - depth * (0.5 + 0.5 * np.sin(2 * np.pi * (xs + 0.3 * ys) / period_px))
        self.base *= wave[..., None]
        self.reflect *= wave

    def light(self, x_mm, y_mm, diameter_mm=80, keep=None):
        """(x_mm, y_mm)에 비춘 점이 각 픽셀을 덮는 비율 (0~1).

        keep: (x, y mm 배열) -> 참/거짓. 점의 일부만 보이게 할 때 쓴다 (잘린 점).
        """
        cx, cy = self.px(x_mm, y_mm)
        reach = int(diameter_mm * 0.4) + 6
        x0, x1 = max(0, int(cx) - reach), min(self.width, int(cx) + reach + 1)
        y0, y1 = max(0, int(cy) - reach), min(self.height, int(cy) + reach + 1)
        cover = np.zeros((self.height, self.width), np.float32)
        if x1 <= x0 or y1 <= y0:
            return cover
        step = (np.arange(SUB) + 0.5) / SUB - 0.5
        xs = (np.arange(x0, x1)[:, None] + step).ravel()
        ys = (np.arange(y0, y1)[:, None] + step).ravel()
        grid = np.stack(np.meshgrid(xs, ys), axis=-1).reshape(1, -1, 2)
        mm = cv2.perspectiveTransform(grid, self.to_mm)[0]
        inside = np.hypot(mm[:, 0] - x_mm, mm[:, 1] - y_mm) <= diameter_mm / 2
        if keep is not None:
            inside &= keep(mm[:, 0], mm[:, 1])
        blocks = inside.reshape(y1 - y0, SUB, x1 - x0, SUB)
        cover[y0:y1, x0:x1] = blocks.mean(axis=(1, 3))
        return cover

    def shoot(self, light=None, power=110, count=5, gain=1.0, blur=0.8, jpeg=85, over=None):
        """사진 여러 장을 찍는다.

        light: 점이 덮는 비율(light()의 결과), power: 점의 빛 세기, gain: 자동 노출로 화면 전체가 변한 배율,
        blur: 렌즈 번짐(px), over(그림, 몇 번째 장): 그 장에만 있는 것(지나가는 다리 등)을 그리는 함수.
        """
        frames = []
        for i in range(count):
            picture = self.base.copy()
            if light is not None:
                # 흰 빛이 매트 색에 비쳐서 초록이 더 많이 밝아진다
                picture += (light * self.reflect)[..., None] * np.array((0.75, 1.0, 0.8), np.float32) * power
            if over is not None:
                over(picture, i)
            picture *= gain
            if blur:
                picture = cv2.GaussianBlur(picture, (0, 0), blur)
            if self.noise:
                picture += self.rng.normal(0, self.noise, picture.shape).astype(np.float32)
            picture = np.clip(np.round(picture), 0, 255).astype(np.uint8)
            if jpeg:  # 카메라가 사진을 압축(MJPG)해서 보내는 것
                picture = cv2.imdecode(cv2.imencode(".jpg", picture, [cv2.IMWRITE_JPEG_QUALITY, jpeg])[1], 1)
            frames.append(picture)
        return frames
