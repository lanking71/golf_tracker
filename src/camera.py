"""
카메라 입력을 담당하는 모듈.

OpenCV VideoCapture로 USB 카메라 영상을 받아온다.
카메라가 연결되지 않았거나 끊겼을 때 예외를 던지지 않고,
open()/read_frame()이 그냥 실패(False/None)를 반환하도록 만들어서
UI 쪽에서 안내 문구를 보여줄 수 있게 한다.

해상도·FPS·MJPG 사용 여부·회전 각도는 config/settings.json에서
읽어온다. 카메라 기종이 바뀌거나 카메라가 옆으로/거꾸로 설치돼도,
이 파일이 아니라 config/settings.json 값만 바꾸면 된다.

22단계부터 이 파일은 카메라에서 '원본 그대로'의 프레임만 읽어 온다.
회전(rotate) -> 처리용 축소(process_scale) -> 렌즈 왜곡 보정(undistort_k1)은
src/lens.py의 FramePreprocessor가 한 곳에서 차례로 처리한다 (엔진이 읽은 직후 적용).
그래서 검출·궤적·시작점·캘리브레이션 등 이후 모든 코드는 그 '전처리된 프레임'
기준의 좌표를 쓴다.

29단계: 카메라 읽기 전용 스레드 (camera.threaded, 기본 켬)
- 예전에는 엔진이 한 줄(메인 스레드)에서 "카메라 사진 기다리기 -> 처리 -> 화면 그리기"를
  차례로 했다. 처리·그리기를 하는 동안 카메라가 보낸 사진을 놓쳐서, 카메라는 초당 약 57장을
  보내는데 엔진은 약 45장만 처리했다.
- 이제는 읽기 스레드(_FrameReader)가 쉬지 않고 사진을 받아 '가장 최근 사진 1장'만 보관한다.
  엔진은 준비되면 그 사진을 가져간다. 처리 중에 도착한 사진은 기다리지 않고 바로 가져갈 수 있다.
- 사진을 받은 시각(last_frame_time)도 같이 기록한다. 엔진은 이 시각으로 공 속도를 계산해서,
  "사진을 기다리기 전에 찍은 시각"을 쓰던 예전보다 시간이 정확하다.
"""

import logging
import threading
import time

import cv2
import numpy as np

from src.config import load_settings
from src.lens import DEFAULT_PROCESS_SCALE, DEFAULT_UNDISTORT_K1

logger = logging.getLogger("camera")

# config/settings.json에 "camera" 항목이 없거나 일부 값이 빠져 있을 때 쓸 기본값.
# 1920x1080 @ 60fps 요청 (29단계, 새 글로벌 셔터 카메라 실측):
#   - 이 카메라는 모든 해상도에서 가로 화각이 같고, 16:9는 4:3 센서의 위아래만 잘라낸 것이다.
#     그래서 해상도를 올려도 더 넓게 보이지 않고 촘촘해질 뿐이다.
#   - MJPG 실측 FPS: 1920x1080 약 57, 2560x1440 약 32, 최대 2592x1944 약 22.
#     퍼팅 추적은 FPS가 더 중요해서 1920x1080을 쓴다. (tools/camera_modes.py로 다시 잴 수 있다)
# fps 0 = 카메라 기본값을 그대로 쓴다. 60은 '요청'일 뿐이고 실제 값은 드라이버가 맞춘다.
# process_scale·undistort_k1은 src/lens.py(전처리)가 쓰는 값이다.
# threaded: True면 읽기 전용 스레드로 카메라를 읽는다 (29단계, 위 설명 참고).
DEFAULT_CAMERA_SETTINGS = {
    "width": 1920,
    "height": 1080,
    "fps": 60,
    "use_mjpg": True,
    "rotate": 0,
    "process_scale": DEFAULT_PROCESS_SCALE,
    "undistort_k1": DEFAULT_UNDISTORT_K1,
    "threaded": True,
}

