"""
프레임 전처리 모듈: 회전 -> 처리용 축소 -> 렌즈 왜곡 보정 (22단계, 30단계 보강).

왜 필요한가
- 카메라는 크게(넓은 화각) 받고, 처리할 때만 줄여서(process_scale) 쓸 수 있다.
  (29단계부터 기본 1.0 = 줄이지 않음)
- 광각 렌즈라 화면 가장자리의 직선(매트 테두리)이 활처럼 휘어 보인다.
  4점 원근 변환은 '직선은 직선으로' 옮기는 변환이라 휜 선을 바로잡지 못해서
  매트 가운데 좌표가 어긋난다. -> 렌즈 왜곡을 먼저 펴 준다.

처리 순서 (이 순서가 중요하다)
    1) 회전(rotate): 카메라가 옆으로/거꾸로 달렸을 때 바로 세운다.
    2) 축소(process_scale): 예) 0.75면 1920x1080 -> 1440x810. (29단계부터 기본 1.0 = 줄이지 않음)
    3) 왜곡 보정: 미리 만들어 둔 '좌표 지도(map)'로 cv2.remap만 한다.
    (실제 코드에서는 왜곡 보정을 할 때 2)와 3)을 remap 한 번으로 합쳐서 한다 - process() 설명 참고)

이 모듈이 돌려준 프레임이 엔진 전체의 기준이 된다. 공 검출 좌표, 시작점,
캘리브레이션 모서리, 화면 표시, 프로토콜 ALIGN corners가 모두
'전처리가 끝난 프레임' 기준의 픽셀 좌표다.

렌즈 왜곡 모델
- 카메라 행렬(렌즈의 초점거리·중심)은 정확히 재지 않고 간단히 가정한다:
  fx = fy = 프레임 폭, cx/cy = 프레임 가운데.
  (그래서 왜곡 값은 해상도와 상관없다 - 가로 화각만 같으면 같은 값을 쓴다)
- 왜곡 계수: [k1, k2, 0, 0, 0] (반지름 방향 왜곡만)
  펴진 반지름 r_u와 찍힌(휜) 반지름 r_d의 관계: r_d = r_u * (1 + k1·r_u² + k2·r_u⁴)
  k1 < 0: 가운데가 부풀어 보이는 '술통형' 왜곡(광각 렌즈에서 흔함)을 편다.
  k2: 화면 가장자리로 갈수록 휘는 정도를 따로 조절한다 (30단계 추가).
  - 22단계에는 k1 하나만 썼다. 그런데 이 카메라(줌 렌즈를 넓게 쓴 상태)는 k1 하나로는
    매트 위·아래 테두리가 끝까지 곧게 펴지지 않았다 (30단계 현장 확인).
    k1·k2를 함께 쓰고, 값은 사람이 슬라이더로 찾는 대신 src/lens_fit.py가
    '매트 녹색 테두리 4변이 곧게 펴지는 값'을 자동으로 찾는다.
  k1 = k2 = 0: 보정하지 않는다 (원본 그대로, 계산도 건너뜀).

보정 후 화면 배율 (30단계)
- 기본(fit_to_mat = false): 원본의 상하좌우 끝(가운데 기준)이 화면 안에 남도록 전체를 줄인다.
  -> 매트가 화면에 다 들어오지만, 보정하며 바깥이 늘어난 만큼 매트가 작아진다.
- '매트에 맞춰 확대'(fit_to_mat = true): 매트의 네 모서리(mat_fit_corners)가 화면을 꽉 채우도록
  확대·이동한다. 매트 밖 바닥은 잘려 나가지만, 매트 안 픽셀이 많아져 공이 더 크게 보인다.
  mat_fit_corners는 '원본 화면 크기 대비 비율(0~1)'로 저장해서 해상도와 상관없다.
"""

import cv2
import numpy as np

