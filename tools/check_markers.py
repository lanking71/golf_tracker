"""
현장 사진 확인 도구: 켠 사진과 끈 사진(또는 녹화한 영상)에서 흰 점(마커)을 엔진과 같은 방법으로 찾아 본다.

엔진을 켜지 않고 파일만 읽는다. 점마다 찾았는지·중심·크기·둥근 정도·밝기 차이를 보여 주고,
찾은 점에 동그라미를 그린 그림을 저장한다. (초록 = 점으로 인정, 빨강 = 밝아졌지만 점으로 인정하지 않음)

사용법 (프로젝트 폴더에서):
    venv\\Scripts\\python.exe tools\\check_markers.py --on 켠사진.png --off 끈사진.png
        사진은 여러 장씩 줄 수 있다: --on a.png b.png c.png --off d.png e.png
    venv\\Scripts\\python.exe tools\\check_markers.py --video 녹화.mp4
        점을 켜고 끄는 때를 스스로 찾는다. 켠 채로, 끈 채로 각각 1초 이상 가만히 두고 찍어야 한다.
    venv\\Scripts\\python.exe tools\\check_markers.py --video 점1.mp4 점2.mp4 점3.mp4 점4.mp4
        점마다 따로 찍은 영상을 한꺼번에 본다. 카메라를 움직이지 않고 찍은 것이어야 한다. 결과 그림은 하나로 합친다.
    venv\\Scripts\\python.exe tools\\check_markers.py --video 녹화.mp4 --off-time 0-2 --on-time 4-6
        스스로 못 찾을 때: 점이 꺼진 시간과 켜진 시간(초)을 직접 알려 준다.

자주 쓰는 옵션:
    --settings 파일   현장 PC의 config\\settings.json 복사본. 카메라 원본(윈도우 카메라 앱 등)이면 준다.
                      회전·렌즈 보정을 엔진과 똑같이 한 뒤에 찾는다. 엔진 화면을 찍은 파일이면 주지 않는다.
    --out 파일.png    결과 그림을 저장할 위치 (생략하면 입력 파일 옆에 '이름_찾은점.png')
    --size 최소-최대  점 지름의 범위(px). 매트가 화면에 작게 보여 bad_size가 나오면 넓힌다. 예) --size 8-40
"""

import argparse
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # tools 폴더에서 실행해도 src를 찾게

from src.lens import FramePreprocessor  # noqa: E402
from src.marker_finder import Candidate, combine_frames, find_candidates, marker_diameter_range  # noqa: E402

DEFAULT_MAT_WIDTH_MM = 4420.0
# 화면을 4등분한 자리 이름. 그림에는 한글을 쓸 수 없어 영어 약자를 함께 쓴다.
PLACES = {(0, 0): ("왼쪽 위", "LT"), (1, 0): ("오른쪽 위", "RT"), (1, 1): ("오른쪽 아래", "RB"), (0, 1): ("왼쪽 아래", "LB")}
REASONS = {
    "too_dim": "너무 어두움", "bad_shape": "둥글지 않음", "bad_size": "크기가 점과 다름", "ambiguous": "점 같은 곳이 여러 개",
}
# 영상에서 '가만히 있는 구간'을 찾는 기준
SMALL_WIDTH = 640  # 이 폭으로 줄여서 비교한다 (빠르게, 잡티도 줄어든다)
CHANGE_LEVEL = 5.0  # 이만큼 밝기가 달라진 픽셀이
CHANGE_PIXELS = 15  # 이 개수를 넘으면 장면이 바뀐 것
COMPARE_GAP_S = 0.2  # 몇 초 전 사진과 비교할지
MIN_STILL_S = 0.4  # 이보다 짧게 멈춘 구간은 쓰지 않는다
FRAMES_PER_PART = 10  # 구간마다 합칠 사진 수 (엔진과 같다)


class CheckError(Exception):
    """사용자에게 그대로 보여 줄 오류."""


@dataclass
class Report:
    """확인 결과."""

    found: list[Candidate]  # 점으로 인정한 곳
    rejected: list[Candidate]  # 밝아졌지만 인정하지 않은 곳
    picture: np.ndarray  # 결과를 그릴 바탕 사진


