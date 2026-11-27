"""
카메라 모드 확인 도구 (29단계).

카메라를 해상도별로 하나씩 열어 보고 아래 표를 출력한다.
  - 요청한 해상도 -> 카메라가 실제로 적용한 해상도
  - 실측 FPS (사진을 실제로 받아 보며 잰 값. 드라이버가 알려 주는 값은 믿을 수 없어서 직접 잰다)
  - 녹색 매트가 화면에서 차지하는 폭(px)과 1px당 mm
    (매트 폭 mm은 config/settings.json의 calibration.mat_width_mm. 녹색 덩어리 전체를 재므로 대략값)

카메라를 새 기종으로 바꿨을 때, 어떤 해상도가 '촘촘함'과 'FPS' 사이에서 가장 좋은지
고르는 데 쓴다. 퍼팅 추적은 FPS가 더 중요하다 (docs/29단계_계획서.md 참고).

실행 방법 (볼 트래커가 꺼져 있어야 한다 - 카메라는 한 프로그램만 쓸 수 있다):
    venv\\Scripts\\python tools\\camera_modes.py
    venv\\Scripts\\python tools\\camera_modes.py --index 1 --frames 60
"""

import argparse
import sys
import time
from pathlib import Path

import cv2
import numpy as np

# tools 폴더에서 실행해도 src 모듈을 찾을 수 있게 프로젝트 폴더를 경로에 넣는다
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import load_settings  # noqa: E402

# 시험해 볼 해상도 목록 (흔한 USB 카메라 해상도). 지원하지 않으면 카메라가 가까운 값으로 바꾼다.
CANDIDATES = [
    (640, 480),
    (1280, 720),
    (1280, 960),
    (1600, 1200),
    (1920, 1080),
    (2048, 1536),
    (2560, 1440),
    (2592, 1944),
    (3840, 2160),
]
# 카메라가 켜진 직후 몇 장은 노출이 자리 잡기 전이라 버린다
WARMUP_FRAMES = 10


def open_camera(index: int, width: int, height: int, use_mjpg: bool):
    """src/camera.py와 같은 방식(열 때 FOURCC·해상도를 한 번에 전달)으로 카메라를 연다."""
    params = []
    if use_mjpg:
        params += [cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG")]
    params += [cv2.CAP_PROP_FRAME_WIDTH, width, cv2.CAP_PROP_FRAME_HEIGHT, height, cv2.CAP_PROP_FPS, 60]
    return cv2.VideoCapture(index, cv2.CAP_DSHOW, params)


def measure_fps(capture, frames: int):
    """사진 frames장을 받는 데 걸린 시간으로 FPS를 잰다. 마지막 사진도 돌려준다."""
    for _ in range(WARMUP_FRAMES):
        capture.read()
    got = 0
    last = None
    started = time.perf_counter()
    for _ in range(frames):
        ok, frame = capture.read()
        if ok:
            got += 1
            last = frame
    elapsed = time.perf_counter() - started
    return (got / elapsed if elapsed > 0 else 0.0), last


def mat_width_px(frame, hsv_lower, hsv_upper):
    """가장 큰 녹색 덩어리(매트)의 폭(px)과 화면 폭 대비 위치(왼쪽, 오른쪽 비율)."""
    if frame is None:
        return None
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, np.array(hsv_lower), np.array(hsv_upper))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    x, _, w, _ = cv2.boundingRect(max(contours, key=cv2.contourArea))
    width = frame.shape[1]
    return w, x / width, (x + w) / width


def main() -> int:
    parser = argparse.ArgumentParser(description="카메라 해상도별 실측 FPS·매트 크기 확인")
    parser.add_argument("--index", type=int, default=0, help="카메라 번호 (기본 0)")
    parser.add_argument("--frames", type=int, default=40, help="FPS를 잴 때 받을 사진 수 (기본 40)")
    parser.add_argument("--yuy2", action="store_true", help="MJPG 대신 카메라 기본 방식으로 연다")
    args = parser.parse_args()

    calibration = load_settings().get("calibration", {})
    mat_mm = float(calibration.get("mat_width_mm", 4500))
    hsv_lower = calibration.get("mat_hsv_lower", [35, 40, 40])
    hsv_upper = calibration.get("mat_hsv_upper", [85, 255, 255])

    print(f"카메라 {args.index}번, 방식 {'기본' if args.yuy2 else 'MJPG'}, 매트 폭 {mat_mm:.0f}mm 기준")
    print(f"{'요청':>11} -> {'실제':>11} | {'실측 FPS':>8} | {'매트 폭(px)':>10} | {'mm/px':>6} | 매트 위치(폭 대비)")
    print("-" * 80)
    seen = set()
    for width, height in CANDIDATES:
        capture = open_camera(args.index, width, height, not args.yuy2)
        if not capture.isOpened():
            print("카메라를 열 수 없습니다. 볼 트래커가 켜져 있으면 끄고 다시 실행하세요.")
            return 1
        actual = (int(capture.get(cv2.CAP_PROP_FRAME_WIDTH)), int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT)))
        if actual in seen:
            # 지원하지 않는 해상도라 이미 잰 해상도로 바뀐 경우는 건너뛴다
            capture.release()
            print(f"{width:>5}x{height:<5} -> {actual[0]:>5}x{actual[1]:<5} | (이미 잰 해상도로 바뀜)")
            continue
        seen.add(actual)
        fps, frame = measure_fps(capture, args.frames)
        capture.release()
        mat = mat_width_px(frame, hsv_lower, hsv_upper)
        if mat is None:
            mat_text = f"{'-':>10} | {'-':>6} | 매트를 못 찾음"
        else:
            mat_text = f"{mat[0]:>10} | {mat_mm / mat[0]:>6.2f} | {mat[1] * 100:.1f}% ~ {mat[2] * 100:.1f}%"
        print(f"{width:>5}x{height:<5} -> {actual[0]:>5}x{actual[1]:<5} | {fps:>8.1f} | {mat_text}")

    print()
    print("고르는 법: 실측 FPS가 55 이상인 해상도 중 mm/px가 가장 작은 것 (퍼팅 추적은 FPS가 더 중요).")
    print("고른 값은 config/settings.json의 camera.width / camera.height에 넣는다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