# config/settings.json의 camera 항목에 값이 없을 때 쓸 기본값 (예전 설정 파일과 호환)
# 29단계: 0.75 -> 1.0. 새 글로벌 셔터 카메라는 1920x1080을 줄이지 않고 처리해도
# 처리 시간이 프레임 간격(약 17ms) 안에 들어오고, 공이 더 크게(지름 약 20px) 잡힌다.
# (카메라 읽기는 src/camera.py의 읽기 스레드가 따로 해서 처리와 겹치지 않는다)
DEFAULT_PROCESS_SCALE = 1.0
DEFAULT_UNDISTORT_K1 = 0.0
DEFAULT_UNDISTORT_K2 = 0.0
# 30단계 '매트에 맞춰 확대'에서 매트 둘레에 남길 여백 (화면 크기 대비). 3%면 1920px 화면에서 양쪽 약 58px
DEFAULT_FIT_MARGIN = 0.03
# process_scale로 허용하는 범위. 너무 작으면 공이 몇 픽셀밖에 안 돼 검출이 불가능하고,
# 1보다 크게 키우는 것은 의미가 없다(정보는 늘지 않고 처리만 느려진다).
MIN_PROCESS_SCALE = 0.1
MAX_PROCESS_SCALE = 1.0

# rotate 설정값(도) -> cv2.rotate()에 넘길 코드. 0은 회전 없음.
ROTATE_CODES = {
    0: None,
    90: cv2.ROTATE_90_CLOCKWISE,
    180: cv2.ROTATE_180,
    270: cv2.ROTATE_90_COUNTERCLOCKWISE,
}