def read_image(path) -> np.ndarray:
    """사진을 읽는다 (cv2.imread는 한글 경로를 못 읽어서 직접 읽어 푼다)."""
    try:
        data = np.fromfile(str(path), np.uint8)
    except OSError as error:
        raise CheckError(f"사진을 열 수 없습니다: {path} ({error})") from error
    image = cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
    if image is None:
        raise CheckError(f"사진 파일이 아니거나 깨졌습니다: {path}")
    return image


def write_image(path, image) -> None:
    ok, data = cv2.imencode(".png", image)
    if not ok:
        raise CheckError("결과 그림을 만들 수 없습니다")
    try:
        data.tofile(str(path))
    except OSError as error:
        raise CheckError(f"결과 그림을 저장할 수 없습니다: {path} ({error})") from error


def load_preprocessor(path) -> FramePreprocessor | None:
    """현장 settings.json의 camera 항목으로 엔진과 같은 전처리(회전·축소·렌즈 보정)를 만든다."""
    if path is None:
        return None
    try:
        settings = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        return FramePreprocessor(settings.get("camera", {}))
    except (OSError, ValueError, AttributeError) as error:
        raise CheckError(f"설정 파일을 읽을 수 없습니다: {path} ({error})") from error


# ----------------------------------------------------------------------
# 점 찾기
# ----------------------------------------------------------------------
def _add(candidates: list[Candidate], new: Candidate) -> None:
    """같은 자리의 결과는 하나로 합친다. 점으로 인정된 것을 먼저, 그다음은 더 둥근 것을 남긴다."""
    for index, old in enumerate(candidates):
        reach = max(old.spot.diameter_px, new.spot.diameter_px) / 2
        if math.hypot(old.spot.x - new.spot.x, old.spot.y - new.spot.y) <= reach:
            if (new.reason is None, new.spot.roundness) > (old.reason is None, old.spot.roundness):
                candidates[index] = new
            return
    candidates.append(new)


def check_pictures(pairs, picture, size_range) -> Report:
    """(켠 사진, 끈 사진) 짝마다 점을 찾아 합친다. 사진은 combine_frames()로 합친 흑백이다."""
    candidates: list[Candidate] = []
    for on, off in pairs:
        for candidate in find_candidates(on, [off], size_range):
            _add(candidates, candidate)
    found = [c for c in candidates if c.reason is None]
    return Report(found, [c for c in candidates if c.reason is not None], picture)


def _same_size(frames) -> None:
    if len({frame.shape[:2] for frame in frames}) > 1:
        raise CheckError("사진들의 크기가 서로 다릅니다. 같은 화면을 같은 방법으로 찍은 파일이어야 합니다")


def check_photos(on_paths, off_paths, pre=None, size_range=None, mat_width_mm=DEFAULT_MAT_WIDTH_MM) -> Report:
    prepare = pre.process if pre else (lambda frame: frame)
    on = [prepare(read_image(p)) for p in on_paths]
    off = [prepare(read_image(p)) for p in off_paths]
    _same_size(on + off)
    size_range = size_range or marker_diameter_range(on[0].shape[1], mat_width_mm)
    return check_pictures([(combine_frames(on), combine_frames(off))], on[0].copy(), size_range)


# ----------------------------------------------------------------------
# 영상
# ----------------------------------------------------------------------
def read_video(path):
    """영상의 사진을 (시각(초), 사진)으로 차례로 내준다. 한 장씩만 메모리에 둔다."""
    if not Path(path).is_file():
        raise CheckError(f"영상 파일이 없습니다: {path}")
    capture = cv2.VideoCapture(str(path))
    try:
        if not capture.isOpened():
            raise CheckError(f"영상을 열 수 없습니다 (지원하지 않는 형식이거나 깨진 파일): {path}")
        fps = capture.get(cv2.CAP_PROP_FPS)
        fps = fps if 1 <= fps <= 240 else 30.0
        index = 0
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            yield index / fps, frame
            index += 1
        if index == 0:
            raise CheckError(f"영상에서 사진을 한 장도 읽지 못했습니다: {path}")
    finally:
        capture.release()