# 읽기 스레드 관련 시간 값
# - 연속으로 이만큼 읽기에 실패하면 카메라가 끊긴 것으로 본다 (USB를 뽑으면 read()가 계속 실패한다)
READ_FAIL_LIMIT = 5
# - 읽기에 실패했을 때 다시 시도하기 전에 쉬는 시간(초). 실패가 CPU를 100% 쓰며 돌지 않게 한다.
READ_FAIL_PAUSE_S = 0.02
# - 엔진이 새 사진을 기다리는 최대 시간(초). 이 시간 안에 사진이 안 오면 끊긴 것으로 본다.
#   첫 사진은 카메라가 켜지는 데 1초쯤 걸려서(현장 로그) 더 길게 기다린다.
FRAME_WAIT_TIMEOUT_S = 1.0
FIRST_FRAME_WAIT_TIMEOUT_S = 3.0
# - 종료할 때 읽기 스레드가 끝나기를 기다리는 최대 시간(초)
READER_STOP_TIMEOUT_S = 1.0


class _FrameReader:
    """카메라 읽기 전용 스레드. 가장 최근 사진 1장과 받은 시각만 보관한다.

    사용 방법 (Camera가 쓴다):
        reader = _FrameReader(capture); reader.start()
        result = reader.take(timeout)   # (사진, 받은 시각) 또는 None
        reader.stop()

    여러 스레드가 같은 값을 만지므로 threading.Condition(잠금 + 알림)으로 보호한다.
    - 읽기 스레드: 새 사진을 넣고 notify_all()로 "새 사진 왔다"고 알린다.
    - 엔진(메인 스레드): take()에서 새 사진이 올 때까지 wait_for()로 기다린다.
    """

    def __init__(self, capture):
        self._capture = capture
        self._cond = threading.Condition()
        self._frame: np.ndarray | None = None
        self._frame_time = 0.0
        self._seq = 0  # 지금까지 받은 사진 번호 (1, 2, 3, ...)
        self._taken_seq = 0  # 엔진이 마지막으로 가져간 사진 번호
        self._failed = False  # 읽기 실패가 계속돼서 끊긴 것으로 판정했는지
        self._stop_requested = False
        # 통계 (take_stats가 읽고 비운다)
        self._received = 0  # 카메라에서 받은 사진 수
        self._dropped = 0  # 엔진이 가져가기 전에 새 사진으로 덮어쓴(놓친) 수
        self._thread = threading.Thread(target=self._run, name="camera-reader", daemon=True)

    def start(self) -> None:
        self._thread.start()

    @property
    def failed(self) -> bool:
        with self._cond:
            return self._failed

    def _run(self) -> None:
        """스레드 본체: 멈추라고 할 때까지 카메라에서 사진을 계속 읽는다."""
        fails = 0
        while True:
            with self._cond:
                if self._stop_requested:
                    return
            try:
                ok, frame = self._capture.read()
            except Exception:  # 드라이버 오류 등. 스레드가 조용히 죽지 않게 실패로 센다
                logger.exception("카메라 읽기 중 오류")
                ok, frame = False, None
            received_at = time.time()  # 사진을 받은 시각 (엔진이 속도 계산에 쓴다)

            if not ok or frame is None:
                fails += 1
                if fails >= READ_FAIL_LIMIT:
                    with self._cond:
                        self._failed = True
                        self._cond.notify_all()  # 기다리던 엔진을 깨워서 '끊김'을 알게 한다
                    logger.warning("카메라 읽기가 %d번 연속 실패 - 끊긴 것으로 봅니다", fails)
                    return
                time.sleep(READ_FAIL_PAUSE_S)
                continue

            fails = 0
            with self._cond:
                if self._seq > self._taken_seq:
                    # 엔진이 아직 안 가져간 사진을 새 사진으로 덮어쓴다 = 그 사진은 놓친 것
                    self._dropped += 1
                self._frame = frame
                self._frame_time = received_at
                self._seq += 1
                self._received += 1
                self._cond.notify_all()

    def take(self, timeout: float):
        """아직 안 가져간 새 사진을 돌려준다: (사진, 받은 시각).

        새 사진이 이미 있으면 기다리지 않고 바로 돌려준다. 없으면 timeout초까지 기다린다.
        끊겼거나 시간 안에 사진이 안 오면 None.
        """
        with self._cond:
            self._cond.wait_for(
                lambda: self._seq > self._taken_seq or self._failed or self._stop_requested, timeout
            )
            if self._seq > self._taken_seq:
                # 끊기기 직전에 받은 사진이 남아 있으면 그것부터 준다 (다음 호출에서 None)
                self._taken_seq = self._seq
                return self._frame, self._frame_time
            return None

    def take_stats(self) -> dict:
        """지난 호출 이후 받은 사진 수·놓친 사진 수를 돌려주고 0으로 비운다."""
        with self._cond:
            stats = {"received": self._received, "dropped": self._dropped}
            self._received = 0
            self._dropped = 0
        return stats

    def stop(self) -> bool:
        """스레드를 멈추고 끝날 때까지 기다린다. 제시간에 끝났으면 True."""
        with self._cond:
            self._stop_requested = True
            self._cond.notify_all()
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(READER_STOP_TIMEOUT_S)
        return not self._thread.is_alive()