def _to_float(value, default: float) -> float:
    """설정값을 실수로 바꾼다. 숫자가 아니면(문자열, null 등) 기본값을 쓴다."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return float(value)


def clamp_process_scale(value) -> float:
    """process_scale 값을 허용 범위(0.1~1.0) 안으로 맞춘다. 잘못된 값이면 기본값."""
    scale = _to_float(value, DEFAULT_PROCESS_SCALE)
    if scale <= 0:
        return DEFAULT_PROCESS_SCALE
    return min(MAX_PROCESS_SCALE, max(MIN_PROCESS_SCALE, scale))


def parse_fit_corners(value) -> list[list[float]] | None:
    """설정의 mat_fit_corners를 읽는다: [[x, y] x 4] (각 0~1 비율). 형식이 틀리면 None."""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    corners = []
    for point in value:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            return None
        x, y = point
        if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
            return None
        corners.append([float(x), float(y)])
    return corners


class FramePreprocessor:
    """카메라 원본 프레임을 엔진이 쓸 '처리 프레임'으로 바꾸는 클래스.

    사용법:
        pre = FramePreprocessor(camera_settings)   # config/settings.json의 camera 항목
        frame = pre.process(raw_frame)             # 매 프레임 호출

    왜곡 보정용 좌표 지도(map)는 계산이 무거워서 매 프레임 만들지 않는다.
    프레임 크기나 렌즈 값(k1·k2·매트 맞춤)이 바뀔 때만 다시 만들고, 평소에는 만들어 둔 지도로
    cv2.remap만 한다. (몇 번 만들었는지 map_build_count로 확인할 수 있다 - 테스트용)
    """

    def __init__(self, settings: dict | None = None):
        settings = settings or {}
        rotate = settings.get("rotate", 0)
        # 0/90/180/270이 아닌 잘못된 값이면 회전하지 않는다.
        self.rotate = rotate if rotate in ROTATE_CODES else 0
        self.process_scale = clamp_process_scale(settings.get("process_scale", DEFAULT_PROCESS_SCALE))
        self.undistort_k1 = _to_float(settings.get("undistort_k1", DEFAULT_UNDISTORT_K1), DEFAULT_UNDISTORT_K1)
        self.undistort_k2 = _to_float(settings.get("undistort_k2", DEFAULT_UNDISTORT_K2), DEFAULT_UNDISTORT_K2)
        # 30단계: 매트에 맞춰 확대 (매트 네 모서리가 있어야 켤 수 있다)
        self.mat_fit_corners = parse_fit_corners(settings.get("mat_fit_corners"))
        self.fit_to_mat = bool(settings.get("fit_to_mat", False)) and self.mat_fit_corners is not None
        self.fit_margin = _to_float(settings.get("fit_margin", DEFAULT_FIT_MARGIN), DEFAULT_FIT_MARGIN)

        # 왜곡 보정 지도 캐시. _map_key가 같으면 만들어 둔 지도를 다시 쓴다.
        self._map_key: tuple | None = None
        self._map_x: np.ndarray | None = None
        self._map_y: np.ndarray | None = None
        self.map_build_count = 0

    # ------------------------------------------------------------------
    # 값 바꾸기 (설정창이 실시간 미리보기로 부른다)
    # ------------------------------------------------------------------
    def set_undistort_k1(self, k1: float) -> None:
        """k1을 바꾼다. 다음 process() 호출 때 지도가 새 값으로 다시 만들어진다."""
        self.undistort_k1 = _to_float(k1, DEFAULT_UNDISTORT_K1)

    def set_lens(self, k1: float, k2: float, fit_to_mat: bool = False, mat_fit_corners=None) -> None:
        """렌즈 값을 한 번에 바꾼다 (30단계: k1·k2·매트에 맞춰 확대)."""
        self.undistort_k1 = _to_float(k1, DEFAULT_UNDISTORT_K1)
        self.undistort_k2 = _to_float(k2, DEFAULT_UNDISTORT_K2)
        self.mat_fit_corners = parse_fit_corners(mat_fit_corners)
        self.fit_to_mat = bool(fit_to_mat) and self.mat_fit_corners is not None

    def set_process_scale(self, scale: float) -> None:
        """처리용 축소 비율을 바꾼다 (프레임 크기가 바뀌므로 지도도 다시 만들어진다)."""
        self.process_scale = clamp_process_scale(scale)

    @property
    def lens_signature(self) -> str:
        """k1 말고 나머지 렌즈 조건을 한 줄 글자로 (캘리브레이션·고정 물체가 '어떤 조건에서 찍었는지' 기록용).

        k2가 0이고 매트 맞춤·회전도 안 쓰면 빈 글자다. 그래서 22~29단계에 저장한 캘리브레이션
        (이 기록이 없음 = 빈 글자)은 k1만 같으면 예전처럼 그대로 쓸 수 있다.
        """
        parts = []
        if self.rotate:
            # 31단계: 화면을 돌리면 화면 좌표가 모두 바뀌므로 회전도 조건에 넣는다
            parts.append(f"rot={self.rotate}")
        if self.undistort_k2 != 0:
            parts.append(f"k2={self.undistort_k2:.4f}")
        if self.fit_to_mat and self.mat_fit_corners is not None:
            flat = ",".join(f"{v:.4f}" for point in self.mat_fit_corners for v in point)
            parts.append(f"fit={flat};m={self.fit_margin:.3f}")
        return ";".join(parts)

    def lens_text(self) -> str:
        """로그용 렌즈 설명. 예) 'k1 -0.70, k2 +0.42, 매트 맞춤'"""
        text = f"k1 {self.undistort_k1:+.2f}"
        if self.undistort_k2 != 0:
            text += f", k2 {self.undistort_k2:+.2f}"
        if self.fit_to_mat:
            text += ", 매트 맞춤"
        if self.rotate:
            text += f", 회전 {self.rotate}도"
        return text

    # ------------------------------------------------------------------
    # 처리
    # ------------------------------------------------------------------
    def rotate_only(self, frame: np.ndarray) -> np.ndarray:
        """회전만 한 원본 (30단계: 왜곡 자동 맞추기는 보정 전 원본에서 테두리를 찾는다)."""
        return self._rotate(frame)

    def _needs_remap(self) -> bool:
        return self.undistort_k1 != 0 or self.undistort_k2 != 0 or self.fit_to_mat

    def process(self, frame: np.ndarray) -> np.ndarray:
        """원본 프레임에 회전 -> 축소 -> 왜곡 보정을 차례로 적용해 돌려준다.

        왜곡 보정을 할 때는 '축소'와 '왜곡 보정'을 remap 한 번으로 합쳐서 한다.
        remap은 '결과 화면의 픽셀 수'만큼 일하므로, 축소된 크기의 결과를 원본에서 바로
        뽑아내면 resize를 따로 할 필요가 없다 (현장 측정: 0.75배에서 6.6ms -> 3.4ms).
        결과는 '축소한 뒤 왜곡 보정'한 것과 같다 (지도를 축소된 크기 기준으로 만들기 때문).
        """
        frame = self._rotate(frame)
        if not self._needs_remap():
            return self._scale(frame)  # 보정하지 않음: 축소만 (축소 1.0이면 원본 그대로)
        return self._scale_and_undistort(frame)

    def _rotate(self, frame: np.ndarray) -> np.ndarray:
        code = ROTATE_CODES.get(self.rotate)
        if code is None:
            return frame
        return cv2.rotate(frame, code)

    def scaled_size(self, width: int, height: int) -> tuple[int, int]:
        """원본(회전 후) 크기 -> 처리 프레임 크기. 예) 1920x1080, 0.75 -> 1440x810"""
        if self.process_scale >= 1.0:
            return width, height
        return (
            max(1, round(width * self.process_scale)),
            max(1, round(height * self.process_scale)),
        )

    def _scale(self, frame: np.ndarray) -> np.ndarray:
        height, width = frame.shape[:2]
        new_size = self.scaled_size(width, height)
        if new_size == (width, height):
            return frame  # 1.0이면 줄이지 않는다 (복사도 하지 않음)
        # INTER_AREA: 영상을 '줄일 때' 가장 깔끔한 보간 방법 (작은 공의 색이 뭉개지지 않는다)
        return cv2.resize(frame, new_size, interpolation=cv2.INTER_AREA)

    def _scale_and_undistort(self, frame: np.ndarray) -> np.ndarray:
        height, width = frame.shape[:2]
        out_width, out_height = self.scaled_size(width, height)
        fit_corners = self.mat_fit_corners if self.fit_to_mat else None
        key = (
            width, height, out_width, out_height,
            self.undistort_k1, self.undistort_k2,
            None if fit_corners is None else tuple(tuple(p) for p in fit_corners),
            self.fit_margin,
        )
        if key != self._map_key:
            # 크기나 렌즈 값이 바뀌었을 때만 지도를 새로 만든다 (무거운 계산은 여기서 한 번만)
            self._map_x, self._map_y = build_undistort_maps(
                out_width,
                out_height,
                self.undistort_k1,
                source_size=(width, height),
                k2=self.undistort_k2,
                fit_corners=fit_corners,
                fit_margin=self.fit_margin,
            )
            self._map_key = key
            self.map_build_count += 1
        # remap: 지도에 적힌 대로 원본의 픽셀을 옮겨 담는다 (가벼운 계산)
        return cv2.remap(frame, self._map_x, self._map_y, interpolation=cv2.INTER_LINEAR)


def camera_matrix_for(width: int, height: int) -> np.ndarray:
    """간단히 가정한 카메라 행렬: fx = fy = 프레임 폭, (cx, cy) = 프레임 가운데."""
    focal = float(width)
    return np.array(
        [[focal, 0.0, width / 2.0], [0.0, focal, height / 2.0], [0.0, 0.0, 1.0]],
        dtype=np.float64,
    )


def distorted_radius(undistorted, k1: float, k2: float = 0.0):
    """펴진 반지름 r_u -> 찍힌 반지름 r_d = r_u·(1 + k1·r_u² + k2·r_u⁴). 숫자·numpy 배열 모두 된다."""
    r2 = undistorted * undistorted
    return undistorted * (1 + k1 * r2 + k2 * r2 * r2)


def fold_radius(k1: float, k2: float = 0.0) -> float | None:
    """r_d가 더 이상 커지지 않고 줄어들기 시작하는('접히는') r_u. 접히지 않으면 None.

    r_d를 r_u로 미분하면 1 + 3·k1·r² + 5·k2·r⁴. 이 값이 0이 되는 가장 작은 r이 접히는 곳이다.
    s = r²로 놓으면 5·k2·s² + 3·k1·s + 1 = 0 (s에 대한 2차 방정식).
    """
    if k2 == 0:
        if k1 >= 0:
            return None
        return float(1.0 / np.sqrt(-3.0 * k1))
    roots = np.roots([5.0 * k2, 3.0 * k1, 1.0])
    positive = [r.real for r in roots if abs(r.imag) < 1e-12 and r.real > 0]
    if not positive:
        return None
    return float(np.sqrt(min(positive)))


def undistorted_radius(distorted, k1: float, k2: float = 0.0):
    """찍힌(휜) 반지름 r_d에 해당하는 '펴진' 반지름 r_u를 구한다. 숫자·numpy 배열 모두 된다.

    모델: r_d = r_u * (1 + k1·r_u² + k2·r_u⁴)  (반지름은 초점거리로 나눈 값, 단위 없음)
    이 식을 r_u에 대해 직접 풀기 어려워서 이분법(범위를 반씩 줄여 가며 찾기)으로 푼다.
    (cv2.undistortPoints는 반복 횟수가 적어서 이 렌즈처럼 왜곡이 크면 가장자리에서 오차가 컸다)

    술통형 왜곡에서는 r_u가 어느 값(fold_radius)을 넘으면 r_d가 오히려 줄어드는
    '접힘'이 생긴다. 그 너머는 모델이 성립하지 않으므로 접히는 곳에서 멈춘다
    (= 그보다 바깥의 원본 픽셀은 보정 후 화면에 나올 수 없다).
    """
    scalar = np.isscalar(distorted)
    r_d = np.maximum(np.asarray(distorted, dtype=np.float64), 0.0)
    if k1 == 0 and k2 == 0:
        return float(r_d) if scalar else r_d

    fold = fold_radius(k1, k2)
    if fold is not None:
        high = np.full_like(r_d, fold)
    else:
        # 접히지 않으면 r_d(high) >= r_d가 될 때까지 위 범위를 넓힌다
        high = np.maximum(r_d, 1e-9)
        for _ in range(60):
            short = distorted_radius(high, k1, k2) < r_d
            if not short.any():
                break
            high = np.where(short, high * 2, high)
    low = np.zeros_like(r_d)
    for _ in range(60):  # 60번이면 오차가 사실상 0이 된다
        mid = (low + high) / 2
        below = distorted_radius(mid, k1, k2) < r_d
        low = np.where(below, mid, low)
        high = np.where(below, high, mid)
    result = (low + high) / 2
    if fold is not None:
        # 접히는 곳보다 바깥(r_d가 최댓값보다 큼)은 접히는 곳에서 멈춘다
        result = np.where(r_d >= distorted_radius(fold, k1, k2), fold, result)
    return float(result) if scalar else result


def undistort_points(points, width: int, height: int, k1: float, k2: float = 0.0) -> np.ndarray:
    """원본 화면의 점(px) -> 왜곡을 편 '정규화 좌표'(초점거리 1 기준, 가운데가 0).

    camera_matrix_for(width, height)를 쓴다. 결과에 focal(=width)을 곱하고 가운데를 더하면
    '배율을 바꾸지 않은' 보정 화면 좌표가 된다.
    """
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    focal = float(width)
    normalized = (pts - [width / 2.0, height / 2.0]) / focal
    r_d = np.hypot(normalized[:, 0], normalized[:, 1])
    r_u = undistorted_radius(r_d, k1, k2)
    ratio = np.where(r_d > 1e-12, r_u / np.maximum(r_d, 1e-12), 1.0)
    return normalized * ratio[:, None]


def new_camera_matrix_for(width: int, height: int, k1: float, k2: float = 0.0) -> np.ndarray:
    """왜곡을 편 뒤 화면에 쓸 카메라 행렬: 원본의 상하좌우 끝이 화면 안에 들어오게 배율을 정한다.

    처음에는 cv2.getOptimalNewCameraMatrix(alpha)를 썼는데, 이 카메라처럼 왜곡이 큰
    광각 렌즈에서는 결과가 값에 따라 크게 튀고 가로·세로 배율이 달라지기까지 해서
    (fx ≠ fy) 쓸 수 없었다. 그래서 직접 계산한다.

    방법: 원본 화면의 왼쪽·오른쪽 끝 가운데 점과 위·아래 끝 가운데 점이, 왜곡을 편 뒤
    어디로 가는지 계산하고, 그 점들이 모두 화면 안에 들어오도록 화면 전체를 같은 비율로
    줄인다(배율 scale). 매트 양 끝(화면 왼쪽·오른쪽 끝)이 잘려 나가지 않는 것이 목적이다.
    네 귀퉁이는 더 멀리 늘어나므로 일부 잘릴 수 있지만, 매트가 아닌 바닥 부분이다.
    """
    camera_matrix = camera_matrix_for(width, height)
    focal = camera_matrix[0, 0]
    half_extents = [width / 2.0, height / 2.0]  # 가운데에서 좌우 끝 / 위아래 끝까지의 거리(px)
    scale = min(
        (extent / focal) / undistorted_radius(extent / focal, k1, k2) for extent in half_extents
    )
    new_matrix = camera_matrix.copy()
    new_matrix[0, 0] = focal * scale
    new_matrix[1, 1] = focal * scale
    return new_matrix


def mat_fit_camera_matrix(
    width: int, height: int, k1: float, k2: float, fit_corners, margin: float = DEFAULT_FIT_MARGIN
) -> np.ndarray:
    """30단계 '매트에 맞춰 확대': 왜곡을 편 매트 네 모서리가 화면을 꽉 채우게 하는 카메라 행렬.

    fit_corners: 원본 화면 크기 대비 비율(0~1)로 적은 매트 네 모서리.
    1) 네 모서리를 원본 좌표(px)로 바꾸고 왜곡을 편다 (정규화 좌표).
    2) 그 네 점을 감싸는 사각형이 화면(여백 margin 제외)에 꽉 차도록 배율을 정한다.
       가로·세로 배율은 같게 한다(모양이 찌그러지지 않게). 매트가 화면보다 가로로 길면
       가로에 맞추고 위아래에 빈 곳이 남는다.
    3) 그 사각형의 가운데가 화면 가운데에 오도록 옮긴다.
    """
    corners = np.asarray(fit_corners, dtype=np.float64).reshape(-1, 2) * [width, height]
    undistorted = undistort_points(corners, width, height, k1, k2)
    x0, y0 = undistorted.min(axis=0)
    x1, y1 = undistorted.max(axis=0)
    usable = 1.0 - 2.0 * margin
    scale = min(width * usable / max(x1 - x0, 1e-9), height * usable / max(y1 - y0, 1e-9))
    return np.array(
        [
            [scale, 0.0, width / 2.0 - scale * (x0 + x1) / 2.0],
            [0.0, scale, height / 2.0 - scale * (y0 + y1) / 2.0],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )


def build_undistort_maps(
    width: int,
    height: int,
    k1: float,
    source_size: tuple[int, int] | None = None,
    k2: float = 0.0,
    fit_corners=None,
    fit_margin: float = DEFAULT_FIT_MARGIN,
):
    """왜곡 모델(k1, k2)로 cv2.remap에 쓸 좌표 지도(map_x, map_y)를 만든다.

    width, height: 처리 프레임(축소된 크기). 렌즈 모델(카메라 행렬)은 이 크기 기준이다.
    source_size: remap에 실제로 넣을 원본 크기. 처리 크기와 다르면(축소를 함께 할 때)
        지도 좌표를 원본 크기에 맞게 늘려서, 원본에서 바로 '축소 + 왜곡 보정' 결과를 뽑는다.
    fit_corners: 있으면 '매트에 맞춰 확대'(mat_fit_camera_matrix), 없으면 원본의 상하좌우 끝이
        화면 안에 남게(new_camera_matrix_for) 배율을 정한다.
    """
    camera_matrix = camera_matrix_for(width, height)
    dist_coeffs = np.array([k1, k2, 0.0, 0.0, 0.0], dtype=np.float64)
    if fit_corners is not None:
        new_matrix = mat_fit_camera_matrix(width, height, k1, k2, fit_corners, fit_margin)
    else:
        new_matrix = new_camera_matrix_for(width, height, k1, k2)
    # 먼저 실수(float) 지도로 만든다: 결과 화면의 각 픽셀이 '처리 크기 원본'의 어디에서 오는지
    map_x, map_y = cv2.initUndistortRectifyMap(
        camera_matrix, dist_coeffs, None, new_matrix, (width, height), cv2.CV_32FC1
    )
    fold = fold_radius(k1, k2)
    if fold is not None:
        # 접히는 곳보다 바깥의 결과 픽셀은 모델이 성립하지 않아 엉뚱한 곳(화면 안쪽)을 다시 가져온다.
        # 그런 픽셀은 화면 밖(-1)을 가리키게 해서 검게 비운다.
        ys, xs = np.mgrid[0:height, 0:width].astype(np.float64)
        nx = (xs - new_matrix[0, 2]) / new_matrix[0, 0]
        ny = (ys - new_matrix[1, 2]) / new_matrix[1, 1]
        outside = np.hypot(nx, ny) > fold
        map_x[outside] = -1
        map_y[outside] = -1
    if source_size is not None and source_size != (width, height):
        # 처리 크기 좌표 -> 실제 원본 크기 좌표 (예: 0.75배였다면 1/0.75배로 늘림)
        map_x *= source_size[0] / width
        map_y *= source_size[1] / height
    # CV_16SC2 형식(정수 지도)으로 바꾸면 remap이 더 빠르다.
    return cv2.convertMaps(map_x, map_y, cv2.CV_16SC2)
