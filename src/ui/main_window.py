"""
볼 트래커 - 설정·확인용 메인 창

17단계부터 이 창은 "엔진(src/engine.py)을 들여다보는 화면"일 뿐이다.
카메라 읽기·공 검출·추적·저장·앱 통신은 모두 VisionEngine이 하고, 이 창은
엔진이 보내는 시그널(frame_processed 등)을 받아 그리기만 하며, 버튼은 엔진
메서드를 호출한다. 화면 없이 엔진만 돌릴 때(python main.py)는 이 창이 필요 없다.
화면과 함께 실행하려면 python main.py --ui 로 시작한다.

- 왼쪽 위: 실시간 카메라 화면
  - CALIBRATING 상태에서는 화면을 클릭해 매트 네 모서리를
    좌상단->우상단->우하단->좌하단 순서로 지정한다. 클릭한 점은
    골드 번호(1~4)로 표시된다. 4점을 다 찍으면 원근 변환 행렬을
    만들어 config/settings.json에 저장한다 (src.calibration 담당).
    '캘리브레이션' 버튼을 다시 누르면 지금까지 찍은 점을 지우고
    '다시 지정'할 수 있다.
  - 캘리브레이션이 됐으면 매트 영역을 얇은 골드 선으로 계속 표시한다.
  - 지금 검출된 공: 흰 원 + 빨간 중심점 (단, 캘리브레이션됐고
    필터가 켜져 있으면 매트 영역 밖 검출은 무시한다 -
    config/settings.json의 calibration.filter_outside_mat)
  - 등록된 시작점(있으면): 골드 십자가 + 링, 계속 표시됨
- 왼쪽 아래: 궤적 결과 화면. TRACKING 중 기록된 궤적을 실시간으로
  그린다 - 시작점은 골드 점, 정지 위치는 골드 링, 이동 경로는
  라임(#95D5B2) 선, 현재 위치는 흰 점. 캘리브레이션이 됐으면 캔버스를
  매트 실제 비율(가로:세로)로 그리고 좌표도 mm로 변환해서 찍는다 -
  안 됐으면 기존처럼 카메라 프레임 비율 그대로 픽셀 좌표로 그린다.
  그 오른쪽에는 별도 Qt 패널로 요약 통계(총 거리·소요 시간·평균/최고
  속도·직진성)를 보여준다 (계산은 src.stats.compute_trajectory_stats
  담당). 캘리브레이션이 됐으면 cm·cm/초 단위로, 안 됐으면 "캘리브레이션
  후 표시됩니다" 안내로 대신한다 (px 단위는 더 이상 보여주지 않는다).
  캔버스에 직접 그리지 않고 별도 QLabel로 분리해서, 카메라 해상도나
  창 크기와 무관하게 글씨가 항상 선명하게 보인다.
- 오른쪽: 세로로 배치된 버튼 6개. 각 버튼은 src.tracker.Tracker의 상태
  전환을 호출하고, 지금 상태에서 허용되지 않는 버튼은 자동으로
  비활성화된다.
- 위쪽: 상태 배지(Tracker.state, FINISHED면 정지/이탈 사유도 표시) +
  검출 좌표 배지 + 시작점 배지 + 정지점 배지 + FPS 배지
- 상단 메뉴 "설정 > 검출 설정...": HSV 튜닝 다이얼로그를 연다.
  다이얼로그가 열려 있는 동안에는 카메라 패널에 원본 대신
  마스크 미리보기(검출되는 영역이 흰색으로 보이는 화면)를 보여준다.
- 상단 메뉴 "기록 > 기록 보기...": 저장된 측정 기록을 날짜순으로 보고
  하나를 클릭하면 그 궤적과 통계를 다시 볼 수 있는 창을 연다
  (src.ui.records_dialog.RecordsDialog 담당). 기록 삭제도 거기서 한다.
- '저장' 버튼(FINISHED 상태에서만 활성화): 캘리브레이션이 안 됐거나
  궤적이 너무 짧아 통계를 계산할 수 없으면 저장하지 않고 상태 배지에
  안내만 잠깐 보여준다. 저장에 성공하면 시작점/정지점(mm)·요약 통계
  (cm·cm/초)·전체 궤적(mm)·사용한 검출 프로필 이름을 SQLite DB
  (src.storage.Storage, config/settings.json의 storage.db_path)에
  기록하고, 상태 배지에 "저장 완료"를 잠깐 보여준다.

'시작 위치 등록' 버튼을 누른 순간 검출된 공이 없으면 등록하지 않고,
상태 배지에 "공이 감지되지 않습니다"를 잠깐 보여준 뒤 원래 상태
문구로 되돌린다 (상태 전환 자체는 일어나지 않는다).
TRACKING 중 공이 잠깐 검출되지 않는 프레임은 궤적 기록을 건너뛰고,
다시 검출되면 이어서 기록한다 (프로그램이 멈추지 않는다).
직전 점과 너무 멀리 떨어진 검출(오검출로 추정)은 기록하지 않고,
연속으로 max_consecutive_jumps번 이상 그런 값이 나오면 공을 실제로
옮긴 것으로 보고 받아들인다 (Tracker.add_trajectory_point 참고).
궤적을 그릴 때도 점 사이 거리가 너무 크면 선으로 잇지 않아서 매트를
가로지르는 가짜 직선이 생기지 않는다.

TRACKING 중 매 프레임 Tracker.update_detection()을 호출해 정지·이탈을
자동으로 판정한다 - 공이 거의 안 움직인 채 stop_duration초 이상
지나면 "정지 감지"로, 공이 lost_duration초 이상 검출되지 않으면
"화면 이탈"로 보고 자동으로 FINISHED로 전환된다.
'궤적 초기화'를 누르면 시작점·정지점·궤적이 카메라/궤적 패널 모두에서
함께 지워지고, 요약 통계 카드도(궤적 데이터가 없어져 계산이 안 되므로)
자연히 사라진다.

카메라가 연결되어 있지 않으면 에러 없이 카메라 패널에
"카메라를 연결해주세요" 안내 문구를 보여준다.

28단계: 시뮬레이터 모드(python main.py --ui --sim, run_sim.bat)
- 상단 맨 앞에 눈에 띄는 "시뮬레이터" 배지가 붙고 창 제목도 바뀐다 (진짜 모드와 헷갈리지 않게).
- 오른쪽에 시뮬레이터 조작판(src/ui/sim_panel.py: 공 놓기 / 가상 퍼팅 / 공 치우기 / 상황 재현)이 생긴다.
- 카메라 보기·전체 보기 모두에서 공을 마우스로 끌었다 놓으면 끈 반대 방향으로 친다 (당구 큐처럼).
- 설정 메뉴의 "시뮬레이터 모드"로 진짜 <-> 시뮬레이터를 바꾼다. 바꾸면 프로그램을 다시 시작한다.
공이 검출되지 않으면(조명, 공이 화면 밖으로 나감 등) 조용히 넘어가고
좌표 배지만 "-"로 표시한다.
"""

import logging
import math
import time

import cv2
import numpy as np

from PySide6.QtCore import QProcess, Qt, QTimer
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.calibration import CORNER_NAMES
from src.config import load_settings, save_settings
from src.detector import (
    auto_color_range,
    sample_ball_pixels,
    DEFAULT_DETECTION_SETTINGS,
    MAX_BALL_AREA_SCALE,
    MIN_BALL_AREA_SCALE,
    BallDetection,
    build_mask,
)
from src.engine import (
    CALIBRATION_AUTO_FAILED,
    SAVE_NO_TRAJECTORY,
    SAVE_NOT_CALIBRATED,
    SAVE_OK,
    START_NO_BALL,
    START_OK,
    START_OUTSIDE_MAT,
    FrameResult,
    VisionEngine,
)
from src.protocol_server import DEFAULT_ENABLED as DEFAULT_PROTOCOL_ENABLED
from src.protocol_server import DEFAULT_PORT as DEFAULT_PROTOCOL_PORT
from src.static_objects import hole_numbers_mm
from src.tracker import TrackerState
from src.voice import VoiceAnnouncer
from src.ui.camera_label import CameraLabel
from src.ui.marker_panel import MarkerPanel, draw_markers, end_text, guide_html, hint_html
from src.ui.mat_view import MatView
from src.ui.records_dialog import RecordsDialog
from src.ui.settings_dialog import SettingsDialog
from src.ui.sim_panel import GRAB_RADIUS_MM, SimPanel, draw_aim
from src.ui.styles import QSS
from src.ui.tuning_dialog import TuningDialog

# 버튼 이름 -> Tracker에 정의된 동작 이름.
# "저장"은 상태를 바꾸지 않는 동작이라 Tracker에 전환 메서드가 없고,
# Tracker.ALLOWED_STATES["save"]로 활성화 여부만 확인한다.
BUTTON_ACTIONS = {
    "캘리브레이션": "calibrate",
    "시작 위치 등록": "register_start_position",
    "추적 준비": "start_tracking",
    "추적 중지": "stop_tracking",
    "궤적 초기화": "reset_trajectory",
    "저장": "save",
}

# 검출된 공 표시 색상 (OpenCV는 BGR 순서). 골드는 시작점 전용 색이라
# 매 프레임 바뀌는 검출 표시는 흰색으로 구분한다.
BALL_CIRCLE_COLOR_BGR = (255, 255, 255)  # 흰색
BALL_CENTER_COLOR_BGR = (0, 0, 255)  # 중심점은 빨간색으로 눈에 띄게
BALL_CIRCLE_THICKNESS = 2
BALL_CENTER_RADIUS = 4

# 등록된 시작점 표시 색상/크기 (골드 십자가 + 링)
START_POINT_COLOR_BGR = (23, 160, 212)  # 골드 (#D4A017)
START_POINT_MARKER_SIZE = 16
START_POINT_RING_RADIUS = 10
START_POINT_THICKNESS = 2

# 캘리브레이션 중 클릭한 매트 모서리 표시 (골드 점 + 번호)
CALIBRATION_POINT_RADIUS = 6
CALIBRATION_FONT_SCALE = 0.8
CALIBRATION_FONT_THICKNESS = 2

# 캘리브레이션된 매트 영역을 카메라 화면에 표시하는 얇은 골드 선
MAT_OUTLINE_COLOR_BGR = START_POINT_COLOR_BGR
MAT_OUTLINE_THICKNESS = 1

# 궤적 그리기 (27단계: 카메라 화면 위와 '전체 보기' 위에 직접 그린다. 둘 다 가로 약 1440px 화면 기준)
TRAJECTORY_START_RADIUS = 10  # 시작점(골드) 반지름 - 전체 보기에서만 (카메라 보기는 기존 시작점 표시를 쓴다)
TRAJECTORY_PATH_COLOR_BGR = (178, 213, 149)  # 라임 (#95D5B2)
TRAJECTORY_PATH_THICKNESS = 3
TRAJECTORY_CURRENT_COLOR_BGR = (255, 255, 255)  # 현재 위치는 흰 점
TRAJECTORY_CURRENT_RADIUS = 6
TRAJECTORY_STOP_RADIUS = 14  # 정지 위치는 골드 "링"(테두리만)으로 표시
TRAJECTORY_STOP_THICKNESS = 3

# 27단계: 보기 모드 (카메라 창 위 토글 버튼). config/settings.json의 ui.view_mode에 저장된다
VIEW_CAMERA = "camera"  # 카메라 영상 그대로 + 궤적
VIEW_MAT = "mat"  # 캘리브레이션 영역을 위에서 반듯하게 펼친 '전체 보기'
# 전체 보기 위에 그리는 공 반지름(mm, 골프공 지름 42.67mm의 절반)
MAT_VIEW_BALL_RADIUS_MM = 21.3
# 화면 그리기 시간을 로그에 남기는 간격(초) - 전체 보기 켬/끔 비교용
# 44단계: 10초 -> 300초. 10초마다 쌓이면 밤새 로그 파일이 가득 차서 퍼팅 기록이 밀려 지워졌다 (현장 로그 2026-12-14)
RENDER_LOG_INTERVAL_S = 300.0

# 요약 통계 패널 (궤적 캔버스 오른쪽의 별도 Qt 라벨). 캔버스에 직접 그리지
# 않고 Qt 텍스트로 표시해서, 카메라 해상도/창 크기와 무관하게 항상 선명하다.
STATS_PLACEHOLDER_TEXT = "<b>요약 통계</b><br><br>추적이 끝나면<br>여기에 표시됩니다"
# 캘리브레이션이 안 된 상태로 FINISHED가 되면, 픽셀 통계 대신 이 안내를 보여준다
# (요구사항: px 단위는 더 이상 화면에 보여주지 않는다).
STATS_NEEDS_CALIBRATION_TEXT = "<b>요약 통계</b><br><br>캘리브레이션 후<br>실제 단위(cm)로<br>표시됩니다"

# 시작 위치 등록 시 공이 검출되지 않았을 때 잠깐 보여줄 안내 문구
NOT_DETECTED_MESSAGE = "공이 감지되지 않습니다"
# 공은 보이지만 매트 영역 밖이라 무시됐을 때 보여줄 안내 문구
OUTSIDE_MAT_MESSAGE = "공이 매트 밖에 있습니다"
NOT_DETECTED_MESSAGE_DURATION_MS = 1500
# 녹색 매트 자동 검출에 실패했을 때 보여줄 안내 문구 (이후 4점 클릭으로 진행)
AUTO_CALIBRATION_FAILED_MESSAGE = "매트 자동 검출 실패 - 모서리 4점을 클릭하세요"

# --- 23단계: 수동 4점 캘리브레이션 ---
# 4점을 다 찍은 뒤, 화면에서 점과 이 거리(화면 픽셀) 안을 누르면 그 점을 잡아 드래그할 수 있다
CORNER_DRAG_RADIUS_SCREEN_PX = 15
# 마커 수동: 잡은 점을 이만큼(화면 픽셀) 이상 움직여야 끌기로 본다
MARKER_DRAG_START_SCREEN_PX = 3
# 돋보기: 화면에 보이는 영상을 몇 배로 확대할지, 돋보기 창 크기(px)
# 37단계: 3배·180px -> 4배·240px (모서리 흰 점을 더 크게), 확대는 부드럽게(INTER_CUBIC) + 선명화·대비 보정
MAGNIFIER_ZOOM = 4
MAGNIFIER_SIZE = 240
# 돋보기 십자선 가운데를 비워 두는 반경(px) - 찍을 점이 선에 가려지지 않게
MAGNIFIER_CROSS_GAP = 7
# 37단계: 캘리브레이션·홀컵 지정·시작 구역 지정 중 화면을 여러 장 평균 내는 비율 (0.25 = 최근 약 8장 효과)
# 카메라가 사진을 압축(MJPG)해서 보내 생기는 잡티·깨짐과 흔들림을 줄여 모서리·컵을 또렷하게 보이게 한다.
CLEAN_VIEW_ALPHA = 0.25
MAGNIFIER_CROSS_COLOR_BGR = (0, 0, 255)  # 돋보기 가운데 십자선 (빨강)
MAGNIFIER_CROSS_EDGE_BGR = (0, 0, 0)  # 십자선 둘레의 어두운 테두리 (밝은 점·녹색 매트 어디서나 보이게)
MAGNIFIER_CROSS_HALF = 1  # 빨간 선 굵기의 절반: 가운데 1px + 양쪽 1px씩 = 3px. 테두리는 그 바깥으로 1px 더
# 자동 검출 '제안' 모서리 표시 색 (하늘색 - 확정된 골드 모서리와 구분)
PROPOSAL_COLOR_BGR = (255, 200, 0)
# 드래그 중인 점 표시 색 (빨강)
DRAG_COLOR_BGR = (0, 0, 255)
logger = logging.getLogger("ui")

# 24단계: 화면에서 공을 클릭해 색 잡기 - 안내 띠 문구
COLOR_PICK_GUIDE_TEXT = "색 추출: 공의 가운데를 클릭하세요 (돋보기로 정확히) · 오른쪽 클릭: 취소"
# 24단계: 검색 영역(ROI) 표시 색 (디버그 표시를 켰을 때만 그린다)
SEARCH_AREA_COLOR_BGR = (0, 200, 255)  # 주황
SEARCH_AREA_LOST_COLOR_BGR = (0, 0, 255)  # 공을 놓쳐 넓힌 상태는 빨강

# 캘리브레이션 안내 띠 높이(px). 숨겨져 있어도 이 높이만큼 자리를 비워 둔다 (화면 크기 고정용)
GUIDE_LABEL_HEIGHT = 64
# 4점이 거절된 이유 코드 -> 화면에 보여줄 문구
CORNER_PROBLEM_TEXTS = {
    "bad_corners": "점 순서(좌상 → 우상 → 우하 → 좌하)나 사각형 모양이 올바르지 않습니다",
    "corners_out_of_frame": "화면 밖에 찍힌 점이 있습니다",
}

# 매트 영역 밖에서 검출됐지만 무시된 공 표시 색 (경고색)
OUTSIDE_MAT_DETECTION_COLOR_BGR = (0, 100, 255)  # 주황빛 빨강

# '저장' 버튼 관련 안내 문구
SAVE_NEEDS_CALIBRATION_MESSAGE = "캘리브레이션이 필요합니다"
# 41단계: 캘리브레이션 중 4점을 다 찍은 뒤 보이는 '끝내기' 버튼 글자
CALIBRATION_DONE_TEXT = "캘리브레이션 완료"
SAVE_NO_TRAJECTORY_MESSAGE = "저장할 궤적이 없습니다"
SAVE_SUCCESS_MESSAGE = "저장 완료"

# 카메라 화면 격자선 (렌즈 왜곡 보정 때 직선인지 보기 쉽게). 가로·세로 각각 몇 칸으로 나눌지
GRID_DIVISIONS = 10
GRID_COLOR_BGR = (255, 255, 0)  # 하늘색 (매트 녹색·공 색과 잘 구분됨)
GRID_THICKNESS = 1

