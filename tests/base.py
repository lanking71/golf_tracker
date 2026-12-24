"""
엔진 테스트의 공통 준비 코드 (여러 테스트 파일이 함께 쓴다).

EngineTestCase는 테스트마다
- 임시 폴더에 테스트 전용 설정을 만들고 (사용자의 config/settings.json은 건드리지 않는다)
- 가짜 카메라로 VisionEngine을 만들고
- 엔진이 보내는 시그널을 모아 둔다.
"""

import logging
import os
import shutil
import tempfile
import unittest
from collections import deque

# 27단계: 화면(위젯) 테스트도 함께 돌리므로 QCoreApplication 대신 QApplication을 만든다.
# 실제 창을 띄우지 않도록 'offscreen'(화면 없는) 방식으로 그린다. QApplication은 반드시
# 다른 Qt 객체보다 먼저 하나만 만들어야 해서, 모든 테스트가 쓰는 이 파일에서 만든다.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402  (환경 변수를 먼저 정해야 해서 import가 아래에 있다)

from src.engine import VisionEngine
from tests.fake_camera import FakeCamera, make_test_settings

# Qt 객체(시그널·타이머·TCP 서버)를 만들려면 Qt 애플리케이션이 하나 있어야 한다.
qt_app = QApplication.instance() or QApplication([])

# 테스트 중에는 로그를 어디에도 출력하지 않는다. (핸들러가 하나도 없으면 파이썬이 경고 이상의
# 로그를 콘솔에 마구 찍기 때문에, 아무것도 안 하는 핸들러를 붙여 둔다. 로그 내용을 확인하는
# 테스트는 assertLogs를 쓰면 된다.)
logging.getLogger().addHandler(logging.NullHandler())


# 처리 결과(사진 포함, 한 장에 약 2.8MB)를 최근 몇 장까지 남길지. 전부 모으면 테스트 파일 하나가 메모리를
# 7GB까지 써서, 여러 개를 함께 돌릴 때 메모리 부족으로 엉뚱한 테스트가 실패했다 (2026-12-24).
RECENT_FRAMES = 10


class EngineTestCase(unittest.TestCase):
    """엔진 테스트의 공통 준비: 임시 설정 + 가짜 카메라 + 시그널 기록."""

    # 하위 클래스가 설정의 일부를 바꾸고 싶을 때 채운다 (예: {"protocol": {...}})
    settings_overrides: dict = {}

    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()
        self.settings_patch = make_test_settings(self.tmp_dir, **self.settings_overrides)
        self.settings_patch.start()

        self.camera = FakeCamera()
        self.engine = VisionEngine(camera=self.camera)
        # 테스트의 가짜 시계는 0.05초씩만 흐르므로, 실제 1초 재연결 간격을 쓰면 재시도가
        # 안 일어난다. 기본은 매번 시도하게 하고, 간격을 시험하는 테스트만 값을 바꾼다.
        self.engine.camera_retry_interval = 0

        # 엔진이 보내는 시그널을 모아 둔다
        self.frames = deque(maxlen=RECENT_FRAMES)  # 최근 결과만 남긴다 (오래된 것부터 자동으로 버려진다)
        self.finished = []
        self.trajectory_updates = []
        self.camera_lost = []
        self.engine.frame_processed.connect(self.frames.append)
        self.engine.tracking_finished.connect(self.finished.append)
        self.engine.trajectory_updated.connect(lambda: self.trajectory_updates.append(1))
        self.engine.camera_unavailable.connect(lambda: self.camera_lost.append(1))

        self.clock = 100.0  # 테스트용 가짜 시계 (초)

    def tearDown(self):
        self.engine.shutdown()
        self.settings_patch.stop()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def step(self, ball=None, dt=0.05):
        """공 위치를 정하고(ball 생략 시 그대로) 시계를 dt초 흘린 뒤 프레임 1장을 처리한다.

        공을 화면에서 없애려면 step() 전에 self.camera.ball = None 으로 직접 지정한다.
        """
        if ball is not None:
            self.camera.ball = ball
        self.clock += dt
        self.engine.process_frame(now=self.clock)