def find_still_parts(path) -> list[tuple[float, float]]:
    """영상에서 화면이 가만히 있는 구간 [(시작, 끝)]을 찾는다. 점을 켜거나 끄면 구간이 나뉜다."""
    recent: list[tuple[float, np.ndarray]] = []
    parts, start, last = [], None, 0.0
    for t, frame in read_video(path):
        height, width = frame.shape[:2]
        size = (SMALL_WIDTH, max(1, round(height * SMALL_WIDTH / width))) if width > SMALL_WIDTH else (width, height)
        small = cv2.cvtColor(cv2.resize(frame, size, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        small = cv2.GaussianBlur(small.astype(np.float32), (5, 5), 0)
        while len(recent) > 1 and recent[1][0] <= t - COMPARE_GAP_S + 1e-6:
            recent.pop(0)
        still = False
        if recent and recent[0][0] <= t - COMPARE_GAP_S + 1e-6:
            change = small - recent[0][1]
            change -= float(np.median(change))  # 자동 노출로 화면 전체가 천천히 변하는 것은 뺀다
            still = np.count_nonzero(np.abs(change) > CHANGE_LEVEL) <= CHANGE_PIXELS
        if still and start is None:
            start = t - COMPARE_GAP_S
        elif not still and start is not None:
            parts.append((start, last - COMPARE_GAP_S))
            start = None
        recent.append((t, small))
        last = t
    if start is not None:
        parts.append((start, last))
    return [(a, b) for a, b in parts if b - a >= MIN_STILL_S]


def _collect(path, parts, prepare):
    """구간마다 사진을 고르게 뽑아 합친다. 반환: (합친 흑백 사진 목록, 구간마다 색 사진 한 장)."""
    wanted = [list(np.linspace(a, b, FRAMES_PER_PART)) for a, b in parts]
    grays: list[list[np.ndarray]] = [[] for _ in parts]
    colors: list[np.ndarray | None] = [None] * len(parts)
    for t, frame in read_video(path):
        for index, times in enumerate(wanted):
            if times and t >= times[0] - 1e-6 and t <= parts[index][1] + 1e-6:
                while times and t >= times[0] - 1e-6:
                    times.pop(0)
                ready = prepare(frame)
                grays[index].append(combine_frames([ready]).astype(np.uint8))
                if colors[index] is None:
                    colors[index] = ready.copy()
    for index, frames in enumerate(grays):
        if not frames:
            raise CheckError(f"영상의 {parts[index][0]:g}~{parts[index][1]:g}초에 사진이 없습니다. 영상 길이를 확인하세요")
    return [combine_frames(frames) for frames in grays], colors


def check_video(path, pre=None, size_range=None, mat_width_mm=DEFAULT_MAT_WIDTH_MM, on_time=None, off_time=None) -> Report:
    prepare = pre.process if pre else (lambda frame: frame)
    if on_time and off_time:
        combined, colors = _collect(path, [on_time, off_time], prepare)
        pairs, picture = [(combined[0], combined[1])], colors[0]
    else:
        parts = find_still_parts(path)
        if len(parts) < 2:
            raise CheckError(
                "영상에서 점이 켜지고 꺼지는 때를 찾지 못했습니다. 켠 채로·끈 채로 1초 이상 가만히 두고 찍었는지 보고, "
                "그래도 안 되면 --off-time 0-2 --on-time 4-6 처럼 시간을 알려 주세요"
            )
        print("가만히 있는 구간(초): " + ", ".join(f"{a:.1f}~{b:.1f}" for a, b in parts))
        combined, colors = _collect(path, parts, prepare)
        # 이웃한 두 구간을 서로 비교한다. 어느 쪽이 켠 것인지 모르므로 양쪽으로 해 본다 (꺼진 쪽은 밝아진 곳이 없다)
        pairs = [pair for a, b in zip(combined, combined[1:]) for pair in ((a, b), (b, a))]
        picture = max(zip(combined, colors), key=lambda item: float(item[0].mean()))[1]
    size_range = size_range or marker_diameter_range(picture.shape[1], mat_width_mm)
    return check_pictures(pairs, picture, size_range)


def merge_reports(reports: list[Report]) -> Report:
    """영상마다 나온 결과를 하나로 합친다. 바탕 그림은 픽셀마다 가장 밝은 값이라, 따로 켠 점이 모두 보인다."""
    _same_size([report.picture for report in reports])
    merged: list[Candidate] = []
    for report in reports:
        for candidate in report.found + report.rejected:
            _add(merged, candidate)
    picture = np.maximum.reduce([report.picture for report in reports])
    return Report([c for c in merged if c.reason is None], [c for c in merged if c.reason is not None], picture)


def check_videos(paths, pre=None, size_range=None, mat_width_mm=DEFAULT_MAT_WIDTH_MM, on_time=None, off_time=None):
    """영상 여러 개를 하나씩 확인한다. 반환: (합친 결과 또는 None, 읽지 못한 영상 수)

    하나가 잘못돼도 나머지는 계속 확인한다.
    """
    reports = []
    for path in paths:
        if len(paths) > 1:
            print(f"--- {Path(path).name}")
        try:
            report = check_video(path, pre, size_range, mat_width_mm, on_time, off_time)
        except CheckError as error:
            print(f"오류: {error}")
            continue
        if len(paths) > 1:
            for c in report.found:
                print(f"찾은 점 [{_place(c.spot, report.picture.shape)[0]}]: {_values(c.spot)}")
            if not report.found:
                print("점을 찾지 못했습니다")
        reports.append(report)
    if len(paths) > 1 and reports:
        print("--- 모두 합친 결과")
    return (merge_reports(reports) if reports else None), len(paths) - len(reports)


# ----------------------------------------------------------------------
# 결과 보여 주기
# ----------------------------------------------------------------------
def _place(spot, shape) -> tuple[str, str]:
    return PLACES[(int(spot.x >= shape[1] / 2), int(spot.y >= shape[0] / 2))]


def _values(spot) -> str:
    return (
        f"중심 ({spot.x:.2f}, {spot.y:.2f})px, 크기 {spot.diameter_px:.1f}px, "
        f"둥근 정도 {spot.roundness:.2f}, 밝기 차이 {spot.contrast:.0f}"
    )


def report_lines(report: Report) -> list[str]:
    """화면에 보여 줄 문장들. 게임의 점 번호는 알 수 없으므로 화면 위치로 부른다."""
    lines = []
    for name, _short in PLACES.values():
        spots = [c.spot for c in report.found if _place(c.spot, report.picture.shape)[0] == name]
        if not spots:
            lines.append(f"[{name}] 못 찾음")
        for spot in spots:
            note = "" if spot.is_round else "  <- 둥글지 않음: 일부가 잘렸는지 확인"
            lines.append(f"[{name}] 찾음: {_values(spot)}{note}")
        if len(spots) > 1:
            lines.append(f"[{name}] 주의: 점 같은 곳이 {len(spots)}개입니다. 이대로면 엔진은 '여러 개'라며 거절할 수 있습니다")
    lines.append(f"점으로 인정한 곳 {len(report.found)}개, 인정하지 않은 밝은 곳 {len(report.rejected)}개")
    # 인정하지 않은 곳은 크기순으로 몇 개만 (잡티까지 모두 보여 주면 읽기 어렵다)
    for c in sorted(report.rejected, key=lambda c: -c.spot.diameter_px)[:8]:
        lines.append(f"  - {REASONS.get(c.reason, c.reason)}: {_values(c.spot)}")
    return lines


def draw_report(report: Report) -> np.ndarray:
    """찾은 점은 초록 동그라미와 중심 십자, 인정하지 않은 곳은 빨간 동그라미."""
    picture = report.picture.copy()
    for candidates, color in ((report.rejected, (0, 0, 255)), (report.found, (0, 255, 0))):
        for c in candidates:
            x, y = int(round(c.spot.x)), int(round(c.spot.y))
            radius = int(round(c.spot.diameter_px / 2)) + 6
            cv2.circle(picture, (x, y), radius, color, 2, cv2.LINE_AA)
            if c.reason is None:
                cv2.drawMarker(picture, (x, y), (0, 0, 255), cv2.MARKER_CROSS, 9, 1)
            label = _place(c.spot, picture.shape)[1] if c.reason is None else c.reason
            cv2.putText(
                picture, label, (x + radius + 4, y - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2, cv2.LINE_AA
            )
    return picture


def _span(text: str) -> tuple[float, float]:
    """'2-4.5' -> (2.0, 4.5)"""
    try:
        a, b = (float(part) for part in text.split("-"))
    except ValueError:
        raise argparse.ArgumentTypeError(f"'2-4'처럼 써 주세요: {text}") from None
    if not (0 <= a < b < math.inf):
        raise argparse.ArgumentTypeError(f"앞의 값이 뒤의 값보다 작아야 합니다: {text}")
    return a, b


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="켠 사진과 끈 사진(또는 영상)에서 흰 점을 찾아 봅니다.",
        epilog="자세한 사용법은 이 파일의 맨 위 설명에 있습니다.",
    )
    parser.add_argument("--on", nargs="+", metavar="사진", help="점을 켠 사진")
    parser.add_argument("--off", nargs="+", metavar="사진", help="점을 끈 사진")
    parser.add_argument("--video", nargs="+", metavar="영상", help="점을 켜고 끄는 것을 찍은 영상 (mp4, avi 등, 여러 개 가능)")
    parser.add_argument("--on-time", type=_span, metavar="초-초", help="영상에서 점이 켜진 시간")
    parser.add_argument("--off-time", type=_span, metavar="초-초", help="영상에서 점이 꺼진 시간")
    parser.add_argument("--settings", metavar="파일", help="현장 settings.json (카메라 원본일 때만)")
    parser.add_argument("--mat-width", type=float, default=DEFAULT_MAT_WIDTH_MM, metavar="mm", help="매트 가로 (기본 4420)")
    parser.add_argument("--size", type=_span, metavar="최소-최대", help="점 지름의 범위(px)")
    parser.add_argument("--out", metavar="그림", help="결과 그림을 저장할 png 파일")
    args = parser.parse_args(argv)
    if bool(args.video) == bool(args.on or args.off):
        parser.error("--video만, 또는 --on과 --off를 함께 주세요")
    if not args.video and not (args.on and args.off):
        parser.error("--on과 --off를 둘 다 주세요")
    if bool(args.on_time) != bool(args.off_time) or (args.on_time and not args.video):
        parser.error("--on-time과 --off-time은 --video와 함께, 둘 다 주세요")
    if args.mat_width <= 0:
        parser.error("--mat-width는 0보다 커야 합니다")

    inputs = args.video if args.video else args.on + args.off
    source = Path(inputs[0])
    out = Path(args.out) if args.out else source.with_name(source.stem + "_찾은점.png")
    try:
        if out.resolve() in [Path(p).resolve() for p in inputs]:
            raise CheckError("결과 그림의 이름이 입력 파일과 같습니다. --out을 바꿔 주세요")
        pre = load_preprocessor(args.settings)
        failed = 0
        if args.video:
            report, failed = check_videos(
                args.video, pre, args.size, args.mat_width, args.on_time, args.off_time
            )
            if report is None:
                return 1  # 이유는 영상마다 이미 보여 주었다
        else:
            report = check_photos(args.on, args.off, pre, args.size, args.mat_width)
        for line in report_lines(report):
            print(line)
        write_image(out, draw_report(report))
    except CheckError as error:
        print(f"오류: {error}")
        return 1
    print(f"결과 그림: {out.resolve()}")
    if failed:
        print(f"주의: 읽지 못한 영상이 {failed}개 있습니다. 위의 '오류' 줄을 보세요")
    return 1 if failed else 0


if __name__ == "__main__":
    # 한글이 깨지지 않게, 그리고 출력할 수 없는 글자 때문에 멈추지 않게
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    sys.exit(main())