# 검출 디버그 표시 (덩어리 면적·지름 글자).
#   흰색 = 공 조건 통과, 주황 = 크기 때문에 걸러짐 (컵 등), 분홍 = 모양(원형도) 때문에 걸러짐,
#   하늘색 = 고정 물체(컵·티) 자리라 뺌
DEBUG_ACCEPTED_COLOR_BGR = (255, 255, 255)
DEBUG_REJECTED_COLOR_BGR = (0, 165, 255)
DEBUG_SHAPE_REJECTED_COLOR_BGR = (203, 102, 255)
DEBUG_STATIC_REJECTED_COLOR_BGR = (255, 200, 120)
# 25단계: 고정 물체(컵·티)를 그리는 파란 원 (디버그 표시를 켰을 때)
STATIC_OBJECT_COLOR_BGR = (255, 80, 0)
# 32단계: 색 잡기에서 클릭한 공이 예상 크기의 이 범위 밖이면 공 크기 보정 배율을 고친다
BALL_SIZE_OK_RANGE = (0.85, 1.15)
BALL_SIZE_FIX_MIN_CIRCULARITY = 0.7
# 31단계: 홀컵 지정 모드 / 시작 구역 끌기
HOLE_EDIT_BUTTON_TEXT = "홀컵 지정"
# 37단계: 지정 모드 (홀컵 / 시작 구역). 모드 중에는 오른쪽에 '적용'·'취소'(+ 홀컵은 '모두 지우기')만 쓴다
EDIT_HOLES = "holes"
EDIT_ZONE = "zone"
EDIT_APPLY_TEXT = "적용"
EDIT_CANCEL_TEXT = "취소"
EDIT_CLEAR_HOLES_TEXT = "모두 지우기"
ROTATE_BUTTON_TEXT = "화면 180도 회전"
# 38단계: 음성 안내 켬/끔 버튼 글자
VOICE_ON_TEXT = "음성: 켬"
VOICE_OFF_TEXT = "음성: 끔"
# 클릭한 곳에서 이 거리(mm) 안에 있는 홀컵을 '잡는다' (컵 지름 108mm보다 조금 넓게)
HOLE_GRAB_RADIUS_MM = 90
# 끌고 있는 홀컵·시작 구역 표시 색 (빨강)
EDIT_DRAG_COLOR_BGR = (0, 0, 255)
# 고정 물체 수집 중 안내 문구
STATIC_SCAN_GUIDE_TEXT = (
    "고정 물체(컵·티)를 찾는 중입니다 (약 3초) - 공과 손을 움직이지 마세요. "
    "(공 크기 물체는 공일 수 있어서 기억하지 않습니다)"
)
DEBUG_FONT_SCALE = 0.5
DEBUG_FONT_THICKNESS = 1

# 카메라가 없을 때, 다시 연결됐는지 확인하는 문구
CAMERA_NOT_CONNECTED_TEXT = "카메라를 연결해주세요"