class Camera:
    """USB 카메라를 열고 프레임을 읽어오는 클래스."""

    def __init__(self, camera_index: int = 0, settings: dict | None = None):
        self._camera_index = camera_index
        self._capture: cv2.VideoCapture | None = None
        self._reader: _FrameReader | None = None
        # 첫 사진을 아직 안 받았는지 (첫 사진은 더 오래 기다린다)
        self._waiting_first_frame = True
        # 마지막으로 돌려준 사진을 받은 시각 (time.time() 기준). 엔진이 속도 계산 시각으로 쓴다.
        self.last_frame_time: float | None = None
        # 마지막으로 열기·읽기에 실패한 이유 (엔진이 로그에 남긴다). 실패한 적이 없으면 None
        self.last_error: str | None = None

        # settings를 직접 넘기지 않으면 config/settings.json에서 읽는다.
        loaded = settings if settings is not None else load_settings().get("camera", {})
        self._settings = {**DEFAULT_CAMERA_SETTINGS, **loaded}

    @property
    def settings(self) -> dict:
        """기본값과 합친 camera 설정 (엔진이 전처리기(FramePreprocessor)를 만들 때 쓴다)."""
        return dict(self._settings)

    @property
    def threaded(self) -> bool:
        """읽기 전용 스레드를 쓰는지 (camera.threaded)."""
        return bool(self._settings.get("threaded", True))

    def open(self) -> bool:
        """카메라를 연다. 성공하면 True, 실패하면 False를 반환한다."""
        params = self._build_open_params()
        # Windows에서는 CAP_DSHOW를 쓰면 카메라가 없을 때 더 빨리 실패한다.
        capture = cv2.VideoCapture(self._camera_index, cv2.CAP_DSHOW, params)
        if not capture.isOpened():
            capture.release()
            # OpenCV는 실패했다는 것만 알려 주고 자세한 원인은 주지 않는다
            self.last_error = (
                f"카메라 {self._camera_index}번 장치를 열 수 없음 (연결이 안 됐거나 다른 프로그램이 사용 중일 수 있음)"
            )
            return False

        self._capture = capture
        self._waiting_first_frame = True
        self.last_frame_time = None
        self._print_applied_settings(capture)
        if self.threaded:
            self._reader = _FrameReader(capture)
            self._reader.start()
        return True

    def _build_open_params(self) -> list:
        """VideoCapture.open()에 한 번에 넘길 (속성, 값) 쌍 목록을 만든다.

        카메라를 먼저 기본(YUY2) 모드로 연 뒤 set()으로 MJPG를 요청하면,
        DirectShow가 이미 잡은 영상 모드를 다시 협상하지 않아서 계속
        YUY2로 남고 대역폭 부족으로 FPS가 크게 떨어지는 문제가 있었다.
        그래서 open() 호출 시점에 FOURCC(MJPG)·해상도·FPS를 함께
        전달해야 처음부터 고속 MJPEG 모드로 연결된다.
        """
        params: list = []

        if self._settings.get("use_mjpg", True):
            fourcc = cv2.VideoWriter_fourcc(*"MJPG")
            params += [cv2.CAP_PROP_FOURCC, fourcc]

        width = self._settings.get("width")
        height = self._settings.get("height")
        if width:
            params += [cv2.CAP_PROP_FRAME_WIDTH, width]
        if height:
            params += [cv2.CAP_PROP_FRAME_HEIGHT, height]

        fps = self._settings.get("fps")
        if fps:
            params += [cv2.CAP_PROP_FPS, fps]

        return params

    def _print_applied_settings(self, capture: cv2.VideoCapture) -> None:
        """카메라가 실제로 받아들인 해상도·FOURCC·FPS를 터미널에 출력한다.

        요청한 값(config/settings.json)과 실제 적용된 값이 다를 수 있어서
        (카메라가 해당 스펙을 지원하지 않으면 드라이버가 다른 값으로 맞춘다)
        반드시 실제 값을 다시 읽어서 보여준다.
        """
        actual_width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        actual_height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        actual_fps = capture.get(cv2.CAP_PROP_FPS)
        # 일부 카메라/드라이버는 이 속성을 지원하지 않아 -1을 돌려준다.
        # 그럴 때는 화면 상단 FPS 배지(실측값)를 참고하라고 안내한다.
        fps_text = f"{actual_fps:.1f}" if actual_fps > 0 else "드라이버 미보고 (화면 FPS 배지 참고)"
        fourcc_code = int(capture.get(cv2.CAP_PROP_FOURCC))
        fourcc_text = "".join(chr((fourcc_code >> (8 * i)) & 0xFF) for i in range(4))
        rotate_degrees = self._settings.get("rotate", 0)
        logger.info(
            "카메라 연결됨 - 적용된 설정 -> 해상도: %sx%s, FOURCC: %s, FPS: %s, 회전: %s도, 읽기 스레드: %s",
            actual_width,
            actual_height,
            fourcc_text,
            fps_text,
            rotate_degrees,
            "켬" if self.threaded else "끔",
        )

    def is_opened(self) -> bool:
        """카메라가 열려 있고, (읽기 스레드를 쓰면) 스레드가 끊김을 알리지 않았는지."""
        if self._capture is None or not self._capture.isOpened():
            return False
        return not (self._reader is not None and self._reader.failed)

    def read_frame(self) -> np.ndarray | None:
        """프레임 한 장을 읽는다. 카메라가 없거나 읽기에 실패하면 None.

        카메라가 보낸 원본 그대로 돌려준다. 회전·축소·왜곡 보정은 엔진이
        src/lens.py의 FramePreprocessor로 한다.

        읽기 스레드를 쓰면: 처리 중에 이미 도착한 새 사진이 있으면 바로 주고,
        없으면 다음 사진이 올 때까지(최대 FRAME_WAIT_TIMEOUT_S초) 기다린다.
        None은 예전과 똑같이 '끊김'이라는 뜻이다 (엔진은 장치를 반납하고 다시 연결한다).
        받은 시각은 last_frame_time에 남긴다.
        """
        if self._capture is None:
            return None

        if self._reader is not None:
            timeout = FIRST_FRAME_WAIT_TIMEOUT_S if self._waiting_first_frame else FRAME_WAIT_TIMEOUT_S
            result = self._reader.take(timeout)
            if result is None:
                self.last_error = self._read_error_text(timeout)
                return None
            frame, received_at = result
        else:
            if not self._capture.isOpened():
                self.last_error = "카메라 장치가 닫혀 있음"
                return None
            ok, frame = self._capture.read()
            received_at = time.time()
            if not ok:
                self.last_error = self._read_error_text(None)
                return None

        self._waiting_first_frame = False
        self.last_frame_time = received_at
        return frame

    def _read_error_text(self, timeout: float | None) -> str:
        """사진을 못 받은 이유를 로그용 문구로 만든다. timeout: 기다린 시간(초), 기다리지 않았으면 None."""
        if self._waiting_first_frame:
            where = "카메라는 열렸지만 첫 사진이 오지 않음"
        else:
            where = "사용 중에 사진이 끊김"
        if timeout is None or (self._reader is not None and self._reader.failed):
            return f"{where} (읽기 실패)"
        return f"{where} ({timeout:.0f}초 기다림)"

    def take_stats(self) -> dict | None:
        """읽기 스레드 통계(받은 사진 수, 놓친 사진 수)를 돌려주고 비운다. 스레드가 없으면 None."""
        if self._reader is None:
            return None
        return self._reader.take_stats()

    def release(self) -> None:
        """카메라 장치를 반납한다. 읽기 스레드를 먼저 멈춘 뒤 장치를 닫는다."""
        if self._reader is not None:
            if not self._reader.stop():
                logger.warning("카메라 읽기 스레드가 제시간에 끝나지 않았습니다 - 장치를 그대로 닫습니다")
            self._reader = None
        if self._capture is not None:
            self._capture.release()
            self._capture = None