class MainWindow(QMainWindow):
    """볼 트래커 설정·확인용 메인 창. 엔진(VisionEngine)을 들여다보고 조작한다."""

    def __init__(self, engine: VisionEngine):
        super().__init__()

        # 28단계: 시뮬레이터 모드면 Simulator, 진짜 모드면 None
        self.simulator = engine.simulator
        self.setWindowTitle("볼 트래커 - 시뮬레이터 (가상 퍼팅)" if self.simulator is not None else "볼 트래커")
        self.resize(1250 if self.simulator is not None else 1100, 650)

        # 실제 일(카메라·검출·추적·통신·저장)은 전부 엔진이 한다. 이 창은 엔진이
        # 보내는 시그널을 받아 그리고, 버튼을 누르면 엔진 메서드를 호출할 뿐이다.
        self.engine = engine
        # 38단계: 음성 안내 (엔진 신호를 받아 '준비 완료·추적 시작·결과'를 말한다)
        self.voice = VoiceAnnouncer(engine)
        self._buttons: dict[str, QPushButton] = {}
        # 28단계: 마우스로 가상 공을 끄는 중이면 {"ball": 공 mm, "mouse": 마우스 mm}, 아니면 None
        self._sim_aim: dict | None = None

        self._build_menu()

        # 중앙 위젯 + 전체를 세로로 나누는 레이아웃
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        root_layout = QVBoxLayout(central_widget)
        root_layout.setContentsMargins(16, 16, 16, 16)
        root_layout.setSpacing(12)

        # 1) 상단: 상태 배지 + FPS 배지 (가로로 나란히)
        top_layout = QHBoxLayout()
        top_layout.setSpacing(12)
        root_layout.addLayout(top_layout)

        # 28단계: 시뮬레이터 배지 (시뮬레이터 모드에서만, 맨 앞에 눈에 띄는 색으로)
        self.sim_badge: QLabel | None = None
        if self.simulator is not None:
            self.sim_badge = QLabel("시뮬레이터")
            self.sim_badge.setObjectName("sim_badge")
            self.sim_badge.setToolTip("진짜 카메라가 아니라 가상 공으로 동작하는 중입니다 (결과는 별도 DB에 저장)")
            top_layout.addWidget(self.sim_badge)

        self.status_label = QLabel("상태: 대기 중")
        self.status_label.setObjectName("status")
        top_layout.addWidget(self.status_label, 1)

        # 26단계: 자동 흐름 켬/끔 배지 (설정 > 프로필/매트 설정의 '자동 흐름'으로 바꾼다)
        self.auto_label = QLabel("자동: -")
        self.auto_label.setObjectName("status")
        top_layout.addWidget(self.auto_label)

        self.coord_label = QLabel("좌표: -")
        self.coord_label.setObjectName("status")
        top_layout.addWidget(self.coord_label)

        self.start_point_label = QLabel("시작점: -")
        self.start_point_label.setObjectName("status")
        top_layout.addWidget(self.start_point_label)

        self.stop_point_label = QLabel("정지점: -")
        self.stop_point_label.setObjectName("status")
        top_layout.addWidget(self.stop_point_label)

        # 앱(Flutter) 통신 상태 (꺼짐 / 대기 중 / 접속 N대 / 포트 사용 불가)
        self.app_label = QLabel("앱: -")
        self.app_label.setObjectName("status")
        top_layout.addWidget(self.app_label)
        self._update_app_label()

        self.fps_label = QLabel("FPS: -")
        self.fps_label.setObjectName("status")
        top_layout.addWidget(self.fps_label)

        # 1-1) 경고 띠: 해상도/왜곡 보정이 바뀌어 캘리브레이션을 다시 해야 할 때만 보인다
        self.warning_label = QLabel("")
        self.warning_label.setObjectName("warning")
        self.warning_label.setWordWrap(True)
        self.warning_label.hide()
        root_layout.addWidget(self.warning_label)

        # 1-2) 캘리브레이션 안내 띠: CALIBRATING 상태에서만 보인다 (몇 번째 점을 어디에 찍을지 등)
        self.guide_label = QLabel("")
        self.guide_label.setObjectName("guide")
        self.guide_label.setWordWrap(True)
        # 안내 띠가 나타나고 사라질 때 카메라 화면 크기가 바뀌지 않도록 자리를 항상 확보해 둔다.
        # - 높이 고정: 두 줄(거절 이유 + 안내)까지 들어가는 높이
        # - retainSizeWhenHidden: 숨겨도 자리는 그대로 남긴다 (빈 공간으로 보임)
        # 카메라 화면 크기가 바뀌면 클릭하려던 위치가 순간 움직여서 모서리를 잘못 찍을 수 있다.
        self.guide_label.setFixedHeight(GUIDE_LABEL_HEIGHT)
        guide_policy = self.guide_label.sizePolicy()
        guide_policy.setRetainSizeWhenHidden(True)
        self.guide_label.setSizePolicy(guide_policy)
        self.guide_label.hide()
        root_layout.addWidget(self.guide_label)

        # 2) 본문: 왼쪽(카메라/궤적) + 오른쪽(버튼들)을 가로로 배치
        body_layout = QHBoxLayout()
        body_layout.setSpacing(12)
        root_layout.addLayout(body_layout)

        body_layout.addLayout(self._build_left_panel(), 3)
        body_layout.addLayout(self._build_right_panel(), 1)
        # 28단계: 시뮬레이터 조작판은 오른쪽에 한 줄 더 (시뮬레이터 모드에서만)
        self.sim_panel: SimPanel | None = None
        if self.simulator is not None:
            self.sim_panel = SimPanel(self.simulator)
            self.sim_panel.setMinimumWidth(170)
            self.sim_panel.message.connect(self._show_temporary_status)
            body_layout.addWidget(self.sim_panel, 1)

        self.camera_label.clicked.connect(self._on_camera_clicked)
        self.camera_label.dragged.connect(self._on_camera_dragged)
        self.camera_label.released.connect(self._on_camera_released)
        self.camera_label.right_clicked.connect(self._on_camera_right_clicked)
        self.camera_label.hovered.connect(self._on_camera_hovered)
        self.camera_label.left.connect(self._on_camera_left)

        # 돋보기: 카메라 화면 위에 겹쳐 띄우는 작은 창 (캘리브레이션 중 마우스 주변을 확대)
        self.magnifier = QLabel(self.camera_label)
        self.magnifier.setObjectName("magnifier")
        self.magnifier.setFixedSize(MAGNIFIER_SIZE, MAGNIFIER_SIZE)
        self.magnifier.hide()
        # 마우스가 가리키는 프레임 좌표 / 드래그로 옮기는 중인 점 (번호, 위치)
        self._hover_point: tuple[int, int] | None = None
        # 37단계: 지정 모드 (None / EDIT_HOLES / EDIT_ZONE). 모드 중 바꾼 내용은 작업 사본에만 두었다가 '적용' 때 저장
        self._edit_mode: str | None = None
        self._hole_draft: list[tuple[float, float]] = []  # 홀컵 작업 사본 (mm)
        self._zone_draft: tuple[float, float] | None = None  # 시작 구역 작업 사본 (mm)
        # 끄는 중인 홀컵 {"index": 작업 사본 순번, "mm": 지금 위치, "moved": 움직였는지}, 시작 구역을 끄는 중인지
        self._hole_drag: dict | None = None
        self._zone_dragging = False
        # 37단계: 깨끗한 화면(여러 장 평균)용 누적 버퍼
        self._clean_acc = None
        self._drag_index: int | None = None
        self._drag_point: tuple[int, int] | None = None
        # 마지막으로 화면에 그린 프레임 (돋보기가 이걸 확대한다)
        self._last_drawn_frame = None
        # 24단계: 색 추출 모드 (검출 설정 창의 "화면에서 공 클릭해 색 잡기")
        self._pick_mode = False
        self._pick_add = False  # True면 '추가 샘플' (이전 샘플과 합침)
        # 35단계: 색 잡기에서 잰 이 색의 공 크기 보정 (프로필을 '저장'할 때 함께 저장)
        self._pending_area_scale: float | None = None
        self._color_samples: list = []

        # 전체 창에 QSS 스타일 적용
        self.setStyleSheet(QSS)

        # 3) 실시간 영상 표시 준비 (FPS 계산은 화면에 보여주려고 이 창이 한다)
        self._last_frame_time: float | None = None
        self._fps: float = 0.0
        # 실제로 카메라에서 읽어온 프레임의 (너비, 높이). 궤적 결과 패널을
        # 카메라와 같은 좌표계로 그리기 위해 첫 프레임을 받은 뒤 채워진다.
        self._frame_size: tuple[int, int] | None = None

        # HSV 튜닝 다이얼로그 (검출 설정 메뉴에서 연다). 슬라이더 값이 정해져
        # 있는 동안(_preview_hsv)은 엔진의 검출을 멈추고 마스크 미리보기를
        # 카메라 패널에 대신 보여준다.
        self.tuning_dialog: TuningDialog | None = None
        self._preview_hsv: tuple[list, list] | None = None

        # 프로필/매트 설정 다이얼로그 (설정 메뉴에서 연다)
        self.settings_dialog: SettingsDialog | None = None
        # 카메라 화면에 격자선을 그릴지 (설정창의 '격자선 표시'로 켠다)
        self._show_grid = False

        # 27단계: 보기 모드와 궤적 표시 (config/settings.json의 ui 항목. 다시 켜도 유지)
        ui_settings = load_settings().get("ui") or {}
        self._view_mode = VIEW_MAT if ui_settings.get("view_mode") == VIEW_MAT else VIEW_CAMERA
        self._show_trajectory = bool(ui_settings.get("show_trajectory", True))
        self._mat_view = MatView()
        # 마지막으로 화면에 보낸 그림과 그때 보기 (테스트·확인용)
        self._last_view_frame = None
        self._last_view = VIEW_CAMERA
        # 화면 그리기 시간 집계 (RENDER_LOG_INTERVAL_S마다 로그)
        self._render_total = 0.0
        self._render_max = 0.0
        self._render_count = 0
        self._render_since = time.perf_counter()

        # 측정 결과 기록 보기 다이얼로그 (기록 메뉴에서 연다)
        self.records_dialog: RecordsDialog | None = None

        # 엔진 시그널 연결: 엔진이 알려 주면 이 창은 그리기만 한다.
        engine.frame_processed.connect(self._on_frame_processed)
        engine.camera_unavailable.connect(self._show_camera_not_connected)
        engine.changed.connect(self._refresh_after_engine_change)
        engine.trajectory_updated.connect(self._refresh_trajectory_view)
        engine.tracking_started.connect(self._refresh_after_engine_change)
        engine.tracking_finished.connect(self._on_tracking_finished)
        engine.protocol_server.client_count_changed.connect(self._update_app_label)
        engine.calibration_invalidated.connect(self._update_warning_label)
        engine.static_scan_changed.connect(self._on_static_scan_changed)
        engine.auto_changed.connect(self._refresh_after_engine_change)

        # 38단계: 음성 켬/끔 버튼을 설정과 맞추고, 설정창에서 바꿔도 따라가게 한다
        self.voice.enabled_changed.connect(self._update_voice_button)
        self._update_voice_button(self.voice.enabled)

        # 시작 상태(IDLE)에 맞게 배지 문구와 버튼 활성화 상태를 맞춘다.
        self._update_view_buttons()
        self._update_auto_label()
        self._update_status_badge()
        self._update_button_states()
        self._update_start_point_label()
        self._update_stop_point_label()
        self._refresh_trajectory_view()
        self._update_warning_label()

    # 엔진의 부품에 self.tracker처럼 짧게 접근하기 위한 통로.
    # (엔진이 설정을 다시 불러오면 calibration 객체가 새로 바뀌므로, 객체를 이 창에
    # 저장해 두지 않고 매번 엔진에서 꺼내 쓴다.)
    @property
    def tracker(self):
        return self.engine.tracker

    @property
    def calibration(self):
        return self.engine.calibration

    @property
    def storage(self):
        return self.engine.storage

    @property
    def protocol_server(self):
        return self.engine.protocol_server

    def _build_menu(self) -> None:
        """상단 메뉴 바에 '설정' 메뉴를 만든다.

        - 검출 설정...: HSV 슬라이더 + 마스크 미리보기로 실시간 튜닝
        - 프로필/매트 설정...: 프로필 목록 관리(선택·추가·삭제·이름변경) +
          매트 크기·매트 밖 필터 설정
        """
        settings_menu = self.menuBar().addMenu("설정")

        tuning_action = settings_menu.addAction("검출 설정...")
        tuning_action.triggered.connect(self._open_tuning_dialog)

        settings_dialog_action = settings_menu.addAction("프로필/매트 설정...")
        settings_dialog_action.triggered.connect(self._open_settings_dialog)

        # 26단계: 저장된 시작 구역을 지운다 (다음 '시작 위치 등록' 때 새로 저장된다)
        clear_zone_action = settings_menu.addAction("시작 구역 지우기")
        clear_zone_action.triggered.connect(self._clear_start_zone)

        # 37단계: 고정 물체는 홀컵을 직접 지정하게 된 뒤로 거의 필요 없어서, 오른쪽 버튼에서 빼고 고급 메뉴로만 남긴다
        settings_menu.addSeparator()
        self.static_scan_action = settings_menu.addAction("고정 물체 다시 찾기 (고급)")
        self.static_scan_action.triggered.connect(self._rescan_static_objects)
        clear_static_action = settings_menu.addAction("고정 물체 모두 지우기 (홀컵 제외)")
        clear_static_action.triggered.connect(self._clear_static_objects)

        # 28단계: 진짜 <-> 시뮬레이터 전환 (프로그램을 다시 시작해서 바꾼다)
        settings_menu.addSeparator()
        self.sim_mode_action = settings_menu.addAction("시뮬레이터 모드")
        self.sim_mode_action.setCheckable(True)
        self.sim_mode_action.setChecked(self.engine.simulator is not None)
        self.sim_mode_action.toggled.connect(self._toggle_sim_mode)

        records_menu = self.menuBar().addMenu("기록")
        records_action = records_menu.addAction("기록 보기...")
        records_action.triggered.connect(self._open_records_dialog)

    def _build_left_panel(self) -> QVBoxLayout:
        """왼쪽 영역: 위(보기 전환 버튼 2개) / 아래(카메라 창, 남는 공간을 모두 차지)

        27단계: 예전에는 카메라 창 아래에 궤적 결과 창이 따로 있었다. 이제 궤적은 카메라 창 위에
        직접 그리므로 아래 창을 없애고 그 자리만큼 카메라 창을 키웠다. 요약 통계는 오른쪽 버튼 열
        아래로 옮겼다 (_build_right_panel).
        """
        layout = QVBoxLayout()
        layout.setSpacing(12)

        # 보기 전환: "카메라 보기" / "전체 보기" 중 하나만 선택된다 (QButtonGroup, exclusive)
        view_row = QHBoxLayout()
        view_row.setSpacing(10)
        self.view_buttons: dict[str, QPushButton] = {}
        self.view_group = QButtonGroup(self)
        self.view_group.setExclusive(True)
        for mode, text in ((VIEW_CAMERA, "카메라 보기"), (VIEW_MAT, "전체 보기")):
            button = QPushButton(text)
            button.setObjectName("view_toggle")  # 선택된 버튼만 골드 (styles.py)
            button.setCheckable(True)
            button.clicked.connect(lambda _checked=False, m=mode: self._set_view_mode(m))
            self.view_group.addButton(button)
            view_row.addWidget(button)
            self.view_buttons[mode] = button
        # 37단계: 화면 180도 회전 버튼 (누를 때마다 0도 <-> 180도, 확인 창을 띄운다)
        self.rotate_button = QPushButton(ROTATE_BUTTON_TEXT)
        self.rotate_button.clicked.connect(self._on_rotate_button)
        view_row.addWidget(self.rotate_button)
        # 38단계: 음성 안내 켬/끔 (켜져 있으면 골드). 누르는 즉시 적용·저장
        self.voice_button = QPushButton(VOICE_ON_TEXT)
        self.voice_button.setObjectName("view_toggle")
        self.voice_button.setCheckable(True)
        self.voice_button.clicked.connect(lambda checked: self.voice.set_enabled(checked))
        view_row.addWidget(self.voice_button)
        view_row.addStretch(1)
        layout.addLayout(view_row)

        self.camera_label = CameraLabel("실시간 카메라 화면")
        self.camera_label.setObjectName("panel")
        self.camera_label.setMinimumSize(400, 250)
        layout.addWidget(self.camera_label, 1)
        return layout

    def _build_right_panel(self) -> QVBoxLayout:
        """오른쪽 영역: 버튼 6개를 세로로 배치"""
        layout = QVBoxLayout()
        layout.setSpacing(10)

        # (버튼에 표시할 이름, 골드 강조 여부) 순서대로 정의
        button_specs = [
            ("캘리브레이션", True),
            ("시작 위치 등록", False),
            ("추적 준비", False),
            ("추적 중지", False),
            ("궤적 초기화", False),
            ("저장", False),
        ]

        for name, is_primary in button_specs:
            button = QPushButton(name)
            if is_primary:
                button.setObjectName("primary")
            # 클릭 시 Tracker의 상태 전환을 시도한다 (BUTTON_ACTIONS 매핑 참고)
            button.clicked.connect(
                lambda _checked=False, n=name: self._on_button_clicked(n)
            )
            layout.addWidget(button)
            self._buttons[name] = button
            if name == "캘리브레이션":
                # 마커 캘리브레이션은 게임이 시작한다는 안내 (끝난 뒤에는 지난 결과도 보여 준다)
                self.marker_hint = QLabel(hint_html(None))
                self.marker_hint.setObjectName("hint")
                self.marker_hint.setWordWrap(True)
                layout.addWidget(self.marker_hint)

        # 마커 캘리브레이션 중에만 보이는 안내와 버튼 (그동안 평소 버튼은 숨긴다)
        self.marker_panel = MarkerPanel(self.engine.marker)
        self.marker_panel.message.connect(self._show_temporary_status)
        self.marker_panel.pressed.connect(self._update_calibration_guide)
        self.marker_panel.hide()
        layout.addWidget(self.marker_panel, 100)  # 아래 빈자리(addStretch)보다 먼저 자리를 받게
        self._marker_shown = False
        # 수동에서 점을 클릭할 화면이 있다고 엔진에 알린다 (화면 없이 실행한 엔진은 no_ui로 거절한다)
        self.engine.marker.manual_allowed = True
        # 수동에서 잡고 있는 점: {"no": 번호, "press": 누른 위치, "point": 지금 위치 또는 None(아직 안 움직임)}
        self._marker_drag: dict | None = None
        self._marker_end_until = 0.0  # 이 시각(time.monotonic)까지 상태 배지에 끝난 결과를 보여 준다

        # 23단계: 캘리브레이션 중에만 보이는 버튼들 (상태 전환이 아니라 모서리 지정 보조 동작)
        #   - 이 모서리로 확정 / 직접 지정: 자동 검출 '제안'이 떠 있을 때만
        #   - 다시 지정: 찍은 점을 모두 지우고 처음부터 (캘리브레이션 버튼을 다시 누르는 것과 같음)
        self._calibration_buttons: dict[str, QPushButton] = {}
        for name, handler in (
            ("이 모서리로 확정", self._accept_proposal),
            ("직접 지정", self._reject_proposal),
            ("다시 지정", self._restart_calibration),
            # 41단계: 4점을 다 찍은 뒤 모서리 지정을 끝내는 버튼 (예전에는 빠져나갈 버튼이 없어 CALIBRATING에 갇혔다)
            (CALIBRATION_DONE_TEXT, self._finish_calibration),
        ):
            button = QPushButton(name)
            button.clicked.connect(lambda _checked=False, h=handler: h())
            button.hide()
            layout.addWidget(button)
            self._calibration_buttons[name] = button
        self._calibration_buttons["이 모서리로 확정"].setObjectName("primary")
        self._calibration_buttons[CALIBRATION_DONE_TEXT].setObjectName("primary")

        # 31·37단계: 홀컵을 마우스로 직접 지정 (누르면 지정 모드 -> '적용'으로 저장 / '취소')
        # (37단계: '고정 물체 다시 찾기' 버튼은 빼고 설정 메뉴의 고급 항목으로 옮겼다)
        self.hole_edit_button = QPushButton(HOLE_EDIT_BUTTON_TEXT)
        self.hole_edit_button.clicked.connect(self._start_hole_edit)
        layout.addWidget(self.hole_edit_button)

        # 37단계: 지정 모드(홀컵·시작 구역) 중에만 보이는 버튼
        self._edit_buttons: dict[str, QPushButton] = {}
        for name, handler in (
            (EDIT_APPLY_TEXT, self._apply_edit),
            (EDIT_CANCEL_TEXT, self._cancel_edit),
            (EDIT_CLEAR_HOLES_TEXT, self._clear_hole_draft),
        ):
            button = QPushButton(name)
            button.clicked.connect(lambda _checked=False, h=handler: h())
            button.hide()
            layout.addWidget(button)
            self._edit_buttons[name] = button
        self._edit_buttons[EDIT_APPLY_TEXT].setObjectName("primary")

        # 27단계: 요약 통계는 오른쪽 버튼 열 아래에 둔다 (예전에는 아래 궤적 창 옆).
        # 캔버스에 직접 그리지 않고 별도 Qt 라벨로 둬서 창 크기와 무관하게 글씨가 항상 선명하다.
        layout.addSpacing(8)
        self.stats_label = QLabel(STATS_PLACEHOLDER_TEXT)
        self.stats_label.setObjectName("stats_card")
        self.stats_label.setMinimumWidth(180)
        self.stats_label.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.stats_label.setWordWrap(True)
        layout.addWidget(self.stats_label)

        # 버튼·통계를 위쪽으로 붙이고 아래는 빈 공간으로 남김
        layout.addStretch(1)
        return layout

    def _on_button_clicked(self, button_name: str) -> None:
        """버튼 클릭 시 호출되는 공통 슬롯. 버튼에 맞는 상태 전환을 시도한다."""
        if button_name == "시작 위치 등록":
            # 37단계: 공 자리 등록 대신 '시작 구역 지정 모드' (원을 끌어 놓고 '적용')
            self._start_zone_edit()
        elif button_name == "저장":
            # 저장은 상태를 바꾸지 않는 동작이라 _update_status_badge()를
            # 뒤에서 또 부르면 안 된다 (그러면 "저장 완료" 임시 문구가
            # 바로 원래 문구로 덮어써진다 - '시작 위치 등록'에서 이미
            # 겪은 버그와 같은 패턴이라 여기도 독립된 분기로 뺐다).
            self._save_result()
        else:
            action = BUTTON_ACTIONS.get(button_name)
            if action == "calibrate":
                # 엔진이 모서리를 지우고 4점 클릭 모드로 들어간다 (23단계부터 기본은 수동).
                # 자동 검출을 켜 둔 경우에는 결과를 '제안'으로만 보여주고 저장하지 않는다.
                # 다시 눌러도 항상 새로 시작한다.
                auto_ok = self.engine.start_calibration() != CALIBRATION_AUTO_FAILED
            elif action == "start_tracking":
                self.engine.start_tracking()
            elif action is not None:
                before = self.tracker.state
                if getattr(self.tracker, action)():
                    # 추적(대기) 중에 눌렀으면 무엇이 끝냈는지 로그에 남긴다
                    self.engine.log_manual_end(before, f"화면 '{button_name}' 버튼")
            self._update_status_badge()
            if action == "calibrate" and not auto_ok:
                # 상태 배지를 먼저 갱신한 뒤 안내 문구를 잠깐 덮어 보여준다.
                self._show_temporary_status(AUTO_CALIBRATION_FAILED_MESSAGE)

        self._update_button_states()
        self._update_start_point_label()
        self._update_stop_point_label()
        self._refresh_trajectory_view()

    def _on_camera_clicked(self, x: int, y: int) -> None:
        """카메라 화면 왼쪽 클릭. CALIBRATING 상태일 때만 쓴다.

        - 4점을 다 찍은 상태: 점 근처를 누르면 그 점을 '잡는다' (드래그로 옮기기 시작)
        - 아직 4점 미만: 매트 모서리로 등록한다. 4번째 점을 찍으면 엔진이 모양을 검사해서
          괜찮으면 원근 변환 행렬을 만들어 저장하고, 이상하면 저장하지 않고 이유를 남긴다.
        """
        if self.engine.marker.active:
            self._marker_press(x, y)  # 마커 캘리브레이션 중: 수동이면 점 찍기, 아니면 아무 일도 없다
            return
        if self._pick_mode:
            self._pick_color_at(x, y)
            return
        if self._sim_try_grab(x, y):
            return  # 28단계: 가상 공을 잡았다 (끌었다 놓으면 친다)
        if self._edit_mode == EDIT_HOLES:
            self._hole_edit_press(x, y)  # 31단계: 홀컵 추가 또는 잡기
            return
        if self._edit_mode == EDIT_ZONE:
            self._zone_edit_press(x, y)  # 37단계: 누른 자리로 시작 구역을 옮기고 끌기 시작
            return
        if self.tracker.shown_state != TrackerState.CALIBRATING:
            return  # 37단계: 지정 모드가 아니면 클릭으로 아무것도 바뀌지 않는다 (실수로 옮겨지지 않게)
        if len(self.calibration.corners) == 4:
            scale = self.camera_label.display_scale() or 1.0
            index = self.calibration.nearest_corner(x, y, CORNER_DRAG_RADIUS_SCREEN_PX * scale)
            if index is not None:
                self._drag_index = index
                self._drag_point = (x, y)
            return
        self.engine.add_calibration_corner(x, y)
        self._after_calibration_edit()

    def _on_camera_dragged(self, x: int, y: int) -> None:
        """점을 잡은 채 움직이는 중: 화면에만 새 위치를 보여준다 (놓을 때 저장)."""
        if self._marker_drag is not None:
            # 손이 떨려 조금 움직인 것은 끌기로 보지 않는다 (흰 점에 맞춰 둔 위치가 실수로 틀어지지 않게)
            px, py = self._marker_drag["press"]
            least = MARKER_DRAG_START_SCREEN_PX * (self.camera_label.display_scale() or 1.0)
            if self._marker_drag["point"] is not None or math.hypot(x - px, y - py) >= least:
                self._marker_drag["point"] = (x, y)
            return
        if self._sim_aim is not None:
            mouse_mm = self._view_point_to_mm(x, y)
            if mouse_mm is not None:
                self._sim_aim["mouse"] = mouse_mm
            return
        if self._hole_drag is not None or self._zone_dragging:
            mm = self._view_point_to_mm(x, y)
            if mm is not None:
                if self._hole_drag is not None:
                    self._hole_drag["mm"] = mm
                    self._hole_drag["moved"] = True
                elif self._mm_inside_mat(mm):
                    self._zone_draft = mm
            return
        if self._drag_index is not None:
            self._drag_point = (x, y)

    def _on_camera_released(self, x: int, y: int) -> None:
        """잡은 점을 놓음: 엔진이 새 위치를 검사하고, 괜찮으면 행렬을 다시 계산해 저장한다."""
        if self._marker_drag is not None:
            drag, self._marker_drag = self._marker_drag, None
            if drag["point"] is not None:
                self.engine.marker.move(drag["no"], x, y)  # 저장은 하지 않는다 ('저장' 버튼을 눌러야 저장)
                self._update_calibration_guide()
            return
        if self._sim_aim is not None:
            self._sim_release(x, y)
            return
        if self._hole_drag is not None:
            drag, self._hole_drag = self._hole_drag, None
            if drag["moved"] and 0 <= drag["index"] < len(self._hole_draft):
                self._hole_draft[drag["index"]] = drag["mm"]  # 작업 사본만 바꾼다 ('적용' 때 저장)
            return
        if self._zone_dragging:
            self._zone_dragging = False  # 작업 사본만 바꾼다 ('적용' 때 저장)
            return
        if self._drag_index is None:
            return
        index = self._drag_index
        self._drag_index = None
        self._drag_point = None
        problem = self.engine.move_calibration_corner(index, x, y)
        self.engine.corner_problem = problem if problem in CORNER_PROBLEM_TEXTS else None
        self._after_calibration_edit()

    def _on_camera_right_clicked(self) -> None:
        """오른쪽 클릭: 마지막으로 찍은 점을 취소한다 (색 추출 모드에서는 색 추출 취소)."""
        if self.engine.marker.active:
            if self._marker_drag is not None:
                self._marker_drag = None  # 끄는 중이면 끌기만 그만둔다 (점은 원래 자리에)
            else:
                self.engine.marker.undo()
            self._update_calibration_guide()
            return
        if self._sim_aim is not None:
            self._sim_aim = None  # 28단계: 끌던 공 놓기 취소 (치지 않음)
            self.camera_label.free_drag = False
            return
        if self._pick_mode:
            self._cancel_color_pick()
            return
        if self._edit_mode == EDIT_HOLES:
            self._hole_edit_remove_at_hover()  # 31단계: 홀컵 위에서 오른쪽 클릭 = 지우기
            return
        if self._edit_mode == EDIT_ZONE:
            return
        self._drag_index = None
        self._drag_point = None
        if self.engine.undo_last_corner():
            self._after_calibration_edit()

    def _marker_press(self, x: int, y: int) -> None:
        """마커 수동: 찍어 둔 점 근처를 누르면 그 점을 잡고, 아니면 다음 번호의 점을 찍는다."""
        marker = self.engine.marker
        session = marker.session
        if not session.can_edit:
            return
        if session.points:
            reach = CORNER_DRAG_RADIUS_SCREEN_PX * (self.camera_label.display_scale() or 1.0)
            no, distance = min(
                ((no, math.hypot(px - x, py - y)) for no, (px, py) in session.points.items()), key=lambda item: item[1]
            )
            if distance <= reach:
                self._marker_drag = {"no": no, "press": (x, y), "point": None}
                return
        clicked = marker.click(x, y)
        self._update_calibration_guide()
        if clicked is not None and not clicked[1]:
            self._show_temporary_status(f"{clicked[0]}번 점 - 흰 점을 못 찾아 클릭한 위치를 썼습니다")

    def _on_camera_hovered(self, x: int, y: int) -> None:
        self._hover_point = (x, y)
        self._update_magnifier()

    def _on_camera_left(self) -> None:
        self._hover_point = None
        self.magnifier.hide()

    # ------------------------------------------------------------------
    # 31단계: 홀컵 지정 모드 · 시작 구역 끌어서 옮기기
    # ------------------------------------------------------------------
    @property
    def _hole_edit(self) -> bool:
        """홀컵 지정 모드인지 (예전 이름과 호환)."""
        return self._edit_mode == EDIT_HOLES

    def _can_start_edit(self) -> bool:
        """지정 모드를 시작할 수 있는지 (캘리브레이션이 있고, 퍼팅 중이 아니고, 다른 모드가 아닐 때)."""
        if self._edit_mode is not None:
            return False
        if not self.calibration.is_calibrated():
            self._show_temporary_status("캘리브레이션을 먼저 해 주세요 (위치는 매트 mm로 저장합니다)")
            return False
        if self.tracker.shown_state == TrackerState.CALIBRATING:
            # 41단계: 4점이 저장된 캘리브레이션 중이면 캘리브레이션을 끝내고 이어서 지정 모드로 들어간다
            # (안내 띠가 '다음 단계'를 알려 줘도 눌리지 않아 막혀 있던 문제)
            self.engine.finish_calibration()
            self._after_calibration_edit()
        if self.tracker.shown_state in (TrackerState.ARMED, TrackerState.TRACKING, TrackerState.CALIBRATING):
            self._show_temporary_status("퍼팅 준비·추적·캘리브레이션 중에는 할 수 없습니다")
            return False
        return True

    def _start_hole_edit(self) -> None:
        """'홀컵 지정' 버튼: 홀컵 지정 모드를 시작한다. 바꾼 내용은 '적용'을 눌러야 저장된다."""
        if not self._can_start_edit():
            return
        self._hole_draft = list(self.engine.hole_positions_mm())
        self._enter_edit(EDIT_HOLES)

    def _start_zone_edit(self) -> None:
        """'시작 위치 등록' 버튼 (37단계): 시작 구역 지정 모드. 원을 끌어 놓고 '적용'을 누르면 저장된다.

        시작 구역이 아직 없으면 매트 왼쪽 가운데(퍼팅하는 쪽)에 원을 놓고 시작한다.
        """
        if not self._can_start_edit():
            return
        zone = self.engine.auto.start_zone
        if zone is None:
            zone = (self.calibration.mat_width_mm * 0.1, self.calibration.mat_height_mm / 2)
        self._zone_draft = (float(zone[0]), float(zone[1]))
        self._enter_edit(EDIT_ZONE)

    def _enter_edit(self, mode: str) -> None:
        self._edit_mode = mode
        self._hole_drag = None
        self._zone_dragging = False
        self._clean_acc = None
        self._update_edit_buttons()
        self._update_calibration_guide()

    def _exit_edit(self, message: str) -> None:
        self._edit_mode = None
        self._hole_drag = None
        self._zone_dragging = False
        self._hole_draft = []
        self._zone_draft = None
        self._update_edit_buttons()
        self._update_calibration_guide()
        self._show_temporary_status(message)

    def _apply_edit(self) -> None:
        """'적용': 작업 사본을 저장하고 모드를 끝낸다."""
        if self._edit_mode == EDIT_HOLES:
            self.engine.set_manual_holes(self._hole_draft)
            self._exit_edit(f"홀컵 {len(self._hole_draft)}개를 저장했습니다")
        elif self._edit_mode == EDIT_ZONE and self._zone_draft is not None:
            zone = self._zone_draft
            self.engine.set_start_zone(zone)
            message = f"시작 구역을 저장했습니다 ({zone[0]:.0f}, {zone[1]:.0f})mm"
            if not self.engine.auto.enabled:
                # 시작 구역은 자동 흐름에서 쓰므로, 꺼져 있으면 켠다
                self.engine.set_auto_enabled(True)
                message += " - 자동 흐름을 켰습니다"
            self._exit_edit(message)

    def _cancel_edit(self) -> None:
        """'취소': 작업 사본을 버리고 모드를 끝낸다 (저장된 값은 그대로)."""
        self._exit_edit("취소했습니다 - 저장된 값은 그대로입니다")

    def _clear_hole_draft(self) -> None:
        """'모두 지우기' (홀컵 지정 모드): 작업 사본의 홀컵을 모두 지운다 ('적용'해야 저장)."""
        if self._edit_mode != EDIT_HOLES or not self._hole_draft:
            return
        answer = QMessageBox.question(self, "모두 지우기", f"홀컵 {len(self._hole_draft)}개를 모두 지울까요? ('적용'을 눌러야 저장됩니다)")
        if answer != QMessageBox.Yes:
            return
        self._hole_draft = []
        self._update_calibration_guide()

    def _update_edit_buttons(self) -> None:
        """지정 모드면 '적용'·'취소'(+ 홀컵은 '모두 지우기')를 보이고, 다른 버튼은 막는다."""
        editing = self._edit_mode is not None
        self._edit_buttons[EDIT_APPLY_TEXT].setVisible(editing)
        self._edit_buttons[EDIT_CANCEL_TEXT].setVisible(editing)
        self._edit_buttons[EDIT_CLEAR_HOLES_TEXT].setVisible(self._edit_mode == EDIT_HOLES)
        self._update_button_states()

    def _hole_edit_press(self, x: int, y: int) -> None:
        """홀컵 지정 모드에서 왼쪽 클릭: 홀컵 근처면 잡고(끌어서 옮기기), 빈 곳이면 홀컵을 추가한다 (작업 사본)."""
        mm = self._view_point_to_mm(x, y)
        if mm is None:
            return
        index = self._nearest_draft_hole(mm)
        if index is not None:
            self._hole_drag = {"index": index, "mm": mm, "moved": False}
            return
        if not self._mm_inside_mat(mm):
            self._show_temporary_status("매트 안을 클릭하세요")
            return
        self._hole_draft.append(mm)
        self._update_calibration_guide()

    def _hole_edit_remove_at_hover(self) -> None:
        """오른쪽 클릭한 자리(마우스 위치)의 홀컵을 작업 사본에서 지운다."""
        self._hole_drag = None
        if self._hover_point is None:
            return
        mm = self._view_point_to_mm(*self._hover_point)
        if mm is None:
            return
        index = self._nearest_draft_hole(mm)
        if index is None:
            self._show_temporary_status("지울 홀컵 위에서 오른쪽 클릭하세요")
            return
        del self._hole_draft[index]
        self._update_calibration_guide()

    def _nearest_draft_hole(self, mm) -> int | None:
        """작업 사본에서 mm 점 근처(HOLE_GRAB_RADIUS_MM 안)의 가장 가까운 홀컵 순번."""
        best, best_distance = None, HOLE_GRAB_RADIUS_MM
        for index, (hx, hy) in enumerate(self._hole_draft):
            distance = ((hx - mm[0]) ** 2 + (hy - mm[1]) ** 2) ** 0.5
            if distance <= best_distance:
                best, best_distance = index, distance
        return best

    def _zone_edit_press(self, x: int, y: int) -> None:
        """시작 구역 지정 모드에서 왼쪽 클릭: 누른 자리로 원을 옮기고, 누른 채 끌면 따라온다 (작업 사본)."""
        mm = self._view_point_to_mm(x, y)
        if mm is None or not self._mm_inside_mat(mm):
            self._show_temporary_status("매트 안을 클릭하세요")
            return
        self._zone_draft = mm
        self._zone_dragging = True

    def _mm_inside_mat(self, mm) -> bool:
        calibration = self.calibration
        return 0 <= mm[0] <= calibration.mat_width_mm and 0 <= mm[1] <= calibration.mat_height_mm

    def _update_voice_button(self, enabled: bool) -> None:
        """38단계: 음성 버튼 글자·색(켜짐 = 골드)을 지금 상태에 맞춘다. 설정창 체크박스도 맞춘다."""
        self.voice_button.blockSignals(True)
        self.voice_button.setChecked(enabled)
        self.voice_button.blockSignals(False)
        self.voice_button.setText(VOICE_ON_TEXT if enabled else VOICE_OFF_TEXT)
        if self.settings_dialog is not None:
            self.settings_dialog.set_voice_enabled(enabled)

    def _on_rotate_button(self) -> None:
        """37단계: '화면 180도 회전' 버튼. 0도 <-> 180도 (확인 창)."""
        current = self.engine.preprocessor.rotate
        target = 0 if current == 180 else 180
        answer = QMessageBox.question(
            self,
            ROTATE_BUTTON_TEXT,
            f"화면을 {current}도 → {target}도로 돌립니다.\n시작 구역·홀컵·캘리브레이션도 함께 돌아갑니다. 계속할까요?",
        )
        if answer != QMessageBox.Yes:
            return
        self._on_rotation_requested(target)

    def _mm_to_frame(self, mm):
        """매트 mm -> 처리 프레임 좌표(정수). 계산이 안 되면 None."""
        point = self.calibration.real_to_pixel(*mm)
        return None if point is None else (int(round(point[0])), int(round(point[1])))

    def _draw_hole_markers(self, frame, to_draw, radius_of) -> None:
        """홀컵(H1, H2...)과 끄는 중인 홀컵을 그린다.

        to_draw(mm) -> 그림 좌표, radius_of(mm 점, mm 길이) -> 그림 길이(px).
        카메라 보기와 전체 보기가 같이 쓴다. 홀컵 지정 모드에서는 지정한 위치를 바로 그린다.
        """
        calibration = self.calibration
        cup_mm = float(self.engine.hole_settings.get("cup_radius_mm", 54))
        if self._edit_mode == EDIT_HOLES:
            self._draw_hole_draft(frame, to_draw, radius_of, cup_mm)
            return
        for hole in self.engine.static_objects.holes():
            center_mm = (hole.x_mm, hole.y_mm) if hole.x_mm is not None else calibration.pixel_to_real(hole.x, hole.y)
            if center_mm is None:
                continue
            center = to_draw(center_mm)
            if center is None:
                continue
            radius = max(3, radius_of(center_mm, cup_mm if hole.manual else None, hole))
            if self._show_trajectory and hole.hole == self._holed_cup():
                # 42단계: 공이 들어간 컵 - 골드로 채우고 "HOLE IN 3" (다음 퍼팅이 시작될 때까지)
                cv2.circle(frame, center, radius, START_POINT_COLOR_BGR, -1, cv2.LINE_AA)
                cv2.circle(frame, center, radius, (255, 255, 255), 2, cv2.LINE_AA)
                cv2.putText(
                    frame, f"HOLE IN {hole.hole}", (center[0] - 55, center[1] - radius - 8),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, START_POINT_COLOR_BGR, 2, cv2.LINE_AA,
                )
                continue
            cv2.circle(frame, center, radius, STATIC_OBJECT_COLOR_BGR, 2, cv2.LINE_AA)
            cv2.putText(
                frame, f"H{hole.hole}", (center[0] - 12, center[1] - radius - 6),
                cv2.FONT_HERSHEY_SIMPLEX, 0.6, STATIC_OBJECT_COLOR_BGR, 2, cv2.LINE_AA,
            )
    def _draw_hole_draft(self, frame, to_draw, radius_of, cup_mm: float) -> None:
        """37단계: 홀컵 지정 모드 - 작업 사본의 홀컵을 번호(H1~)와 함께 그린다. 끄는 중인 홀컵은 빨강."""
        numbers = hole_numbers_mm(self._hole_draft)
        for index, (center_mm, number) in enumerate(zip(self._hole_draft, numbers)):
            color = STATIC_OBJECT_COLOR_BGR
            if self._hole_drag is not None and self._hole_drag["index"] == index and self._hole_drag["moved"]:
                center_mm = self._hole_drag["mm"]
                color = EDIT_DRAG_COLOR_BGR
            center = to_draw(center_mm)
            if center is None:
                continue
            radius = max(3, radius_of(center_mm, cup_mm, None))
            cv2.circle(frame, center, radius, color, 2, cv2.LINE_AA)
            cv2.putText(
                frame, f"H{number}", (center[0] - 12, center[1] - radius - 6),
                cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2, cv2.LINE_AA,
            )

    # ------------------------------------------------------------------
    # 28단계: 시뮬레이터 - 마우스로 가상 공 치기, 모드 전환
    # ------------------------------------------------------------------
    def _view_point_to_mm(self, x: int, y: int):
        """카메라 화면에서 누른 점 -> 매트 mm 좌표 (캘리브레이션이 없으면 None).

        CameraLabel은 누른 위치를 '처리 프레임 크기' 기준 좌표로 알려 준다. 전체 보기에서는 화면에 보이는 그림이
        매트를 펼친 그림이라, 그 좌표의 비율(0~1)이 곧 매트 위 비율이다.
        """
        if not self.calibration.is_calibrated():
            return None
        if self._last_view == VIEW_MAT and self._frame_size:
            width, height = self._frame_size
            return (x / width * self.calibration.mat_width_mm, y / height * self.calibration.mat_height_mm)
        return self.calibration.pixel_to_real(x, y)

    def _sim_try_grab(self, x: int, y: int) -> bool:
        """시뮬레이터에서 가상 공 근처를 눌렀으면 '끌기'를 시작한다. 시작했으면 True."""
        if self.simulator is None or self.tracker.shown_state == TrackerState.CALIBRATING:
            return False
        ball_mm = self.simulator.ball_mm()
        point_mm = self._view_point_to_mm(x, y)
        if ball_mm is None or point_mm is None:
            return False
        if ((point_mm[0] - ball_mm[0]) ** 2 + (point_mm[1] - ball_mm[1]) ** 2) ** 0.5 > GRAB_RADIUS_MM:
            return False
        self._sim_aim = {"ball": ball_mm, "mouse": point_mm}
        # 28단계 보완: 끄는 동안은 영상 밖·창 밖까지 마우스를 따라간다 (공 왼쪽 공간이 좁아도 세게 칠 수 있게)
        self.camera_label.free_drag = True
        return True

    def _sim_aim_values(self):
        """끄는 중인 (속도, 각도). 끄는 중이 아니면 None."""
        if self._sim_aim is None:
            return None
        # 세기 배율·끄는 방식(당기기/밀기)은 시뮬레이터 설정(조작판에서 바꿈)을 따른다
        return self.simulator.drag_values(self._sim_aim["ball"], self._sim_aim["mouse"])

    def _sim_release(self, x: int, y: int) -> None:
        """끌던 공을 놓음: 끈 반대 방향으로, 끈 길이에 비례한 속도로 친다."""
        mouse_mm = self._view_point_to_mm(x, y)
        if mouse_mm is not None:
            self._sim_aim["mouse"] = mouse_mm
        values = self._sim_aim_values()
        self._sim_aim = None
        self.camera_label.free_drag = False
        if values is None or values[0] <= 0:
            return
        speed, angle = values
        try:
            putt = self.simulator.request_putt(speed=speed, angle=angle)
        except ValueError as error:
            self._show_temporary_status("공이 굴러가는 중입니다" if str(error) == "busy" else f"칠 수 없음 ({error})")
            return
        text = f"마우스 퍼팅: {putt['speed']:.0f}mm/s, {putt['angle']:.1f}도"
        if putt["pending"]:
            text += " - 공이 준비되면 칩니다"
        self._show_temporary_status(text)

    def _draw_sim_aim(self, frame, to_draw) -> None:
        """끄는 중이면 방향선·세기를 그린다. to_draw(mm 점) -> 그림 좌표."""
        values = self._sim_aim_values()
        if values is None:
            return
        ball_px = to_draw(self._sim_aim["ball"])
        mouse_px = to_draw(self._sim_aim["mouse"])
        if ball_px is None or mouse_px is None:
            return
        draw_aim(frame, ball_px, mouse_px, to_draw, self._sim_aim["ball"], values[0], values[1],
                 float(self.simulator.config["max_speed"]))

    def _toggle_sim_mode(self, checked: bool) -> None:
        """설정 메뉴 '시뮬레이터 모드': 프로그램을 다시 시작해서 진짜 <-> 시뮬레이터를 바꾼다.

        실행 중에 카메라·설정 파일을 바꿔 끼우면 놓치는 상태가 생기기 쉬워서, 깨끗하게 다시 시작하는 방식으로 했다.
        현장 설정 파일(settings.json)은 시뮬레이터가 건드리지 않으므로 진짜 모드로 돌아오면 그대로다.
        """
        want_sim = bool(checked)
        if want_sim == (self.engine.simulator is not None):
            return
        target = "시뮬레이터 모드(가상 퍼팅)" if want_sim else "진짜 모드(카메라)"
        answer = QMessageBox.question(
            self,
            "시뮬레이터 모드",
            f"프로그램을 다시 시작해서 {target}로 바꿉니다. 계속할까요?",
        )
        if answer != QMessageBox.Yes:
            self.sim_mode_action.blockSignals(True)
            self.sim_mode_action.setChecked(not want_sim)
            self.sim_mode_action.blockSignals(False)
            return
        from src.app import prepare_restart_environment, restart_command

        program, arguments, workdir = restart_command(want_sim)
        logger.info("모드 전환: %s로 다시 시작합니다", target)
        # 통신 포트·카메라를 먼저 놓아야 새로 시작한 프로그램이 바로 쓸 수 있다
        self.engine.shutdown()
        # 36단계: exe일 때 새 exe가 꺼져 가는 지금 프로그램의 임시 폴더를 쓰지 않게 한다
        prepare_restart_environment()
        QProcess.startDetached(program, arguments, workdir)
        QApplication.quit()

    def _accept_proposal(self) -> None:
        """'이 모서리로 확정': 자동 검출 제안을 저장한다."""
        self.engine.accept_calibration_proposal()
        self._after_calibration_edit()

    def _reject_proposal(self) -> None:
        """'직접 지정': 제안을 버리고 4점을 직접 찍는다."""
        self.engine.reject_calibration_proposal()
        self._after_calibration_edit()

    def _rescan_static_objects(self) -> None:
        """설정 메뉴 '고정 물체 다시 찾기 (고급)': 약 3초 동안 가만히 있는 공 색 물체(테이프·티 등)를 다시 모은다.

        37단계: 홀컵은 직접 지정하므로 보통은 필요 없다. 매트 위 흰 물체를 공으로 자꾸 잘못 볼 때만 쓴다
        (공을 모두 치운 뒤).
        """
        if not self.engine.rescan_static_objects():
            self._show_temporary_status("추적 대기·추적 중에는 고정 물체를 다시 찾을 수 없습니다")

    def _clear_static_objects(self) -> None:
        """37단계: 설정 메뉴 '고정 물체 모두 지우기 (홀컵 제외)'."""
        answer = QMessageBox.question(
            self, "고정 물체 모두 지우기", "자동으로 모은 고정 물체를 모두 지울까요? (직접 지정한 홀컵은 그대로입니다)"
        )
        if answer != QMessageBox.Yes:
            return
        removed = self.engine.clear_static_objects()
        self._show_temporary_status(f"고정 물체 {removed}개를 지웠습니다 (홀컵은 그대로)")

    def _on_static_scan_changed(self, active: bool) -> None:
        """고정 물체 수집이 시작되거나 끝났을 때: 메뉴 항목과 안내 띠를 바꾼다."""
        self.static_scan_action.setEnabled(not active)
        self._update_calibration_guide()
        if not active:
            count = len(self.engine.static_objects.objects)
            holes = len(self.engine.static_objects.holes())
            self._show_temporary_status(f"고정 물체 {count}개 (홀컵 {holes}개)")

    def _restart_calibration(self) -> None:
        """'다시 지정': 찍은 점을 모두 지우고 처음부터 (캘리브레이션 버튼과 같음)."""
        self._on_button_clicked("캘리브레이션")

    def _finish_calibration(self) -> None:
        """41단계 '캘리브레이션 완료': 모서리 지정을 끝내고 준비 상태(READY)로 간다."""
        self._drag_index = None
        self._drag_point = None
        if self.engine.finish_calibration():
            self._show_temporary_status("캘리브레이션 완료 - 공을 시작 구역에 놓으세요")
        self._after_calibration_edit()
        self._update_button_states()

    def _after_calibration_edit(self) -> None:
        """모서리를 찍거나 고친 뒤 상태 배지·안내 띠·경고 띠·궤적 패널을 다시 맞춘다."""
        self._update_status_badge()
        self._update_calibration_guide()
        self._update_warning_label()
        self._refresh_trajectory_view()
        # 41단계: 4점이 저장되면 '시작 위치 등록'·'홀컵 지정'이 바로 눌리도록 버튼 상태도 맞춘다
        self._update_button_states()

    def _update_marker_view(self) -> None:
        """마커 캘리브레이션이 시작되거나 끝났으면 오른쪽 버튼들을 바꾸고, 진행 중이면 안내를 고친다."""
        marker = self.engine.marker
        if marker.active != self._marker_shown:
            self._marker_shown = marker.active
            if marker.active:
                # 하던 일(홀컵·시작 구역 지정, 색 잡기, 모서리 끌기)은 저장하지 않고 끝낸다
                if self._edit_mode is not None:
                    self._exit_edit("마커 캘리브레이션을 시작해서 지정을 취소했습니다")
                if self._pick_mode:
                    self._cancel_color_pick()
                self._drag_index = self._drag_point = None
                self.magnifier.hide()
            self._marker_drag = None
            # 숨길 것을 먼저 숨긴다 (둘 다 보이는 순간이 있으면 자리가 모자라 창이 커진다)
            if not marker.active:
                self.marker_panel.hide()
            for widget in (*self._buttons.values(), self.marker_hint, self.hole_edit_button, self.stats_label):
                widget.setVisible(not marker.active)
            if marker.active:
                self.marker_panel.show()
            self.marker_hint.setText(hint_html(marker.last_end))
            # 끝난 직후에는 상태 알림이 여러 번 와서 배지가 덮이므로, 정한 시각까지 결과를 유지한다
            self._marker_end_until = 0.0 if marker.active else time.monotonic() + NOT_DETECTED_MESSAGE_DURATION_MS / 1000
            QTimer.singleShot(NOT_DETECTED_MESSAGE_DURATION_MS + 50, self._update_status_badge)
        if marker.active:
            self.marker_panel.refresh()

    def _update_calibration_guide(self) -> None:
        """캘리브레이션 안내 띠와 보조 버튼(확정/직접 지정/다시 지정)을 지금 상태에 맞게 보여준다."""
        self._update_marker_view()
        if self.engine.marker.active:
            for button in self._calibration_buttons.values():
                button.hide()
            text = guide_html(self.engine.marker.session)
            if self.guide_label.text() != text:
                self.guide_label.setText(text)
            if self.guide_label.isHidden():
                self.guide_label.show()
            return
        calibrating = self.tracker.shown_state == TrackerState.CALIBRATING
        has_proposal = calibrating and self.engine.calibration_proposal is not None
        self._calibration_buttons["이 모서리로 확정"].setVisible(has_proposal)
        self._calibration_buttons["직접 지정"].setVisible(has_proposal)
        self._calibration_buttons["다시 지정"].setVisible(calibrating)
        # 41단계: 4점이 저장돼 캘리브레이션이 유효할 때만 '캘리브레이션 완료'를 보여준다
        self._calibration_buttons[CALIBRATION_DONE_TEXT].setVisible(
            calibrating and not has_proposal and self.calibration.is_calibrated()
        )
        if self._pick_mode:
            # 색 추출 모드 안내가 캘리브레이션 안내보다 먼저다
            if self.guide_label.text() != COLOR_PICK_GUIDE_TEXT:
                self.guide_label.setText(COLOR_PICK_GUIDE_TEXT)
            if self.guide_label.isHidden():
                self.guide_label.show()
            return
        if self._edit_mode is not None and not calibrating:
            # 31·37단계: 지정 모드 안내 (무엇을 누르면 되는지 순서대로)
            text = self._edit_guide_text()
            if self.guide_label.text() != text:
                self.guide_label.setText(text)
            if self.guide_label.isHidden():
                self.guide_label.show()
            return
        if not calibrating:
            # 25단계: 고정 물체 수집 중 안내 > 26단계: 자동 흐름 안내 순서로 보여준다.
            # 단, 추적 대기·추적 중에는 "준비 완료 - 퍼팅하세요" 같은 자동 흐름 안내가 더 중요하다.
            auto_text = self.engine.auto_guide_text()
            busy = self.tracker.shown_state in (TrackerState.ARMED, TrackerState.TRACKING)
            if self.engine.static_scan_active and not (busy and auto_text):
                text = STATIC_SCAN_GUIDE_TEXT
            else:
                text = auto_text
            if text:
                if self.guide_label.text() != text:
                    self.guide_label.setText(text)
                if self.guide_label.isHidden():
                    self.guide_label.show()
            elif not self.guide_label.isHidden():
                self.guide_label.hide()
            self.magnifier.hide()
            return

        count = len(self.calibration.corners)
        size_text = f"{self.calibration.mat_width_mm:g}x{self.calibration.mat_height_mm:g}mm"
        if has_proposal:
            text = (
                "자동 검출 제안(하늘색 선)을 확인하세요. 맞으면 '이 모서리로 확정', "
                "아니면 '직접 지정'을 누르거나 바로 모서리를 클릭하세요."
            )
        elif count < 4:
            text = (
                f"좌상 → 우상 → 우하 → 좌하 순서로 실제 측정 영역({size_text})의 모서리를 클릭하세요 "
                f"({count}/4) · 오른쪽 클릭: 마지막 점 취소"
            )
        else:
            text = (
                "4점 완료·저장됨 - 점을 드래그해 미세 조정할 수 있습니다 · 오른쪽 클릭: 마지막 점 취소 · "
                f"다 됐으면 오른쪽 '{CALIBRATION_DONE_TEXT}'"
            )
        problem = self.engine.corner_problem
        if problem:
            text = f"저장하지 않음: {CORNER_PROBLEM_TEXTS.get(problem, problem)}. 다시 찍어 주세요.\n" + text
        if self.guide_label.text() != text:
            self.guide_label.setText(text)
        if self.guide_label.isHidden():
            self.guide_label.show()

    def _edit_guide_text(self) -> str:
        """37단계: 지정 모드 안내 문구."""
        if self._edit_mode == EDIT_HOLES:
            return (
                f"홀컵 지정 ({len(self._hole_draft)}개): 컵 가운데 클릭 = 추가 · 홀컵 끌기 = 옮기기 · "
                "홀컵 위 오른쪽 클릭 = 지우기  →  다 됐으면 오른쪽 '적용'(저장) / '취소'"
            )
        return (
            "시작 위치 등록: 매트에서 퍼팅할 자리를 클릭하거나 원을 끌어 놓으세요  →  "
            "오른쪽 '적용'(저장) / '취소'  (원 크기: 설정 > 프로필/매트 설정 > 시작 구역 지름)"
        )

    def _update_magnifier(self) -> None:
        """캘리브레이션 중 마우스 주변을 확대해서 돋보기 창에 보여준다 (모서리를 정확히 찍기 위해).

        화면에 보이는 영상 기준 MAGNIFIER_ZOOM배로 보이도록, 처리 프레임에서 작은 사각형을
        잘라 돋보기 크기로 키운다. 가운데 빨간 십자선이 지금 클릭될 위치다.
        """
        point = self._drag_point or self._hover_point
        frame = self._last_drawn_frame
        scale = self.camera_label.display_scale()
        magnifier_on = self.tracker.shown_state == TrackerState.CALIBRATING or self._pick_mode
        if self.engine.marker.active:
            magnifier_on = self.engine.marker.session.can_edit  # 자동에는 클릭할 것이 없다
        if not magnifier_on or point is None or frame is None or not scale:
            self.magnifier.hide()
            return
        # 돋보기 창 한 변이 프레임에서 몇 픽셀에 해당하는지 (화면 배율 x 확대 배율로 나눔)
        half = max(4, int(MAGNIFIER_SIZE * scale / MAGNIFIER_ZOOM / 2))
        x, y = point
        # 가장자리에서도 크기가 일정하도록 테두리를 검은색으로 채운 뒤 자른다
        padded = cv2.copyMakeBorder(frame, half, half, half, half, cv2.BORDER_CONSTANT, value=(0, 0, 0))
        crop = padded[y : y + 2 * half, x : x + 2 * half]
        zoomed = _enhance_for_magnifier(crop)
        _draw_magnifier_cross(zoomed)
        rgb = cv2.cvtColor(zoomed, cv2.COLOR_BGR2RGB)
        image = QImage(rgb.data, MAGNIFIER_SIZE, MAGNIFIER_SIZE, 3 * MAGNIFIER_SIZE, QImage.Format_RGB888).copy()
        self.magnifier.setPixmap(QPixmap.fromImage(image))

        # 돋보기 창은 마우스 오른쪽 아래에 띄우고, 화면 밖으로 나가면 반대편으로 옮긴다
        label_point = self.camera_label.to_label_point(point)
        if label_point is None:
            self.magnifier.hide()
            return
        offset = 24
        mx = int(label_point[0]) + offset
        my = int(label_point[1]) + offset
        if mx + MAGNIFIER_SIZE > self.camera_label.width():
            mx = int(label_point[0]) - offset - MAGNIFIER_SIZE
        if my + MAGNIFIER_SIZE > self.camera_label.height():
            my = int(label_point[1]) - offset - MAGNIFIER_SIZE
        self.magnifier.move(max(0, mx), max(0, my))
        if self.magnifier.isHidden():
            self.magnifier.show()
        self.magnifier.raise_()

    def _register_start_position(self) -> None:
        """엔진에게 검출된 공의 현재 좌표를 시작점으로 등록하게 한다.

        등록 순간 공이 검출되지 않았다면 등록하지 않고, 상태 배지에
        안내 문구만 잠깐 보여준 뒤 원래 상태 문구로 되돌린다
        (상태 전환은 일어나지 않는다). 공은 보이지만 매트 영역 밖이라
        무시된 경우에는 그 사실을 알 수 있는 문구를 따로 보여준다.
        """
        result = self.engine.register_start()
        if result == START_OK:
            self._update_status_badge()
        elif result == START_OUTSIDE_MAT:
            self._show_temporary_status(OUTSIDE_MAT_MESSAGE)
        elif result == START_NO_BALL:
            self._show_temporary_status(NOT_DETECTED_MESSAGE)
        # START_BAD_STATE: 버튼이 이미 비활성화돼 있어 여기까지 오지 않는다

    def _save_result(self) -> None:
        """'저장' 버튼: 엔진에게 이번 측정 결과를 SQLite DB에 기록하게 한다.

        캘리브레이션이 안 됐거나 궤적이 너무 짧아(점 2개 미만) 통계를 계산할
        수 없으면 저장하지 않고 안내만 잠깐 보여준다. 저장에 성공하면
        "저장 완료"를 잠깐 보여준다.
        """
        status, _result_id = self.engine.save_result()
        if status == SAVE_OK:
            self._show_temporary_status(SAVE_SUCCESS_MESSAGE)
        elif status == SAVE_NOT_CALIBRATED:
            self._show_temporary_status(SAVE_NEEDS_CALIBRATION_MESSAGE)
        elif status == SAVE_NO_TRAJECTORY:
            self._show_temporary_status(SAVE_NO_TRAJECTORY_MESSAGE)

    def _show_temporary_status(self, message: str) -> None:
        """상태 배지에 message를 잠깐 보여준 뒤 원래 상태 문구로 되돌린다."""
        self.status_label.setText(f"상태: {message}")
        QTimer.singleShot(NOT_DETECTED_MESSAGE_DURATION_MS, self._update_status_badge)

    def _update_status_badge(self) -> None:
        """상단 상태 배지를 현재 Tracker 상태 문구로 갱신한다.

        FINISHED 상태이고 종료 사유(Tracker.finish_reason)가 있으면
        "상태: 추적 완료 (정지 감지)"처럼 사유도 함께 보여준다.
        CALIBRATING 상태면 몇 번째 모서리를 찍어야 하는지 안내한다.
        """
        text = f"상태: {self.tracker.shown_state.value}"
        if self.tracker.shown_state == TrackerState.FINISHED and self.tracker.shown_finish_reason:
            if self.tracker.shown_finish_hole is not None:
                text += f" ({self.tracker.shown_finish_reason} - {self.tracker.shown_finish_hole}번 컵)"
            else:
                text += f" ({self.tracker.shown_finish_reason})"
        elif self.engine.marker.active:
            text = "상태: 마커 캘리브레이션 중"
        elif time.monotonic() < self._marker_end_until and self.engine.marker.last_end is not None:
            text = f"상태: {end_text(self.engine.marker.last_end)}"
        elif self.tracker.shown_state == TrackerState.CALIBRATING:
            count = len(self.calibration.corners)
            if count < 4:
                text += f" ({count}/4 - {CORNER_NAMES[count]} 클릭)"
            else:
                text += " (4/4 완료)"
        self.status_label.setText(text)

    def _update_button_states(self) -> None:
        """현재 상태에서 허용되지 않는 버튼은 비활성화한다."""
        editing = self._edit_mode is not None
        # 41단계: 캘리브레이션 중이라도 4점이 저장됐으면(is_calibrated) 시작 구역·홀컵 지정을 누를 수 있다
        # (누르면 캘리브레이션을 끝내고 지정 모드로 들어간다 - _can_start_edit)
        busy = self.tracker.shown_state in (TrackerState.ARMED, TrackerState.TRACKING)
        for name, button in self._buttons.items():
            if editing:
                button.setEnabled(False)  # 37단계: 지정 모드 중에는 '적용'·'취소'만
            elif name == "시작 위치 등록":
                # 37단계: 시작 구역 지정 모드 버튼 (캘리브레이션이 있고 퍼팅 중이 아닐 때)
                button.setEnabled(self.calibration.is_calibrated() and not busy)
            else:
                button.setEnabled(self.tracker.can(BUTTON_ACTIONS[name]))
        if hasattr(self, "hole_edit_button"):
            self.hole_edit_button.setEnabled(not editing and self.calibration.is_calibrated() and not busy)
        if hasattr(self, "rotate_button"):
            self.rotate_button.setEnabled(not editing and not self.engine.marker.active and self.tracker.shown_state not in (TrackerState.ARMED, TrackerState.TRACKING))

    def _update_start_point_label(self) -> None:
        """등록된 시작점 좌표를 배지에 표시한다. 없으면 '-'."""
        self.start_point_label.setText(f"시작점: {self._format_point(self.tracker.shown_start_position)}")

    def _update_stop_point_label(self) -> None:
        """정지 판정으로 멈춘 좌표를 배지에 표시한다. 없으면 '-'."""
        self.stop_point_label.setText(f"정지점: {self._format_point(self.tracker.shown_stop_position)}")

    def _format_point(self, pixel_point: tuple | None) -> str:
        """좌표 배지에 표시할 문자열을 만든다.

        캘리브레이션이 됐으면 매트 실제 좌표(mm)로 바꿔서 보여주고,
        아직 안 됐으면 픽셀 좌표를 px 단위로 보여준다 (캘리브레이션
        전에도 앱을 계속 쓸 수 있도록 하는 대체 표시).
        """
        if pixel_point is None:
            return "-"
        if self.calibration.is_calibrated():
            real = self.calibration.pixel_to_real(*pixel_point)
            if real is not None:
                return f"({real[0]:.0f}, {real[1]:.0f})mm"
        x, y = pixel_point
        return f"({x}, {y})px"

    def _open_tuning_dialog(self) -> None:
        """'설정 > 검출 설정...' 메뉴를 눌렀을 때 HSV 튜닝 창을 연다."""
        # 35단계: 지운 프로필은 빼고, 공 인식에 함께 쓰는 색 목록도 함께 넘긴다
        active_profile, profiles = self.engine.profiles()
        detect_keys = self.engine.detect_profiles()

        if self.tuning_dialog is None:
            self.tuning_dialog = TuningDialog(profiles, active_profile, self, detect_keys)
            self.tuning_dialog.values_changed.connect(self._on_tuning_values_changed)
            self.tuning_dialog.saved.connect(self._on_tuning_profile_saved)
            self.tuning_dialog.finished.connect(self._on_tuning_dialog_closed)
            self.tuning_dialog.pick_requested.connect(self._start_color_pick)
            self.tuning_dialog.detect_toggled.connect(self._on_detect_toggled)
            self.tuning_dialog.delete_requested.connect(self._on_profile_delete_requested)
        else:
            self.tuning_dialog.refresh_profiles(profiles, active_profile, detect_keys)

        self.tuning_dialog.show()
        self.tuning_dialog.raise_()
        self.tuning_dialog.activateWindow()

    def _on_tuning_values_changed(self, lower: list, upper: list) -> None:
        """튜닝 창 슬라이더가 움직일 때마다 마스크 미리보기에 쓸 범위를 갱신한다.

        미리보기 중에는 엔진이 검출·추적을 멈추고 프레임만 넘겨 준다.
        """
        self._preview_hsv = (lower, upper)
        self.engine.detection_paused = True

    def _on_tuning_dialog_closed(self) -> None:
        """튜닝 창이 닫히면 마스크 미리보기·색 추출 모드를 끄고 엔진의 검출을 다시 켠다."""
        self._preview_hsv = None
        self._pick_mode = False
        self.engine.detection_paused = False
        self._update_calibration_guide()

    # ------------------------------------------------------------------
    # 24단계: 화면에서 공을 클릭해 색(HSV 범위) 잡기
    # ------------------------------------------------------------------
    def _start_color_pick(self, add: bool) -> None:
        """색 추출 모드로 들어간다. 카메라 화면에 마스크 대신 영상을 보여주고 공 클릭을 기다린다."""
        self._pick_mode = True
        self._pick_add = add
        # 검출을 멈추고 프레임만 받는다 (튜닝 미리보기와 같음)
        self.engine.detection_paused = True
        if self.tuning_dialog is not None:
            self.tuning_dialog.set_picking(True)
        self._update_calibration_guide()

    def _cancel_color_pick(self) -> None:
        self._pick_mode = False
        if self.tuning_dialog is not None:
            self.tuning_dialog.set_picking(False)
        if self._preview_hsv is None:
            self.engine.detection_paused = False
        self._update_calibration_guide()

    def _pick_color_at(self, x: int, y: int) -> None:
        """색 추출 모드에서 공을 클릭함: 주변 공 픽셀로 범위를 만들어 튜닝 창에 채운다 (저장은 아직)."""
        frame = self.engine.last_raw_frame
        self._pick_mode = False
        self._update_calibration_guide()
        if frame is None or self.tuning_dialog is None:
            return
        # 25단계: 공을 클릭한 자리가 고정 물체로 잘못 기억돼 있으면 지운다 (그대로 두면 공을 못 찾음)
        self.engine.forget_static_at(x, y)
        sample = sample_ball_pixels(frame, (x, y))
        if sample is None:
            self.tuning_dialog.apply_color_result(None, len(self._color_samples))
            return
        if not self._pick_add:
            self._color_samples = []
        self._color_samples.append(sample)
        corners = self.calibration.corners if len(self.calibration.corners) == 4 else None
        # 25단계: 캘리브레이션이 있으면 그 위치의 공 예상 면적과 비교한다
        # (32단계: 공 크기 보정 배율까지 곱한 '지금 쓰는' 예상 면적과 비교한다)
        expected = None
        if self.calibration.is_calibrated():
            expected = self.engine._expected_ball_area(x, y)
            if expected:
                # 35단계: 지금 고친 색(프로필)에 자기 공 크기 보정이 있으면 그 값 기준으로 비교한다
                expected *= self._profile_scale_ratio(self._editing_profile())
        result = auto_color_range(frame, self._color_samples, corners, expected)
        if result is not None:
            logger.info(
                "공 색 추출 (샘플 %d개): HSV %s ~ %s (여유 x%g), 공 %s 면적 %.0fpx² 지름 %.1fpx 원형도 %.2f, "
                "매트 위 다른 덩어리 %d개, 면적 제안 %d ~ %d",
                len(self._color_samples),
                result.hsv_lower,
                result.hsv_upper,
                result.margin_scale,
                "찾음" if result.ball_found else "못 찾음",
                result.ball_area,
                result.ball_diameter,
                result.ball_circularity,
                result.other_blobs,
                result.suggested_min_area,
                result.suggested_max_area,
            )
            if result.area_ratio is not None:
                logger.info(
                    "  공 예상 면적 %.0fpx² 대비 x%.2f%s",
                    result.expected_area,
                    result.area_ratio,
                    " - " + result.area_warning if result.area_warning else "",
                )
            self._adjust_ball_size(result)
        self.tuning_dialog.apply_color_result(result, len(self._color_samples))

    def _adjust_ball_size(self, result) -> None:
        """32단계: 클릭한 공이 예상 크기와 많이 다르면 공 크기 보정 배율을 실제 크기에 맞춘다.

        흰 공은 빛이 번져서 계산(42.67mm)보다 크게 잡힐 수 있고, 그러면 '크기가 안 맞다'며 공을 모두
        걸러 버린다(현장: x1.7). 공이 둥글게 잘 잡혔을 때만(원형도 0.7 이상) 고친다.

        35단계: 예전에는 하나뿐인 배율(ball.area_scale)을 바꿔서, 다른 색 공을 찍으면 흰 공 인식이 깨졌다
        (현장: 주황 공 x3.00, 분홍 공 하이라이트 x0.52 → 흰 공이 '너무 큼'으로 걸러짐).
        이제는 지금 고치는 색(프로필)의 배율로 기억해 두었다가, 그 프로필을 '저장'할 때 함께 저장한다.
        """
        ratio = result.area_ratio
        self._pending_area_scale = None
        if ratio is None or not result.ball_found or result.ball_circularity < BALL_SIZE_FIX_MIN_CIRCULARITY:
            return
        if BALL_SIZE_OK_RANGE[0] <= ratio <= BALL_SIZE_OK_RANGE[1]:
            return  # 이미 잘 맞는다
        base = float(self.engine.ball.get("area_scale", 1.0) or 1.0)
        old = base * self._profile_scale_ratio(self._editing_profile())
        new = min(MAX_BALL_AREA_SCALE, max(MIN_BALL_AREA_SCALE, old * ratio))
        self._pending_area_scale = round(new, 3)
        self._show_temporary_status(
            f"공 크기 보정: 이 색의 공이 계산보다 x{ratio:.2f} - 배율 x{old:.2f} → x{new:.2f} ('저장'하면 적용)"
        )

    def _editing_profile(self) -> dict | None:
        """35단계: 검출 설정 창에서 지금 고치고 있는 프로필 (새 이름을 입력 중이면 None)."""
        if self.tuning_dialog is None:
            return None
        key = self.tuning_dialog.current_key()
        if key is None:
            return None
        _active, profiles = self.engine.profiles()
        return profiles.get(key)

    def _profile_scale_ratio(self, profile: dict | None) -> float:
        """35단계: 이 프로필의 공 크기 보정 / 기본 보정 (프로필에 없으면 1.0)."""
        base = float(self.engine.ball.get("area_scale", 1.0) or 1.0)
        own = (profile or {}).get("area_scale")
        if isinstance(own, bool) or not isinstance(own, (int, float)) or own <= 0 or base <= 0:
            return 1.0
        return float(own) / base

    def _on_tuning_profile_saved(self, key: str, profile: dict) -> None:
        """'저장'을 누르면 config/settings.json에 반영하고 검출기를 새로 만든다."""
        settings = load_settings()
        detection_settings = settings.setdefault("detection", {})
        profiles = detection_settings.setdefault("profiles", {})
        merged = {**profiles.get(key, {}), **profile}
        if self._pending_area_scale is not None:
            # 35단계: 색 잡기에서 잰 공 크기 보정을 이 색(프로필)에 저장한다
            merged["area_scale"] = self._pending_area_scale
            self._pending_area_scale = None
        profiles[key] = merged
        detection_settings["active_profile"] = key
        # 35단계: 지웠던 이름으로 다시 저장하면 '지운 목록'에서 뺀다
        detection_settings["deleted_profiles"] = [k for k in detection_settings.get("deleted_profiles") or [] if k != key]
        save_settings(settings)

        # 35단계: 저장한 색은 바로 공 인식에 쓴다 (등록된 색이면 자동으로 인식)
        keys = self.engine.detect_profiles()
        if key not in keys:
            keys.append(key)
        used = self.engine.set_detect_profiles(keys)  # 저장 + 검출기 다시 만들기
        if self.tuning_dialog is not None:
            self.tuning_dialog.set_detect_keys(used)

    def _on_detect_toggled(self, key: str, checked: bool) -> None:
        """35단계: 검출 설정 창의 '이 색으로 공 인식하기' 체크박스."""
        keys = self.engine.detect_profiles()
        if checked and key not in keys:
            keys.append(key)
        elif not checked:
            keys = [k for k in keys if k != key]
        used = self.engine.set_detect_profiles(keys)
        if self.tuning_dialog is not None:
            self.tuning_dialog.set_detect_keys(used)
        _active, profiles = self.engine.profiles()
        names = ", ".join(profiles[k].get("name", k) for k in used)
        self._show_temporary_status(f"공 인식 색: {names}")

    def _on_profile_delete_requested(self, key: str) -> None:
        """35단계: 검출 설정 창의 '삭제' 버튼."""
        result = self.engine.delete_profile(key)
        if result == "last_profile":
            self._show_temporary_status("프로필은 최소 1개가 있어야 합니다")
            return
        if result != "OK":
            return
        active, profiles = self.engine.profiles()
        if self.tuning_dialog is not None:
            self.tuning_dialog.refresh_profiles(profiles, active, self.engine.detect_profiles())
        if self.settings_dialog is not None:
            self.settings_dialog.reload_from_settings()
        self._show_temporary_status("검출 색을 삭제했습니다")

    def _on_lens_autofit(self) -> None:
        """30단계: 설정창의 '왜곡 자동 맞추기' 버튼. 엔진이 값을 찾고(약 1~2초), 결과를 설정창에 보여준다.

        계산하는 동안 화면이 잠깐 멈추므로 마우스 커서를 '기다림'으로 바꿔 둔다.
        """
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            result = self.engine.auto_fit_lens()
        finally:
            QApplication.restoreOverrideCursor()
        calibration = self.engine.calibration
        self.settings_dialog.show_autofit_result(result, calibration.mat_width_mm, calibration.mat_height_mm)

    def _on_rotation_requested(self, degrees: int) -> None:
        """31단계: 설정창의 '화면 180도 회전'. 엔진이 회전을 바꾸고 mm 위치(시작 구역·홀컵)도 함께 옮겨 저장한다."""
        if self.engine.set_rotation(degrees):
            # 매트 맞춤 모서리도 함께 바뀌었으므로 설정창 값을 다시 읽는다 (37단계: 회전 버튼은 설정창 없이도 부른다)
            if self.settings_dialog is not None:
                self.settings_dialog.reload_from_settings()
            if self.calibration.is_calibrated():
                self._show_temporary_status(f"화면 회전 {degrees}도 - 캘리브레이션·시작 구역·홀컵도 함께 돌렸습니다")
            else:
                self._show_temporary_status(f"화면 회전 {degrees}도 - 캘리브레이션을 다시 해 주세요")
            self._after_calibration_edit()

    def _open_settings_dialog(self) -> None:
        """'설정 > 프로필/매트 설정...' 메뉴를 눌렀을 때 설정 창을 연다."""
        if self.settings_dialog is None:
            self.settings_dialog = SettingsDialog(self)
            self.settings_dialog.settings_changed.connect(self._on_settings_changed)
            self.settings_dialog.protocol_settings_changed.connect(
                self._on_protocol_settings_changed
            )
            # 렌즈 왜곡 보정(k1·k2·매트에 맞춰 확대): 엔진의 전처리 값을 바로 바꿔 카메라 영상에 반영 (미리보기)
            # preview=True: 슬라이더를 움직이는 동안은 '처리 조건 바뀜' 로그를 쌓지 않는다
            self.settings_dialog.lens_preview.connect(lambda lens: self.engine.set_lens(**lens, preview=True))
            self.settings_dialog.lens_preview_finished.connect(self.engine.end_k1_preview)
            # 30단계: 왜곡 자동 맞추기
            self.settings_dialog.lens_autofit_requested.connect(self._on_lens_autofit)
            # 31단계: 화면 180도 회전
            self.settings_dialog.rotation_requested.connect(self._on_rotation_requested)
            # 38단계: 음성 안내 설정·들어 보기
            self.settings_dialog.voice_changed.connect(self.voice.update_settings)
            self.settings_dialog.voice_test_requested.connect(self.voice.test)
            self.settings_dialog.grid_toggled.connect(self._on_grid_toggled)
            self.settings_dialog.detection_debug_toggled.connect(self.engine.set_detection_debug)
            self.settings_dialog.auto_toggled.connect(self._on_auto_toggled)
            # 33단계: 시작 구역 지름
            self.settings_dialog.zone_size_changed.connect(lambda diameter: self.engine.set_zone_radius(diameter / 2))
            self.settings_dialog.trajectory_toggled.connect(self._on_trajectory_toggled)
        else:
            # 그 사이 다른 곳(HSV 튜닝 등)에서 바뀐 내용도 반영되도록 다시 불러온다.
            self.settings_dialog.reload_from_settings()

        # 자동 흐름 체크박스를 지금 값으로 맞춘다 (바꾸는 동안 시그널이 나가지 않게 막는다)
        self.settings_dialog.auto_checkbox.blockSignals(True)
        self.settings_dialog.auto_checkbox.setChecked(self.engine.auto.enabled)
        self.settings_dialog.auto_checkbox.blockSignals(False)
        self.settings_dialog.zone_size_input.blockSignals(True)
        self.settings_dialog.zone_size_input.setValue(int(round(self.engine.auto.zone_radius_mm * 2)))
        self.settings_dialog.zone_size_input.blockSignals(False)
        self.settings_dialog.trajectory_checkbox.blockSignals(True)
        self.settings_dialog.trajectory_checkbox.setChecked(self._show_trajectory)
        self.settings_dialog.trajectory_checkbox.blockSignals(False)
        self.settings_dialog.show()
        self.settings_dialog.raise_()
        self.settings_dialog.activateWindow()

    def _on_settings_changed(self) -> None:
        """프로필/매트 설정 창에서 뭔가 저장되면 엔진이 검출기·캘리브레이션을 새로 불러온다."""
        self.engine.reload_settings()
        # 매트 크기가 바뀌었을 수 있으니(비율이 달라짐) 궤적 패널을 다시 그린다.
        self._refresh_trajectory_view()

    def _open_records_dialog(self) -> None:
        """'기록 > 기록 보기...' 메뉴를 눌렀을 때 저장된 측정 기록 창을 연다."""
        if self.records_dialog is None:
            self.records_dialog = RecordsDialog(self.storage, self)
        else:
            # 그 사이 새로 저장되거나 삭제된 기록이 반영되도록 다시 불러온다.
            self.records_dialog.refresh()

        self.records_dialog.show()
        self.records_dialog.raise_()
        self.records_dialog.activateWindow()

    def _on_frame_processed(self, result: FrameResult) -> None:
        """엔진이 한 프레임 처리를 마칠 때마다 불리는 함수. 결과를 화면에 그린다.

        카메라 읽기·검출·추적·앱 전송은 이미 엔진이 끝냈다. 여기서는 엔진이 넘겨 준
        원본 프레임 위에 공 윤곽·시작점·매트 테두리를 그려서 보여주기만 한다.
        """
        raw_frame = result.frame

        # 궤적 결과 패널을 카메라와 같은 좌표계로 그리기 위해 실제 프레임 크기를 기억해둔다.
        # 크기가 처음 정해지거나 바뀔 때만 패널을 다시 그린다 (매 프레임 다시 그리면 낭비).
        new_frame_size = (raw_frame.shape[1], raw_frame.shape[0])
        if self._frame_size != new_frame_size:
            self._frame_size = new_frame_size
            self.camera_label.set_frame_size(self._frame_size)
            self._refresh_trajectory_view()

        if result.paused and self._pick_mode:
            # 색 추출 모드: 마스크 대신 실제 영상을 보여줘야 공을 보고 클릭할 수 있다
            self.coord_label.setText("좌표: -")
            self._update_fps()
            self._last_drawn_frame = raw_frame
            if self._hover_point is not None:
                self._update_magnifier()
            self.camera_label.setPixmap(self._frame_to_pixmap(raw_frame, self.camera_label.size()))
            return

        if result.paused and self._preview_hsv is not None and not self.engine.marker.active:
            # 튜닝 중에는 원본 대신 마스크(검출 영역이 흰색)를 보여준다.
            lower, upper = self._preview_hsv
            mask = build_mask(raw_frame, lower, upper)
            self.coord_label.setText("좌표: -")
            self._update_fps()
            self.camera_label.setPixmap(self._mask_to_pixmap(mask))
            return

        render_started = time.perf_counter()
        self._update_coord_label(result.detection, result.outside_mat)
        self._update_view_buttons()
        view = self._effective_view()
        # 37단계: 캘리브레이션·지정 모드 중에는 여러 장 평균 낸 깨끗한 화면 위에 그린다
        base = self._clean_view_frame(result.frame)
        if view == VIEW_MAT:
            frame = self._compose_mat_view(result, base)
        else:
            frame = self._compose_camera_view(result, base)
        self._last_view_frame = frame
        self._last_view = view

        self._update_fps()
        self._update_warning_label()
        self._update_calibration_guide()
        if view == VIEW_CAMERA:
            # 37단계: 돋보기는 선·점을 그리기 전의 (평균 낸) 화면을 확대한다 - 모서리가 선에 가려지지 않게
            self._last_drawn_frame = base
            if self._hover_point is not None or self._drag_point is not None:
                self._update_magnifier()
        pixmap = self._frame_to_pixmap(frame, self.camera_label.size())
        self.camera_label.setPixmap(pixmap)
        self._record_render_time(time.perf_counter() - render_started, view)

    # ------------------------------------------------------------------
    # 27단계: 카메라 보기 / 전체 보기
    # ------------------------------------------------------------------
    def _clean_view_frame(self, frame):
        """37단계: 캘리브레이션·홀컵 지정·시작 구역 지정 중이면 최근 프레임들을 평균 낸 화면을 돌려준다.

        카메라는 사진을 압축(MJPG)해서 보내서 한 장 한 장에는 잡티·깨짐이 있다. 매트는 가만히 있으므로
        여러 장을 평균 내면 잡티가 사라져 모서리·컵이 또렷해진다 (움직이는 사람은 흐릿하게 남는다).
        화면 표시만 바꾸고 엔진(공 검출)은 그대로 원본을 쓴다. 그 밖의 때는 원본을 그대로 돌려준다.
        """
        wants = self.tracker.shown_state == TrackerState.CALIBRATING or self._edit_mode is not None
        if self.engine.marker.active:
            # 자동은 켜고 끄는 점이 평균에 섞여 흐려지므로 그대로 보여 준다. 수동은 점이 계속 켜져 있어 평균이 더 또렷하다
            wants = self.engine.marker.session.can_edit
        if not wants:
            self._clean_acc = None
            return frame
        if self._clean_acc is None or self._clean_acc.shape != frame.shape:
            self._clean_acc = frame.astype(np.float32)
        else:
            cv2.accumulateWeighted(frame, self._clean_acc, CLEAN_VIEW_ALPHA)
        return cv2.convertScaleAbs(self._clean_acc)

    def _compose_camera_view(self, result: FrameResult, base=None):
        """카메라 보기: 처리 프레임 위에 매트 윤곽·시작 구역·궤적·공 표시를 그린 그림을 돌려준다.

        그리는 순서 (뒤에 그린 것이 위에 보인다):
          격자선 → 매트 윤곽선·시작 구역 → 궤적 → 디버그(검색 영역·후보·고정 물체) → 공 검출 → 시작점
          → 캘리브레이션 모서리
        궤적을 공 표시보다 먼저 그려서, 선이 지금 공을 가리지 않게 한다.
        """
        # 엔진이 넘긴 원본은 다른 곳(캘리브레이션 등)에서도 쓰므로, 그림은 복사본에 그린다.
        # (37단계: base = 깨끗한 화면(평균)이 있으면 그 위에 그린다)
        frame = (result.frame if base is None else base).copy()
        if self._show_grid:
            # 격자선은 가장 먼저(맨 아래에) 그려서 공·모서리 표시를 가리지 않게 한다
            self._draw_grid(frame)

        if self.engine.marker.active:
            # 마커 캘리브레이션 중: 지금까지의 테두리·시작 구역은 그리지 않고, 이번에 찾은 것만 보여준다 (헷갈리지 않게)
            drag = self._marker_drag
            preview = (drag["no"], drag["point"]) if drag is not None and drag["point"] is not None else None
            draw_markers(frame, self.engine.marker.session, preview)
            return frame

        corners = list(self.calibration.corners)
        if self._drag_index is not None and self._drag_point is not None and len(corners) == 4:
            # 드래그 중인 점은 아직 저장 전이지만 새 위치로 미리 보여준다
            corners[self._drag_index] = self._drag_point
        if self.calibration.is_calibrated():
            # 4점을 다 찍은 직후(아직 CALIBRATING 상태일 때)도 매트 영역이 바로 확인되게 한다
            self._draw_mat_outline(frame, corners)
            if self.engine.auto.enabled or self._edit_mode == EDIT_ZONE:
                # 26단계: 자동 모드면 시작 구역을 얇은 원으로 항상 그린다 (37단계: 지정 모드면 빨강)
                self._draw_start_zone(frame)
            if self.tracker.shown_state != TrackerState.CALIBRATING:
                # 31단계: 홀컵(H1~)은 디버그 표시가 아니어도 항상 그린다 (직접 지정한 홀컵 확인용)
                def frame_radius(center_mm, radius_mm, hole):
                    if radius_mm is None:
                        return int(round(hole.radius))
                    point = self.calibration.real_to_pixel(*center_mm)
                    length = self.calibration.mm_radius_to_px(point, radius_mm) if point is not None else None
                    return int(round(length or 0))

                self._draw_hole_markers(frame, self._mm_to_frame, frame_radius)

        if self._show_trajectory and self.tracker.shown_state != TrackerState.CALIBRATING:
            # 27단계: 궤적을 카메라 화면 위에 픽셀 좌표 그대로 그린다. 시작점은 아래 _draw_start_point가 그린다.
            points = [(p.x, p.y) for p in self.tracker.shown_trajectory]
            stop = self.tracker.shown_stop_position
            # 42단계: 홀인이면 정지 위치(= 컵 중심)까지 선을 잇고 컵을 강조한다
            hole_point = stop if self._holed_cup() is not None else None
            self._paint_trajectory(frame, points, None, stop, hole_point)

        if result.candidates is not None:
            # 디버그 표시를 켰을 때만: 이번 프레임의 검색 영역(24단계)과 덩어리 정보,
            # 고정 물체(25단계, 파란 원)
            self._draw_static_objects(frame, [obj for obj in self.engine.static_objects.objects if obj.hole is None])
            self._draw_search_area(frame, result.search_plan)
            self._draw_debug_candidates(frame, result.candidates)
        if result.detection is not None:
            self._draw_detection(frame, result.detection)
        elif result.outside_mat:
            # 공은 보이지만 매트 밖이라 무시된 검출은 경고색으로 표시한다.
            self._draw_outside_mat_detection(frame, result.raw_detection)

        if self.tracker.shown_start_position is not None:
            self._draw_start_point(frame, self.tracker.shown_start_position)

        if self._sim_aim is not None:
            # 28단계: 마우스로 가상 공을 끄는 중 (방향선·세기)
            self._draw_sim_aim(frame, lambda mm: self.calibration.real_to_pixel(*mm))

        if self.tracker.shown_state == TrackerState.CALIBRATING:
            if self.engine.calibration_proposal is not None:
                self._draw_proposal(frame, self.engine.calibration_proposal)
            self._draw_calibration_corners(frame, corners)
            if self._drag_index is not None and self._drag_point is not None:
                cv2.circle(frame, self._drag_point, CALIBRATION_POINT_RADIUS + 4, DRAG_COLOR_BGR, 2)
        return frame

    def _compose_mat_view(self, result: FrameResult, base=None):
        """전체 보기: 캘리브레이션 영역을 위에서 반듯하게 펼친 그림 위에 mm 좌표로 그린다.

        펼치기(cv2.warpPerspective)는 src/ui/mat_view.py가 한다. 그 위에 시작 구역·홀컵·궤적·
        지금 공 위치를 매트 mm 좌표 → 출력 화면 좌표로 바꿔서 그린다.
        디버그 표시(검색 영역·후보)는 카메라 좌표 기준이라 전체 보기에서는 그리지 않는다.
        """
        calibration = self.calibration
        view = self._mat_view.render(result.frame if base is None else base, calibration)
        to_view = self._mat_view.mm_to_view

        zone_editing = self._edit_mode == EDIT_ZONE
        if self.engine.auto.enabled or zone_editing:
            zone_mm = self._zone_draft if zone_editing else self.engine.auto_zone_mm()
            if zone_mm is not None:
                cv2.circle(
                    view,
                    to_view(zone_mm),
                    self._mat_view.mm_length_to_view(self.engine.auto.zone_radius_mm),
                    EDIT_DRAG_COLOR_BGR if zone_editing else START_POINT_COLOR_BGR,
                    2 if zone_editing else 1,
                    cv2.LINE_AA,
                )

        def view_radius(center_mm, radius_mm, hole):
            if radius_mm is None:
                # 자동으로 찾은 홀컵: px 반경을 mm로 바꿔서 그린다
                px_per_mm = (calibration.mm_radius_to_px((hole.x, hole.y), 100.0) or 0) / 100.0
                radius_mm = hole.radius / px_per_mm if px_per_mm > 0 else 0
            return self._mat_view.mm_length_to_view(radius_mm)

        self._draw_hole_markers(view, to_view, view_radius)

        if self._show_trajectory:
            def pixel_to_view(point):
                mm = calibration.pixel_to_real(*point)
                return to_view(mm) if mm is not None else None

            points = [pixel_to_view((p.x, p.y)) for p in self.tracker.shown_trajectory]
            if all(point is not None for point in points):
                start = pixel_to_view(self.tracker.shown_start_position) if self.tracker.shown_start_position else None
                stop = pixel_to_view(self.tracker.shown_stop_position) if self.tracker.shown_stop_position else None
                hole_point = stop if self._holed_cup() is not None else None  # 42단계: 홀인이면 컵 중심까지
                self._paint_trajectory(view, points, start, stop, hole_point)

        if result.detection is not None:
            ball_mm = calibration.pixel_to_real(result.detection.x, result.detection.y)
            if ball_mm is not None:
                center = to_view(ball_mm)
                radius = self._mat_view.mm_length_to_view(MAT_VIEW_BALL_RADIUS_MM)
                cv2.circle(view, center, radius, BALL_CIRCLE_COLOR_BGR, BALL_CIRCLE_THICKNESS, cv2.LINE_AA)
                cv2.circle(view, center, BALL_CENTER_RADIUS, BALL_CENTER_COLOR_BGR, -1)
        if self._sim_aim is not None:
            self._draw_sim_aim(view, to_view)
        return view

    def _effective_view(self) -> str:
        """지금 실제로 보여줄 보기.

        사용자가 '전체 보기'를 골랐어도 다음 경우에는 카메라 보기로 보여준다 (끝나면 원래 보기로 돌아간다):
          - 캘리브레이션이 없거나 무효 (펼칠 기준이 없음)
          - 캘리브레이션 중(모서리 찍기), 색 잡기 중, HSV 튜닝 미리보기 중: 카메라 화면을 클릭해야 하므로
        """
        if self._view_mode != VIEW_MAT or not self.calibration.is_calibrated():
            return VIEW_CAMERA
        if self.tracker.shown_state == TrackerState.CALIBRATING or self._pick_mode or self._preview_hsv is not None:
            return VIEW_CAMERA
        return VIEW_MAT

    def _set_view_mode(self, mode: str) -> None:
        """보기 전환 버튼: 고른 보기를 기억하고 현장 파일(ui.view_mode)에 저장한다."""
        if mode == VIEW_MAT and not self.calibration.is_calibrated():
            mode = VIEW_CAMERA
        self._view_mode = mode
        settings = load_settings()
        settings.setdefault("ui", {})["view_mode"] = mode
        save_settings(settings)
        self._update_view_buttons()

    def _update_view_buttons(self) -> None:
        """보기 버튼의 선택·활성 상태를 지금 실제로 보여주는 보기에 맞춘다 (매 프레임 불려도 가볍다)."""
        effective = self._effective_view()
        forced = self._view_mode == VIEW_MAT and effective == VIEW_CAMERA
        mat_button = self.view_buttons[VIEW_MAT]
        # 캘리브레이션이 없거나, 캘리브레이션·색 잡기 중에는 '전체 보기'를 누를 수 없다
        mat_button.setEnabled(self.calibration.is_calibrated() and not forced)
        for mode, button in self.view_buttons.items():
            if button.isChecked() != (mode == effective):
                button.blockSignals(True)
                button.setChecked(mode == effective)
                button.blockSignals(False)

    def _on_trajectory_toggled(self, enabled: bool) -> None:
        """설정창의 '카메라 화면에 궤적 표시' 체크박스: 바로 적용하고 저장한다."""
        self._show_trajectory = bool(enabled)
        settings = load_settings()
        settings.setdefault("ui", {})["show_trajectory"] = self._show_trajectory
        save_settings(settings)

    def _record_render_time(self, elapsed: float, view: str) -> None:
        """화면 그리기 시간을 모아 두었다가 RENDER_LOG_INTERVAL_S마다 로그에 남긴다 (전체 보기 켬/끔 비교용)."""
        self._render_total += elapsed
        self._render_max = max(self._render_max, elapsed)
        self._render_count += 1
        now = time.perf_counter()
        if now - self._render_since < RENDER_LOG_INTERVAL_S:
            return
        logger.info(
            "화면 그리기 - 보기 %s, 평균 %.1fms, 최대 %.1fms, 화면 FPS %.1f",
            "전체 보기" if view == VIEW_MAT else "카메라 보기",
            self._render_total / self._render_count * 1000,
            self._render_max * 1000,
            self._fps,
        )
        self._render_total = 0.0
        self._render_max = 0.0
        self._render_count = 0
        self._render_since = now

    def _on_tracking_finished(self, *_reason) -> None:
        """정지·이탈 판정으로 TRACKING -> FINISHED 자동 전환이 일어났을 때 UI를 갱신한다."""
        self._update_status_badge()
        self._update_button_states()
        self._update_stop_point_label()
        self._refresh_trajectory_view()

    def _update_coord_label(self, detection: BallDetection | None, outside_mat: bool = False) -> None:
        """검출된 공의 중심 좌표를 상태 라벨 옆 배지에 표시한다.

        공을 아예 못 찾았을 때는 "-", 찾긴 했지만 매트 밖이라 무시된
        경우에는 "매트 밖"으로 구분해서 보여준다.
        """
        if detection is not None:
            self.coord_label.setText(f"좌표: {self._format_point((detection.x, detection.y))}")
        elif outside_mat:
            self.coord_label.setText("좌표: 매트 밖")
        else:
            self.coord_label.setText("좌표: -")

    @staticmethod
    def _draw_detection(frame, detection: BallDetection) -> None:
        """검출된 공 위치에 원과 중심점을 그린다. (frame을 그 자리에서 수정)"""
        center = (detection.x, detection.y)
        cv2.circle(frame, center, detection.radius, BALL_CIRCLE_COLOR_BGR, BALL_CIRCLE_THICKNESS)
        cv2.circle(frame, center, BALL_CENTER_RADIUS, BALL_CENTER_COLOR_BGR, -1)

    @staticmethod
    def _draw_outside_mat_detection(frame, detection: BallDetection) -> None:
        """매트 영역 밖이라 무시된 검출을 경고색 원으로 그린다. (frame을 그 자리에서 수정)

        공을 아예 못 찾은 것과 달리, 카메라에는 보이지만 캘리브레이션한
        매트 영역 밖이라 추적/기록에서 제외됐다는 것을 한눈에 알 수
        있게 한다 (매트 영역이 실제 이동 경로보다 좁게 잡혀서 궤적이
        중간에 끊기는 문제를 바로 알아챌 수 있다).
        """
        center = (detection.x, detection.y)
        cv2.circle(frame, center, detection.radius, OUTSIDE_MAT_DETECTION_COLOR_BGR, BALL_CIRCLE_THICKNESS)

    @staticmethod
    def _draw_start_point(frame, position: tuple) -> None:
        """등록된 시작점 위치에 골드 십자가 + 링을 그린다. (frame을 그 자리에서 수정)"""
        cv2.drawMarker(
            frame,
            position,
            START_POINT_COLOR_BGR,
            markerType=cv2.MARKER_CROSS,
            markerSize=START_POINT_MARKER_SIZE,
            thickness=START_POINT_THICKNESS,
        )
        cv2.circle(frame, position, START_POINT_RING_RADIUS, START_POINT_COLOR_BGR, START_POINT_THICKNESS)

    @staticmethod
    def _draw_proposal(frame, corners: list) -> None:
        """자동 검출 '제안' 모서리를 하늘색 선과 번호로 그린다 (아직 저장 전)."""
        points = np.array(corners, dtype=np.int32)
        cv2.polylines(frame, [points], isClosed=True, color=PROPOSAL_COLOR_BGR, thickness=2)
        for i, (x, y) in enumerate(corners, start=1):
            cv2.circle(frame, (int(x), int(y)), CALIBRATION_POINT_RADIUS, PROPOSAL_COLOR_BGR, 2)
            cv2.putText(
                frame,
                f"{i}?",
                (int(x) + 10, int(y) + 24),
                cv2.FONT_HERSHEY_SIMPLEX,
                CALIBRATION_FONT_SCALE,
                PROPOSAL_COLOR_BGR,
                CALIBRATION_FONT_THICKNESS,
                cv2.LINE_AA,
            )

    @staticmethod
    def _draw_calibration_corners(frame, corners: list) -> None:
        """캘리브레이션 중 클릭한 매트 모서리를 골드 점 + 번호로 그린다. (frame을 그 자리에서 수정)"""
        for i, (x, y) in enumerate(corners, start=1):
            x, y = int(round(x)), int(round(y))  # 모서리가 소수일 수 있는데, 그리기는 정수 픽셀만 받는다
            cv2.circle(frame, (x, y), CALIBRATION_POINT_RADIUS, START_POINT_COLOR_BGR, -1)
            cv2.putText(
                frame,
                str(i),
                (x + 10, y - 10),
                cv2.FONT_HERSHEY_SIMPLEX,
                CALIBRATION_FONT_SCALE,
                START_POINT_COLOR_BGR,
                CALIBRATION_FONT_THICKNESS,
                cv2.LINE_AA,
            )

    @staticmethod
    def _draw_grid(frame) -> None:
        """카메라 화면에 가로·세로 격자선을 그린다. 매트 테두리가 격자선과 나란하면 왜곡이 펴진 것."""
        height, width = frame.shape[:2]
        for i in range(1, GRID_DIVISIONS):
            x = round(width * i / GRID_DIVISIONS)
            y = round(height * i / GRID_DIVISIONS)
            cv2.line(frame, (x, 0), (x, height - 1), GRID_COLOR_BGR, GRID_THICKNESS)
            cv2.line(frame, (0, y), (width - 1, y), GRID_COLOR_BGR, GRID_THICKNESS)

    def _draw_start_zone(self, frame) -> None:
        """시작 구역(저장된 구역 또는 앱의 어드레스)을 얇은 골드 원으로 그린다. 끄는 중이면 빨간 원으로 그 자리에."""
        dragging = self._edit_mode == EDIT_ZONE  # 37단계: 지정 모드 중에는 작업 사본을 빨강으로
        zone_mm = self._zone_draft if dragging else self.engine.auto_zone_mm()
        if zone_mm is None:
            return
        center = self.calibration.real_to_pixel(*zone_mm)
        if center is None:
            return
        radius = self.calibration.mm_radius_to_px(center, self.engine.auto.zone_radius_mm)
        if not radius:
            return
        color = EDIT_DRAG_COLOR_BGR if dragging else START_POINT_COLOR_BGR
        cv2.circle(frame, (int(round(center[0])), int(round(center[1]))), int(round(radius)), color, 2 if dragging else 1, cv2.LINE_AA)

    def _on_auto_toggled(self, enabled: bool) -> None:
        """설정창의 '자동 흐름' 체크박스: 엔진에 바로 적용하고 저장한다."""
        self.engine.set_auto_enabled(enabled)

    def _clear_start_zone(self) -> None:
        """메뉴 '시작 구역 지우기'."""
        self.engine.set_start_zone(None)
        self._show_temporary_status("시작 구역을 지웠습니다 - '시작 위치 등록'을 하면 새로 저장됩니다")

    def _update_auto_label(self) -> None:
        self.auto_label.setText("자동: 켬" if self.engine.auto.enabled else "자동: 끔")

    @staticmethod
    def _draw_static_objects(frame, objects: list) -> None:
        """고정 물체(컵·티)를 파란 원으로 그린다. 홀컵이면 옆에 H1, H2...처럼 홀 번호를 쓴다."""
        for obj in objects:
            center = (int(round(obj.x)), int(round(obj.y)))
            cv2.circle(frame, center, max(2, int(round(obj.radius))), STATIC_OBJECT_COLOR_BGR, 2)
            if obj.hole is not None:
                cv2.putText(
                    frame,
                    f"H{obj.hole}",
                    (center[0] - 10, center[1] - int(obj.radius) - 6),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.6,
                    STATIC_OBJECT_COLOR_BGR,
                    2,
                    cv2.LINE_AA,
                )

    @staticmethod
    def _draw_debug_candidates(frame, candidates: list) -> None:
        """검출 디버그: 색 범위에 맞은 덩어리마다 면적(px²)·지름(px)·원형도를 글자로 쓴다.

        흰 글자 = 공 조건을 통과한 덩어리, 주황 = 크기 때문에 걸러짐, 분홍 = 모양 때문에 걸러짐,
        하늘색 = 고정 물체 자리라 뺌.
        25단계: 캘리브레이션이 있으면 '예상 대비 면적 비율'(예: x1.02, 컵은 x2.10)도 함께 쓴다.
        공이 x1.0 근처면 정상이다. 공인데 주황이면 ball.area_ratio_min/max(또는 캘리브레이션 전이면
        min_area/max_area)를 이 숫자에 맞게 고치면 된다.
        """
        colors = {
            None: DEBUG_ACCEPTED_COLOR_BGR,
            "size": DEBUG_REJECTED_COLOR_BGR,
            "shape": DEBUG_SHAPE_REJECTED_COLOR_BGR,
            "static": DEBUG_STATIC_REJECTED_COLOR_BGR,
        }
        for c in candidates:
            color = colors.get(c.reject, DEBUG_REJECTED_COLOR_BGR)
            cv2.circle(frame, (c.x, c.y), max(2, round(c.diameter / 2)), color, 1)
            text = f"A{c.area:.0f} D{c.diameter:.1f} C{c.circularity:.2f}"
            if c.area_ratio is not None:
                text += f" x{c.area_ratio:.2f}"
            cv2.putText(
                frame,
                text,
                (c.x + round(c.diameter / 2) + 4, c.y - 4),
                cv2.FONT_HERSHEY_SIMPLEX,
                DEBUG_FONT_SCALE,
                color,
                DEBUG_FONT_THICKNESS,
                cv2.LINE_AA,
            )

    @staticmethod
    def _draw_search_area(frame, plan) -> None:
        """검색 영역(ROI)을 얇은 사각형 + 원으로 그린다. 전체 검색이면 왼쪽 위에 글자로만 알린다."""
        if plan is None:
            return
        color = SEARCH_AREA_LOST_COLOR_BGR if plan.widened else SEARCH_AREA_COLOR_BGR
        if plan.roi is not None:
            x, y, w, h = plan.roi
            if w > 0 and h > 0:
                cv2.rectangle(frame, (x, y), (x + w - 1, y + h - 1), color, 1)
        if plan.center is not None and plan.radius is not None:
            center = (int(plan.center[0]), int(plan.center[1]))
            cv2.circle(frame, center, int(plan.radius), color, 1)
            cv2.drawMarker(frame, center, color, cv2.MARKER_CROSS, 10, 1)
        # OpenCV 글꼴은 한글을 못 쓰므로 영문으로 표시한다:
        # full = 전체, start = 시작점 주변, addr = 어드레스 주변, track = 예상 위치, lost = 놓쳐서 넓힘
        cv2.putText(frame, f"ROI: {plan.reason}", (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2, cv2.LINE_AA)

    def _on_grid_toggled(self, enabled: bool) -> None:
        self._show_grid = bool(enabled)

    def _update_warning_label(self, *_args) -> None:
        """엔진에 캘리브레이션 경고가 있으면 경고 띠를 보여주고, 없으면 숨긴다.

        - calibration_warning: 처리 조건이 바뀌어 캘리브레이션이 무효가 됨 (다시 해야 함)
        - calibration_notice: 매트 크기와 찍은 모양의 비율이 크게 다름 (크기 오타일 수 있음)
        """
        warning = self.engine.calibration_warning
        notice = self.engine.calibration_notice
        text = ""
        if warning:
            text = f"{warning} - '캘리브레이션' 버튼을 눌러 다시 지정하세요"
        elif notice:
            text = notice
        if text:
            if self.warning_label.text() != text:
                self.warning_label.setText(text)
            if self.warning_label.isHidden():
                self.warning_label.show()
        elif not self.warning_label.isHidden():
            self.warning_label.hide()

    @staticmethod
    def _draw_mat_outline(frame, corners: list) -> None:
        """캘리브레이션된 매트 영역(모서리 4점)을 얇은 골드 선으로 그린다. (frame을 그 자리에서 수정)"""
        if len(corners) != 4:
            return
        points = np.array(corners, dtype=np.int32)
        cv2.polylines(frame, [points], isClosed=True, color=MAT_OUTLINE_COLOR_BGR, thickness=MAT_OUTLINE_THICKNESS)

    def _show_camera_not_connected(self) -> None:
        """카메라 패널에 안내 문구를 표시하고 FPS·좌표 표시를 초기화한다.

        (검출 상태 자체는 엔진이 이미 비웠다. 여기서는 화면 표시만 정리한다.)
        """
        self.camera_label.setText(CAMERA_NOT_CONNECTED_TEXT)
        self.fps_label.setText("FPS: -")
        self.coord_label.setText("좌표: -")
        self._update_marker_view()  # 카메라가 끊겨도 마커 캘리브레이션의 남은 시간은 계속 줄어든다
        self._last_frame_time = None
        self._fps = 0.0

    def _update_fps(self) -> None:
        """프레임 간 실제 시간 간격을 재서 FPS를 계산하고 라벨에 표시한다."""
        now = time.perf_counter()
        if self._last_frame_time is not None:
            elapsed = now - self._last_frame_time
            if elapsed > 0:
                instant_fps = 1.0 / elapsed
                # 값이 프레임마다 크게 튀지 않도록 지수 이동 평균으로 부드럽게 만든다.
                if self._fps == 0.0:
                    self._fps = instant_fps
                else:
                    self._fps = self._fps * 0.9 + instant_fps * 0.1
                self.fps_label.setText(f"FPS: {self._fps:.1f}")
        self._last_frame_time = now

    def _frame_to_pixmap(self, frame, target_size) -> QPixmap:
        """OpenCV 프레임(BGR numpy 배열)을 target_size에 맞는 QPixmap으로 바꾼다."""
        rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        height, width, channels = rgb_frame.shape
        bytes_per_line = channels * width
        # numpy 배열 메모리가 QImage보다 먼저 해제되지 않도록 .copy()로 복사한다.
        image = QImage(
            rgb_frame.data, width, height, bytes_per_line, QImage.Format_RGB888
        ).copy()
        pixmap = QPixmap.fromImage(image)
        return pixmap.scaled(
            target_size,
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )

    def _refresh_trajectory_view(self) -> None:
        """궤적이 바뀌었을 때 화면을 갱신한다.

        27단계부터 궤적은 카메라 보기·전체 보기 위에 매 프레임 직접 그리므로(_compose_camera_view,
        _compose_mat_view) 여기서는 오른쪽 요약 통계만 다시 계산한다. 다음 프레임에 궤적도 새로 그려진다.
        """
        self._update_stats_panel()

    def _paint_trajectory(
        self, canvas, points: list, start_point: tuple | None, stop_point: tuple | None, hole_point: tuple | None = None
    ) -> None:
        """그림 위에 시작점(골드 점)·경로(라임 선)·현재 위치(흰 점)·정지 위치(골드 링)를 그린다.

        points/start_point/stop_point/hole_point는 이미 그 그림의 좌표계로 바꾼 값이어야 한다
        (카메라 보기는 처리 프레임 픽셀 그대로, 전체 보기는 mm를 출력 화면 좌표로 바꾼 값).
        start_point가 None이면 시작점은 그리지 않는다.
        42단계:
          - 흰 '현재 위치' 점은 추적 중(TRACKING)에만 그린다. 예전에는 끝난 뒤에도 마지막으로 본 자리
            (홀인이면 컵 옆)에 남아서 "컵에 들어갔는데 옆에 공 점이 남아 있다"로 보였다.
          - hole_point(홀인이면 들어간 컵 중심): 마지막 점에서 컵 중심까지 선을 이어 그리고, 정지 링은 그리지 않는다
            (컵은 _draw_hole_markers가 골드로 채워 강조한다).
        """
        if start_point is not None:
            cv2.circle(canvas, start_point, TRAJECTORY_START_RADIUS, START_POINT_COLOR_BGR, -1)

        self._draw_trajectory_segments(canvas, points)

        if hole_point is not None and points:
            self._draw_polyline(canvas, [points[-1], hole_point])

        if points and self.tracker.shown_state == TrackerState.TRACKING:
            cv2.circle(canvas, points[-1], TRAJECTORY_CURRENT_RADIUS, TRAJECTORY_CURRENT_COLOR_BGR, -1)

        if stop_point is not None and hole_point is None:
            cv2.circle(canvas, stop_point, TRAJECTORY_STOP_RADIUS, START_POINT_COLOR_BGR, TRAJECTORY_STOP_THICKNESS)

    def _holed_cup(self) -> int | None:
        """42단계: 방금 끝난 퍼팅이 홀인이면 그 컵 번호 (화면에 강조할 컵). 추적 중이면 None."""
        if self.tracker.shown_state == TrackerState.TRACKING:
            return None
        return self.tracker.shown_finish_hole

    def _draw_trajectory_segments(self, canvas, points: list) -> None:
        """points(캔버스 좌표계, 픽셀 그대로거나 mm 변환됨)를 선으로 잇는다.

        오검출이 섞였거나 공을 다시 옮겨서 생긴 큰 점프는 선으로 잇지
        않고 구간을 끊어서, 매트를 가로지르는 가짜 직선(부챗살)이 그려지지
        않게 한다. 점프 여부는 항상 '원본 픽셀' 궤적의 이동 거리 기준
        (Tracker.max_jump_distance)으로 판단한다 - 캔버스 좌표가 mm로
        바뀌어도(원근 변환 때문에 픽셀 거리와 mm 거리가 비례하지 않아도)
        판단 기준이 흔들리지 않게 하기 위해서다. points는 항상
        self.tracker.trajectory와 같은 순서·개수로 만들어진다고 가정한다.
        """
        if len(points) < 2:
            return

        px_trajectory = self.tracker.shown_trajectory

        segment = [points[0]]
        for i in range(1, len(points)):
            prev_px, curr_px = px_trajectory[i - 1], px_trajectory[i]
            px_distance = ((curr_px.x - prev_px.x) ** 2 + (curr_px.y - prev_px.y) ** 2) ** 0.5
            # 25단계: 기준은 그 위치 근처의 px 값 (캘리브레이션이 있으면 max_jump_distance_mm 기준)
            if px_distance >= self.tracker.max_jump_threshold((prev_px.x, prev_px.y)):
                if len(segment) >= 2:
                    self._draw_polyline(canvas, segment)
                segment = [points[i]]
            else:
                segment.append(points[i])

        if len(segment) >= 2:
            self._draw_polyline(canvas, segment)

    @staticmethod
    def _draw_polyline(canvas, segment: list) -> None:
        cv2.polylines(
            canvas,
            [np.array(segment, dtype=np.int32)],
            isClosed=False,
            color=TRAJECTORY_PATH_COLOR_BGR,
            thickness=TRAJECTORY_PATH_THICKNESS,
        )

    def _update_stats_panel(self) -> None:
        """오른쪽 요약 통계 패널을 갱신한다.

        FINISHED 상태이고 캘리브레이션이 됐고 궤적 점이 2개 이상이면
        cm·cm/초 단위로 실제 수치를 보여준다. 캘리브레이션이 안 됐으면
        px 대신 "캘리브레이션 후 표시됩니다" 안내로 대신한다.
        """
        if self.tracker.shown_state != TrackerState.FINISHED:
            self.stats_label.setText(STATS_PLACEHOLDER_TEXT)
            return

        if not self.calibration.is_calibrated():
            self.stats_label.setText(STATS_NEEDS_CALIBRATION_TEXT)
            return

        # 통계 계산은 엔진이 한다 (점이 2개 미만이면 None)
        current = self.engine.current_stats()
        if current is None:
            self.stats_label.setText(STATS_PLACEHOLDER_TEXT)
            return
        stats = current[0]

        # 25단계: 종료 사유 (홀인이면 컵 번호)
        reason = self.tracker.shown_finish_reason or "-"
        if self.tracker.shown_finish_hole is not None:
            reason += f" ({self.tracker.shown_finish_hole}번 컵)"

        # mm -> cm
        self.stats_label.setText(
            "<b>요약 통계</b><br>"
            f"결과: {reason}<br>"
            f"총 거리: {stats.total_distance / 10:.1f}cm<br>"
            f"소요 시간: {stats.duration:.2f}초<br>"
            f"평균 속도: {stats.average_speed / 10:.1f}cm/초<br>"
            f"최고 속도: {stats.max_speed / 10:.1f}cm/초<br>"
            f"직진성: {stats.straightness:.2f}"
        )

    def _mask_to_pixmap(self, mask) -> QPixmap:
        """흑백 마스크(numpy 2차원 배열)를 카메라 패널에 그릴 QPixmap으로 바꾼다."""
        height, width = mask.shape
        image = QImage(
            mask.data, width, height, width, QImage.Format_Grayscale8
        ).copy()
        pixmap = QPixmap.fromImage(image)
        return pixmap.scaled(
            self.camera_label.size(),
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )

    def resizeEvent(self, event) -> None:
        """창 크기가 바뀔 때.

        카메라 창(궤적 포함)은 다음 프레임에 지금 라벨 크기에 맞춰 비율을 유지하며 다시 그려진다
        (_frame_to_pixmap). 27단계에서 아래 궤적 창을 없앴으므로 따로 다시 그릴 것이 없다.
        """
        super().resizeEvent(event)

    def _update_app_label(self, *_args) -> None:
        """상단의 앱 통신 상태 문구를 서버의 현재 상태로 갱신한다."""
        server = self.protocol_server
        if not server.enabled:
            text = "앱: 꺼짐"
        elif not server.is_listening():
            # 같은 포트를 다른 프로그램이 쓰고 있을 때 등
            text = f"앱: 포트 {server.port} 사용 불가"
        elif server.client_count() > 0:
            text = f"앱: 접속 {server.client_count()}대 (포트 {server.port})"
        else:
            text = f"앱: 대기 중 (포트 {server.port})"
        self.app_label.setText(text)

    def _on_protocol_settings_changed(self) -> None:
        """설정창에서 앱 통신 설정이 저장되면 서버를 새 설정으로 다시 시작한다."""
        protocol = load_settings().get("protocol", {})
        ok = self.protocol_server.apply_settings(
            protocol.get("enabled", DEFAULT_PROTOCOL_ENABLED),
            protocol.get("port", DEFAULT_PROTOCOL_PORT),
        )
        self._update_app_label()
        if not ok:
            QMessageBox.warning(
                self,
                "앱 통신",
                f"포트 {self.protocol_server.port}을(를) 열 수 없습니다.\n"
                "다른 프로그램이 이미 사용 중일 수 있습니다. 다른 포트를 지정해 주세요.",
            )

    def _refresh_after_engine_change(self) -> None:
        """앱 명령 등으로 엔진 상태가 바뀌었을 때, 버튼을 눌렀을 때와 같게 화면을 갱신한다."""
        # 엔진이 시작될 때도 이 알림이 온다 -> 통신 상태 문구("포트 사용 불가" 등)도 다시 맞춘다
        self._update_app_label()
        self._update_auto_label()
        self._update_calibration_guide()
        self._update_status_badge()
        self._update_button_states()
        self._update_start_point_label()
        self._update_stop_point_label()
        self._refresh_trajectory_view()

    def closeEvent(self, event) -> None:
        """창을 닫을 때 열려 있는 대화상자를 닫는다.

        엔진(카메라·타이머·통신 서버) 정리는 프로그램이 끝날 때 src/app.py가
        engine.shutdown()으로 한다 (창을 닫는 것 = 프로그램 종료).
        """
        if self.tuning_dialog is not None:
            self.tuning_dialog.close()
        if self.settings_dialog is not None:
            self.settings_dialog.close()
        if self.records_dialog is not None:
            self.records_dialog.close()
        self.engine.marker.manual_allowed = False  # 클릭할 화면이 없어졌다
        super().closeEvent(event)


def _draw_magnifier_cross(image) -> None:
    """돋보기 가운데를 가리키는 십자선 (빨강 3px + 어두운 테두리 1px). image를 그 자리에서 고친다.

    가운데(MAGNIFIER_CROSS_GAP 안쪽)는 비워서 찍을 점이 가려지지 않게 한다.
    굵은 cv2.line은 끝이 둥글게 튀어나와 빈 곳을 침범하므로, 네모로 칠해서 끝을 정확히 맞춘다.
    """
    height, width = image.shape[:2]
    cx, cy, gap = width // 2, height // 2, MAGNIFIER_CROSS_GAP
    # 테두리를 먼저 칠하고, 그 위에 더 가늘고 짧은(안쪽 끝도 1px 짧은) 빨간 선을 칠한다
    for color, half, near in ((MAGNIFIER_CROSS_EDGE_BGR, MAGNIFIER_CROSS_HALF + 1, gap),
                              (MAGNIFIER_CROSS_COLOR_BGR, MAGNIFIER_CROSS_HALF, gap + 1)):
        columns, rows = slice(cx - half, cx + half + 1), slice(cy - half, cy + half + 1)
        image[: cy - near + 1, columns] = color  # 위
        image[cy + near :, columns] = color  # 아래
        image[rows, : cx - near + 1] = color  # 왼쪽
        image[rows, cx + near :] = color  # 오른쪽


def _enhance_for_magnifier(crop):
    """37단계: 돋보기용으로 잘라 낸 작은 그림을 또렷하게 키운다.

    1) 밝기 대비 보정(CLAHE): 흰 점·테두리와 잔디의 밝기 차이를 키운다 (밝기 채널만, 색은 그대로)
    2) 부드럽게 확대(INTER_CUBIC): 예전 INTER_NEAREST는 계단처럼 깨져 보였다
    3) 약한 선명화(언샤프 마스크): 확대로 흐려진 테두리를 살린다
    """
    lab = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB)
    l_channel, a_channel, b_channel = cv2.split(lab)
    l_channel = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4)).apply(l_channel)
    enhanced = cv2.cvtColor(cv2.merge((l_channel, a_channel, b_channel)), cv2.COLOR_LAB2BGR)
    zoomed = cv2.resize(enhanced, (MAGNIFIER_SIZE, MAGNIFIER_SIZE), interpolation=cv2.INTER_CUBIC)
    blurred = cv2.GaussianBlur(zoomed, (0, 0), 2.0)
    return cv2.addWeighted(zoomed, 1.5, blurred, -0.5, 0)
