"""
비전 엔진: 화면(UI) 없이 돌아가는 프로그램의 핵심.

예전에는 카메라 읽기·공 검출·추적·통신·저장 로직이 전부 MainWindow(화면)
안에 들어 있어서, 화면 없이는 프로그램을 돌릴 수 없었다. 이 모듈이 그
로직을 모두 가져와서 "화면 없는 엔진"으로 만든다.

    메인 컨트롤 프로그램  --JSON(TCP)-->  VisionEngine  --> 좌표·거리·속도

- 평소(헤드리스) 실행: 엔진만 돈다 (python main.py)
- 설치·조정할 때(--ui): 같은 엔진 위에 화면(MainWindow)을 얹어서 본다.
  화면은 엔진이 보내는 시그널(frame_processed 등)을 받아 그리기만 하고,
  버튼도 엔진의 메서드를 호출할 뿐이다. 그래서 화면이 있든 없든 동작이 같다.

이 파일은 PySide6.QtWidgets / QtGui를 import하지 않는다 (화면 없는 환경에서도
돌아야 하기 때문). 시그널·타이머·TCP 서버를 위한 QtCore/QtNetwork만 쓴다.

한 프레임이 처리되는 순서 (process_frame):
    카메라 읽기 -> 전처리(회전·축소·왜곡 보정, src/lens.py) -> 공 검출 -> 매트 밖 검출 무시
    -> 궤적 기록·정지/이탈 판정 -> 앱(메인 컨트롤)에 상태 전송 -> (끝났으면) 결과 전송 -> 화면에 알림

22단계부터 엔진의 모든 픽셀 좌표(검출, 시작점, 캘리브레이션 모서리, 화면 표시,
프로토콜 ALIGN corners)는 '전처리가 끝난 프레임' 기준이다. 처리 프레임 크기나
왜곡 보정 값(k1)이 바뀌면 예전에 찍은 모서리는 맞지 않으므로, 엔진이 캘리브레이션을
'안 된 상태'로 돌리고 로그·화면에 다시 하라고 알린다 (_check_processing_changed).

25단계 추가:
- 공 크기를 mm 기준으로 판정한다: 캘리브레이션으로 '그 위치에서 공이 보여야 할 면적'을 계산해
  검출기에 넘긴다 (_expected_ball_area). 흰 홀컵(공의 약 2배)은 크기로 걸러진다.
- 고정 물체(컵·티) 기억 (src/static_objects.py): 캘리브레이션 직후·시작점 등록 직후·엔진 시작
  (저장된 값이 없거나 무효일 때)·'고정 물체 다시 찾기' 버튼에서 scan_duration초 동안 화면 전체를
  지켜보고, 계속 같은 자리에 있던 공 색 물체를 기억한다. 그 자리의 후보는 공으로 보지 않는다.
- 홀인: 공이 홀컵 근처에서 사라지면 Tracker가 "홀인"으로 끝낸다. 컵 근처인지는 _hole_at이 mm로 판단.
- 이동 기준(추적 시작·궤적 기록·점프)을 mm로: Tracker에 _mm_to_px를 넣어 준다.

26단계 추가:
- 자동 흐름 (src/auto_flow.py): 버튼 없이 "공 놓기 → 퍼팅 → 결과 → 공 다시 놓기". 판단은 AutoFlow가 하고
  엔진은 그 결과대로 상태를 바꾸고 앱에 알린다 (_auto_step, _check_readdress).
- 컵 테두리에 붙어 멈춘 공: 홀인 확인 중 컵 자리 덩어리가 '컵 + 공 반 개' 이상으로 커지고 컵 밖으로
  튀어나오면 홀인이 아니라 정지로 끝낸다 (_check_ball_at_rim).
- 캘리브레이션이 있으면 '화면 전체' 검색도 매트 영역(모서리 4점을 감싸는 사각형 + 여유)만 찾는다 (_mat_roi).
"""

import logging
import math
import time
from dataclasses import dataclass

import cv2
import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal

from src.calibration import Calibration, check_corners, detect_mat_corners
from src.camera import Camera
from src.config import load_settings, save_settings
from src.detector import (
    DEFAULT_DETECTION_SETTINGS,
    MAX_BALL_AREA_SCALE,
    MIN_BALL_AREA_SCALE,
    REJECT_SIZE,
    BallDetection,
    BallDetector,
    ball_settings,
    detect_profile_keys,
    profiles_from_settings,
)
from src.lens import FramePreprocessor
from src.lens_fit import LensFitResult, fit_lens_from_mat
from src.marker_link import PROCESSING_CHANGED, MarkerLink
from src.parked_balls import ParkedBallMemory
from src.picture_ball import CHANGED, FOUND, NOTHING, find_new_balls
from src.search import EMPTY_ROI, SearchPlan, SearchPlanner, _square_roi
from src.auto_flow import ACTION_ARM, ACTION_DROP, ACTION_READY, AutoFlow
from src.static_objects import (
    RADIUS_MARGIN_PX,
    StaticObject,
    number_by_position,
    hole_numbers_mm,
    MIN_OBJECT_AREA_PX,
    MIN_OBJECT_AREA_RATIO,
    SCAN_AUTO,
    SCAN_MANUAL,
    StaticObjectCollector,
    StaticObjectMap,
    number_holes,
    static_settings,
)
from src.protocol_handler import ProtocolHandler
from src.protocol_server import ProtocolServer, is_vision_engine_on_port
from src.stats import compute_launch, compute_trajectory_stats
from src.storage import Storage
from src.tracker import HOLE_REASON, LOST_REASON, STOP_REASON, Tracker, TrackerState, TrajectoryPoint

logger = logging.getLogger("engine")

# 카메라를 확인하는 주기(ms). 실제 처리 속도는 카메라 프레임 도착 속도가 정한다.
CAMERA_POLL_INTERVAL_MS = 8
# 카메라가 안 열려 있을 때 다시 연결을 시도하는 간격(초). 장치가 없을 때 열기를 시도하면
# 오래 걸려서, 8ms마다 시도하면 엔진이 거의 멈춰 버린다.
CAMERA_RETRY_INTERVAL_S = 1.0
# 같은 오류가 프레임마다 반복될 때 로그에 남기는 최소 간격(초)
ERROR_LOG_INTERVAL_S = 5.0
# 상태 요약(FPS·처리 시간)을 로그에 남기는 기본 간격(초). 0이면 남기지 않는다.
DEFAULT_STATS_INTERVAL_S = 10
# 44단계: 한가할 때(추적 대기·추적 중이 아니고 카메라도 정상)는 상태 요약을 이 간격(초)마다만 INFO로 남긴다
# (그 사이 요약은 DEBUG). 현장 로그(2026-12-14): 밤새 10초마다 쌓인 요약이 1MB x 4개 파일을 다 채워서
# 낮에 있었던 퍼팅 기록(추적 시작·가짜 출발·다른 공 맞힘 등)이 모두 밀려 지워졌다.
IDLE_STATS_LOG_S = 300

# 카메라 연결 실패 로그: 처음 몇 번은 매번, 그 뒤에는 이 횟수마다 한 번만 남긴다 (1초마다 재시도해서 로그가 넘치지 않게)
CAMERA_FAIL_LOG_FIRST = 3
CAMERA_FAIL_LOG_EVERY = 30

# 25단계: 홀인 판정 기본값 (config/settings.json의 "hole" 항목에 값이 없을 때)
DEFAULT_HOLE_SETTINGS = {
    "enabled": True,
    "capture_radius_mm": 60,  # 공이 컵 중심에서 이 거리(mm) 안에서 사라지면 홀인 후보
    "confirm_duration": 0.5,  # 그 뒤 이 시간(초) 동안 다시 안 보이면 홀인 (src/tracker.py)
    "min_area_ratio": 1.3,  # 고정 물체 면적이 공 예상 면적의 이 배수 이상이면 '홀컵'으로 본다
    # 26단계: 홀인 확인 중 컵 자리 덩어리가 '기억한 컵 면적 + 공 예상 면적 x 이 값' 이상이면 공이 붙은 것
    "stuck_ball_area_fraction": 0.5,
    # 31단계: 마우스로 직접 지정한 홀컵 위치 [[x_mm, y_mm], ...]. 비어 있으면 예전처럼 자동으로 찾은 홀컵을 쓴다
    "positions_mm": [],
    # 31단계: 직접 지정한 홀컵의 반경(mm). 규격 컵 지름 108mm
    "cup_radius_mm": 54,
}
# 33단계: 시작 구역 반경의 최솟값(mm). 공(지름 약 43mm)이 들어갈 수는 있어야 한다
MIN_ZONE_RADIUS_MM = 30.0
# 33단계: 빠른 퍼팅 출발 놓침 보완 (_try_launch_recovery 설명 참고)
LAUNCH_SEARCH_WINDOW_S = 0.4  # 추적 대기 중 공이 사라진 뒤 이 시간(초) 동안만 넓게 찾는다
# 찾을 범위 = 이 속도 x 지난 시간. (찾은 후보가 너무 빠른지는 tracking.max_launch_speed_mm_s로 따로 검사한다)
LAUNCH_MAX_SPEED_MM_S = 7000.0
# 추적을 막 시작했는데(점이 이 개수 이하) 공을 놓치면 빠른 출발 찾기를 한 번 더 한다 (_recover_started_putt)
RECOVER_MAX_POINTS = 3
# 두 프레임 사이에 '이 속도 x 프레임 간격'(최소 LAUNCH_MIN_STEP_MM)만큼은 움직여야 '굴러가는 공'
# (가만히 놓인 다른 공은 검출 좌표가 2~5mm 흔들릴 뿐이다). 34단계: 15mm 고정 -> 속도 기준 (느린 퍼팅도 잡게)
LAUNCH_MIN_SPEED_MM_S = 400.0
LAUNCH_MIN_STEP_MM = 6.0
# 34단계: 준비(ARMED) 전에 친 퍼팅 잡기 - 공이 이 시간(초) 이상 가만히 있던 자리에서 굴러 나가면 퍼팅으로 본다
UNARMED_STILL_MIN_S = 0.2
# 시간 비교 여유 (0.05초씩 더한 시각이 0.19999...처럼 되는 소수 오차 때문)
TIME_EPSILON_S = 1e-6
LAUNCH_DIRECTION_MIN_COS = 0.96  # 시작점에서 본 두 위치의 방향 차이가 약 16도 이내 (한 줄로 굴러감)
LAUNCH_SPEED_RATIO = (0.35, 2.5)  # 출발~첫 위치 속도와 첫~둘째 위치 속도의 비율 범위
# 42단계: 홀인 판정 - 공이 사라질 때 '가던 길'이 컵을 지나는지 본다 (engine._hole_at 설명 참고)
HOLE_LOOKAHEAD_S = 0.15  # 마지막 속도로 이 시간(초) 동안 갈 길을 본다 (약 16fps에서 2~3장)
HOLE_PATH_BALL_RATIO = 0.5  # 길이 '컵 반경 + 공 반경 x 이 값' 안을 지나야 컵에 들어간 것으로 본다 (스쳐 지나감 제외)
# 42단계: 매트 위에 가만히 있는 다른 공 기억 (_scan_parked_balls 설명 참고)
PARKED_SCAN_INTERVAL_S = 0.5  # 추적하지 않는 동안 이 간격(초)마다 매트를 한 번 본다
PARKED_SCAN_PARTS = 8  # 매트를 이만큼 나눠 사진 한 장에 한 조각씩 본다 (처리 시간이 한 장에 몰리지 않게)
PARKED_FRESH_S = 3.0  # 준비(ARMED)가 됐을 때 마지막으로 본 지 이보다 오래됐으면 바로 한 번 다 본다
PARKED_CONFIRM_PER_FRAME = 5  # 한 번만 보인 자리를 사진 한 장에 이만큼까지 다시 확인한다
PARKED_OVERLAP_RATIO = 0.75  # 추적 중인 공을 '공 지름 x 이 값' 안에서 봤으면 그 자리에 다른 공은 있을 수 없다
PARKED_LOG_AREA_RATIO = (0.35, 2.5)  # 버린 후보를 로그에 남기는 크기 (공 예상 면적의 배수. 잡티·사람은 남기지 않는다)
PARKED_LOG_MAX = 6  # 로그 한 줄에 적는 최대 위치 수
PARKED_LOG_REPEAT_S = 600.0  # 같은 자리·같은 이유는 이 시간(초) 동안 한 번만 남긴다
PARKED_START_CLEAR_MM = 150.0  # 시작점(지금 칠 공) 둘레 이 거리(mm) 안의 공은 기억하지 않는다
# 놓인 공 자리를 본 결과 (_spot_status). '모름'은 치운 것도, 맞아서 떠난 것도 아니다
SPOT_BALL = "ball"  # 공이 있다
SPOT_UNSURE = "unsure"  # 공 색 덩어리는 있는데 크기·모양이 공과 다르다 (비춘 그림의 빛이 겹친 공 등)
SPOT_EMPTY = "empty"  # 공 색 덩어리가 없다 = 비었다
TOUCHING_MAX_RATIO = 2.6  # 맞닿은 두 공이 한 덩어리로 보일 때의 최대 크기 (공 예상 면적의 배수. 공 두 개 + 사이의 틈)
SPOT_BLOB_MIN_RATIO = 0.2  # 공 예상 면적의 이 배수보다 작은 덩어리는 잔털 잡티로 보고 '비었다'고 한다
PARKED_MARGIN_MM = 5.0  # 기억한 공 자리 = 그 공 중심에서 '공 반경 + 이 값'(mm) 안
# 퍼팅 직전 사진과 지금 사진에서 공 둘레의 평균 밝기 차이가 이보다 작으면 '똑같다' (공이 새로 왔으면 차이가 훨씬 크다)
PRE_PUTT_SAME_LEVEL = 15.0
# 옆으로 튐 검사 (_check_side_jump 설명 참고)
SIDE_JUMP_MIN_SPEED_MM_S = 400.0  # 이보다 빠르게 굴러가던 공만 본다
SIDE_JUMP_MIN_POINTS = 4  # 궤적 점이 이만큼 쌓인 뒤부터 (막 출발한 공은 방향을 아직 모른다)
SIDE_JUMP_RATIO = 0.3  # 가던 길에서 옆으로 벗어난 거리가 '공 지름'과 '앞으로 간 거리 x 이 값(약 17도)'을 모두 넘으면 튄 것
REACH_SPEED_RATIO = 1.5  # 굴러가는 공은 '마지막 속도 x 지난 시간 x 이 값 + REACH_MARGIN_MM'보다 멀리 갈 수 없다
REACH_MARGIN_MM = 120.0  # (공은 느려지기만 하므로 넉넉한 값이다. 속도를 잘못 쟀을 때를 위한 여유)
SIDE_JUMP_STILL_MM = 8.0  # 이만큼 안 움직였으면 가만히 있는 공
SIDE_JUMP_STILL_FRAMES = 2  # 미룬 뒤 이만큼 더 가만히 있으면 멈춘 공으로 본다
# 비춘 그림 위의 공 찾기 (_find_on_picture 설명 참고)
PICTURE_RECENT_S = 0.3  # 퍼팅 직전 사진 말고도 이만큼(초) 전 사진과 비교한다 (그 사이 그림이 바뀌었을 때를 위해)
PICTURE_KEEP_EVERY_S = 0.1  # 비교할 사진을 이 간격(초)으로 남긴다
PICTURE_MAX_ROLL_S = 0.6  # 공을 놓친 뒤 이 시간(초) 동안 굴러갈 거리까지만 찾는다
PICTURE_MAX_ROLL_PX = 260  # 찾는 범위의 최대 길이 (처리 시간 제한)
PICTURE_STILL_BALLS = 3.0  # 처음부터 가만히 있는 후보는 마지막 위치에서 '공 지름 x 이 값' 안일 때만 믿는다
SIDE_JUMP_WAIT_S = 0.25  # 튄 후보가 안 보이면 이 시간(초) 뒤 잊는다
# 43단계: 다른 공을 맞혔는지 보는 거리 - 추적 중인 공이 기억한 공에서 '공 지름 + 이 값(mm) + 0.15초 동안 갈 거리' 안
COLLISION_NEAR_MM = 40.0  # (다른 공이 실제로 제자리를 떠났는지도 함께 보므로 넉넉해도 된다)
# 44단계: 맞은 공 따라가기 보강 (_follow_struck 설명 참고)
# 현장: 부딪치는 순간 두 공이 한 덩어리로 붙어 보여 맞은 공을 몇 장 못 찾으면, 예전에는 3장 뒤 속도를 0으로 만들어
# 굴러가는 맞은 공을 놓쳤다 -> 추적이 맞은 공으로 넘어가 '부딪친 궤적'이 그려졌다.
STRUCK_MISS_DECAY = 0.85  # 맞은 공을 못 찾은 프레임마다 예상 속도에 곱한다 (매트 마찰로 서서히 느려진다고 봄)
STRUCK_UNCERTAINTY_RATIO = 0.5  # 마지막으로 본 뒤 '속도 x 지난 시간 x 이 값'만큼 맞은 공 자리를 넓게 본다
# 공을 맞힌 뒤 친 공을 이만큼 볼 때까지는 '맞히기 전 속도'로 갈 수 있는 거리를 잰다 (그 뒤에는 실제로 잰 속도)
STRUCK_HITTER_SEEN = 3
STRUCK_VELOCITY_SMOOTHING = 0.6  # 맞은 공 속도를 새로 잴 때 새 값의 비율 (좌표 흔들림에 속도가 튀지 않게)
# 41단계: '가짜 출발' 검사 (_check_false_start 설명 참고)
# 현장 로그: 공은 시작점에 그대로 있는데, 퍼터·발 등 공 색과 비슷한 다른 물체가 한 줄로 움직여서
# '빠른 출발'·'준비 전에 친 퍼팅'으로 추적이 시작됐다 (점 3~7개짜리 궤적, 시작 원 밖 검출, 잘못된 결과).
FALSE_START_CHECK_S = 1.5  # 추적이 시작된 뒤 이 시간(초) 동안 시작점에 공이 그대로 있는지 살핀다
FALSE_START_STILL_MM = 25.0  # 시작점에서 이 거리(mm) 안에 공이 보이면 '공이 아직 그 자리에 있다'
FALSE_START_AWAY_MM = 60.0  # 그때 추적 중인 물체는 시작점에서 이 거리(mm) 넘게 떨어져 있어야 한다 (다른 물체)
FALSE_START_FRAMES = 3  # 이만큼 연속한 프레임에서 시작점의 공이 보여야 가짜 출발로 본다 (한 장의 오검출 무시)
# 44단계: 퍼터가 공 앞뒤로 왔다 갔다 하면, 공을 가린 퍼터를 보고 추적이 시작된 뒤 시작점에 그대로 있는 공을
# '추적 중인 공'으로 계속 잡았다 (예전 검사는 추적 물체가 시작점에서 60mm 넘게 떨어져 있을 때만 봤다).
# 추적 중인 공이 '추적 시작 거리 x 이 값' 안(= 시작점 바로 그 자리)에서 FALSE_START_FRAMES번 보이면 가짜 출발이다.
# 진짜 퍼팅한 공은 시작점을 떠난 뒤 그 자리로 되돌아오지 않는다.
FALSE_START_HOME_RATIO = 0.5
# 원 밖으로 나가 확정된 퍼팅은 경사 때문에 시작점으로 굴러 돌아올 수 있다. 직전 위치에서 '이 거리 + 이 속도 x 지난 시간'
# 넘게 건너뛰어 시작점에 나타났을 때만 (굴러온 것이 아니라) 원래 거기 있던 다른 공으로 본다.
HOME_JUMP_MM = 80.0
HOME_JUMP_SPEED_MM_S = 500.0
# 31단계: 직접 지정한 홀컵 근처(컵 반경 x 이 값 안)에 있는 자동 고정 물체는 그 컵을 색으로 찾은 것으로 본다
MANUAL_HOLE_MATCH_RATIO = 1.5
# 컵에 붙은 공으로 판단하려면 홀인 확인 중 이 횟수(프레임) 이상 그렇게 보여야 한다 (한 프레임 잡음 무시)
RIM_STUCK_MIN_FRAMES = 3
# 매트 영역 검색: 모서리 4점을 감싸는 사각형에 더하는 여유(px). 매트 가장자리의 공이 잘리지 않게
MAT_ROI_MARGIN_PX = 20
# 자동 흐름: 시작 구역을 찾을 때 반경에 더하는 여유(mm)
# 39단계(버그 수정): 공을 기다릴 때 찾는 범위 = 시작 구역 원 반경 + 원 가장자리 여유(auto.start_zone_margin_mm)
# + 이 값(공 몸통 반쯤). 34단계에는 '반경 + 150mm' 네모 안을 찾아서, 원 옆에 모아 둔 다른 공들까지 검출됐다
# (현장: "시작 위치 원 밖의 공도 여러 개 검출된다"). 네모 모서리 쪽은 _zone_filter가 원 거리로 한 번 더 거른다.
ZONE_SEARCH_PAD_MM = 25
# 화면 안내에 '자리 고쳐 놓기' 문구를 보여줄 시간(초)
AUTO_NOTICE_S = 3.0

# 공 예상 면적을 기억해 두는 칸 크기(px). 이 칸 안에서는 같은 값을 쓴다 (처리 속도용)
AREA_CACHE_CELL_PX = 16

# 처리 프레임 크기·왜곡 보정이 바뀌어 저장된 캘리브레이션을 쓸 수 없을 때 알리는 문구
CALIBRATION_STALE_MESSAGE = "해상도/왜곡 보정이 바뀌어 캘리브레이션을 다시 해야 합니다"

# start_calibration()이 돌려주는 결과 코드 (23단계)
CALIBRATION_MANUAL = "manual"  # 자동 검출 안 함(기본): 바로 4점 클릭 모드
CALIBRATION_PROPOSED = "proposed"  # 자동 검출 결과를 '제안'으로 보여줌 (아직 저장 안 됨)
CALIBRATION_AUTO_FAILED = "auto_failed"  # 자동 검출 실패: 4점 클릭 모드

# register_start()가 돌려주는 결과 코드
START_OK = "OK"
START_NO_BALL = "no_ball"  # 공이 검출되지 않음
START_OUTSIDE_MAT = "outside_mat"  # 공은 보이지만 매트 밖이라 무시됨
START_BAD_STATE = "bad_state"  # 지금 상태에서는 등록할 수 없음

# save_result()가 돌려주는 결과 코드
SAVE_OK = "OK"
SAVE_NOT_CALIBRATED = "not_calibrated"  # 캘리브레이션 전이라 실제 단위(mm)를 모름
SAVE_NO_TRAJECTORY = "no_trajectory"  # 궤적 점이 2개 미만이라 통계를 못 구함


@dataclass
class FrameResult:
    """한 프레임을 처리한 결과. 화면(UI)은 이걸 받아서 그리기만 한다."""

    # 전처리(회전·축소·왜곡 보정)가 끝난 프레임 (그림을 그리기 전). 그리려면 복사해서 쓸 것
    frame: np.ndarray
    detection: BallDetection | None  # 매트 안에서 인정된 공 (없으면 None)
    raw_detection: BallDetection | None  # 매트 밖이라 무시된 것까지 포함한 원래 검출
    outside_mat: bool  # 공은 찾았지만 매트 밖이라 무시했는지
    now: float  # 이 프레임을 처리한 시각 (time.time())
    # True면 HSV 튜닝 미리보기 중이라 검출·추적을 건너뛴 프레임이다.
    paused: bool = False
    # 검출 디버그 표시가 켜져 있을 때만 채워지는 덩어리 목록 (DetectionCandidate). 면적 측정용
    candidates: list | None = None
    # 이번 프레임의 검색 영역 (24단계, src/search.py). 디버그 표시 때 화면에 그린다
    search_plan: SearchPlan | None = None


class VisionEngine(QObject):
    """카메라·검출·추적·캘리브레이션·저장·앱 통신을 모두 묶어서 돌리는 엔진."""

    # 한 프레임 처리가 끝날 때마다 (화면이 이걸 받아서 그린다)
    frame_processed = Signal(object)
    # 카메라가 없거나 연결이 끊겨서 프레임을 못 읽었을 때
    camera_unavailable = Signal()
    # 카메라 영상 수신 상태가 바뀌었을 때 (True: 영상을 받기 시작/복구, False: 끊김)
    camera_status_changed = Signal(bool)
    # 앱 명령 등으로 상태가 바뀌었을 때 (화면이 버튼·배지를 다시 맞춘다)
    changed = Signal()
    # 궤적에 점이 새로 기록됐을 때
    trajectory_updated = Signal()
    # 38단계: 추적 대기(ARMED)가 됐을 때 = 공이 준비됨 (자동 흐름·'추적 준비' 버튼·앱의 ADD). 음성 안내가 쓴다
    armed = Signal()
    # 공이 움직여서 추적 대기(ARMED)에서 추적(TRACKING)으로 자동 전환됐을 때
    tracking_started = Signal()
    # 정지·이탈로 추적이 자동 종료됐을 때 (종료 사유 문구를 함께 전달)
    tracking_finished = Signal(str)
    # 처리 조건이 바뀌어 저장된 캘리브레이션이 무효가 됐을 때 (알림 문구를 함께 전달)
    calibration_invalidated = Signal(str)
    # 25단계: 고정 물체 수집이 시작되거나(True) 끝났을 때(False) (화면이 안내 문구를 바꾼다)
    static_scan_changed = Signal(bool)
    # 26단계: 자동 흐름이 상태를 바꿨을 때 (자동 준비·자리 고쳐 놓기·공 집어 감 등. 화면이 버튼·배지를 다시 맞춘다)
    auto_changed = Signal()

    def __init__(self, camera=None, parent=None, simulator=None):
        """camera를 넘기지 않으면 실제 USB 카메라를 쓴다 (테스트에서는 가짜 카메라를 넘긴다).

        28단계: simulator(src/simulator.py의 Simulator)를 넘기면 시뮬레이터 모드다. 카메라 대신 가상 카메라
        (simulator.camera)를 쓰고, 매 프레임 처리 전에 simulator.step(now)으로 가상 공의 시각을 맞춘다.
        그 밖의 처리(검출·추적·자동 흐름·홀인·프로토콜)는 진짜 모드와 완전히 같다.
        """
        super().__init__(parent)

        # 28단계: 시뮬레이터 모드면 Simulator, 진짜 모드면 None (프로토콜 HELLO.sim, SIM_* 명령이 본다)
        self.simulator = simulator
        if simulator is not None:
            camera = simulator.camera
        self.camera = camera if camera is not None else Camera()
        # 카메라 원본 -> 처리 프레임 (회전·축소·왜곡 보정). 설정은 config/settings.json의 camera
        self.preprocessor = FramePreprocessor(load_settings().get("camera", {}))
        # 검출 디버그 표시(덩어리 면적·지름) 켜짐 여부. 검출기를 새로 만들어도 유지한다.
        self.detection_debug = False
        self.detector = BallDetector()
        self.tracker = Tracker()
        self.calibration = Calibration()
        # 25단계: mm 기준 공 크기·홀인·고정 물체 설정
        self._load_size_settings()
        # Tracker는 캘리브레이션을 모르므로, mm -> px 변환과 '컵 근처인지' 판단을 엔진이 넣어 준다
        self.tracker.mm_to_px = self._mm_to_px
        self.tracker.hole_finder = self._hole_at
        # 크기 판정으로 걸러진 후보 수 (상태 요약 로그용, 구간마다 비운다)
        self._stats_size_rejected = 0
        # 26단계: 자동 흐름 (버튼 없이 공을 놓고 퍼팅). 설정은 config/settings.json의 "auto"
        self.auto = AutoFlow(load_settings().get("auto"))
        # 화면에 잠깐 보여줄 자동 흐름 안내 (문구, 보여주기 시작한 시각)
        self._auto_notice: tuple[str, float] | None = None
        # 컵 테두리에 붙은 공으로 보인 프레임 수와 그때 계산한 공 위치 (홀인 확인 중에만 쓴다)
        self._rim_stuck_frames = 0
        self._rim_ball_position = None
        self.storage = Storage()
        # 24단계: 공을 화면 전체가 아니라 '있을 만한 곳' 주변에서만 찾는다 (src/search.py)
        self.search = SearchPlanner(load_settings().get("search"))
        # 검색 영역을 넓혀 찾았지만 진행 방향·거리가 맞지 않아 버린 후보 수 (로그용)
        self.rejected_candidates = 0

        # 처리 프레임 크기 (폭, 높이). 첫 프레임을 받기 전에는 모른다(None).
        self.frame_size: tuple[int, int] | None = None
        # 마지막으로 캘리브레이션을 검사한 처리 조건 (프레임 크기, k1)
        self._checked_processing: tuple | None = None
        # 캘리브레이션이 무효가 된 이유 문구 (화면이 보여준다). 문제 없으면 None
        self.calibration_warning: str | None = None
        # 23단계: 수동 캘리브레이션 관련 상태 (화면이 읽어서 보여준다)
        # - calibration_proposal: 자동 검출이 '제안'한 4점 (auto_detect가 켜져 있을 때만, 확정 전)
        # - corner_problem: 마지막으로 찍은/옮긴 4점이 왜 거절됐는지 (check_corners의 이유 코드)
        # - calibration_notice: 저장은 됐지만 확인이 필요한 점 (매트 크기와 찍은 모양의 비율 차이)
        self.calibration_proposal: list | None = None
        self.corner_problem: str | None = None
        self.calibration_notice: str | None = None
        # 설정창의 k1 슬라이더를 움직이는 중인지 (그동안은 '처리 조건 바뀜' 로그를 남기지 않는다)
        self._k1_previewing = False

        # 앱(메인 컨트롤)과 JSON으로 통신하는 TCP 서버 + 명령 처리기.
        # 서버가 받은 명령을 핸들러가 해석하고, 핸들러는 화면 버튼과 같은
        # 엔진·Tracker 메서드를 쓴다 (그래서 상태 규칙이 항상 같다).
        self.protocol_server = ProtocolServer(parent=self)
        self.protocol_handler = ProtocolHandler(
            engine=self,
            send=self.protocol_server.send,
            send_to=self.protocol_server.send_to,
            settings=load_settings().get("protocol", {}),
        )
        # 명령은 보낸 앱의 소켓과 함께 핸들러로 가서, 응답이 그 앱에만 돌아간다.
        self.protocol_server.command_received.connect(self.protocol_handler.handle)
        # 마커(흰 점) 캘리브레이션. 앱이 시작하기 전에는 아무 일도 하지 않는다 (src/marker_link.py)
        self.marker = MarkerLink(self, self.protocol_server.send_to)
        self.protocol_server.client_disconnected.connect(self.marker.on_client_disconnected)
        # 새 앱이 접속하면 인사(HELLO)와 현재 상태를 보낸다.
        self.protocol_server.client_connected.connect(self.protocol_handler.on_client_connected)
        # 40단계: 홀컵·시작 구역·매트 크기가 바뀌었을 수 있는 알림이 오면 핸들러가 비교해서,
        # 바뀌었으면 접속한 모든 앱에 LAYOUT 이벤트를 보낸다 (앱이 다시 접속하지 않아도 새 좌표를 받는다).
        self.changed.connect(self.protocol_handler.check_layout)
        self.auto_changed.connect(self.protocol_handler.check_layout)
        # 캘리브레이션이 무효가 된 순간(처리 조건이 바뀜)도 HELLO.calibration.valid가 바뀌므로 알린다
        self.calibration_invalidated.connect(lambda _reason: self.protocol_handler.check_layout())

        # 카메라에서 프레임을 정상적으로 읽고 있는지 (앱의 STATUS.camera로 알려 준다).
        # 아직 첫 프레임을 읽기 전이거나 끊겨 있으면 False.
        self.camera_ok = False
        # 지금까지 처리한 프레임 수 (앱이 프레임 누락·지연을 알 수 있게 STATUS에 실어 보낸다)
        self.frame_count = 0
        # 카메라 재연결 시도 간격(초)과 마지막 시도 시각. 테스트에서는 0으로 줄여 쓴다.
        self.camera_retry_interval = CAMERA_RETRY_INTERVAL_S
        self._last_open_attempt = float("-inf")
        # 마지막으로 알린 카메라 상태 (바뀔 때만 로그·이벤트를 내보내려고 기억한다. None = 아직 모름)
        self._camera_reported: bool | None = None
        # 프레임 처리 중 난 오류 횟수와, 마지막으로 오류를 로그에 남긴 시각
        self.error_count = 0
        self._last_error_log = float("-inf")
        # 상태 요약 로그용 집계 (log_stats가 읽고 비운다)
        self._stats_since = time.perf_counter()
        self._stats_frames = 0
        self._stats_proc_total = 0.0
        self._stats_proc_max = 0.0
        self._stats_pre_total = 0.0  # 그중 전처리(축소·왜곡 보정)에 걸린 시간 합계
        self._stats_detect_total = 0.0  # 그중 공 검출에 걸린 시간 합계 (24단계)
        self._stats_roi_ratio_total = 0.0  # 검색 영역 넓이 / 화면 넓이 합계 (전체 검색 = 1.0)
        self._stats_detect_frames = 0
        self._proc_started = 0.0

        # 가장 최근 프레임의 정보 (앱 명령 처리와 화면이 읽어 간다)
        self.last_raw_frame: np.ndarray | None = None
        # 30단계: 카메라가 보낸 '보정 전 원본' (왜곡 자동 맞추기가 매트 테두리를 찾는 데 쓴다)
        self.last_camera_frame: np.ndarray | None = None
        # 33단계: 추적 대기(ARMED) 중 공을 마지막으로 본 시각, 넓게 찾기에서 지난 프레임에 찾은 후보들
        self._armed_seen_at: float | None = None
        self._launch_prev: dict | None = None
        # 34단계: 준비 전(공을 기다리는 중) 가만히 있던 공 {"px": 위치, "since": 처음 본 시각, "seen": 마지막으로 본 시각}
        self._idle_ball: dict | None = None
        # 41단계: 추적이 시작된 뒤 시작점에 공이 그대로 보인 연속 프레임 수 (가짜 출발 검사)
        self._false_start_frames = 0
        # 44단계: 이번 추적에서 '추적 중인 공'이 시작점 바로 그 자리에서 보인 횟수 {"started": 추적 시작 시각, "count": 횟수}
        self._home_frames: dict | None = None
        # 42단계: 매트 위에 가만히 있는 다른 공들의 위치(px)와 마지막으로 살펴본 시각.
        # 추적 중에는 이 자리의 후보를 공으로 보지 않는다 (궤적이 다른 공으로 넘어가지 않게)
        self._parked_memory = ParkedBallMemory()
        self._parked_scan_at: float | None = None  # 마지막으로 매트를 보기 시작한 시각
        self._parked_scan: dict | None = None  # 나눠서 보는 중인 상태 (_scan_parked_part)
        self._parked_key: tuple | None = None  # 기억한 px 좌표가 어느 캘리브레이션 것인지
        self._parked_last_state: TrackerState | None = None
        self._parked_logged: dict = {}  # 최근에 로그로 남긴 (이유, 자리) -> 시각
        self._pre_putt_frame: np.ndarray | None = None  # 퍼팅 직전 사진 (추적 중에는 바뀌지 않는다)
        self._vacated_spots: list[tuple[float, float]] = []  # 이번 추적 중에 빈 것을 확인한 자리
        self._parked_empty: dict = {}  # 추적 중 멀리서 비어 보인 자리 -> 연속 횟수
        self._unreachable_logged = False  # '갈 수 없는 거리' 로그를 이번 퍼팅에 남겼는지
        # 비춘 그림 위의 공 찾기: 최근 사진들 [(시각, 사진)], 확인을 기다리는 후보, 이번 퍼팅의 횟수·걸린 시간
        self._picture_frames: list = []
        self._picture_pending: dict | None = None
        self._picture_stats: dict = {}
        # 미뤄 둔 점을 궤적에 넣다가 난 끝 판정 (정지 등). 버리지 않고 이번 프레임의 끝 판정으로 쓴다 (_add_held_point)
        self._held_finish: str | None = None
        # 앱에 추적 시작을 알렸고 아직 끝난 이유를 로그에 남기지 않았는지 (이유 없이 끝나면 경고, _warn_silent_end)
        self._track_open = False
        self._side_jump: dict | None = None  # 옆으로 튀어서 확인을 기다리는 후보 {"pos", "t", "still"}
        # 43단계: 추적 중 다른 공을 맞혔으면 그 공을 따로 따라간다 {"pos": 지금 위치 px, "vel": 속도 px/초, "t": 시각, "missed": 못 찾은 횟수}
        # 44단계: + "seen_t": 실제로 마지막 본 시각, "margin": 그 자리로 보는 반경(px, 못 찾을수록 넓어진다)
        self._struck: dict | None = None
        # 34단계: '공이 시작 구역 원 밖에 있음' 안내를 로그에 한 번만 남기려고 기억
        self._near_miss_logged = False
        # 매트 안에서 인정된 공. '시작 위치 등록'이 이 값을 시작점으로 쓴다.
        self.last_detection: BallDetection | None = None
        # 방금 프레임에서 공을 찾긴 했지만 매트 밖이라 무시했는지
        self.last_detection_outside_mat = False

        # start()가 실패한 이유 (화면 모드의 안내 창에 보여준다). 실패하지 않았으면 None
        self.start_error: str | None = None
        # 카메라 연결에 연속으로 실패한 횟수 (영상을 받으면 0으로 돌아간다)
        self._camera_failures = 0

        # True면 검출·추적을 건너뛰고 프레임만 화면에 넘긴다 (HSV 튜닝 미리보기용)
        self.detection_paused = False

        # timeout이 보내는 값에 영향받지 않도록 lambda로 감싼다 (process_frame의 now와 혼동 방지)
        self._timer = QTimer(self)
        self._timer.setInterval(CAMERA_POLL_INTERVAL_MS)
        self._timer.timeout.connect(lambda: self.process_frame())

        # 상태 요약을 주기적으로 로그에 남기는 타이머 (간격 0이면 만들지 않는다)
        stats_interval = load_settings().get("logging", {}).get(
            "stats_interval_s", DEFAULT_STATS_INTERVAL_S
        )
        self._stats_timer: QTimer | None = None
        if stats_interval and stats_interval > 0:
            self._stats_timer = QTimer(self)
            self._stats_timer.setInterval(int(stats_interval * 1000))
            self._stats_timer.timeout.connect(self.log_stats)

        # 시작하자마자 k1·처리 조건 기록 여부만이라도 먼저 검사한다 (예전 설정 파일은 여기서
        # 무효 처리된다). 프레임 크기는 첫 프레임을 받은 뒤 _check_processing_changed에서 검사한다.
        self._validate_calibration()
        self._validate_static_objects()
        # 저장된 모서리 모양과 매트 크기의 비율이 크게 다르면(크기 오타) 경고를 남긴다.
        self._update_calibration_notice()
        if simulator is not None:
            simulator.attach(self)

    # ------------------------------------------------------------------
    # 시작 / 종료
    # ------------------------------------------------------------------
    def start(self) -> bool:
        """TCP 서버를 열고 프레임 처리를 시작한다.

        반환값: 통신이 꺼져 있거나(설정) 서버를 정상적으로 열었으면 True,
        열어야 하는데 포트를 못 열었으면(이미 사용 중 등) False. 이때는 카메라도 열지 않는다
        (부르는 쪽이 프로그램을 끝낸다 - src/app.py). 이유는 start_error에 남는다.
        """
        self.start_error = None
        self.protocol_server.start()
        server = self.protocol_server
        if not server.enabled:
            logger.info("엔진 시작 - 통신 꺼짐 (config/settings.json의 protocol.enabled)")
        elif server.is_listening():
            logger.info("엔진 시작 - 통신 대기 중 (TCP 포트 %d)", server.port)
        else:
            # 누가 포트를 쓰고 있는지 확인해서 분명히 남긴다 (현장 2026-12-24: 이유를 알 수 없었다)
            if is_vision_engine_on_port(server.port):
                why = "다른 비전엔진이 이미 실행 중입니다. 먼저 켜진 볼 트래커를 끄고 다시 실행하세요."
            else:
                why = (
                    "다른 프로그램이 이 포트를 쓰고 있습니다. 그 프로그램을 끄거나 "
                    "config/settings.json의 protocol.port를 바꾸세요."
                )
            self.start_error = f"통신 포트 {server.port}을(를) 열 수 없습니다. {why}"
            logger.error("엔진 시작 실패 - %s 프로그램을 종료합니다.", self.start_error)
            self.changed.emit()
            return False
        self._stats_since = time.perf_counter()
        self._timer.start()
        if self._stats_timer is not None:
            self._stats_timer.start()
        # 화면(있다면)이 통신 상태 문구 등을 다시 그리게 알린다. 23단계 버그 수정:
        # 화면은 엔진이 시작되기 전에 만들어지므로, 이 알림이 없으면 서버가 정상적으로
        # 열렸는데도 처음 그린 "포트 9000 사용 불가" 문구가 그대로 남아 있었다.
        self.changed.emit()
        return (not server.enabled) or server.is_listening()

    def shutdown(self) -> None:
        """프로그램을 끝낼 때 타이머를 멈추고 서버·카메라를 정리한다."""
        if self._track_open and self.tracker.state == TrackerState.TRACKING:
            self.log_manual_end(TrackerState.TRACKING, "프로그램 종료")
        self._timer.stop()
        if self._stats_timer is not None:
            self._stats_timer.stop()
        self.marker.cancel("cancelled")  # 저장하지 않고 끝낸다 (앱에 알리려고 서버를 닫기 전에 한다)
        self.protocol_server.stop()
        self.camera.release()
        logger.info("엔진 종료")

    # ------------------------------------------------------------------
    # 프레임 처리 (프로그램의 심장박동)
    # ------------------------------------------------------------------
    def process_frame(self, now: float | None = None) -> None:
        """카메라에서 한 프레임을 읽어 검출·추적·전송까지 처리한다.

        타이머가 주기적으로 부른다. now는 테스트에서 시각을 직접 정해
        넣을 때만 쓰고, 평소에는 현재 시각을 쓴다.

        어떤 일이 있어도 예외를 밖으로 던지지 않는다:
        - 카메라가 없거나 끊기면 camera_unavailable 시그널만 보내고, 1초(camera_retry_interval)
          간격으로 다시 연결을 시도한다.
        - 처리 중 예상 못 한 오류가 나면 로그에 남기고 이 프레임만 건너뛴다. 엔진이 멈추면
          메인 컨트롤이 응답을 못 받게 되므로 한 프레임의 오류로 전체가 죽으면 안 된다.
        """
        # 29단계: 시각을 직접 넣지 않았고(평소) 진짜 카메라면, 시각을 '사진을 받은 시각'으로 바꿔 쓴다
        # (_process_frame 참고). 테스트처럼 now를 직접 넣거나 시뮬레이터면 그 시각을 그대로 쓴다.
        use_frame_time = now is None and self.simulator is None
        if now is None:
            now = time.time()
        self._clock_hint = now
        processed = False
        try:
            if self.simulator is not None:
                # 28단계: 가상 공을 이 시각으로 맞춘다 (가상 카메라가 이 시각의 공 위치를 그린다)
                self.simulator.step(now)
            processed = self._process_frame(now, use_frame_time)
        except Exception:
            self.error_count += 1
            # 같은 오류가 프레임마다 반복돼도 로그가 넘치지 않게 일정 간격으로만 남긴다.
            if now - self._last_error_log >= ERROR_LOG_INTERVAL_S:
                self._last_error_log = now
                logger.exception("프레임 처리 중 오류 (누적 %d번) - 엔진은 계속 동작합니다", self.error_count)

        if self.marker.active:
            # 카메라가 끊기거나 위에서 오류가 나도 마커 캘리브레이션의 시간 초과는 계속 잰다
            self.marker.tick(now)

        if processed:
            # 처리 시간은 '프레임을 받은 뒤부터' 잰다. 카메라를 열거나 다음 프레임을 기다리는
            # 시간은 엔진이 어쩔 수 없는 시간이라 섞으면 엔진이 느려졌는지 알 수 없다.
            elapsed = time.perf_counter() - self._proc_started
            self._stats_frames += 1
            self._stats_proc_total += elapsed
            self._stats_proc_max = max(self._stats_proc_max, elapsed)

    def _process_frame(self, now: float, use_frame_time: bool = False) -> bool:
        """프레임 한 장 처리 본체. 프레임을 실제로 처리했으면 True, 카메라에서 못 읽었으면 False."""
        raw = self._read_frame(now)
        if raw is None:
            self._on_no_frame(now)
            return False

        if use_frame_time:
            # 29단계: 카메라가 '사진을 받은 시각'을 알려 주면 그 시각을 이 프레임의 시각으로 쓴다.
            # 예전에는 사진을 기다리기 '전'에 시각을 찍어서 실제보다 최대 1프레임(약 17ms) 일렀다.
            # 공 속도·출발 속도(TRACK LAUNCH)가 이 시각 차이로 계산되므로 정확할수록 좋다.
            frame_time = getattr(self.camera, "last_frame_time", None)
            if frame_time is not None:
                now = frame_time
                self._clock_hint = now

        self.last_camera_frame = raw
        self._proc_started = time.perf_counter()  # 여기부터가 엔진의 처리 시간 (log_stats용)
        # 전처리: 회전 -> 축소 -> 왜곡 보정. 이후 모든 좌표는 이 프레임 기준이다.
        frame = self.preprocessor.process(raw)
        self._stats_pre_total += time.perf_counter() - self._proc_started
        self._check_processing_changed((frame.shape[1], frame.shape[0]))
        self._sync_manual_holes()

        # (이름은 예전 그대로 last_raw_frame: '그림을 그리기 전' 프레임이라는 뜻. 전처리는 끝난 상태)
        self.last_raw_frame = frame
        self._set_camera_ok(True)
        self.frame_count += 1

        if self.marker.active:
            # 마커 캘리브레이션 중: 공 검출·추적을 쉬고 사진만 넘긴다 (비춘 점을 공으로 보지 않게)
            self.last_detection = None
            self.last_detection_outside_mat = False
            self.marker.add_frame(frame, now)
            self._update_parked_balls(frame, now)  # CALIBRATING이므로 기억한 공 자리를 비운다
            self.protocol_handler.on_frame(None, now)
            self.frame_processed.emit(FrameResult(frame, None, None, False, now, paused=self.detection_paused))
            return True

        if self.detection_paused:
            # HSV 튜닝 중에는 검출·추적을 하지 않는다 (화면이 마스크 미리보기를 그린다).
            self.last_detection = None
            self.last_detection_outside_mat = False
            self.frame_processed.emit(FrameResult(frame, None, None, False, now, paused=True))
            return True

        # 43단계: 추적 중 다른 공을 맞혔는지 먼저 본다 (맞은 공은 이번 프레임부터 따라가지 않는다)
        self._check_collision(frame, now)

        # 공 검출 (못 찾아도 예외 없이 None만 돌아온다)
        # 24단계: 상태에 맞는 검색 영역(시작점·예상 위치 주변) 안에서만 찾는다.
        plan = self._plan_search(now)
        self.detector.debug_enabled = self.detection_debug
        detect_started = time.perf_counter()
        raw_detection = self.detector.detect(
            frame,
            roi=plan.roi,
            prefer=plan.center,
            expected_area=self._expected_ball_area if self.calibration.is_calibrated() else None,
            static_filter=self._static_filter if (self.static_objects.objects or self.tracker.state == TrackerState.TRACKING) else None,
        )
        self._stats_size_rejected += self.detector.last_size_rejected
        self._stats_detect_total += time.perf_counter() - detect_started
        self._stats_detect_frames += 1
        self._stats_roi_ratio_total += _roi_ratio(plan.roi, self.frame_size)
        if raw_detection is not None and not self.search.accept(plan, raw_detection.x, raw_detection.y):
            # 공을 놓쳐서 넓힌 영역에서 찾았는데, 공이 가던 방향·거리와 맞지 않는 후보는 버린다
            # (엉뚱한 물체를 공으로 잡지 않기 위해서)
            self.rejected_candidates += 1
            logger.debug("검색 후보 버림 (%d, %d): 예상 진행 방향·거리와 맞지 않음", raw_detection.x, raw_detection.y)
            raw_detection = None
        if raw_detection is not None and not self._zone_accepts(plan, raw_detection):
            # 39단계: 시작 구역을 찾는 중인데 원(+ 가장자리 여유) 밖의 공 -> 없는 것으로 본다 (원 옆에 둔 다른 공)
            raw_detection = None
        detection = raw_detection
        outside_mat = False
        if (
            raw_detection is not None
            and self.calibration.filter_outside_mat
            and not self.calibration.is_inside(raw_detection.x, raw_detection.y)
        ):
            # 매트 영역 밖에서 검출된 건 오검출로 보고 추적/기록에서는 무시한다
            # (검출 안 된 것과 동일하게 처리). 다만 화면에는 "찾았지만 무시했다"는
            # 걸 알 수 있게 raw_detection과 outside_mat을 함께 넘긴다 - 그냥
            # 안 보이는 것과 구분이 안 되면 왜 궤적이 안 그려지는지 알기 어렵다.
            outside_mat = True
            detection = None
        detection = self._check_side_jump(frame, detection, now)
        if self.tracker.picture_ball_check and self.tracker.state == TrackerState.TRACKING:
            detection = self._find_on_picture(frame, detection, now)
        self.last_detection = detection
        self.last_detection_outside_mat = outside_mat
        # 검색 계획에 이번 결과(공 위치 또는 못 찾음)를 알려 준다 -> 다음 프레임의 예상 위치·속도
        self.search.observe((detection.x, detection.y) if detection is not None else None, now)

        was_armed = self.tracker.state == TrackerState.ARMED
        # 미뤄 둔 점을 넣는 동안 이미 '정지'로 끝났으면 그 판정을 쓴다 (예전에는 버려져서 결과가 사라졌다)
        finish_reason = self._take_held_finish()
        if finish_reason is None and detection is None and self.tracker.lost_hole is not None:
            # 26단계(25단계 보완): 홀인 확인 중. 공이 컵에 들어간 게 아니라 컵 테두리에 붙어 멈췄으면 정지로 끝낸다
            finish_reason = self._check_ball_at_rim(frame, now)
        else:
            self._rim_stuck_frames = 0
        if finish_reason is not None:
            pass
        elif detection is not None:
            if was_armed:
                # 33단계: 추적 대기 중 공을 본 마지막 시각 (빠른 출발을 놓쳤을 때 넓게 찾는 기준)
                self._armed_seen_at = now
                self._launch_prev = None
            # TRACKING 상태일 때만 실제로 기록된다 (Tracker가 알아서 상태를 확인한다).
            if self.tracker.add_trajectory_point(detection.x, detection.y, now) and not self.tracker.provisional:
                self.trajectory_updated.emit()
            finish_reason = self.tracker.update_detection(detection.x, detection.y, now)
        else:
            finish_reason = self.tracker.update_detection(None, None, now)
            if was_armed and self.tracker.state == TrackerState.ARMED:
                # 33단계: 시작점 주변에서 공이 사라짐 -> 빠르게 굴러 나갔을 수 있으니 넓게 찾아 본다
                self._try_launch_recovery(frame, now)
        if not was_armed:
            # (넓게 찾기 후보 _launch_prev는 기준 시각(seen_at)과 함께 저장하므로 여기서 지우지 않는다 - 34단계에서
            #  준비 전 퍼팅 잡기가 같은 기억을 쓴다)
            self._armed_seen_at = None

        if finish_reason == STOP_REASON and self._stop_in_cup():
            # 43단계: 컵 안에서 멈춘 공(컵 안이 보이는 경우) -> 정지가 아니라 홀인
            finish_reason = HOLE_REASON

        if was_armed and self.tracker.state == TrackerState.TRACKING and self._needs_confirmation():
            # 시작 구역에서 공이 움직이기 시작했다 -> 원 밖으로 나갈 때까지는 임시 추적 (앱·화면에 알리지 않는다)
            self.tracker.hold_provisional(TrackerState.ARMED, self.tracker.start_position)
            self._prepare_tracking()
        elif self.tracker.confirmed and self.tracker.state == TrackerState.TRACKING and detection is None:
            self._recover_started_putt(frame, now)

        was_provisional = self.tracker.provisional
        if was_provisional:
            self._step_provisional(frame, detection, now, finish_reason)
            finish_reason = None
        elif (
            finish_reason is None
            and not was_armed
            and self.tracker.state == TrackerState.TRACKING
            and self._check_false_start(frame, now)
        ):
            # 41단계: 공은 시작점에 그대로 있었다 -> 다른 물체를 쫓던 추적을 취소하고 다시 추적 대기(ARMED)
            pass
        elif finish_reason is not None and self._check_readdress(finish_reason):
            # 26단계: 퍼팅이 아니라 '자리 고쳐 놓기'였다 -> 결과(RESULT)를 보내지 않고 다시 준비했다
            finish_reason = None
        elif finish_reason in (STOP_REASON, LOST_REASON) and self._check_ended_at_start(finish_reason):
            # 44단계: 시작점 바로 그 자리에서 멈췄거나 사라졌다 = 공은 출발하지 않았다 (퍼터가 왔다 갔다 함·퍼터가 공을 가림)
            # -> 결과 없이 다시 추적 대기
            finish_reason = None
        elif finish_reason is not None and self._discard_short_track(finish_reason):
            # 점이 몇 개뿐인 믿을 수 없는 궤적이었다 -> 결과를 저장·전송하지 않고 다음 공을 기다린다
            finish_reason = None

        if was_provisional:
            pass  # 확정됐다면 _step_provisional이 이미 알렸다
        elif was_armed and self.tracker.state == TrackerState.TRACKING:
            # 이번 프레임에서 공이 움직여 추적이 시작됐다 (ARMED -> TRACKING).
            self._announce_tracking_started("시작 위치에서 공이 움직임")
        elif not was_armed and finish_reason is None:
            # 34단계: 준비(ARMED)가 되기 전에 친 퍼팅도 잡는다
            self._watch_unarmed_putt(frame, detection, now)

        # 앱에 상태 변화·실시간 좌표를 보낸다 (종료 시에는 STATUS(FINISHED) 다음에 RESULT가 간다).
        self.protocol_handler.on_frame(detection, now)

        if finish_reason is not None:
            self._finish_tracking(finish_reason)
        self._warn_silent_end()

        # 26단계: 자동 흐름 (공이 놓이면 준비, 공을 집어 가면 대기 해제 등)
        self._auto_step(detection, now)

        # 25단계: 고정 물체 수집 중이면 화면 전체 덩어리를 모은다 (수집 시간 동안만)
        self._feed_static_scan(frame, now)

        # 42단계: 다른 공 위치 기억 (추적하지 않는 동안 매트를 나눠서 살펴본다)
        self._update_parked_balls(frame, now)

        candidates = list(self.detector.last_candidates) if self.detection_debug else None
        self.frame_processed.emit(
            FrameResult(
                frame, detection, raw_detection, outside_mat, now, candidates=candidates, search_plan=plan
            )
        )
        return True

    def _plan_search(self, now: float) -> SearchPlan:
        """지금 상태(시작점, 어드레스, 추적 중 예상 위치)에 맞는 검색 영역을 정한다 (src/search.py)."""
        addr_px = None
        addr_mm = self.protocol_handler.addr_mm
        if addr_mm is not None:
            addr_px = self.calibration.real_to_pixel(*addr_mm)

        def to_px_radius(center, radius_mm, default_px):
            # 매트 위 mm 반경 -> 그 위치 근처의 픽셀 반경. 캘리브레이션이 없으면 픽셀 기본값.
            radius = self.calibration.mm_radius_to_px(center, radius_mm)
            return radius if radius is not None else default_px

        plan = self.search.plan(
            self.tracker.state,
            self.tracker.start_position,
            addr_px,
            self.frame_size,
            now,
            to_px_radius,
        )

        # 26단계 자동 흐름: 공이 놓이기를 기다릴 때(시작점 없는 READY, 결과가 나온 FINISHED)는
        # 시작 구역 원(반경 + 여유)만 찾는다. anywhere 모드면 매트 영역 전체(아래)에서 찾는다.
        state = self.tracker.state
        # 39단계: 자동 흐름에서는 READY(시작점이 있어도)·FINISHED 모두 '공을 기다리는 중'으로 보고 시작 구역 안만 찾는다.
        # (예전에는 시작점이 있는 READY에서 공을 계속 못 찾으면 매트 전체로 넓혀서, 다른 곳에 놓인 공을 잡았다)
        waiting = state in (TrackerState.READY, TrackerState.FINISHED)
        zone_mm = self.auto_zone_mm()
        if self._auto_active() and waiting and not self.auto.anywhere:
            center = self.calibration.real_to_pixel(*zone_mm) if zone_mm is not None else None
            if center is not None:
                radius_mm = self._zone_accept_radius_mm() + ZONE_SEARCH_PAD_MM
                radius = to_px_radius(center, radius_mm, 150)
                roi = _square_roi(center, radius, self.frame_size)
                plan = SearchPlan(roi if roi is not None else EMPTY_ROI, center, radius, "zone")
            else:
                # 39단계: 시작 구역이 아직 없으면 아무 데도 찾지 않는다 (예전에는 매트 전체를 찾아서 여기저기 놓인
                # 공을 잡았다 - 현장 로그: 2m 떨어진 공을 '원 밖의 공'으로 계속 검출). '시작 위치 등록'으로 구역을 정하면 찾는다.
                plan = SearchPlan(EMPTY_ROI, None, None, "zone")

        # 26단계(0절): '화면 전체' 검색이라도 캘리브레이션이 있으면 매트 영역만 찾는다.
        # 매트 밖은 어차피 매트 밖 필터에서 버려지는데, 색 범위를 넓히면 바닥·벽의 잡티 덩어리가 많아져서
        # 화면 전체를 처리하는 시간이 꽤 길었다 (FPS 30~42).
        # (검색 영역 제한을 끄면(search.enabled = false) 예전처럼 화면 전체를 찾는다 - 비교·문제 해결용)
        if plan.roi is None and self.search.enabled:
            mat_roi = self._mat_roi()
            if mat_roi is not None:
                plan.roi = mat_roi
                if plan.reason == "full":
                    plan.reason = "mat"
        return plan

    def _zone_accept_radius_mm(self) -> float:
        """39단계: 시작 구역에서 공으로 받아 주는 반경(mm) = 원 반경 + 가장자리 여유 (자동 흐름 in_zone과 같은 기준)."""
        return self.auto.zone_radius_mm + self.auto.zone_margin_mm

    def _zone_accepts(self, plan: SearchPlan, detection) -> bool:
        """39단계: 시작 구역을 찾는 중(plan.reason == "zone")이면 원(+ 여유) 안의 공만 받는다. 그 밖의 검색은 그대로."""
        if plan.reason != "zone":
            return True
        zone_mm = self.auto_zone_mm()
        ball_mm = self.calibration.pixel_to_real(detection.x, detection.y)
        if zone_mm is None or ball_mm is None:
            return True
        return math.hypot(ball_mm[0] - zone_mm[0], ball_mm[1] - zone_mm[1]) <= self._zone_accept_radius_mm()

    def _mat_roi(self):
        """매트 모서리 4점을 감싸는 사각형 + 여유 (x, y, 폭, 높이). 매트 밖 필터를 끄거나 캘리브레이션 전이면 None."""
        if (
            not self.calibration.is_calibrated()
            or not self.calibration.filter_outside_mat
            or len(self.calibration.corners) != 4
            or self.frame_size is None
        ):
            return None
        xs = [c[0] for c in self.calibration.corners]
        ys = [c[1] for c in self.calibration.corners]
        width, height = self.frame_size
        x0 = max(0, min(xs) - MAT_ROI_MARGIN_PX)
        y0 = max(0, min(ys) - MAT_ROI_MARGIN_PX)
        x1 = min(width, max(xs) + MAT_ROI_MARGIN_PX)
        y1 = min(height, max(ys) + MAT_ROI_MARGIN_PX)
        if x1 - x0 < 2 or y1 - y0 < 2:
            return None
        return (int(x0), int(y0), int(x1 - x0), int(y1 - y0))

    # ------------------------------------------------------------------
    # 처리 조건(프레임 크기·왜곡 보정)과 캘리브레이션
    # ------------------------------------------------------------------
    def _check_processing_changed(self, frame_size: tuple[int, int]) -> None:
        """처리 프레임 크기나 k1이 지난 검사 때와 달라졌으면 캘리브레이션을 다시 검사한다.

        매 프레임 불리지만 값 두 개를 비교할 뿐이라 가볍다.
        - 첫 프레임: 지금 쓰고 있는 캘리브레이션이 이 크기에서 찍은 것인지 확인한다.
        - 그 뒤에 바뀜(설정창의 k1 슬라이더 등): 설정 파일에서 다시 불러와서 확인한다.
          값을 원래대로 되돌리면 저장돼 있던 캘리브레이션이 다시 살아난다.
        """
        self.frame_size = frame_size
        key = (frame_size, self.preprocessor.undistort_k1, self.preprocessor.lens_signature)
        if key == self._checked_processing:
            return
        first_check = self._checked_processing is None
        self._checked_processing = key
        if first_check:
            self._validate_calibration()
            self._validate_static_objects()
            if not self.static_objects.objects and not self._static_checked_once:
                # 저장된 고정 물체가 없거나 무효면, 캘리브레이션이 있을 때 한 번 자동으로 모은다
                self._static_checked_once = True
                if self.calibration.is_calibrated():
                    self.start_static_scan(SCAN_AUTO, now=self._clock_hint)
            return
        self.marker.cancel(PROCESSING_CHANGED)  # 진행 중인 마커 캘리브레이션은 더 쓸 수 없다
        self._validate_static_objects()

        if not self._k1_previewing:
            # 슬라이더를 움직이는 동안에는 값마다 로그가 쌓이지 않게 남기지 않는다
            # (슬라이더를 놓거나 저장할 때 end_k1_preview()가 한 번만 남긴다).
            self._log_processing()
        self._reload_calibration_for_processing()

    def _log_processing(self) -> None:
        size = self.frame_size
        size_text = f"{size[0]}x{size[1]}" if size else "첫 프레임 전"
        logger.info("처리 조건 바뀜 - 처리 프레임 %s, 왜곡 보정 %s", size_text, self.preprocessor.lens_text())

    def _reload_calibration_for_processing(self) -> None:
        """설정 파일의 캘리브레이션을 다시 불러와 지금 처리 조건과 맞는지 검사한다."""
        fresh = Calibration()
        if fresh.is_calibrated() and fresh.matches_processing(
            self.frame_size, self.preprocessor.undistort_k1, self.preprocessor.lens_signature
        ):
            # 저장된 캘리브레이션이 지금 조건과 맞다 (예: k1을 원래 값으로 되돌림) -> 다시 쓴다
            was_stale = self.calibration_warning is not None
            self.calibration = fresh
            self.calibration_warning = None
            if was_stale:
                logger.info("저장된 캘리브레이션이 지금 처리 조건과 맞아 다시 사용합니다")
                self.changed.emit()
            return
        if not self.calibration.is_calibrated():
            # 이미 미보정(무효) 상태면 다시 알릴 필요가 없다 (슬라이더를 끄는 동안 알림이 반복되지 않게)
            return
        self._validate_calibration()

    def _validate_calibration(self) -> None:
        """지금 캘리브레이션이 현재 처리 조건(프레임 크기·k1)에서 찍은 것이 아니면 무효로 만든다."""
        if not self.calibration.is_calibrated():
            return
        k1 = self.preprocessor.undistort_k1
        if self.calibration.matches_processing(self.frame_size, k1, self.preprocessor.lens_signature):
            return

        saved_size = self.calibration.frame_size
        saved_text = f"{saved_size[0]}x{saved_size[1]}" if saved_size else "기록 없음"
        saved_k1 = self.calibration.undistort_k1
        saved_k1_text = f"{saved_k1:.2f}" if saved_k1 is not None else "기록 없음"
        now_text = f"{self.frame_size[0]}x{self.frame_size[1]}" if self.frame_size else "첫 프레임 전"
        saved_lens = self.calibration.lens_signature
        logger.warning(
            "%s (저장: %s, k1=%s%s / 현재: %s, %s) - 캘리브레이션 안 된 상태로 취급합니다",
            CALIBRATION_STALE_MESSAGE,
            saved_text,
            saved_k1_text,
            f", {saved_lens}" if saved_lens else "",
            now_text,
            self.preprocessor.lens_text(),
        )
        self.calibration.invalidate()
        self.calibration_warning = CALIBRATION_STALE_MESSAGE
        self.calibration_invalidated.emit(CALIBRATION_STALE_MESSAGE)
        self.changed.emit()

    def _save_calibration(self) -> None:
        """캘리브레이션을 지금 처리 조건(프레임 크기·k1)과 함께 저장한다.

        프레임 크기를 아직 모르면(첫 프레임 전) 저장돼 있던 크기를 그대로 둔다.
        """
        frame_size = self.frame_size if self.frame_size is not None else self.calibration.frame_size
        self.calibration.stamp(frame_size, self.preprocessor.undistort_k1, self.preprocessor.lens_signature)
        self.calibration.save()
        # 41단계: 현장 로그로 캘리브레이션이 실제로 저장됐는지 알 수 있게 남긴다
        logger.info("캘리브레이션 저장: 모서리 %s, 화면 %s", [list(c) for c in self.calibration.corners], frame_size)
        self.calibration_warning = None
        self._update_calibration_notice()
        # 25단계: 캘리브레이션 직후 고정 물체(컵 등)를 자동으로 모은다. 매트(컵 위치의 mm 좌표)가
        # 바뀌었을 수 있기 때문이다. 공이 매트 위에 있을 수 있으니 공 크기 덩어리는 기억하지 않는다.
        self.start_static_scan(SCAN_AUTO, now=self._clock_hint)

    def _update_calibration_notice(self) -> None:
        """찍은 4점 모양과 매트 크기의 비율이 크게 다르면 calibration_notice에 경고를 남긴다 (저장은 막지 않음)."""
        notice = self.calibration.aspect_warning() if self.calibration.is_calibrated() else None
        if notice and notice != self.calibration_notice:
            logger.warning(notice)
        self.calibration_notice = notice

    def set_undistort_k1(self, k1: float, preview: bool = False) -> None:
        """렌즈 왜곡 보정 값(k1)을 바로 바꾼다 (설정창 슬라이더의 실시간 미리보기용).

        settings.json에는 저장하지 않는다 (설정창의 '저장' 버튼이 따로 저장한다).
        다음 프레임부터 바뀐 값으로 처리되고, 캘리브레이션 검사도 그때 다시 한다.
        preview=True(슬라이더를 움직이는 중)이면 '처리 조건 바뀜' 로그를 미뤄 둔다.
        """
        if preview:
            self._k1_previewing = True
        self.preprocessor.set_undistort_k1(k1)

    def set_lens(self, k1: float, k2: float, fit_to_mat: bool = False, mat_fit_corners=None, preview: bool = False) -> None:
        """렌즈 값(k1·k2·매트에 맞춰 확대)을 한 번에 바로 바꾼다 (30단계, 설정창 미리보기용).

        set_undistort_k1과 같이 settings.json에는 저장하지 않는다 (설정창의 '저장'이 따로 저장한다).
        """
        if preview:
            self._k1_previewing = True
        self.preprocessor.set_lens(k1, k2, fit_to_mat, mat_fit_corners)

    def auto_fit_lens(self) -> LensFitResult:
        """30단계 '왜곡 자동 맞추기': 마지막 원본 프레임에서 매트 테두리를 곧게 펴는 k1·k2를 찾는다.

        값을 바로 적용하지는 않는다. 설정창이 결과를 받아 미리보기로 보여 주고, '저장'을 누르면 저장된다.
        """
        raw = self.last_camera_frame
        if raw is None:
            return LensFitResult(ok=False, reason="카메라 영상이 없습니다 - 카메라 연결을 확인하세요")
        frame = self.preprocessor.rotate_only(raw)
        started = time.perf_counter()
        result = fit_lens_from_mat(
            frame,
            self.calibration.mat_hsv_lower,
            self.calibration.mat_hsv_upper,
            self.preprocessor.undistort_k1,
            self.preprocessor.undistort_k2,
        )
        text = result.summary_text(self.calibration.mat_width_mm, self.calibration.mat_height_mm)
        if result.ok:
            logger.info("왜곡 자동 맞추기 (%.1f초): %s, 사용한 테두리 점 %s", time.perf_counter() - started, text, result.points_used)
        else:
            logger.warning("왜곡 자동 맞추기 실패: %s", text)
        return result

    def end_k1_preview(self) -> None:
        """슬라이더를 놓았거나 저장·취소했을 때: 미뤄 둔 '처리 조건 바뀜' 로그를 한 번만 남긴다."""
        if self._k1_previewing:
            self._k1_previewing = False
            self._log_processing()

    def set_detection_debug(self, enabled: bool) -> None:
        """검출 디버그 표시(덩어리 면적·지름)를 켜거나 끈다."""
        self.detection_debug = bool(enabled)
        if not enabled:
            self.detector.last_candidates = []

    def _finish_tracking(self, reason: str) -> None:
        """정지·이탈·홀인으로 추적이 끝났을 때: 결과를 앱에 보내고 화면에 알린다."""
        if reason == HOLE_REASON:
            last = self.tracker._last_raw_position
            last_mm = self.calibration.pixel_to_real(*last) if last is not None else None
            logger.info(
                "홀인 판정 - %s번 컵, 공이 사라진 위치 %s",
                self.tracker.finish_hole,
                f"({last_mm[0]:.0f}, {last_mm[1]:.0f})mm" if last_mm else f"{last}px",
            )
        logger.info(
            "추적 종료 (%s) - 기록된 점 %d개, 끝 위치 %s", reason, len(self.tracker.trajectory), self._end_text(reason)
        )
        self._track_open = False
        self.protocol_handler.on_finished(reason)
        if self._auto_active():
            # 26단계: 다음 퍼팅은 공을 집었다가(또는 움직였다가) 시작 구역에 다시 놓아야 준비된다
            stop = self.tracker.stop_position
            stop_mm = self.calibration.pixel_to_real(*stop) if stop is not None else None
            if stop_mm is not None and self._ball_in_auto_zone(stop_mm):
                self.auto.hold_until_released(stop_mm)
            else:
                # 시작 구역 밖에서 끝남: 시작 구역 검색에는 그 공이 안 보이므로 바로 다음 공을 받을 수 있다
                self.auto.hold_until_released(None)
            if self.auto.save_results:
                status, result_id = self.save_result()
                if status == SAVE_OK:
                    logger.info("자동 흐름: 결과 자동 저장 (id %s)", result_id)
                else:
                    logger.info("자동 흐름: 결과를 저장하지 못함 (%s)", status)
        self.tracking_finished.emit(reason)

    def _end_text(self, reason: str) -> str:
        """추적이 끝난 위치를 로그용 문구로 만든다.

        화면 이탈은 멈춘 위치가 없으므로 사라지기 직전에 마지막으로 본 위치를 쓴다. 매트 가장자리까지의
        거리도 함께 남겨서, 매트 밖으로 나간 것(가장자리 근처)과 중간에 놓친 것을 로그로 구분할 수 있게 한다.
        """
        if reason != LOST_REASON:
            stop = self.tracker.stop_position
            return _mm_text(self.calibration.pixel_to_real(*stop) if stop is not None else None)
        last = self.tracker.last_seen_position
        last_mm = self.calibration.pixel_to_real(*last) if last is not None else None
        if last_mm is None:
            return _mm_text(None)
        x, y = last_mm
        edge = min(x, y, self.calibration.mat_width_mm - x, self.calibration.mat_height_mm - y)
        return f"{_mm_text(last_mm)} (사라지기 직전 위치, 매트 가장자리까지 {max(0.0, edge):.0f}mm)"

    def _discard_short_track(self, reason: str) -> bool:
        """방금 끝난 추적이 점 몇 개뿐인 믿을 수 없는 궤적이면 결과 없이 버린다. 버렸으면 True.

        왜 필요한가 (현장 로그 2026-12-24): 점 2~4개짜리 결과 35건이 저장되고 앱에도 전송됐다.
        점이 tracking.short_track_max_points(기본 4)개 이하일 때, 끝난 이유에 따라 이렇게 판단한다.
          - 정지: 버린다. 진짜로 굴러가다 멈춘 공은 10mm마다 점이 남아서 점이 훨씬 많다.
          - 화면 이탈: 마지막으로 본 위치가 시작점에서 short_track_min_distance_mm(기본 300mm) 미만이면 버린다.
          - 홀인: 출발 속도가 tracking.max_launch_speed_mm_s(있을 수 없는 속도)를 넘을 때만 버린다. 그 밖의 홀인은 살린다.
            (2026-12-22 20:38:18: 매트에 놓여 있던 다른 공을 8363mm/s로 굴러간 공으로 착각해 가짜 홀인이 됐다)
        버리면 앱에는 RESULT 대신 TRACK CANCEL(reason "SHORT_TRACK")을 보내고 다음 공을 기다린다.
        """
        tracker = self.tracker
        if not tracker.is_short_track() or not self.calibration.is_calibrated():
            return False
        start = tracker.start_position
        if reason == HOLE_REASON:
            # 로그·앱에 나가는 출발 속도(TRACK LAUNCH)와 같은 방법으로 계산한다
            launch = compute_launch(self.trajectory_to_real(), self.protocol_handler.launch_window_s, final=True)
            if launch is None or not self._too_fast(launch.speed):
                return False
            why = f"출발 속도 {launch.speed:.0f}mm/s가 최대 {tracker.max_launch_speed_mm_s:.0f}mm/s를 넘음"
        elif reason == LOST_REASON:
            last = tracker.last_seen_position
            if start is None or last is None:
                return False
            start_mm = self.calibration.pixel_to_real(*start)
            last_mm = self.calibration.pixel_to_real(*last)
            moved = math.hypot(last_mm[0] - start_mm[0], last_mm[1] - start_mm[1])
            if moved >= tracker.short_track_min_distance_mm:
                return False
            why = f"시작점에서 {moved:.0f}mm만 이동 (기준 {tracker.short_track_min_distance_mm:.0f}mm)"
        else:
            why = "굴러가다 멈춘 공으로 보기에는 점이 너무 적음"
        logger.info(
            "짧은 궤적을 버림 (%s) - 기록된 점 %d개, 끝 위치 %s, 이유: %s - 결과를 저장·전송하지 않습니다",
            reason,
            len(tracker.trajectory),
            self._end_text(reason),
            why,
        )
        self._track_open = False
        self.protocol_handler.on_tracking_cancelled("SHORT_TRACK")
        if self._auto_active() or start is None:
            # 자동 흐름: 시작점을 지우고 READY로 -> 시작 구역에 공이 놓이면(또는 이미 있으면) 바로 다시 준비된다
            tracker.reset_trajectory()
        else:
            # 앱·버튼으로 직접 준비하는 방식: 시작점은 남겨서 '추적 준비'(ADD)만 다시 하면 되게 한다
            tracker.register_start_position(*start)
        self.auto.reset()
        self.search.reset()
        # 이번 추적에서 쓰던 기억을 비운다 (다음 퍼팅을 새로 판단하게)
        self._launch_prev = None
        self._idle_ball = None
        self._armed_seen_at = None
        self._home_frames = None
        self._auto_notice = ("궤적이 너무 짧아 결과에서 뺐습니다 - 공을 시작 구역에 놓으세요", self._clock_hint or time.time())
        self.auto_changed.emit()
        self.trajectory_updated.emit()
        self.changed.emit()
        return True

    def _read_frame(self, now: float):
        """카메라에서 프레임을 읽는다. 못 읽으면 None.

        카메라가 안 열려 있으면 다시 연결을 시도하는데, 장치가 없을 때 열기를 시도하는 것은
        오래 걸리는 동작이라 camera_retry_interval(기본 1초)마다 한 번만 시도한다
        (예전에는 8ms마다 시도해서 CPU를 낭비했다).
        """
        if not self.camera.is_opened():
            if now - self._last_open_attempt < self.camera_retry_interval:
                return None  # 아직 다시 시도할 때가 아니다
            self._last_open_attempt = now
            if not self.camera.open():
                self._log_camera_failure()
                self.camera_unavailable.emit()
                return None

        frame = self.camera.read_frame()
        if frame is None:
            # 읽기에 실패했다면 연결이 끊긴 것으로 보고 장치를 반납한 뒤 재연결을 기다린다.
            self._log_camera_failure()
            self.camera.release()
            self._last_open_attempt = now
            self.camera_unavailable.emit()
            return None
        return frame

    def _log_camera_failure(self) -> None:
        """카메라 연결 실패를 이유·횟수와 함께 남긴다 (처음 3번은 매번, 그 뒤에는 30번마다)."""
        self._camera_failures += 1
        count = self._camera_failures
        if count > CAMERA_FAIL_LOG_FIRST and count % CAMERA_FAIL_LOG_EVERY != 0:
            return
        reason = getattr(self.camera, "last_error", None) or "이유를 알 수 없음"
        logger.info("카메라 연결 실패 %d번째 - %s", count, reason)

    def _on_no_frame(self, now: float) -> None:
        """카메라 프레임을 못 얻었을 때: 검출 상태를 비우고 알린다."""
        # 오래된 프레임으로 캘리브레이션·시작점 등록을 하지 않도록 함께 비운다.
        self.last_raw_frame = None
        self.last_detection = None
        self.last_detection_outside_mat = False
        self._set_camera_ok(False)

        # 추적 중에 카메라가 끊겨도 '공이 안 보이는 시간'은 계속 센다. 그래야 끊김이 길어지면
        # lost_duration 뒤에 "화면 이탈"로 끝나서 결과(RESULT)가 나간다 (안 그러면 영원히
        # TRACKING에 머물러서 컨트롤이 결과를 못 받는다).
        if self.tracker.state == TrackerState.TRACKING:
            finish_reason = self.tracker.update_detection(None, None, now)
            if finish_reason is not None and self.tracker.provisional:
                self._step_provisional(None, None, now, finish_reason)  # 확정 전이었다 -> 결과 없이 다시 대기
                self.protocol_handler.on_frame(None, now)
            elif finish_reason is not None:
                discarded = self._discard_short_track(finish_reason)
                self.protocol_handler.on_frame(None, now)  # STATUS(FINISHED)가 RESULT보다 먼저 간다 (버렸으면 READY)
                if not discarded:
                    self._finish_tracking(finish_reason)

    def _set_camera_ok(self, ok: bool) -> None:
        """카메라 수신 상태를 갱신하고, 바뀌었을 때만 로그·앱 이벤트(CAMERA)·시그널로 알린다."""
        self.camera_ok = ok
        if ok and self._camera_failures:
            logger.info("카메라 연결 복구 - 실패 %d번 뒤 영상을 다시 받습니다", self._camera_failures)
            self._camera_failures = 0
        if self._camera_reported == ok:
            return
        self._camera_reported = ok
        if ok:
            logger.info("카메라 영상 수신 시작%s", " (시뮬레이터: 가상 카메라)" if self.simulator is not None else "")
        else:
            logger.warning(
                "카메라 영상을 받을 수 없음 - %.0f초 간격으로 다시 연결을 시도합니다",
                self.camera_retry_interval,
            )
        self.protocol_handler.on_camera_changed(ok)
        self.camera_status_changed.emit(ok)

    def log_stats(self) -> dict:
        """지난 구간의 FPS·프레임 처리 시간 요약을 로그에 남긴다 (stats_interval_s마다 자동 호출).

        엔진이 느려지는지(처리 시간이 프레임 간격보다 길어지는지) 현장에서 확인하는 데
        쓴다. 처리 시간에는 카메라를 열거나 다음 프레임을 기다리는 시간은 포함하지 않는다.
        요약 내용을 dict로도 돌려준다.
        """
        elapsed = time.perf_counter() - self._stats_since
        frames = self._stats_frames
        summary = {
            "frames": frames,
            "fps": frames / elapsed if elapsed > 0 else 0.0,
            "avg_ms": (self._stats_proc_total / frames * 1000) if frames else 0.0,
            "max_ms": self._stats_proc_max * 1000,
            # 처리 시간 중 전처리(축소·왜곡 보정)가 차지한 평균 시간
            "pre_avg_ms": (self._stats_pre_total / frames * 1000) if frames else 0.0,
            # 24단계: 공 검출 시간과 검색 영역 크기 (화면 대비 %, 전체 검색이면 100%)
            "detect_avg_ms": (
                self._stats_detect_total / self._stats_detect_frames * 1000 if self._stats_detect_frames else 0.0
            ),
            "roi_avg_pct": (
                self._stats_roi_ratio_total / self._stats_detect_frames * 100 if self._stats_detect_frames else 0.0
            ),
            "errors": self.error_count,
            # 25단계: 크기 판정(mm 기준 공 크기 등)으로 걸러진 후보 수 (컵 등)
            "size_rejected": self._stats_size_rejected,
        }
        # 29단계: 카메라 읽기 스레드 통계 (카메라가 실제로 보낸 FPS, 엔진이 처리 못 하고 놓친 사진 수).
        # 진짜 카메라 + 읽기 스레드일 때만 있다 (가짜·가상 카메라, 스레드 끔이면 None)
        camera_stats = None
        take_stats = getattr(self.camera, "take_stats", None)
        if callable(take_stats):
            camera_stats = take_stats()
        camera_text = ""
        if camera_stats is not None:
            summary["camera_fps"] = camera_stats["received"] / elapsed if elapsed > 0 else 0.0
            summary["dropped"] = camera_stats["dropped"]
            camera_text = f" (카메라 FPS {summary['camera_fps']:.1f}, 놓친 사진 {summary['dropped']}장)"
        frame_text = f"{self.frame_size[0]}x{self.frame_size[1]}" if self.frame_size else "-"
        # 44단계: 한가할 때는 IDLE_STATS_LOG_S초마다만 INFO로 남긴다 (퍼팅 기록이 로그 파일에서 밀려나지 않게)
        busy = self.tracker.state in (TrackerState.ARMED, TrackerState.TRACKING) or not self.camera_ok
        clock = time.monotonic()
        last_info = getattr(self, "_stats_info_at", None)
        if busy or last_info is None or clock - last_info >= IDLE_STATS_LOG_S:
            level = logging.INFO
            self._stats_info_at = clock
        else:
            level = logging.DEBUG
        logger.log(
            level,
            "상태 요약 - FPS %.1f%s, 처리 시간(프레임을 받은 뒤 전처리~전송) 평균 %.1fms 최대 %.1fms "
            "(그중 전처리 평균 %.1fms, 공 검출 평균 %.1fms, 검색 영역 평균 화면의 %.0f%%%s), "
            "처리 프레임 %s (scale %.2f, %s), "
            "카메라 %s, 접속 %d대, 상태 %s, 오류 %d번, 크기로 걸러진 후보 %d개, 고정 물체 %d개",
            summary["fps"],
            camera_text,
            summary["avg_ms"],
            summary["max_ms"],
            summary["pre_avg_ms"],
            summary["detect_avg_ms"],
            summary["roi_avg_pct"],
            "" if self.search.enabled else " - 검색 영역 제한 꺼짐",
            frame_text,
            self.preprocessor.process_scale,
            self.preprocessor.lens_text(),
            "OK" if self.camera_ok else "LOST",
            self.protocol_server.client_count(),
            self.tracker.shown_state.name,
            self.error_count,
            self._stats_size_rejected,
            len(self.static_objects.objects),
        )
        self._stats_since = time.perf_counter()
        self._stats_size_rejected = 0
        self._stats_frames = 0
        self._stats_proc_total = 0.0
        self._stats_proc_max = 0.0
        self._stats_pre_total = 0.0
        self._stats_detect_total = 0.0
        self._stats_roi_ratio_total = 0.0
        self._stats_detect_frames = 0
        return summary

    # ------------------------------------------------------------------
    # 화면 버튼과 앱 명령이 함께 쓰는 동작
    # ------------------------------------------------------------------
    def start_calibration(self) -> str:
        """'캘리브레이션'(또는 '다시 지정') 버튼: 모서리를 모두 지우고 CALIBRATING으로 들어간다.

        23단계부터 흐름이 바뀌었다. 예전에는 녹색 매트 자동 검출이 먼저 돌았는데,
        매트 모양에 따라 틀린 4점으로 '성공'해 버려서(4점이 이미 차 있으니) 클릭이
        모두 무시되는 문제가 있었다. 그래서:
        - calibration.auto_detect가 False(기본): 자동 검출 없이 바로 수동 4점 클릭 모드
          -> CALIBRATION_MANUAL
        - True: 자동 검출 결과를 저장하지 않고 '제안'(calibration_proposal)으로만 둔다.
          화면에서 '이 모서리로 확정'(accept_calibration_proposal)을 누르거나, 그냥
          직접 찍기 시작하면 된다 -> CALIBRATION_PROPOSED
          검출에 실패하면 수동 모드 -> CALIBRATION_AUTO_FAILED
        다시 눌러도(이미 CALIBRATING이어도) 항상 새로 시작한다.
        41단계: 지금 상태에서 캘리브레이션을 시작할 수 없으면(추적 대기·추적 중) 저장된 모서리를 지우지 않는다.
        """
        if not self.tracker.can("calibrate"):
            return CALIBRATION_MANUAL
        self.calibration.reset_corners()
        self.calibration_proposal = None
        self.corner_problem = None
        self.calibration_notice = None
        if self.tracker.calibrate():
            logger.info("캘리브레이션 시작 (화면 버튼) - 매트 모서리 4점을 찍어 주세요")
        if not self.calibration.auto_detect:
            return CALIBRATION_MANUAL
        corners = None
        if self.last_raw_frame is not None:
            corners = detect_mat_corners(
                self.last_raw_frame, self.calibration.mat_hsv_lower, self.calibration.mat_hsv_upper
            )
        if corners is None:
            return CALIBRATION_AUTO_FAILED
        self.calibration_proposal = [tuple(c) for c in corners]
        return CALIBRATION_PROPOSED

    def _picking_corners(self) -> bool:
        """화면에서 모서리를 찍는 중인지. 마커 캘리브레이션 중(역시 CALIBRATING)에는 모서리를 건드리면 안 된다."""
        return self.tracker.state == TrackerState.CALIBRATING and not self.marker.active

    def finish_calibration(self) -> bool:
        """41단계: 화면의 '캘리브레이션 완료' - 모서리 지정을 끝내고 준비(READY)로 간다. 끝냈으면 True.

        4점이 저장된(캘리브레이션이 유효한) 상태에서만 된다. 자동 흐름이면 이어서 공을 시작 구역에
        놓으면 바로 추적 대기(ARMED)가 된다.
        """
        if not self._picking_corners() or not self.calibration.is_calibrated():
            return False
        self.calibration_proposal = None
        self.corner_problem = None
        if not self.tracker.finish_calibration():
            return False
        self.search.reset()
        self.auto.reset()
        logger.info("캘리브레이션 완료 -> 준비 상태(READY) (모서리 %s)", [list(c) for c in self.calibration.corners])
        self.auto_changed.emit()
        self.changed.emit()
        return True

    def accept_calibration_proposal(self) -> bool:
        """'이 모서리로 확정': 자동 검출 제안을 실제 캘리브레이션으로 적용하고 저장한다."""
        if not self._picking_corners() or self.calibration_proposal is None:
            return False
        proposal = [list(c) for c in self.calibration_proposal]
        self.calibration_proposal = None  # 확정하든 거절되든 제안은 여기서 끝난다
        problem = check_corners(proposal, self.frame_size)
        if problem is not None:
            # 제안이 화면 밖으로 나가는 등 쓸 수 없는 모양이면 저장하지 않고 수동 모드로 남는다.
            self.corner_problem = problem
            return False
        self.calibration.set_corners(proposal)
        self._save_calibration()
        return True

    def reject_calibration_proposal(self) -> None:
        """'직접 지정': 자동 검출 제안을 버리고 수동 4점 클릭 모드로 간다."""
        self.calibration_proposal = None

    def add_calibration_corner(self, x: int, y: int) -> bool:
        """화면에서 클릭한 매트 모서리를 등록한다 (CALIBRATING 상태일 때만). 점이 등록되면 True.

        자동 검출 제안이 떠 있는 상태에서 클릭하면 '직접 지정'으로 보고 제안을 버린다.
        4번째 점을 찍으면 check_corners()로 검사한다 (볼록한 사각형인지, 좌상→우상→우하→좌하
        순서인지, 화면 안인지).
        - 문제가 없으면 원근 변환 행렬을 만들어 config/settings.json에 저장한다.
        - 문제가 있으면 저장하지 않고 4점을 모두 지운 뒤 False를 돌려준다. 이유 코드는
          corner_problem에 남는다 (화면이 이유를 보여주고 다시 찍게 한다).
        """
        if not self._picking_corners():
            return False
        self.calibration_proposal = None
        if not self.calibration.add_corner(x, y):
            return False  # 이미 4점이 다 찍혀 있음 (옮기려면 드래그)
        self.corner_problem = None
        if len(self.calibration.corners) == 4:
            problem = check_corners([list(c) for c in self.calibration.corners], self.frame_size)
            if problem is not None:
                logger.info("찍은 모서리 4점이 올바르지 않아 저장하지 않음 (%s) - 다시 찍어야 합니다", problem)
                self.corner_problem = problem
                self.calibration.reset_corners()
                return False
            self._save_calibration()
        return True

    def undo_last_corner(self) -> bool:
        """화면 오른쪽 클릭: 마지막으로 찍은 점을 취소한다 (CALIBRATING 상태일 때만)."""
        if not self._picking_corners():
            return False
        self.corner_problem = None
        self.calibration_notice = None
        return self.calibration.undo_last_corner()

    def move_calibration_corner(self, index: int, x: int, y: int) -> str | None:
        """4점을 다 찍은 뒤 점 하나를 드래그해서 옮긴다 (미세 조정).

        옮긴 모양도 check_corners()로 검사해서, 괜찮으면 행렬을 다시 계산하고 저장한다.
        반환: None = 옮김 / 이유 코드 = 옮기지 않음 ("bad_state", "bad_corners",
        "corners_out_of_frame")
        """
        if not self._picking_corners() or len(self.calibration.corners) != 4:
            return "bad_state"
        if not 0 <= index < 4:
            return "bad_corners"
        corners = [list(c) for c in self.calibration.corners]
        corners[index] = [int(x), int(y)]
        problem = check_corners(corners, self.frame_size)
        if problem is not None:
            return problem
        self.calibration.set_corners(corners, exact=True)  # 옮기지 않은 점의 소수 자리를 잃지 않게
        self._save_calibration()
        return None

    # 앱의 ALIGN 명령은 매트 모서리를 얻는 방법이 세 가지다. 셋 모두 같은 규칙을 따른다:
    #   1) 상태·크기를 먼저 확인하고  2) 모서리를 얻고(여기서 실패하면 아무것도 바꾸지 않음)
    #   3) 모두 성공한 뒤에만 크기·모서리를 적용·저장하고 CALIBRATING으로 들어간다.
    # (실패했는데 크기만 바뀌거나 기존 캘리브레이션이 지워지는 일이 없도록)
    # 성공하면 "OK", 실패하면 이유 코드를 돌려준다.

    def align_auto(self, width_mm=None, height_mm=None) -> str:
        """녹색 매트를 카메라 영상에서 자동 검출해 캘리브레이션한다.

        이유 코드: "bad_state", "bad_size", "no_frame"(카메라 영상 없음), "mat_not_found"
        """
        size = self._align_precheck(width_mm, height_mm)
        if isinstance(size, str):
            return size

        if self.last_raw_frame is None:
            return "no_frame"
        corners = detect_mat_corners(
            self.last_raw_frame, self.calibration.mat_hsv_lower, self.calibration.mat_hsv_upper
        )
        if corners is None:
            return "mat_not_found"
        self._apply_alignment(size, corners)
        return "OK"

    def align_corners(self, corners, width_mm=None, height_mm=None) -> str:
        """컨트롤이 직접 알려 준 모서리 4점(픽셀 좌표)으로 캘리브레이션한다.

        자동 검출이 실패할 때(조명, 매트 일부 가림) 쓴다. 점은 좌상 -> 우상 -> 우하 -> 좌하
        순서의 카메라 화면 픽셀 좌표여야 하고, 값이 이상하면 적용하지 않는다.
        이유 코드: "bad_state", "bad_size", "bad_corners", "corners_out_of_frame"
        """
        size = self._align_precheck(width_mm, height_mm)
        if isinstance(size, str):
            return size

        frame_size = None
        if self.last_raw_frame is not None:
            frame_size = (self.last_raw_frame.shape[1], self.last_raw_frame.shape[0])
        problem = check_corners(corners, frame_size)
        if problem is not None:
            return problem
        self._apply_alignment(size, corners)
        return "OK"

    def align_saved(self, width_mm=None, height_mm=None) -> str:
        """이미 저장돼 있는 캘리브레이션을 그대로 쓴다 (카메라 영상 없이도 가능).

        카메라와 매트를 옮기지 않았다면 매번 다시 검출할 필요가 없다. 크기가 오면
        저장된 모서리로 새 크기 기준 변환 행렬을 다시 계산한다.
        이유 코드: "bad_state", "bad_size", "not_calibrated"(저장된 캘리브레이션 없음)
        """
        size = self._align_precheck(width_mm, height_mm)
        if isinstance(size, str):
            return size
        if not self.calibration.is_calibrated():
            return "not_calibrated"
        self._apply_alignment(size, None)
        return "OK"

    def _align_precheck(self, width_mm, height_mm):
        """ALIGN 공통 확인: 지금 상태에서 가능한지, 크기가 올바른지.

        통과하면 적용할 (가로, 세로) mm를, 실패하면 이유 코드(문자열)를 돌려준다.
        크기가 안 오면 현재 설정값을 그대로 쓴다.
        """
        if not self.tracker.can("calibrate"):
            return "bad_state"
        width = self.calibration.mat_width_mm if width_mm is None else width_mm
        height = self.calibration.mat_height_mm if height_mm is None else height_mm
        if not (_is_positive_number(width) and _is_positive_number(height)):
            return "bad_size"
        return (width, height)

    def _apply_alignment(self, size: tuple, corners) -> None:
        """검사를 모두 통과한 뒤 크기·모서리를 적용하고 저장한다 (corners가 None이면 기존 모서리 유지)."""
        self.calibration.set_mat_size(*size)
        if corners is not None:
            self.calibration.set_corners(corners)
        self.calibration_proposal = None
        self.corner_problem = None
        self._save_calibration()
        self.tracker.calibrate()
        # 40단계(버그 수정): 앱의 ALIGN 뒤에 엔진이 CALIBRATING에 머물러서 자동 흐름이 멈췄다 (공을 놓아도
        # 준비·추적이 안 되고, 앱이 INIT을 따로 보내야만 움직였다). 자동 흐름이 켜져 있으면 캘리브레이션이 끝난
        # 것이므로 바로 READY로 가서, 엔진을 켰을 때처럼 공을 시작 구역에 놓으면 스스로 준비하게 한다.
        # (이 함수는 앱의 ALIGN에서만 쓴다. 화면의 '캘리브레이션' 버튼은 모서리를 고치는 동안 CALIBRATING에 있어야 해서 그대로)
        if self._auto_active() and self.tracker.enter_ready():
            logger.info("자동 흐름: 앱의 ALIGN이 끝나 바로 준비 상태(READY)로 갑니다")

    def register_start(self) -> str:
        """'시작 위치 등록': 지금 검출된 공을 시작점으로 등록한다.

        결과 코드(START_*)를 돌려준다. 공이 검출되지 않았으면 등록하지 않고
        (상태 전환도 없이) START_NO_BALL을, 공은 보이지만 매트 밖이라 무시된
        경우는 START_OUTSIDE_MAT을 돌려준다.
        """
        if self.last_detection is None:
            return START_OUTSIDE_MAT if self.last_detection_outside_mat else START_NO_BALL
        if not self.tracker.register_start_position(self.last_detection.x, self.last_detection.y):
            return START_BAD_STATE
        # 25단계: 시작점에 놓인 공을 뺀 나머지 '가만히 있는 공 색 물체'를 고정 물체로 모은다
        self.start_static_scan(SCAN_AUTO, now=self._clock_hint)
        # 26단계: 처음 한 번 등록한 시작점을 '시작 구역'으로 저장한다 (다음부터는 버튼 없이 이 구역을 쓴다)
        if self.auto.start_zone is None:
            start_mm = self.calibration.pixel_to_real(*self.tracker.start_position)
            if start_mm is not None:
                self.set_start_zone(start_mm)
        return START_OK

    def start_tracking(self) -> bool:
        """'추적 준비' / 앱의 ADD 명령: 추적 대기(ARMED)로 들어간다.

        공이 시작점에서 움직이는 순간 process_frame이 자동으로 추적(TRACKING)을
        시작한다. 허용되는 상태(시작점 등록 후)가 아니면 False.
        """
        if not self.tracker.start_tracking():
            return False
        self.armed.emit()  # 38단계: 음성 안내 '공이 준비되었습니다'
        return True

    def abort(self, source: str = "엔진 abort()") -> bool:
        """앱의 ABORT: 추적 대기(ARMED)나 추적(TRACKING)을 멈추고 READY로 돌아간다. source: 로그에 남길 이유."""
        before = self.tracker.state
        if not self.tracker.stop_tracking():
            return False
        self.log_manual_end(before, source)
        self._hold_auto_after_button()
        return True

    def reset(self, source: str = "엔진 reset()") -> bool:
        """앱의 RESET: 시작점과 궤적을 지우고 READY로 돌아간다 (캘리브레이션은 유지). source: 로그에 남길 이유."""
        before = self.tracker.state
        if not self.tracker.reset_trajectory():
            return False
        self.log_manual_end(before, source)
        self._hold_auto_after_button()
        return True

    def log_manual_end(self, before: TrackerState, source: str) -> None:
        """사람이나 앱이 추적 대기·추적을 끝냈다: 무엇이 끝냈는지 로그에 남긴다. before: 끝내기 직전 상태.

        현장 2026-12-24 14:47:50: 퍼팅이 결과도 취소 로그도 없이 끝나서, 버튼 때문인지 버그인지 바로 알 수 없었다.
        """
        if before == TrackerState.TRACKING:
            logger.info("추적을 끝냄 (이유: %s) - 추적 중이던 퍼팅의 결과를 저장·전송하지 않습니다", source)
        elif before == TrackerState.ARMED:
            logger.info("추적 대기를 끝냄 (이유: %s)", source)
        self._track_open = False

    def _warn_silent_end(self) -> None:
        """추적 시작을 알린 퍼팅이 이유를 남기지 않고 끝났으면 경고한다 (결과가 사라진 것을 로그로 찾을 수 있게)."""
        if self._track_open and self.tracker.state != TrackerState.TRACKING:
            self._track_open = False
            logger.warning(
                "추적이 이유 없이 끝남 - 상태 %s, 판정 %s, 점 %d개. 결과를 저장·전송하지 못했습니다 (프로그램 오류)",
                self.tracker.state.name, self.tracker.finish_reason, len(self.tracker.trajectory),
            )

    def _add_held_point(self, x: float, y: float, t: float) -> None:
        """확인을 기다리느라 미뤄 둔 점을 궤적에 넣는다. 그 점에서 추적이 끝나면 끝 판정을 기억해 둔다.

        현장 2026-12-24 14:47:50: 여기서 난 '정지' 판정을 버려서, 추적은 끝났는데 결과가 저장도 전송도 되지 않았다.
        """
        self.tracker.add_trajectory_point(int(x), int(y), t)
        reason = self.tracker.update_detection(int(x), int(y), t)
        if reason is not None:
            self._held_finish = reason

    def _take_held_finish(self) -> str | None:
        """_add_held_point가 기억해 둔 끝 판정을 꺼낸다 (한 번만). 그 사이 상태가 바뀌었으면 쓰지 않는다."""
        reason, self._held_finish = self._held_finish, None
        return reason if self.tracker.state == TrackerState.FINISHED else None

    def _hold_auto_after_button(self) -> None:
        """버튼(또는 앱 명령)으로 멈췄을 때: 공을 집었다가 다시 놓기 전에는 자동으로 다시 준비하지 않는다.

        '버튼 동작이 우선'이라서다. 이게 없으면 '추적 중지'를 누르자마자 공이 그대로 있으니
        1초 뒤에 자동 흐름이 다시 추적 대기로 만들어 버린다.
        """
        if not self.auto.enabled:
            return
        ball = self.last_detection
        ball_mm = self.calibration.pixel_to_real(ball.x, ball.y) if ball is not None else None
        self.auto.hold_until_released(ball_mm)

    # ------------------------------------------------------------------
    # 좌표 변환 · 통계 · 저장
    # ------------------------------------------------------------------
    def trajectory_to_real(self) -> list[TrajectoryPoint]:
        """현재 궤적 전체를 매트 실제 좌표(mm)로 변환한다 (임시 추적 중이면 화면에 남아 있는 이전 퍼팅의 궤적).

        호출하기 전에 calibration.is_calibrated()가 True인지 확인해야 한다
        (그래야 pixel_to_real이 항상 값을 돌려준다).
        """
        result = []
        for p in self.tracker.shown_trajectory:
            real_x, real_y = self.calibration.pixel_to_real(p.x, p.y)
            result.append(TrajectoryPoint(x=real_x, y=real_y, timestamp=p.timestamp))
        return result

    def real_start_stop(self) -> tuple[tuple | None, tuple | None]:
        """시작점·정지점을 mm 좌표로 돌려준다 (없거나 캘리브레이션 전이면 None)."""
        start = (
            self.calibration.pixel_to_real(*self.tracker.shown_start_position)
            if self.tracker.shown_start_position is not None
            else None
        )
        stop = (
            self.calibration.pixel_to_real(*self.tracker.shown_stop_position)
            if self.tracker.shown_stop_position is not None
            else None
        )
        return start, stop

    def current_stats(self):
        """현재 궤적의 요약 통계(mm 기준)를 계산한다.

        캘리브레이션 전이거나 궤적 점이 2개 미만이면 None.
        반환: (TrajectoryStats, 실제좌표 궤적, 시작점mm, 정지점mm) 또는 None
        """
        if not self.calibration.is_calibrated():
            return None
        real_trajectory = self.trajectory_to_real()
        real_start, real_stop = self.real_start_stop()
        stats = compute_trajectory_stats(real_trajectory, real_start, real_stop)
        if stats is None:
            return None
        return stats, real_trajectory, real_start, real_stop

    def save_result(self) -> tuple[str, int | None]:
        """이번 측정 결과를 SQLite DB에 기록한다.

        반환: (결과 코드 SAVE_*, 저장된 행 id 또는 None).
        캘리브레이션이 안 됐으면(실제 단위 mm를 모르면) 저장하지 않고,
        궤적이 너무 짧아(점 2개 미만) 통계를 계산할 수 없을 때도 저장하지 않는다.
        """
        if not self.calibration.is_calibrated():
            return SAVE_NOT_CALIBRATED, None
        current = self.current_stats()
        if current is None:
            return SAVE_NO_TRAJECTORY, None
        stats, real_trajectory, real_start, real_stop = current

        result_id = self.storage.save_result(
            profile_name=self.active_profile_name(),
            start_point_mm=real_start,
            stop_point_mm=real_stop,
            total_distance_cm=stats.total_distance / 10,
            duration_s=stats.duration,
            average_speed_cm=stats.average_speed / 10,
            max_speed_cm=stats.max_speed / 10,
            straightness=stats.straightness,
            mat_width_mm=self.calibration.mat_width_mm,
            mat_height_mm=self.calibration.mat_height_mm,
            trajectory_mm=[(p.x, p.y) for p in real_trajectory],
            finish_reason=self.tracker.finish_reason,
            hole=self.tracker.finish_hole,
        )
        return SAVE_OK, result_id

    def profiles(self) -> tuple[str, dict]:
        """검출 프로필 목록을 돌려준다: (지금 활성화된 프로필의 키, {키: 프로필 설정}).

        설정 파일에 없는 기본 프로필(흰 공, 분홍 공, 연두 공)도 함께 들어 있다 (35단계: 지운 프로필은 빠진다).
        """
        detection_settings = load_settings().get("detection", {})
        profiles = profiles_from_settings(detection_settings)
        active_key = detection_settings.get(
            "active_profile", DEFAULT_DETECTION_SETTINGS["active_profile"]
        )
        return active_key, profiles

    def detect_profiles(self) -> list[str]:
        """35단계: 공을 찾을 때 함께 쓰는 검출 색(프로필 키) 목록."""
        detection_settings = load_settings().get("detection", {})
        return detect_profile_keys(detection_settings, profiles_from_settings(detection_settings))

    def set_detect_profiles(self, keys) -> list[str]:
        """35단계: 함께 쓰는 검출 색을 정하고 저장한다. 하나도 없으면 활성 프로필 하나를 쓴다. 실제로 쓰게 된 목록을 돌려준다."""
        settings = load_settings()
        detection = settings.setdefault("detection", {})
        profiles = profiles_from_settings(detection)
        detection["detect_profiles"] = [key for key in keys if key in profiles]
        save_settings(settings)
        self.reload_detector()
        used = detect_profile_keys(detection, profiles)
        logger.info("공 검출 색: %s", ", ".join(profiles[key].get("name", key) for key in used))
        return used

    def delete_profile(self, key: str) -> str:
        """35단계: 검출 색(프로필)을 지운다. 반환: "OK" / "unknown_profile" / "last_profile"(마지막 하나는 못 지움).

        기본 프로필(흰 공 등)은 코드·기본값 파일에도 있어서 그냥 지우면 다시 생긴다. 그래서
        detection.deleted_profiles에 키를 적어 둔다. 활성 프로필이었으면 남은 것 중 첫 번째로 바꾼다.
        """
        settings = load_settings()
        detection = settings.setdefault("detection", {})
        profiles = profiles_from_settings(detection)
        if key not in profiles:
            return "unknown_profile"
        if len(profiles) <= 1:
            return "last_profile"
        name = profiles[key].get("name", key)
        detection.setdefault("profiles", {}).pop(key, None)
        deleted = list(detection.get("deleted_profiles") or [])
        if key not in deleted:
            deleted.append(key)
        detection["deleted_profiles"] = deleted
        detection["detect_profiles"] = [k for k in (detection.get("detect_profiles") or []) if k != key]
        remaining = [k for k in profiles if k != key]
        if detection.get("active_profile", DEFAULT_DETECTION_SETTINGS["active_profile"]) == key:
            detection["active_profile"] = remaining[0]
        save_settings(settings)
        self.reload_detector()
        logger.info("검출 색 삭제: %s", name)
        return "OK"

    def active_profile_name(self) -> str:
        """지금 활성화된 검출 프로필의 표시 이름을 돌려준다."""
        active_key, profiles = self.profiles()
        return profiles.get(active_key, {}).get("name", active_key)

    def select_profile(self, key: str) -> str:
        """앱의 PROFILE 명령: 공 검출 프로필(공 색 설정)을 바꾼다 (예: 연습용 연두 공 -> 실전용 분홍 공).

        설정 파일에 저장해서 다음 실행에도 유지하고, 검출기를 바로 새로 만든다.
        반환: "OK" / "unknown_profile"(그런 프로필 없음) / "bad_state"(추적 대기·추적 중에는
        검출 조건이 바뀌면 안 되므로 바꿀 수 없다).
        """
        if self.tracker.state in (TrackerState.ARMED, TrackerState.TRACKING):
            return "bad_state"
        _active, profiles = self.profiles()
        if key not in profiles:
            return "unknown_profile"

        settings = load_settings()
        settings.setdefault("detection", {})["active_profile"] = key
        save_settings(settings)
        self.reload_detector()
        return "OK"

    # ------------------------------------------------------------------
    # 26단계: 자동 흐름
    # ------------------------------------------------------------------
    def _auto_active(self) -> bool:
        """자동 흐름이 지금 동작하는지 (켜져 있고 캘리브레이션이 유효해야 한다: 거리 판단을 mm로 하므로)."""
        return self.auto.enabled and self.calibration.is_calibrated()

    def auto_zone_mm(self):
        """지금 쓰는 시작 구역 중심(mm): 앱이 SET_ADDR로 정한 어드레스가 있으면 그것, 없으면 저장된 구역."""
        addr = self.protocol_handler.addr_mm
        return addr if addr is not None else self.auto.start_zone

    def _ball_in_auto_zone(self, ball_mm) -> bool:
        start = self.tracker.start_position
        start_mm = self.calibration.pixel_to_real(*start) if start is not None else None
        return self.auto.in_zone(ball_mm, self.auto_zone_mm(), start_mm)

    def set_auto_enabled(self, enabled: bool) -> None:
        """자동 흐름을 켜거나 끄고 현장 파일에 저장한다 (설정창·앱의 AUTO 명령)."""
        self.auto.enabled = bool(enabled)
        self.auto.reset()
        self._save_auto_settings()
        logger.info("자동 흐름 %s", "켬" if enabled else "끔")
        self.auto_changed.emit()
        self.changed.emit()

    def set_start_zone(self, zone_mm) -> None:
        """시작 구역(mm)을 정하고 현장 파일에 저장한다. None이면 지운다."""
        self.auto.start_zone = (float(zone_mm[0]), float(zone_mm[1])) if zone_mm is not None else None
        self._save_auto_settings()
        if zone_mm is None:
            logger.info("시작 구역을 지움 - 다음 '시작 위치 등록' 때 새로 저장합니다")
        else:
            logger.info("시작 구역 저장: (%.0f, %.0f)mm, 반경 %.0fmm", zone_mm[0], zone_mm[1], self.auto.zone_radius_mm)
        self.auto_changed.emit()

    def set_zone_radius(self, radius_mm: float) -> None:
        """33단계: 시작 구역 반경(mm)을 바꾸고 현장 파일(auto.start_zone_radius_mm)에 저장한다 (설정창 '시작 구역 지름')."""
        self.auto.zone_radius_mm = max(MIN_ZONE_RADIUS_MM, float(radius_mm))
        self._save_auto_settings()
        logger.info("시작 구역 크기: 지름 %.0fmm", self.auto.zone_radius_mm * 2)
        self.auto_changed.emit()
        self.changed.emit()

    def _save_auto_settings(self) -> None:
        settings = load_settings()
        settings["auto"] = {**(settings.get("auto") or {}), **self.auto.to_settings()}
        save_settings(settings)

    def auto_guide_text(self, now: float | None = None) -> str | None:
        """화면 안내 띠에 보여줄 자동 흐름 문구 (자동 흐름이 꺼져 있으면 None)."""
        if not self.auto.enabled:
            return None
        if now is None:
            now = time.time()
        if self._auto_notice is not None:
            text, since = self._auto_notice
            if now - since < AUTO_NOTICE_S:
                return text
            self._auto_notice = None
        if not self.calibration.is_calibrated():
            return "자동 모드: 캘리브레이션을 먼저 해 주세요"
        state = self.tracker.shown_state
        if state == TrackerState.ARMED:
            return "준비 완료 - 퍼팅하세요"
        if state == TrackerState.TRACKING:
            return "추적 중..."
        if state == TrackerState.FINISHED:
            reason = self.tracker.shown_finish_reason or "-"
            if self.tracker.shown_finish_hole is not None:
                reason += f" ({self.tracker.shown_finish_hole}번 컵)"
            return f"결과: {reason} - 다음 퍼팅은 공을 시작 구역에 놓으세요"
        if state in (TrackerState.READY, TrackerState.FINISHED) and self.auto.near_miss:
            # 34단계: 공이 가만히 놓였는데 시작 구역 원 밖
            return "공이 시작 구역 원 밖에 있습니다 - 원 안으로 옮겨 놓으세요 (그대로 쳐도 기록은 됩니다)"
        if state == TrackerState.READY:
            if not self.auto.can_wait_for_ball(self.auto_zone_mm()) and self.tracker.start_position is None:
                return "시작 위치 등록을 한 번 해 주세요 (자동 모드는 그 자리를 시작 구역으로 기억합니다)"
            return "공을 시작 구역에 놓으세요"
        return None

    def _auto_step(self, detection, now: float) -> None:
        """매 프레임: 자동 흐름의 판단을 받아 실제로 상태를 바꾼다."""
        if not self._auto_active():
            return
        ball_px = (detection.x, detection.y) if detection is not None else None
        ball_mm = self.calibration.pixel_to_real(*ball_px) if ball_px is not None else None
        start = self.tracker.start_position
        start_mm = self.calibration.pixel_to_real(*start) if start is not None else None
        holes_mm = [(h.x_mm, h.y_mm) for h in self.static_objects.holes() if h.x_mm is not None]
        action = self.auto.step(
            self.tracker.state,
            True,
            start is not None,
            ball_px,
            ball_mm,
            now,
            zone_mm=self.auto_zone_mm(),
            start_mm=start_mm,
            inside_mat=ball_px is not None and self.calibration.is_inside(*ball_px),
            holes_mm=holes_mm,
        )
        if self.auto.near_miss and not self._near_miss_logged:
            self._near_miss_logged = True
            logger.info("자동 흐름: 공이 시작 구역 원 밖에 가만히 있어 준비하지 않습니다 (%s)", _mm_text(ball_mm))
        elif not self.auto.near_miss:
            self._near_miss_logged = False
        if action is None:
            return
        if action.kind == ACTION_READY:
            if self.tracker.enter_ready():
                logger.info("자동 흐름: 저장된 캘리브레이션이 유효해서 바로 준비 상태(READY)로 갑니다")
        elif action.kind == ACTION_ARM:
            x, y = action.position_px
            keep = action.keep_previous
            if not (self.tracker.register_start_position(x, y, keep_previous=keep) and self.tracker.start_tracking(keep_previous=keep)):
                return
            self.search.reset()
            logger.info(
                "자동 흐름: 시작점 자동 등록 (%.0f, %.0f)mm -> 추적 대기(ARMED)%s",
                action.position_mm[0],
                action.position_mm[1],
                " - 다음 퍼팅 준비" if keep else "",
            )
            self.protocol_handler.on_auto_init(action.position_mm)
            self.armed.emit()  # 38단계: 음성 안내 '공이 준비되었습니다'
        elif action.kind == ACTION_DROP:
            if self.tracker.reset_trajectory():
                logger.info(
                    "자동 흐름: 추적 대기 중 공이 %.1f초 넘게 안 보여 대기를 풀었습니다 (공을 집어 감)",
                    self.auto.ball_gone_duration,
                )
        self.auto_changed.emit()
        self.changed.emit()

    def _announce_tracking_started(self, why: str) -> None:
        """추적이 시작됐다고 로그·앱·화면에 알린다. 앱에는 STATUS(TRACKING)보다 먼저 TRACK START 이벤트를 보낸다."""
        logger.info("추적 시작 (%s)", why)
        self._track_open = True
        if not self.tracker.confirmed:
            self._prepare_tracking()  # 임시 추적을 거쳤으면 공이 움직이기 시작할 때 이미 했다
        self.protocol_handler.on_tracking_started(self.tracker.tracking_started_at)
        self.tracking_started.emit()
        self.trajectory_updated.emit()

    def _prepare_tracking(self) -> None:
        """공이 움직이기 시작했을 때 엔진 안에서 할 준비 (밖에는 알리지 않는다)."""
        if self.static_collector.active:
            # 공이 움직이는 중에는 '가만히 있는 물체'를 제대로 모을 수 없다 -> 수집 취소 (이전 목록 유지)
            self._cancel_static_scan("추적 시작")
        self._vacated_spots = []
        self._parked_empty = {}
        self._unreachable_logged = False
        self._forget_parked_near_start()  # 준비 전에 친 퍼팅: 지금 친 공을 '놓인 공'으로 기억했을 수 있다

    # ------------------------------------------------------------------
    # 임시 추적: 시작 구역 원 밖으로 나가야 퍼팅으로 확정한다
    # ------------------------------------------------------------------
    # 왜 필요한가 (현장 로그 2026-12-24): 공이 시작점에서 20mm만 움직여도 추적이 시작돼서, 공 자리를 고치거나
    # 퍼터로 건드린 것이 결과로 저장됐다 (시작 구역 안에서 끝난 결과 19건).
    # 방법: 공이 움직이면 안에서는 평소처럼 따라가되(궤적·출발 시각 기록), 확정될 때까지 앱·화면·음성에는
    # 알리지 않는다. 원 밖으로 나가고 min_putt_distance_mm 이상 움직이면 그때 확정해서 TRACK START를 보낸다.
    def _needs_confirmation(self) -> bool:
        """지금 시작점에서 움직인 공은 확정을 기다려야 하는지 (자동 흐름 + 시작 구역이 있을 때만)."""
        start = self.tracker.start_position
        if start is None or not self._auto_active():
            return False
        return self.auto.needs_confirmation(self.calibration.pixel_to_real(*start), self.auto_zone_mm())

    def _step_provisional(self, frame, detection, now: float, finish_reason: str | None) -> None:
        """임시 추적 중 매 프레임: 퍼팅으로 확정하거나, 멈춤·사라짐이면 알림 없이 다시 추적 대기로 돌아간다."""
        if finish_reason is not None:
            self._cancel_provisional(frame, finish_reason)
            return
        if detection is None:
            self._recover_started_putt(frame, now)
        if self._check_false_start(frame, now):
            return  # 공은 시작점에 그대로 있었다 (_cancel_false_start가 알림 없이 되돌렸다)
        self._confirm_if_left_zone(frame)

    def _confirm_if_left_zone(self, frame) -> bool:
        """공이 원 밖으로 충분히 나갔으면 퍼팅으로 확정하고 앱·화면에 알린다. 확정했으면 True."""
        start = self.tracker.start_position
        last = self.tracker.trajectory[-1]
        start_mm = self.calibration.pixel_to_real(*start)
        last_mm = self.calibration.pixel_to_real(last.x, last.y)
        if not self.auto.left_zone(last_mm, start_mm, self.auto_zone_mm()):
            return False
        if self._ball_still_at(frame, start):
            return False  # 공은 시작점에 그대로 있다 -> 퍼터 등 다른 물체를 따라간 것이라 확정하지 않는다
        was_armed = self.tracker.shown_state == TrackerState.ARMED
        self.tracker.confirm_provisional()
        if was_armed:
            why = "시작 구역 밖으로 나감"
        else:
            # 준비(ARMED) 전에 친 퍼팅: 앱은 시작점을 아직 모르므로 먼저 알려 준다
            self.auto.reset()
            self.protocol_handler.on_auto_init(start_mm)
            why = f"준비 전에 친 퍼팅 - 가만히 있던 자리 {_mm_text(start_mm)}에서 시작 구역 밖으로 나감"
        self._announce_tracking_started(why)
        self.auto_changed.emit()
        self.changed.emit()
        return True

    def _recover_started_putt(self, frame, now: float) -> None:
        """추적을 막 시작했는데 공을 놓쳤으면, 빠르게 굴러 나간 공을 넓게 찾아 추적을 이어 간다.

        추적 대기 중의 '빠른 출발을 다시 찾음'(_try_launch_recovery)은 공이 움직인 것을 한 번이라도 보면 끝난다.
        그런데 빠른 공은 한 장만 시작점 근처에서 보이고 다음 장에는 예상 위치를 벗어날 수 있다.
        """
        tracker = self.tracker
        if len(tracker.trajectory) > RECOVER_MAX_POINTS or tracker.trajectory[-1].timestamp >= now:
            return
        launch = self._find_launch(frame, now, tracker.start_position, tracker.tracking_started_at)
        if launch is None:
            return
        tracker.resume_from(launch["points"])
        self._continue_search_after_launch(launch, now)
        logger.info(
            "빠른 출발을 다시 찾음 - 움직이기 시작한 뒤 놓친 공을 %.0fms에 %.0fmm/s로 다시 찾아 추적을 이어 갑니다",
            launch["elapsed"] * 1000,
            launch["speed"],
        )

    def _cancel_provisional(self, frame, reason: str) -> None:
        """확정 전에 멈췄거나 사라졌다: 결과·취소 신호 없이 다시 추적 대기로 돌아간다."""
        tracker = self.tracker
        start = tracker.start_position
        if reason != STOP_REASON:
            # 사라짐 (공을 집어 감, 가려짐): 원래 자리에서 기다린다. 계속 안 보이면 자동 흐름이 대기를 푼다
            self._end_provisional(start, "공이 사라짐", gone_since=tracker.lost_since)
            return
        stop = tracker.stop_position
        zone_mm = self.auto_zone_mm()
        away = self.calibration.mm_radius_to_px(start, FALSE_START_AWAY_MM)
        # 시작점 가까이에 멈췄으면 그 공이 바로 움직인 공이다. 멀리서 멈췄는데 시작점에도 공이 있을 때만 '다른 물체를 쫓은 것'
        far = away is not None and math.hypot(stop[0] - start[0], stop[1] - start[1]) > away
        if far and self._ball_still_at(frame, start):
            self._end_provisional(start, "공이 시작점에 그대로 있음")
        elif zone_mm is None or self.auto.in_zone(self.calibration.pixel_to_real(*stop), zone_mm):
            self._end_provisional(stop, "시작 구역 안에서 멈춤")
        else:
            self._end_provisional(None, "시작 구역 밖에서 멈춤")

    def _end_provisional(self, position, why: str, gone_since: float | None = None) -> None:
        """임시 추적을 끝내고 조용히 되돌린다. position: 새 시작점(px), None이면 시작점을 지우고 준비 상태(READY)로."""
        tracker = self.tracker
        moved = len(tracker.trajectory)
        tracker.end_provisional(position)
        if position is None and tracker.state == TrackerState.ARMED:
            tracker.reset_trajectory()
        self.search.reset()
        self.auto.reset()
        if tracker.state == TrackerState.ARMED:
            self.auto.ball_gone_since(gone_since)
        self._launch_prev = None
        self._idle_ball = None
        self._armed_seen_at = None
        self._home_frames = None
        self._false_start_frames = 0
        start = tracker.start_position
        logger.info(
            "퍼팅으로 확정하지 않음 (%s, 점 %d개) - 상태 %s, 시작점 %s",
            why,
            moved,
            tracker.state.name,
            _mm_text(self.calibration.pixel_to_real(*start) if start is not None else None),
        )
        self.auto_changed.emit()
        self.changed.emit()  # 화면의 시작점 표시만 새 자리로 옮긴다

    def _try_launch_recovery(self, frame, now: float) -> None:
        """33단계: 추적 대기 중 공이 시작점 주변(검색 반경 150mm)에서 갑자기 사라졌을 때, 빠르게 굴러 나간 공을 찾는다.

        왜 필요한가: 추적 대기 중에는 시작점 주변만 찾는다 (다른 공·물체를 퍼팅 시작으로 오해하지 않게).
        그런데 빠른 퍼팅(초속 3~4m)은 한 프레임에 70~100mm씩 가고, 프레임이 하나라도 빠지면
        공이 이미 검색 반경 밖에 있다. 그러면 추적이 시작되지 않고, 사람이 다음 공을 같은 자리에
        놓으면 그 공을 기다리게 돼서 방금 퍼팅은 '검출 안 됨'으로 사라졌다 (현장).

        방법: 공을 마지막으로 본 뒤 LAUNCH_SEARCH_WINDOW_S초 동안, 시작점에서 (검색 반경 + 최대 속도 x 지난 시간)
        안을 찾는다. 매트 위에 가만히 놓인 다른 공과 헷갈리지 않도록, 연속한 두 프레임의 후보가
          - 두 번째가 시작점에서 더 멀고, 그 사이 LAUNCH_MIN_STEP_MM 넘게 움직였고 (굴러가는 중)
          - 시작점에서 본 방향이 거의 같고 (한 줄로 굴러감)
          - 출발~첫 위치 속도와 첫~둘째 위치 속도가 비슷할 때만 (LAUNCH_SPEED_RATIO)
        그 공으로 보고 추적을 시작한다. 궤적은 시작점 → 첫 위치 → 둘째 위치로 시작한다.
        """
        start = self.tracker.start_position
        if start is None or self._armed_seen_at is None:
            return
        launch = self._find_launch(frame, now, start, self._armed_seen_at)
        if launch is None or not self.tracker.begin_tracking_from(launch["points"]):
            return
        self._continue_search_after_launch(launch, now)
        logger.info(
            "빠른 출발을 다시 찾음 - 시작점 주변에서 공이 사라진 뒤 %.0fms에 %.0fmm/s로 굴러가는 공을 찾아 추적을 시작합니다",
            launch["elapsed"] * 1000,
            launch["speed"],
        )

    def _find_launch(self, frame, now: float, start, seen_at: float):
        """start(px)에 가만히 있던 공이 seen_at 이후 굴러 나갔는지 넓게 찾아 본다 (33단계, 34단계 공용).

        한 번 부를 때마다 이번 프레임의 후보를 기억해 두고, 지난 프레임 후보와 짝이 맞으면
        {"points": [(x, y, 시각) x 2], "speed": mm/s, "elapsed": 초, "velocity_px": (vx, vy)}를 돌려준다. 아니면 None.
        짝이 맞는 조건은 _try_launch_recovery 설명 참고.
        """
        if not self.calibration.is_calibrated() or self.frame_size is None:
            return None
        elapsed = now - seen_at
        if elapsed <= 0 or elapsed > LAUNCH_SEARCH_WINDOW_S:
            self._launch_prev = None
            return None
        start_mm = self.calibration.pixel_to_real(*start)
        reach_mm = self.search.idle_radius_mm + LAUNCH_MAX_SPEED_MM_S * elapsed
        radius = self.calibration.mm_radius_to_px(start, reach_mm) if start_mm is not None else None
        roi = _square_roi(start, radius, self.frame_size) if radius else None
        if roi is None:
            return None
        x0, y0, width, height = roi
        blobs = self.detector.find_blobs(
            frame[y0 : y0 + height, x0 : x0 + width], lambda bx, by: self._expected_ball_area(bx + x0, by + y0)
        )
        min_move = self.tracker.arm_move_threshold(start)
        points = []
        for blob in blobs:
            if not blob.accepted:
                continue
            x, y = blob.x + x0, blob.y + y0
            if self.static_objects.objects and self._static_filter(x, y, True):
                continue
            if self.calibration.filter_outside_mat and not self.calibration.is_inside(x, y):
                continue
            mm = self.calibration.pixel_to_real(x, y)
            if mm is None:
                continue
            distance = math.hypot(mm[0] - start_mm[0], mm[1] - start_mm[1])
            if distance > reach_mm or math.hypot(x - start[0], y - start[1]) <= min_move:
                continue
            points.append(((x, y), mm, distance))
        previous = self._launch_prev
        self._launch_prev = {"t": now, "points": points, "seen_at": seen_at}
        if previous is None or previous.get("seen_at") != seen_at:
            return None

        first_dt = previous["t"] - seen_at
        second_dt = now - previous["t"]
        if first_dt <= 0 or second_dt <= 0:
            return None
        min_step = max(LAUNCH_MIN_STEP_MM, LAUNCH_MIN_SPEED_MM_S * second_dt)
        best = None
        for p_px, p_mm, p_dist in previous["points"]:
            for c_px, c_mm, c_dist in points:
                step = math.hypot(c_mm[0] - p_mm[0], c_mm[1] - p_mm[1])
                if step < min_step or c_dist <= p_dist:
                    continue
                if self._too_fast(step / second_dt) or self._too_fast(p_dist / first_dt):
                    # 있을 수 없는 속도: 놓여 있던 서로 다른 공 두 개를 한 공으로 본 것 (현장 2026-12-22 20:38:18).
                    # 이 짝만 버린다 -> 다른 짝과 다음 프레임에서 진짜 공을 계속 찾는다
                    continue
                cos = (
                    (p_mm[0] - start_mm[0]) * (c_mm[0] - start_mm[0]) + (p_mm[1] - start_mm[1]) * (c_mm[1] - start_mm[1])
                ) / (p_dist * c_dist)
                if cos < LAUNCH_DIRECTION_MIN_COS:
                    continue
                ratio = (step / second_dt) / (p_dist / first_dt)
                if not LAUNCH_SPEED_RATIO[0] <= ratio <= LAUNCH_SPEED_RATIO[1]:
                    continue
                score = abs(math.log(ratio)) + (1.0 - cos)
                if best is None or score < best[0]:
                    best = (score, p_px, c_px, step / second_dt)
        if best is None:
            return None
        _score, p_px, c_px, speed = best
        self._launch_prev = None
        if self._ball_still_at(frame, start):
            # 41단계: 한 줄로 움직인 물체는 있지만 공은 아직 시작점에 그대로 있다 -> 출발이 아니다 (퍼터·발 등)
            logger.debug("넓게 찾기: 움직이는 물체가 있지만 공이 시작점에 그대로 있어 출발로 보지 않음")
            return None
        return {
            "points": [
                (int(round(p_px[0])), int(round(p_px[1])), previous["t"]),
                (int(round(c_px[0])), int(round(c_px[1])), now),
            ],
            "speed": speed,
            "elapsed": elapsed,
            "velocity_px": ((c_px[0] - p_px[0]) / second_dt, (c_px[1] - p_px[1]) / second_dt),
        }

    def _too_fast(self, speed_mm_s: float) -> bool:
        """퍼팅으로는 있을 수 없는 속도인지 (tracking.max_launch_speed_mm_s, 0이면 검사하지 않음)."""
        limit = self.tracker.max_launch_speed_mm_s
        return limit > 0 and speed_mm_s > limit

    def _continue_search_after_launch(self, launch: dict, now: float) -> None:
        """다음 프레임부터 예상 위치 주변을 찾도록 검색 계획에 위치·속도를 넣어 준다."""
        x, y, _t = launch["points"][-1]
        self.search.last_position = (float(x), float(y))
        self.search.last_time = now
        self.search.velocity = launch["velocity_px"]
        self.search.lost_frames = 0

    def _ball_still_at(self, frame, point) -> bool:
        """41단계: point(px) 바로 옆(FALSE_START_STILL_MM 안)에 공으로 보이는 덩어리가 있는지."""
        return self._find_still_ball(frame, point, FALSE_START_STILL_MM) is not None

    def _spot_status(self, frame, point) -> str:
        """놓인 공 자리(px)에 공이 있는지: SPOT_BALL(있음) / SPOT_UNSURE(모름) / SPOT_EMPTY(비었음).

        현장 2026-12-24 id 2496: 비춘 그림의 빛 때문에 놓인 공이 x2.05로 크게 보여 크기에서 거절됐는데, 그것을
        '치웠다'고 보고 기억에서 지웠다. 그 뒤 궤적이 그 공으로 넘어갔다. 그래서 공 색 덩어리가 정말 없을 때만 비었다고 본다.
        """
        if self._ball_still_at(frame, point):
            return SPOT_BALL
        radius = self._ball_radius_px(*point)
        if frame is None or not radius:
            return SPOT_UNSURE  # 볼 수 없으면 비었다고 말할 수도 없다
        found = self.detector.blob_around(frame, point, radius * 3)
        if found is None:
            return SPOT_EMPTY
        area, contour = found
        if area < math.pi * radius * radius * SPOT_BLOB_MIN_RATIO:
            return SPOT_EMPTY
        # 덩어리가 그 자리를 덮고 있어야 한다 (바로 옆에 온 친 공은 테두리까지 공 반지름만큼 떨어져 있다)
        inside = cv2.pointPolygonTest(contour.reshape(-1, 1, 2), (float(point[0]), float(point[1])), True)
        return SPOT_UNSURE if inside >= -radius * 0.5 else SPOT_EMPTY

    def _find_still_ball(self, frame, point, within_mm: float) -> tuple[float, float] | None:
        """point(px)에서 within_mm 안에 있는 공 덩어리의 위치(px). 없으면 None.

        추적 중의 검색 영역은 '공이 갈 곳' 주변이라 시작점의 공은 보통 찾지 않는다.
        그래서 시작점 둘레의 작은 사각형만 따로 검사한다 (매우 가볍다: 한 변 수십 px).
        고정 물체 자리(컵 등)와 매트 밖은 공으로 보지 않는다.
        """
        if frame is None or self.frame_size is None:
            return None
        ball_radius = self._ball_radius_px(*point) or 0.0
        still_radius = self.calibration.mm_radius_to_px(point, within_mm)
        if still_radius is None:
            return None
        # 덩어리 전체가 들어오도록 공 반경만큼 넉넉하게 잘라 본다
        roi = _square_roi(point, still_radius + ball_radius * 1.5 + 2, self.frame_size)
        if roi is None:
            return None
        x0, y0, width, height = roi
        blobs = self.detector.find_blobs(
            frame[y0 : y0 + height, x0 : x0 + width], lambda bx, by: self._expected_ball_area(bx + x0, by + y0)
        )
        for blob in blobs:
            if not blob.accepted:
                continue
            x, y = blob.x + x0, blob.y + y0
            if math.hypot(x - point[0], y - point[1]) > still_radius:
                continue
            # 고정 물체(컵 등)만 뺀다. (_static_filter를 쓰면 추적 중에는 '기억한 다른 공 자리'도 빠져서,
            #  43단계 충돌 검사가 제자리에 있는 다른 공을 '없다'고 잘못 볼 수 있다)
            if self.static_objects.objects and self.static_objects.is_static_candidate(x, y, True, self._ball_radius_px(x, y)):
                continue
            if self.calibration.filter_outside_mat and not self.calibration.is_inside(x, y):
                continue
            return float(x), float(y)
        return None

    def _check_false_start(self, frame, now: float) -> bool:
        """41단계: 방금 시작된 추적이 '가짜 출발'(공은 그대로 있는데 다른 물체를 쫓는 중)이면 취소한다.

        왜 필요한가 (현장 로그 2026-12-02): 공이 시작점에 가만히 있는데 퍼터 헤드·신발 등 공 색과 비슷한
        물체가 공을 잠깐 가린 채 한 줄로 움직이면, '빠른 출발을 다시 찾음'·'준비 전에 친 퍼팅'·
        '시작 위치에서 공이 움직임'으로 추적이 시작됐다. 그 물체는 금방 멈추거나 사라져서
          - 점 3~7개짜리 궤적(궤적이 거의 안 그려짐), 시작 원 밖의 엉뚱한 검출, 잘못된 결과가 나왔고
          - 그동안 진짜 공은 추적 대기가 아니어서, 바로 친 진짜 퍼팅을 놓치기도 했다.
        방법: 추적 시작 뒤 FALSE_START_CHECK_S초 동안, 추적 중인 물체가 시작점에서 FALSE_START_AWAY_MM 넘게
        떨어져 있는데도 시작점 바로 옆에 공이 FALSE_START_FRAMES장 연속으로 보이면 → 공은 출발하지 않았다.
        추적을 버리고(RESULT 없음, 앱에는 TRACK CANCEL reason "FALSE_START") 그 자리에서 다시 추적 대기한다.
        진짜 퍼팅이면 공이 시작점을 떠났으므로 시작점에는 아무것도 보이지 않는다.
        취소했으면 True.
        """
        start = self.tracker.start_position
        started = self.tracker.tracking_started_at
        trajectory = self.tracker.trajectory
        if start is None or started is None or not trajectory or not self.calibration.is_calibrated():
            self._false_start_frames = 0
            return False
        if self._tracked_ball_at_home(start, started):
            # 44단계: 추적 중인 '공'이 시작점 바로 그 자리에 있다 -> 시작점의 공을 보고 있는 것 (퍼터가 왔다 갔다 함)
            self._false_start_frames = 0
            self._cancel_false_start(start, len(trajectory))
            return True
        if now - started > FALSE_START_CHECK_S:
            self._false_start_frames = 0
            return False
        last = trajectory[-1]
        away = self.calibration.mm_radius_to_px(start, FALSE_START_AWAY_MM)
        if away is None or math.hypot(last.x - start[0], last.y - start[1]) <= away:
            # 추적 중인 공이 아직 시작점 근처 (느린 퍼팅의 처음 등) -> 그 공을 시작점의 공으로 착각할 수 있어 판단하지 않음
            self._false_start_frames = 0
            return False
        if not self._ball_still_at(frame, start):
            self._false_start_frames = 0
            return False
        self._false_start_frames += 1
        if self._false_start_frames < FALSE_START_FRAMES:
            return False
        self._false_start_frames = 0
        self._cancel_false_start(start, len(trajectory))
        return True

    def _tracked_ball_at_home(self, start, started: float) -> bool:
        """44단계: 이번 프레임에 추적 중인 공이 시작점 바로 그 자리에 보였는지 세고, FALSE_START_FRAMES번이 되면 True.

        현장: 퍼터가 공 앞뒤로 왔다 갔다 하면, 퍼터가 공을 가린 순간 공 색의 퍼터 덩어리가 시작점에서 조금
        떨어진 곳에 보여 추적이 시작됐다. 그 뒤 퍼터가 비키면 시작점에 그대로 있는 진짜 공이 '추적 중인 공'으로 잡혀서
        궤적이 시작점과 퍼터 사이를 왔다 갔다 하다가 시작점에서 '정지'로 끝나고 결과가 나갔다.
        예전 검사(_check_false_start)는 추적 중인 물체가 시작점에서 60mm 넘게 떨어져 있을 때만 봐서 이 경우를 못 잡았다.

        판단: 추적이 시작될 때 공은 이미 시작점에서 '추적 시작 거리'(arm_move_distance_mm) 넘게 움직였다. 진짜로 굴러간
        공은 그 자리로 되돌아오지 않으므로, 추적 중에 '추적 시작 거리의 절반' 안(시작점 바로 그 자리)에서 공이 보이면
        그건 시작점에 가만히 있는 공이다. 한 장짜리 오검출을 무시하려고 이번 추적에서 FALSE_START_FRAMES번
        (연속이 아니어도 된다 - 퍼터가 사이사이 공을 가리므로) 보였을 때만 True.
        """
        if self._home_frames is None or self._home_frames["started"] != started:
            self._home_frames = {"started": started, "count": 0, "last": None, "jumped": True}  # 새 추적 -> 처음부터 센다
        detection = self.last_detection
        if detection is None:
            return False
        home = self.tracker.arm_move_threshold(start) * FALSE_START_HOME_RATIO
        previous = self._home_frames["last"]  # 직전에 본 (x, y, 시각)
        now = self._clock_hint
        self._home_frames["last"] = (detection.x, detection.y, now)
        if math.hypot(detection.x - start[0], detection.y - start[1]) > home:
            return False
        if self.tracker.confirmed and previous is not None:
            # 원 밖으로 나가 확정된 퍼팅: 경사 때문에 굴러 돌아온 공은 퍼팅으로 남기고, 갑자기 나타난 공만 센다
            if math.hypot(previous[0] - start[0], previous[1] - start[1]) > home:
                a, b = self.calibration.pixel_to_real(*previous[:2]), self.calibration.pixel_to_real(detection.x, detection.y)
                allowed = HOME_JUMP_MM + HOME_JUMP_SPEED_MM_S * (now - previous[2])
                self._home_frames["jumped"] = math.hypot(a[0] - b[0], a[1] - b[1]) > allowed
            if not self._home_frames["jumped"]:
                return False
        self._home_frames["count"] += 1
        return self._home_frames["count"] >= FALSE_START_FRAMES

    def _check_ended_at_start(self, reason: str) -> bool:
        """44단계: 방금 끝난 추적이 시작점 바로 그 자리(FALSE_START_STILL_MM 안)에서 끝났으면 퍼팅이 아니다.

        - 정지: 퍼터가 오래 왔다 갔다 해서 _tracked_ball_at_home으로 못 걸러도, 결과는 '시작점에서 정지'다.
        - 화면 이탈: 퍼터가 공에 붙어 멈추면 둘이 한 덩어리로 보여 공이 시작점에서 '사라진' 것처럼 보인다.
        어느 쪽이든 공은 시작점을 떠나지 않았으므로 결과를 보내지 않고 다시 추적 대기한다 (가짜 출발과 같은 처리).
        (진짜 퍼팅은 시작점에서 '추적 시작 거리' 넘게 움직인 뒤라 시작점 그 자리에서 끝나지 않는다.
         자동 흐름의 '자리 고쳐 놓기'가 먼저 판단한다 - 그쪽에서 걸러지면 여기까지 오지 않는다)
        취소했으면 True.
        """
        if self.tracker.confirmed:
            return False  # 원 밖으로 나갔다가 시작점까지 굴러 돌아온 퍼팅 (다른 공이 나타난 경우는 위에서 이미 걸렀다)
        start = self.tracker.start_position
        end = self.tracker.stop_position if reason == STOP_REASON else self.tracker.last_seen_position
        if start is None or end is None or not self.calibration.is_calibrated():
            return False
        still = self.calibration.mm_radius_to_px(start, FALSE_START_STILL_MM)
        if still is None:
            return False
        # 공 반경과 비교해 큰 쪽을 쓴다: 공 중심이 '처음 공이 있던 자리(공 몸통)' 밖으로 나가지 못했다는 뜻
        still = max(still, self._ball_radius_px(*start) or 0.0)
        if math.hypot(end[0] - start[0], end[1] - start[1]) > still:
            return False
        # 정지: 멈춘 자리(지금 공이 있는 곳, 시작점과 몇 mm 차이)에서 다시 대기. 이탈: 원래 시작점에서 다시 대기
        rearm_at = end if reason == STOP_REASON else None
        self._cancel_false_start(start, len(self.tracker.trajectory), rearm_at=rearm_at)
        return True

    def _cancel_false_start(self, start, point_count: int, rearm_at=None) -> None:
        """41단계: 가짜 출발 취소 - 추적을 버리고 같은 시작점에서 다시 추적 대기(ARMED)로 돌아간다.

        rearm_at: 다시 대기할 자리(px). 없으면 원래 시작점 (44단계: 시작점에서 '정지'로 끝난 경우는 멈춘 자리).
        """
        if self.tracker.provisional:
            self._end_provisional(rearm_at if rearm_at is not None else start, "공이 시작점에 그대로 있음")
            return  # 아직 앱에 추적 시작을 알리지 않았으므로 취소도 알리지 않는다
        start_mm = self.calibration.pixel_to_real(*start)
        logger.info(
            "가짜 출발로 보고 추적을 취소 - 공은 시작점 %s에 그대로 있습니다 (다른 물체를 쫓던 점 %d개 버림, 결과를 보내지 않습니다)",
            _mm_text(start_mm),
            point_count,
        )
        self._track_open = False
        self.protocol_handler.on_tracking_cancelled("FALSE_START")
        self.tracker.stop_tracking()  # TRACKING -> READY (궤적은 다음 줄의 등록이 지운다. 이미 FINISHED면 그대로 다음 줄로)
        rearm = rearm_at if rearm_at is not None else start
        self.tracker.register_start_position(int(rearm[0]), int(rearm[1]))
        self.tracker.start_tracking()
        self.search.reset()
        self.auto.reset()
        self._launch_prev = None
        self._idle_ball = None
        self._armed_seen_at = None
        self._home_frames = None
        self._auto_notice = ("공이 그대로 있어 추적을 취소했습니다 (가짜 출발)", self._clock_hint or time.time())
        self.trajectory_updated.emit()
        self.auto_changed.emit()
        self.changed.emit()

    def _update_parked_balls(self, frame, now: float) -> None:
        """추적하지 않는 동안 다른 공들의 자리를 계속 살펴 기억한다 (규칙은 src/parked_balls.py).

        - 추적 대기(ARMED)와, 자동 흐름이 공을 기다리는 동안(READY·FINISHED) 살핀다. 준비 전에 친 퍼팅도 있어서다.
        - 추적 중(임시 추적 포함)에는 살피지 않는다. 처리 시간을 공 추적에만 쓴다.
        - PARKED_SCAN_INTERVAL_S마다 매트를 한 번 보되, PARKED_SCAN_PARTS조각으로 나눠 사진 한 장에 한 조각씩만 본다.
          한꺼번에 보면 1920x1080에서 약 9ms(느린 PC는 더)가 걸려 사진을 놓칠 수 있다.
        """
        state = self.tracker.state
        previous, self._parked_last_state = self._parked_last_state, state
        if state == TrackerState.TRACKING:
            self._parked_scan = None  # 보던 것은 버린다
            return
        self._finish_picture_search()
        self._struck = None  # 43단계: 부딪친 공 기억은 그 추적에만 쓴다
        self._side_jump = None
        self._pre_putt_frame = frame  # 퍼팅 직전 사진: 추적이 시작되면 더 바뀌지 않는다

        # 캘리브레이션·화면 크기가 바뀌면 px로 기억한 자리는 쓸 수 없다
        key = (self.frame_size, id(self.calibration.matrix)) if self.calibration.is_calibrated() else None
        if key is None or key != self._parked_key or state in (TrackerState.IDLE, TrackerState.CALIBRATING):
            self._parked_memory.clear()
            self._parked_scan = None
            self._parked_scan_at = None
            self._parked_key = key
        if key is None:
            return

        if previous == TrackerState.TRACKING and state == TrackerState.FINISHED:
            stop = self.tracker.stop_position
            if self.tracker.finish_reason == STOP_REASON and stop is not None:
                # 방금 멈춘 공은 그 자리에 놓여 있다 -> 다음 퍼팅으로 넘긴다. 치웠으면 빈자리 규칙으로 지워진다
                self._parked_memory.remember(stop, self._same_ball_radius_px(stop))

        if state != TrackerState.ARMED and not (
            self._auto_active() and state in (TrackerState.READY, TrackerState.FINISHED)
        ):
            self._parked_scan = None
            return
        self._confirm_parked_balls(frame)
        if state == TrackerState.ARMED and (
            self._parked_scan_at is None or now - self._parked_scan_at > PARKED_FRESH_S
        ):
            # 버튼으로 바로 준비한 경우 등: 살펴본 적이 없거나 오래됐으면 나누지 않고 바로 한 번 다 본다
            self._scan_parked_balls(frame, now)
        elif self._parked_scan is not None or (
            self._parked_scan_at is None or now - self._parked_scan_at >= PARKED_SCAN_INTERVAL_S - TIME_EPSILON_S
        ):
            self._scan_parked_part(frame, now)

    @property
    def _parked_balls(self) -> list[tuple[float, float]]:
        """기억하고 있는 다른 공 자리들 (px)."""
        return self._parked_memory.positions()

    def _same_ball_radius_px(self, point) -> float:
        """두 위치를 '같은 자리의 공'으로 볼 거리(px): 공 반지름. 서로 다른 공은 지름보다 가까울 수 없다."""
        return max(3.0, self._ball_radius_px(*point) or 0.0)

    def _check_collision(self, frame, now: float) -> None:
        """43단계: 추적 중인 공이 기억한 다른 공을 맞혔는지 보고, 맞았으면 그 '맞은 공'을 따로 따라간다.

        왜 필요한가 (현장 2026-12-02): 퍼팅한 공이 중간에 놓인 다른 공을 치면, 맞은 공이 원래 공이 가던 방향·속도로
        굴러가서 '예상 위치'와 잘 맞는다. 그래서 추적이 맞은 공으로 넘어갔다 (그 공의 궤적·정지 위치가 결과가 됨).
        판단: 추적 중인 공이 기억한 공 가까이(공 지름 + 40mm + 0.15초 동안 갈 거리) 왔는데, 그 공의 자리가 비었으면
        (맞아서 움직였다) 부딪친 것이다.
        그 뒤: 맞은 공의 위치를 매 프레임 따로 찾아 기억하고(_follow_struck), 그 자리의 후보는 공으로 보지 않는다
        (_static_filter). 그래서 친 공이 멈추든, 옆으로 비껴 가든, 맞은 공 뒤를 따라 굴러가든 친 공만 추적한다.
        """
        if self.tracker.state != TrackerState.TRACKING:
            return
        if self._struck is not None:
            if self.search.last_time != self._struck["hitter_t"]:
                self._struck["hitter_t"] = self.search.last_time
                self._struck["hitter_seen"] += 1
            self._follow_struck(frame, now)
            return
        if not self._parked_balls:
            return
        trajectory = self.tracker.trajectory
        if not trajectory or not self.calibration.is_calibrated():
            return
        last = (trajectory[-1].x, trajectory[-1].y)
        diameter = 2.0 * (self._ball_radius_px(*last) or 0.0)
        if diameter <= 0:
            return
        velocity = self.tracker.last_velocity_px or (0.0, 0.0)
        speed = math.hypot(velocity[0], velocity[1])
        reach = diameter + (self.calibration.mm_radius_to_px(last, COLLISION_NEAR_MM) or 0.0) + speed * HOLE_LOOKAHEAD_S
        # 추적 중인 공이 지금까지 실제로 갈 수 있었던 거리. 이보다 먼 자리가 비었으면 우리 공이 맞힌 것이 아니다
        possible = diameter * 1.5 + speed * max(0.0, now - trajectory[-1].timestamp) * 1.2
        for spot in self._parked_balls:
            distance = math.hypot(last[0] - spot[0], last[1] - spot[1])
            if distance > reach + speed * HOLE_LOOKAHEAD_S or distance <= 0:
                continue
            status = self._spot_status(frame, spot)
            if status == SPOT_BALL:
                self._parked_empty.pop(spot, None)
                continue  # 그 공은 아직 제자리 -> 부딪치지 않았다 (옆을 지나가는 중)
            if status == SPOT_UNSURE and not self._touches_hitter(frame, spot, last):
                continue  # 크기·모양 때문에 공으로 못 본 것뿐이다 -> 치웠다고도, 맞았다고도 하지 않는다
            gone_before = self._was_empty_before_putt(spot)
            if gone_before or distance > possible or spot in self._parked_empty:
                # 공이 닿기 전부터 비어 있다 = 퍼팅 직전에 치운 공의 자리. 한 장만 안 보인 것일 수 있어 두 번 확인한다
                # (퍼팅 직전 사진에서도 비어 있었으면 바로 안다)
                self._parked_empty[spot] = self._parked_empty.get(spot, 0) + 1
                if gone_before or self._parked_empty[spot] >= 2:
                    self._parked_memory.drop(spot)
                    self._vacated_spots.append(spot)
                    logger.info("기억한 공이 이미 치워져 있음 - %s", _mm_text(self.calibration.pixel_to_real(*spot)))
                continue
            if distance > reach:
                continue
            # 맞은 공은 '친 공 -> 맞은 공' 방향(n)으로 출발한다. 같은 무게의 공이므로 친 공 속도 중 n 방향 성분을
            # 맞은 공이 거의 다 가져간다 (정면 충돌이면 친 공은 그 자리에 서고 맞은 공이 같은 속도로 굴러감).
            ux, uy = (spot[0] - last[0]) / distance, (spot[1] - last[1]) / distance
            along = velocity[0] * ux + velocity[1] * uy
            if along <= 0:
                along = speed  # 속도를 모르거나 방향이 이상하면 예전처럼 친 공 속도로 본다
            self._struck = {
                "pos": spot,
                "vel": (ux * along, uy * along),
                "t": now,
                "seen_pos": spot,  # 가만히 있던 자리 = 실제로 본 마지막 위치
                "seen_t": now,
                "missed": 0,
                "margin": None,
                "hitter_speed": self._ball_speed_mm(),  # 맞히기 전 친 공의 속도 (mm/초)
                "hitter_seen": 0,  # 맞힌 뒤 친 공을 본 사진 수
                "hitter_t": self.search.last_time,
            }
            self._parked_memory.drop(spot)
            self._vacated_spots.append(spot)
            # 44단계: 친 공의 검색 '예상 위치'도 바꾼다. 예전에는 충돌 전 속도로 계속 앞으로 나가서, 바로 그 자리로
            # 굴러가는 맞은 공을 고르고 궤적이 맞은 공으로 넘어갔다. 친 공에는 n 방향을 뺀 옆 방향 성분만 남는다.
            self.search.velocity = (velocity[0] - along * ux, velocity[1] - along * uy)
            logger.info(
                "다른 공을 맞힘 - 맞은 공이 있던 자리 %s. 맞은 공은 따라가지 않고 친 공을 계속 추적합니다",
                _mm_text(self.calibration.pixel_to_real(*spot)),
            )
            self._follow_struck(frame, now)
            return

    def _touches_hitter(self, frame, spot, last) -> bool:
        """'모름'인 덩어리가, 친 공과 놓인 공이 맞닿아 한 덩어리로 보이는 것인지 (맞는 순간의 사진).

        친 공이 놓인 공에 닿으면 두 중심 사이가 공 지름이다. 그 자리까지 덮는 공 두 개 크기의 덩어리면 맞닿은 것이다.
        놓인 공 혼자 빛 때문에 크게 보이는 것이면 친 공이 닿는 자리까지는 덮지 않는다.
        """
        radius = self._ball_radius_px(*spot)
        distance = math.hypot(last[0] - spot[0], last[1] - spot[1])
        found = self.detector.blob_around(frame, spot, radius * 5) if radius and distance > 0 else None
        if found is None or found[0] > math.pi * radius * radius * TOUCHING_MAX_RATIO:
            return False
        reach = 2.0 * radius / distance
        contact = (spot[0] + (last[0] - spot[0]) * reach, spot[1] + (last[1] - spot[1]) * reach)
        return cv2.pointPolygonTest(found[1].reshape(-1, 1, 2), contact, False) >= 0

    def _follow_struck(self, frame, now: float) -> None:
        """43단계: 맞은 공의 지금 위치를 찾아 기억한다 (예상 위치 주변에서 가장 가까운 공, 친 공 자리는 뺌).

        44단계 보강 (현장: 부딪치는 순간 두 공이 한 덩어리로 붙어 보여 맞은 공을 몇 장 못 찾음):
          - 못 찾는 동안에도 맞은 공은 계속 굴러간다고 보고 예상 위치를 옮긴다. 속도는 프레임마다
            STRUCK_MISS_DECAY배로 줄인다 (예전: 3장 뒤 속도 0 -> 굴러가는 맞은 공을 놓쳐서 추적이 그 공으로 넘어감).
          - 속도는 '실제로 본 위치'끼리만 잰다 (예전: 추측한 위치와 비교해서 속도가 거꾸로 튀기도 했다).
          - 마지막으로 본 뒤 지난 시간만큼 맞은 공 자리(margin)를 넓게 본다 (_static_filter가 그 안의 후보를 뺀다).
        """
        struck = self._struck
        dt = max(0.0, now - struck["t"])
        vx, vy = struck["vel"]
        speed = math.hypot(vx, vy)
        predicted = (struck["pos"][0] + vx * dt, struck["pos"][1] + vy * dt)
        radius_px = self._ball_radius_px(*predicted) or 0.0
        if radius_px <= 0 or self.frame_size is None:
            return
        # 못 본 시간이 길수록 예상 위치가 틀릴 수 있다 -> 그만큼 넓게 찾고, 넓게 뺀다
        uncertainty = speed * max(0.0, now - struck["seen_t"]) * STRUCK_UNCERTAINTY_RATIO
        search = radius_px * 3.0 + speed * dt + uncertainty
        margin = (self.calibration.mm_radius_to_px(predicted, PARKED_MARGIN_MM * 2) or 0.0) + uncertainty
        roi = _square_roi(predicted, search, self.frame_size)
        best = None
        if roi is not None:
            x0, y0, width, height = roi
            blobs = self.detector.find_blobs(
                frame[y0 : y0 + height, x0 : x0 + width], lambda bx, by: self._expected_ball_area(bx + x0, by + y0)
            )
            hitter = self.tracker.last_seen_position
            for blob in blobs:
                if not blob.accepted:
                    continue
                x, y = blob.x + x0, blob.y + y0
                if hitter is not None and math.hypot(x - hitter[0], y - hitter[1]) <= radius_px:
                    continue  # 친 공 (지난 프레임 위치) - 맞은 공이 아니다
                if self.static_objects.objects and self.static_objects.is_static_candidate(x, y, True, radius_px):
                    continue
                gap = math.hypot(x - predicted[0], y - predicted[1])
                if gap <= search and (best is None or gap < best[0]):
                    best = (gap, (float(x), float(y)))
        if best is None:
            # 못 찾음 (친 공과 한 덩어리로 붙음·가려짐·흐려짐 등): 계속 굴러간다고 보고 예상 위치로 옮기되 조금씩 느려진다
            struck["missed"] += 1
            struck["pos"], struck["t"] = predicted, now
            struck["vel"] = (vx * STRUCK_MISS_DECAY, vy * STRUCK_MISS_DECAY)
            struck["margin"] = margin
            return
        position = best[1]
        seen_gap = now - struck["seen_t"]
        if seen_gap > 0:
            # 실제로 본 두 위치 사이의 속도 (못 찾은 동안의 평균 속도)
            measured = ((position[0] - struck["seen_pos"][0]) / seen_gap, (position[1] - struck["seen_pos"][1]) / seen_gap)
            a = STRUCK_VELOCITY_SMOOTHING
            struck["vel"] = (a * measured[0] + (1 - a) * vx, a * measured[1] + (1 - a) * vy)
        struck["pos"], struck["t"], struck["missed"] = position, now, 0
        struck["seen_pos"], struck["seen_t"] = position, now
        struck["margin"] = self.calibration.mm_radius_to_px(position, PARKED_MARGIN_MM * 2) or 0.0

    def _scan_parked_balls(self, frame, now: float) -> None:
        """매트 전체를 이번 사진 한 장에서 다 본다 (처음 한 번만. 평소에는 _scan_parked_part로 나눠서 본다)."""
        self._parked_scan = None
        while True:
            self._scan_parked_part(frame, now)
            if self._parked_scan is None:
                return

    def _scan_parked_part(self, frame, now: float) -> None:
        """42단계: 매트 위에 가만히 놓인 다른 공들을 찾는다. 한 번 부를 때마다 매트의 한 조각(세로 띠)만 본다.

        왜 필요한가 (현장): 퍼팅한 공이 가는 곳(컵 근처 등)에 다른 공이 놓여 있으면, 공을 잠깐 놓치거나
        공이 느려질 때 그 공을 다음 위치로 잡아서 궤적이 다른 공으로 넘어갔다.
        방법: 공 모양 덩어리를 모두 찾아 위치를 기억한다. 지금 칠 공(시작점 둘레·시작 구역)과 고정 물체(컵 등)는 뺀다.
        추적 중에는 그 자리(공 반경 + PARKED_MARGIN_MM 안)의 후보를 공으로 보지 않는다.
        움직이는 공은 다른 공에 닿아도 두 중심 사이가 공 지름 이상이라 걸러지지 않는다.
        """
        scan = self._parked_scan
        if scan is None:
            corners = np.array(self.calibration.corners, dtype=float)
            x0, y0 = max(0, int(corners[:, 0].min())), max(0, int(corners[:, 1].min()))
            x1 = min(self.frame_size[0], int(math.ceil(corners[:, 0].max())) + 1)
            y1 = min(self.frame_size[1], int(math.ceil(corners[:, 1].max())) + 1)
            self._parked_scan_at = now
            if x1 - x0 < 2 or y1 - y0 < 2:
                return
            # 띠 경계에 걸친 공이 잘리지 않게 양옆을 더 보고(pad), 중심이 자기 띠 안에 있는 것만 센다
            radius = max(self._ball_radius_px(*c) or 0.0 for c in self.calibration.corners)
            scan = self._parked_scan = {
                "edges": np.linspace(x0, x1, PARKED_SCAN_PARTS + 1).astype(int).tolist(),
                "y": (y0, y1), "pad": int(radius * 3) + 10, "part": 0, "found": [], "rejected": [],
            }
        part, (y0, y1) = scan["part"], scan["y"]
        left, right = scan["edges"][part], scan["edges"][part + 1]
        x0, x1 = max(0, left - scan["pad"]), min(self.frame_size[0], right + scan["pad"])
        blobs = self.detector.find_blobs(
            frame[y0:y1, x0:x1], lambda bx, by: self._expected_ball_area(bx + x0, by + y0)
        )
        clear = self._parked_clear_areas()
        for blob in blobs:
            x, y = float(blob.x + x0), float(blob.y + y0)
            if not left <= x < right or not self.calibration.is_inside(x, y):
                continue
            why = self._parked_reject_reason(blob, x, y, clear)
            if why is None:
                scan["found"].append((x, y))
            elif why:
                scan["rejected"].append((x, y, why))
        scan["part"] += 1
        if scan["part"] < PARKED_SCAN_PARTS:
            return
        self._parked_scan = None
        self._finish_parked_scan(frame, scan["found"], scan["rejected"], clear, now)

    def _parked_clear_areas(self) -> list[tuple[tuple[float, float], float]]:
        """'지금 칠 공'이 있는 곳 [(중심 mm, 반경 mm)]: 이 안의 공은 다른 공으로 기억하지 않는다.

        앞 퍼팅의 궤적은 보지 않는다. 자동 준비 때 화면에 보여 주려고 남겨 둔 것이라, 그 끝점을 빼면
        방금 멈춘 공을 기억하지 못한다 (현장 2026-12-24 id 2484: 궤적이 그 공으로 넘어감).
        """
        if self.tracker.state in (TrackerState.ARMED, TrackerState.TRACKING):
            start = self.tracker.start_position
            start_mm = self.calibration.pixel_to_real(*start) if start is not None else None
            return [(start_mm, PARKED_START_CLEAR_MM)] if start_mm is not None else []
        zone_mm = self.auto_zone_mm()  # 공을 기다리는 중: 시작 구역에 놓이는 공이 곧 칠 공이다
        return [(zone_mm, self._zone_accept_radius_mm())] if zone_mm is not None else []

    def _parked_reject_reason(self, blob, x: float, y: float, clear) -> str | None:
        """다른 공으로 기억하지 않을 이유. None이면 기억할 공이고, 빈 글자면 공과 거리가 멀어 로그에도 남기지 않는다."""
        ratio = f"x{blob.area_ratio:.2f}" if blob.area_ratio else f"{blob.area:.0f}px²"
        if not blob.accepted:
            low, high = PARKED_LOG_AREA_RATIO
            if blob.area_ratio is not None and not low <= blob.area_ratio <= high:
                return ""  # 잔털 잡티나 사람·큰 물체
            if blob.reject == REJECT_SIZE:
                return f"크기 {ratio}"
            return f"모양 (둥근 정도 {blob.circularity:.2f}, 크기 {ratio})"
        if self.static_objects.objects and self.static_objects.is_static_candidate(x, y, True, self._ball_radius_px(x, y)):
            return "고정 물체 자리"
        mm = self.calibration.pixel_to_real(x, y)
        if mm is None:
            return ""
        for center, radius in clear:
            distance = math.hypot(mm[0] - center[0], mm[1] - center[1])
            if distance < radius:
                # 지금 칠 공 자체는 당연히 빠지는 것이라 남기지 않는다
                return "" if distance < self.ball["diameter_mm"] else f"시작점 근처 ({distance:.0f}mm)"
        return None

    def _finish_parked_scan(self, frame, found, rejected, clear, now: float) -> None:
        """매트를 한 번 다 봤다: 기억을 고치고, 달라진 것과 버린 후보의 이유를 로그에 남긴다."""
        memory = self._parked_memory
        before = len(memory.positions())
        missed = memory.update(
            found, self._same_ball_radius_px, lambda pos: self._spot_status(frame, pos) != SPOT_EMPTY
        )
        self._forget_parked_near_start(clear)
        if self.tracker.state == TrackerState.ARMED:
            self._log_parked_rejects(missed, rejected, now)
        self._log_parked_count(before)

    def _forget_parked_near_start(self, clear=None) -> None:
        """지금 칠 공의 둘레에 있는 자리를 기억에서 뺀다 (기다리는 동안 그 공을 '놓인 공'으로 기억했을 수 있다)."""
        for spot in list(self._parked_memory.spots):
            mm = self.calibration.pixel_to_real(*spot.pos)
            for center, radius in self._parked_clear_areas() if clear is None else clear:
                if mm is not None and math.hypot(mm[0] - center[0], mm[1] - center[1]) < radius:
                    self._parked_memory.drop(spot.pos)

    def _confirm_parked_balls(self, frame) -> None:
        """한 번만 보인 자리를 다음 사진에서 그 둘레만 다시 본다 (0.5초를 기다리지 않고 바로 확인. 매우 가볍다)."""
        before = len(self._parked_memory.positions())
        for spot in self._parked_memory.unconfirmed()[:PARKED_CONFIRM_PER_FRAME]:
            position = self._find_still_ball(frame, spot.pos, SIDE_JUMP_STILL_MM)
            if position is None:
                self._parked_memory.drop(spot.pos)
            else:
                spot.pos, spot.seen = position, spot.seen + 1
        self._parked_memory.merge(self._same_ball_radius_px)
        self._log_parked_count(before)

    def _log_parked_count(self, before: int) -> None:
        spots = self._parked_memory.positions()
        if len(spots) != before:
            shown = ", ".join(_mm_text(self.calibration.pixel_to_real(*p)) for p in spots[:PARKED_LOG_MAX])
            more = f" 외 {len(spots) - PARKED_LOG_MAX}개" if len(spots) > PARKED_LOG_MAX else ""
            logger.info(
                "다른 공 %d개 위치 기억 - 추적 중에는 그 자리를 공으로 보지 않습니다%s",
                len(spots),
                f": {shown}{more}" if spots else "",
            )

    def _log_parked_rejects(self, missed, rejected, now: float) -> None:
        """기억한 공이 안 보인 일과, 공 후보를 버린 이유를 남긴다. 같은 자리·같은 이유는 PARKED_LOG_REPEAT_S 동안 한 번만."""
        lines = []
        for spot in missed:
            near = [r for r in rejected if math.hypot(r[0] - spot.pos[0], r[1] - spot.pos[1]) <= self._same_ball_radius_px(spot.pos) * 2]
            lines.append((spot.pos, "missed", f"기억한 공이 안 보임 ({near[0][2] if near else '공 색 덩어리가 없음'})"))
        lines += [((x, y), why.split()[0], why) for x, y, why in rejected]
        texts = []
        for pos, kind, text in lines:
            mm = self.calibration.pixel_to_real(*pos)
            key = (kind, round(mm[0] / 50), round(mm[1] / 50)) if mm is not None else (kind, None, None)
            if now - self._parked_logged.get(key, float("-inf")) >= PARKED_LOG_REPEAT_S:
                self._parked_logged[key] = now
                texts.append(f"{_mm_text(mm)} {text}")
        if len(self._parked_logged) > 500:  # 오래 켜 두어도 계속 커지지 않게
            self._parked_logged = {k: t for k, t in self._parked_logged.items() if now - t < PARKED_LOG_REPEAT_S}
        if texts:
            more = f" 외 {len(texts) - PARKED_LOG_MAX}개" if len(texts) > PARKED_LOG_MAX else ""
            logger.info("다른 공 찾기에서 뺀 후보: %s%s", ", ".join(texts[:PARKED_LOG_MAX]), more)

    def _can_be_parked(self, x: float, y: float) -> bool:
        """놓인 공으로 기억해도 되는 자리인지 (매트 안이고, 컵 같은 고정 물체 자리가 아님)."""
        if not self.calibration.is_inside(x, y):
            return False
        return not (
            self.static_objects.objects
            and self.static_objects.is_static_candidate(x, y, True, self._ball_radius_px(x, y))
        )

    def _tracked_ball_covers(self, x: float, y: float) -> bool:
        """추적 중인 공을 방금 (x, y)에 거의 겹치는 곳에서 봤는지. 그렇다면 그 자리에 다른 공이 있을 수 없다.

        두 공의 중심은 지름보다 가까워질 수 없다. 그래서 치운 공의 자리에 굴러와 멈추는 공은 걸러지지 않는다.
        """
        last = self.search.last_position
        diameter = 2.0 * (self._ball_radius_px(x, y) or 0.0)
        return last is not None and math.hypot(x - last[0], y - last[1]) < diameter * PARKED_OVERLAP_RATIO

    def _near_vacated(self, x: float, y: float) -> bool:
        """이번 추적 중에 비어 있는 것을 확인한 자리인지 (맞아서 떠난 공, 이미 치운 공)."""
        reach = 2.0 * (self._ball_radius_px(x, y) or 0.0)
        return any(math.hypot(x - px, y - py) <= reach for px, py in self._vacated_spots)

    def _was_empty_before_putt(self, spot) -> bool:
        """기억한 자리가 퍼팅 직전 사진에서 이미 비어 있었는지 (공을 치우고 곧바로 친 경우).

        한 장에서 공을 못 찾은 것만으로는 믿지 않는다. 마지막으로 매트를 봤을 때도 안 보였거나,
        그 자리가 지금(비어 있음)과 똑같이 보일 때만 비어 있었다고 본다.
        """
        if self._pre_putt_frame is None or self._spot_status(self._pre_putt_frame, spot) != SPOT_EMPTY:
            return False
        remembered = self._parked_memory.nearest(spot, 1.0)
        return (remembered is not None and remembered.missed > 0) or self._same_as_before_putt(*spot)

    def _same_as_before_putt(self, x: float, y: float) -> bool:
        """퍼팅 직전 사진과 지금 사진에서 (x, y) 둘레가 똑같은지 = 그 공은 치기 전부터 거기 있었다."""
        before, frame = self._pre_putt_frame, self.last_raw_frame
        radius = self._ball_radius_px(x, y)
        if before is None or frame is None or before.shape != frame.shape or not radius:
            return False
        roi = _square_roi((x, y), radius * 1.2 + 1, self.frame_size)
        if roi is None:
            return False
        x0, y0, width, height = roi
        area = (slice(y0, y0 + height), slice(x0, x0 + width))
        return float(cv2.absdiff(before[area], frame[area]).mean()) < PRE_PUTT_SAME_LEVEL

    def _was_there_before_putt(self, x: float, y: float) -> bool:
        """6번 규칙: 이 후보가 치기 전부터 놓여 있던 공이면 True (기억에도 넣어 다음 사진부터 바로 거른다)."""
        if not self.tracker.pre_putt_photo_check or self._near_vacated(x, y) or self._tracked_ball_covers(x, y):
            return False
        mm = self.calibration.pixel_to_real(x, y) if self.calibration.is_calibrated() else None
        if mm is None or any(math.hypot(mm[0] - c[0], mm[1] - c[1]) < r for c, r in self._parked_clear_areas()):
            return False  # 시작점 둘레는 '가짜 출발' 검사가 따로 본다
        if not self._same_as_before_putt(x, y):
            return False
        if not self._can_be_parked(x, y):
            return True  # 매트 밖의 물체나 컵: 공으로 보지 않지만 '놓인 공'도 아니다
        self._parked_memory.remember((x, y), self._same_ball_radius_px((x, y)))
        logger.info("퍼팅 직전 사진에도 있던 공이라 거름 - %s", _mm_text(mm))
        return True

    # ------------------------------------------------------------------
    # 5번 규칙: 굴러가던 공이 갑자기 옆으로 튀어 멈춘 공으로 바뀌면 받아들이지 않는다
    # ------------------------------------------------------------------
    def _ball_speed_mm(self) -> float:
        """추적 중인 공의 지금 속도(mm/초). 두 가지로 잰 것 중 빠른 쪽 (검색 예상용 속도, 마지막 두 위치의 속도)."""
        last = self.search.last_position
        last_mm = self.calibration.pixel_to_real(*last) if last is not None else None
        speed = 0.0
        for vx, vy in (self.search.velocity, self.tracker.last_velocity_px or (0.0, 0.0)):
            ahead_mm = self.calibration.pixel_to_real(last[0] + vx * 0.05, last[1] + vy * 0.05) if last_mm else None
            if ahead_mm is not None:
                speed = max(speed, math.hypot(ahead_mm[0] - last_mm[0], ahead_mm[1] - last_mm[1]) / 0.05)
        return speed

    def _is_unreachable(self, x: float, y: float) -> bool:
        """추적 중인 공이 마지막으로 보인 뒤 지난 시간 동안 (x, y)까지 갈 수 없는지.

        현장 2026-12-24 id 2481: 약 0.4m/s로 느려진 공을 놓친 뒤, 화면 전체에서 찾다가 1.6m 떨어진 앞 공으로 넘어갔다.
        """
        last, seen_at, now = self.search.last_position, self.search.last_time, self._clock_hint
        if (
            not self.tracker.side_jump_check
            or self.tracker.provisional
            or last is None
            or seen_at is None
            or now is None
            or len(self.tracker.trajectory) < SIDE_JUMP_MIN_POINTS
            or not self.calibration.is_calibrated()
        ):
            return False
        speed = self._ball_speed_mm()
        if self._struck is not None and self._struck["hitter_seen"] < STRUCK_HITTER_SEEN:
            # 방금 다른 공을 맞혔다: 지금 속도는 추측한 값이라 믿을 수 없다. 부딪쳐서 더 빨라질 수는 없으므로 맞히기 전 속도로 본다
            speed = max(speed, self._struck["hitter_speed"])
        last_mm = self.calibration.pixel_to_real(*last)
        here_mm = self.calibration.pixel_to_real(x, y)
        if last_mm is None or here_mm is None:
            return False
        distance = math.hypot(here_mm[0] - last_mm[0], here_mm[1] - last_mm[1])
        limit = speed * max(0.0, now - seen_at) * REACH_SPEED_RATIO + REACH_MARGIN_MM
        if distance <= limit:
            return False
        if not self._unreachable_logged:
            self._unreachable_logged = True  # 한 퍼팅에 한 번만
            logger.info(
                "갈 수 없는 거리의 후보를 거름 - %s에서 %s까지 %.0fmm (%.2f초 동안 갈 수 있는 거리 %.0fmm)",
                _mm_text(last_mm), _mm_text(here_mm), distance, now - seen_at, limit,
            )
        return True

    # ------------------------------------------------------------------
    # 비춘 그림 위의 공 찾기 (사진 비교는 src/picture_ball.py)
    # ------------------------------------------------------------------
    def _find_on_picture(self, frame, detection, now: float):
        """평소 방법으로 공을 못 찾은 사진에서만, 앞서 찍은 사진과 비교해 공을 찾는다. 쓸 공 위치(없으면 None)를 돌려준다.

        - 공이 갈 수 있는 범위(마지막 위치 ~ 지금 있을 위치)만 본다. 놓인 공·맞은 공·컵 자리 검사는 평소와 똑같이 한다.
        - 한 장만 보고 믿지 않는다. 두 장 연속으로 움직임이 맞을 때 받아들이고, 미뤄 둔 첫 점도 궤적에 넣는다.
        """
        reference = self._picture_reference(frame, now)
        if detection is not None:
            self._picture_pending = None
            return detection
        last, seen_at = self.search.last_position, self.search.last_time
        if (
            self.tracker.provisional
            or self.tracker.lost_hole is not None  # 컵으로 들어가는 중인지 보고 있다
            or self._side_jump is not None  # 옆으로 튄 후보를 확인하는 중이다
            or last is None
            or seen_at is None
            or not self.calibration.is_calibrated()
        ):
            return None
        started = time.perf_counter()
        stats = self._picture_stats
        candidate, code = self._search_on_picture(frame, reference, last, now - seen_at)
        found = None
        if candidate is None:
            stats[code] = stats.get(code, 0) + 1
            if self._picture_pending is not None and now - self._picture_pending["t"] > SIDE_JUMP_WAIT_S:
                self._picture_pending = None
        elif self._picture_moves_like_ball(candidate, last, now):
            found = candidate
        else:
            stats["waiting"] = stats.get("waiting", 0) + 1
        stats.setdefault("ms", []).append((time.perf_counter() - started) * 1000)
        if found is None:
            return None
        stats[FOUND] = stats.get(FOUND, 0) + 1
        return BallDetection(
            x=int(found.x), y=int(found.y), radius=int(math.sqrt(found.area / math.pi)), area=float(found.area)
        )

    def _picture_reference(self, frame, now: float) -> list:
        """비교할 사진들: 퍼팅 직전 사진과 약 0.3초 전 사진. 이번 사진도 다음을 위해 남겨 둔다."""
        frames = self._picture_frames
        old = [f for t, f in frames if now - t >= PICTURE_RECENT_S - TIME_EPSILON_S]
        if not frames or now - frames[-1][0] >= PICTURE_KEEP_EVERY_S - TIME_EPSILON_S:
            frames.append((now, frame))
        while len(frames) > 1 and now - frames[1][0] >= PICTURE_RECENT_S - TIME_EPSILON_S:
            frames.pop(0)
        references = [self._pre_putt_frame] + old[-1:]
        return [f for f in references if f is not None and f.shape == frame.shape]

    def _search_on_picture(self, frame, references, last, elapsed: float):
        """(가장 그럴듯한 후보, 결과 코드). 후보의 좌표는 프레임 전체 기준."""
        radius = self._ball_radius_px(*last)
        scaled = self._expected_ball_area(*last)
        if not radius or not scaled:
            return None, NOTHING
        # 나눈 사진에서는 빛 번짐이 거의 없으므로 크기 보정 배율(area_scale)을 곱하지 않은 진짜 공 넓이와 비교한다
        ball_area = scaled / _ball_area_scale(self.ball)
        vx, vy = self.search.velocity
        step = min(max(0.0, elapsed), PICTURE_MAX_ROLL_S)
        roll = math.hypot(vx, vy) * step
        if roll > PICTURE_MAX_ROLL_PX:
            step *= PICTURE_MAX_ROLL_PX / roll
            roll = PICTURE_MAX_ROLL_PX
        ahead = (last[0] + vx * step, last[1] + vy * step)
        pad = radius * 5 + roll * 0.25
        x0, y0 = max(0, int(min(last[0], ahead[0]) - pad)), max(0, int(min(last[1], ahead[1]) - pad))
        x1 = min(self.frame_size[0], int(max(last[0], ahead[0]) + pad) + 1)
        y1 = min(self.frame_size[1], int(max(last[1], ahead[1]) + pad) + 1)
        if x1 - x0 < 5 or y1 - y0 < 5:
            return None, NOTHING
        area = (slice(y0, y1), slice(x0, x1))
        size_range = (float(self.ball["area_ratio_min"]), float(self.ball["area_ratio_max"]))
        code = NOTHING
        for reference in references:
            result, balls = find_new_balls(frame[area], reference[area], ball_area, size_range)
            if result == CHANGED:
                code = CHANGED
            best = None
            for ball in balls:
                ball.x, ball.y = ball.x + x0, ball.y + y0
                gap = math.hypot(ball.x - ahead[0], ball.y - ahead[1])
                if (best is None or gap < best[0]) and self._can_be_putted_ball(ball.x, ball.y, last, roll, radius):
                    best = (gap, ball)
            if best is not None:
                return best[1], FOUND
        return None, code

    def _can_be_putted_ball(self, x: float, y: float, last, roll: float, radius: float) -> bool:
        """친 공이 있을 수 있는 곳인지: 갈 수 있는 거리, 방향, 매트 안, 놓인 공·맞은 공·컵 자리가 아님."""
        if math.hypot(x - last[0], y - last[1]) > roll * REACH_SPEED_RATIO + radius * 2:
            return False
        if self.calibration.filter_outside_mat and not self.calibration.is_inside(x, y):
            return False
        if self._struck is None and self._is_side_jump(x, y):
            return False
        return not self._static_filter(x, y, True)

    def _picture_moves_like_ball(self, ball, last, now: float) -> bool:
        """두 장 연속으로 공처럼 움직이는지 (굴러감, 또는 마지막으로 본 자리 근처에서 멈춤)."""
        pending = self._picture_pending
        diameter = 2.0 * (self._ball_radius_px(ball.x, ball.y) or 0.0)
        away = math.hypot(ball.x - last[0], ball.y - last[1])
        self._picture_pending = {"pos": (ball.x, ball.y), "t": now, "away": away, "ok": False}
        if pending is None:
            return False
        moved = math.hypot(ball.x - pending["pos"][0], ball.y - pending["pos"][1])
        limit = math.hypot(*self.search.velocity) * (now - pending["t"]) * REACH_SPEED_RATIO + diameter / 2
        if moved > limit:
            return False
        still = moved <= (self.calibration.mm_radius_to_px((ball.x, ball.y), SIDE_JUMP_STILL_MM) or 0.0)
        if still and not pending["ok"] and pending["away"] > diameter * PICTURE_STILL_BALLS:
            # 멀리서 갑자기 나타나 가만히 있다 = 굴러온 공이 아니라 새로 비춘 그림
            self._picture_pending["away"] = pending["away"]
            return False
        if not pending["ok"]:
            x, y = pending["pos"]
            self._add_held_point(x, y, pending["t"])
            self.search.observe((x, y), pending["t"])
        self._picture_pending["ok"] = True
        return True

    def _finish_picture_search(self) -> None:
        """추적이 끝났다: 이번 퍼팅에서 몇 장을 찾았고 얼마나 걸렸는지 로그에 남기고 비운다."""
        stats, self._picture_stats = self._picture_stats, {}
        self._picture_frames, self._picture_pending = [], None
        times = sorted(stats.get("ms", ()))
        if times:
            logger.info(
                "그림 위의 공 찾기 - 공을 못 찾은 %d장 중 %d장에서 찾음 (후보 없음 %d, 그림이 바뀜 %d, 움직임 확인 중 %d), "
                "걸린 시간 보통 %.1fms 최대 %.1fms",
                len(times), stats.get(FOUND, 0), stats.get(NOTHING, 0), stats.get(CHANGED, 0), stats.get("waiting", 0),
                times[len(times) // 2], times[-1],
            )

    def _is_side_jump(self, x: float, y: float) -> bool:
        """추적 중인 빠른 공의 다음 위치라고 보기에는 가던 길에서 너무 옆(또는 뒤)인지."""
        last = self.search.last_position
        if last is None or len(self.tracker.trajectory) < SIDE_JUMP_MIN_POINTS:
            return False  # 막 출발한 공은 방향을 아직 모른다
        vx, vy = self.search.velocity
        last_mm = self.calibration.pixel_to_real(*last)
        ahead_mm = self.calibration.pixel_to_real(last[0] + vx * 0.05, last[1] + vy * 0.05)
        here_mm = self.calibration.pixel_to_real(x, y)
        if last_mm is None or ahead_mm is None or here_mm is None:
            return False
        ux, uy = ahead_mm[0] - last_mm[0], ahead_mm[1] - last_mm[1]
        step = math.hypot(ux, uy)
        if step / 0.05 < SIDE_JUMP_MIN_SPEED_MM_S:
            return False  # 거의 멈춘 공은 좌표 흔들림 때문에 방향이 의미 없다
        dx, dy = here_mm[0] - last_mm[0], here_mm[1] - last_mm[1]
        along = (dx * ux + dy * uy) / step
        aside = abs(dx * uy - dy * ux) / step
        diameter = float(self.ball["diameter_mm"])
        return along < -diameter or aside > max(diameter, abs(along) * SIDE_JUMP_RATIO)

    def _check_side_jump(self, frame, detection, now: float):
        """옆으로 튄 후보를 바로 믿지 않고 한두 장 더 본다. 이번 사진에서 쓸 공 위치(없으면 None)를 돌려준다.

        - 가던 방향에서 공이 다시 보이면: 튄 후보를 버린다.
        - 튄 후보가 계속 움직이면: 벽에 맞고 꺾인 공이다 -> 미뤄 둔 점까지 궤적에 넣고 따라간다.
        - 튄 후보가 가만히 있으면: 치기 전에 그 자리에 공이 없었을 때만 받아들인다 (굴러와 멈춘 공).
          공이 있었거나 알 수 없으면 놓인 공으로 기억하고, 가던 방향에서 계속 찾는다.
        """
        if (
            not self.tracker.side_jump_check
            or self.tracker.state != TrackerState.TRACKING
            or self.tracker.provisional
            or self._struck is not None  # 다른 공을 맞힌 뒤에는 43·44단계의 충돌 처리가 방향을 정한다
            or not self.calibration.is_calibrated()
        ):
            self._side_jump = None
            return detection
        pending = self._side_jump
        jumped = detection is not None and self._is_side_jump(detection.x, detection.y)
        if pending is None:
            if not jumped:
                return detection
            self._side_jump = {"pos": (float(detection.x), float(detection.y)), "t": now, "still": 0}
            return None
        where = _mm_text(self.calibration.pixel_to_real(*pending["pos"]))
        if detection is not None and not jumped:
            self._side_jump = None
            logger.info("옆으로 튄 후보 %s를 거름 - 가던 방향에서 공을 다시 찾았습니다", where)
            return detection

        blob = self._find_near_jump(frame, pending, now)
        if blob is None:
            if now - pending["t"] > SIDE_JUMP_WAIT_S:
                self._side_jump = None  # 잠깐 보인 잡티였다
            return None
        still_px = self.calibration.mm_radius_to_px(pending["pos"], SIDE_JUMP_STILL_MM) or 0.0
        if math.hypot(blob.x - pending["pos"][0], blob.y - pending["pos"][1]) <= still_px:
            pending["still"] += 1
            if pending["still"] < SIDE_JUMP_STILL_FRAMES:
                return None
            if self._had_ball_before_putt(*pending["pos"]):
                self._side_jump = None
                self._parked_memory.remember(pending["pos"], self._same_ball_radius_px(pending["pos"]))
                logger.info("옆으로 튄 후보 %s를 거름 - 가만히 놓인 다른 공입니다. 가던 방향에서 계속 찾습니다", where)
                return None
        # 진짜로 방향이 바뀐 공: 미뤄 둔 점부터 이어서 기록한다
        self._side_jump = None
        (x, y), t = pending["pos"], pending["t"]
        self._add_held_point(x, y, t)
        self.search.last_position, self.search.last_time, self.search.lost_frames = (x, y), t, 0
        if now > t:
            self.search.velocity = ((blob.x - x) / (now - t), (blob.y - y) / (now - t))
        logger.info("공의 방향이 갑자기 바뀜 - %s에서 꺾인 공을 계속 추적합니다 (벽에 맞음 등)", where)
        radius = int(math.sqrt(blob.area / math.pi))
        return BallDetection(x=blob.x, y=blob.y, radius=radius, area=blob.area, profile=blob.profile)

    def _find_near_jump(self, frame, pending, now: float):
        """미뤄 둔 후보가 지금 어디 있는지: 그 자리에서 공이 갈 수 있는 거리 안의 공 덩어리 (그 자리에 있으면 그것 먼저)."""
        x, y = pending["pos"]
        speed = math.hypot(*self.search.velocity)
        reach = speed * (now - pending["t"]) * 1.2 + (self.calibration.mm_radius_to_px((x, y), 60.0) or 0.0)
        roi = _square_roi((x, y), reach, self.frame_size)
        if roi is None:
            return None
        x0, y0, width, height = roi
        blobs = self.detector.find_blobs(
            frame[y0 : y0 + height, x0 : x0 + width], lambda bx, by: self._expected_ball_area(bx + x0, by + y0)
        )
        best = None
        for blob in blobs:
            blob.x, blob.y = blob.x + x0, blob.y + y0
            distance = math.hypot(blob.x - x, blob.y - y)
            if (
                blob.accepted
                and distance <= reach
                and (not self.calibration.filter_outside_mat or self.calibration.is_inside(blob.x, blob.y))
                and not self._static_filter(blob.x, blob.y, True)
                and (best is None or distance < best[0])
            ):
                best = (distance, blob)
        return best[1] if best is not None else None

    def _had_ball_before_putt(self, x: float, y: float) -> bool:
        """퍼팅 직전 사진의 그 자리에 공이 있었는지. 사진이 없으면(알 수 없으면) True."""
        if self._near_vacated(x, y):
            return False
        before = self._pre_putt_frame
        if before is None or self.last_raw_frame is None or before.shape != self.last_raw_frame.shape:
            return True
        # 공 색 덩어리가 있었는데 크기 때문에 공인지 모르는 경우도 '있었다'로 본다 (놓인 공으로 넘어가지 않는 쪽이 안전하다)
        return self._same_as_before_putt(x, y) or self._spot_status(before, (x, y)) != SPOT_EMPTY

    def _near_parked_ball(self, x: float, y: float) -> bool:
        """42단계: (x, y)가 기억한 다른 공 자리인지 (추적 중에만 쓴다)."""
        if not self._parked_balls or self._tracked_ball_covers(x, y):
            return False
        radius = (self._ball_radius_px(x, y) or 0.0) + (self.calibration.mm_radius_to_px((x, y), PARKED_MARGIN_MM) or 0.0)
        for spot in self._parked_memory.spots:
            if spot.confirmed and math.hypot(x - spot.pos[0], y - spot.pos[1]) <= radius:
                if not (spot.unsure and self._rolled_onto_unsure_spot(x, y)):
                    return True
        return False

    def _rolled_onto_unsure_spot(self, x: float, y: float) -> bool:
        """공이 있는지 '모르는' 자리에 친 공이 굴러온 것인지.

        정말 치운 공의 자리가 '모름'으로 남아 있으면, 거기 굴러와 멈춘 새 공까지 계속 버리게 된다.
        그래서 (1) 퍼팅 직전 사진과 다르게 보이고 (2) 친 공이 마지막 위치에서 굴러올 수 있는 거리면 친 공으로 본다.
        """
        last, seen_at, now = self.search.last_position, self.search.last_time, self._clock_hint
        if self._pre_putt_frame is None or last is None or seen_at is None or now is None:
            return False
        rolled = math.hypot(*self.search.velocity) * max(0.0, now - seen_at) * REACH_SPEED_RATIO
        reach = rolled + 2.0 * (self._ball_radius_px(x, y) or 0.0)
        return math.hypot(x - last[0], y - last[1]) <= reach and not self._same_as_before_putt(x, y)

    def _waiting_for_ball(self) -> bool:
        """자동 흐름이 공이 놓이기를 기다리는 중인지 (시작점 없는 READY, 결과가 나온 FINISHED)."""
        state = self.tracker.state
        return self._auto_active() and (
            (state == TrackerState.READY and self.tracker.start_position is None) or state == TrackerState.FINISHED
        )

    def _watch_unarmed_putt(self, frame, detection, now: float) -> None:
        """34단계: 준비(ARMED)가 되기 전에 친 퍼팅을 잡는다.

        왜 필요한가: 다음 퍼팅 준비는 공이 시작 구역 원 안에 0.5초 가만히 있어야 된다. 그런데
          - 공을 놓자마자 치거나, 퍼터 헤드가 공을 가리고 있거나,
          - 공을 원 가장자리 살짝 밖에 놓으면
        준비가 안 된 채로 퍼팅을 해서 그 퍼팅이 통째로 빠졌다 (현장: 가끔 검출·궤적이 안 됨).

        방법: 공을 기다리는 동안(시작 구역 + 150mm 안을 찾는 중), 공이 UNARMED_STILL_MIN_S(0.2초) 이상 가만히 있던
        자리를 기억해 둔다. 그 공이 그 자리를 벗어나면, 추적 대기 때와 같은 방법(_find_launch)으로 한 줄로
        굴러 나가는 공인지 확인하고, 맞으면 그 자리를 시작점으로 등록하고 바로 추적을 시작한다.
        공을 손으로 집어 가면(굴러가는 공이 없음) 아무것도 하지 않는다.
        """
        if not self._waiting_for_ball():
            self._idle_ball = None
            return
        ball = self._idle_ball
        if detection is not None:
            position = (detection.x, detection.y)
            tolerance = self.calibration.mm_radius_to_px(position, self.auto.settle_tolerance_mm) or 3.0
            if ball is not None and math.hypot(position[0] - ball["px"][0], position[1] - ball["px"][1]) <= max(tolerance, 2.0):
                ball["seen"] = now  # 그 자리에 그대로 있다
                self._launch_prev = None
                return
            if ball is None or ball["seen"] - ball["since"] < UNARMED_STILL_MIN_S - TIME_EPSILON_S or now - ball["seen"] > LAUNCH_SEARCH_WINDOW_S:
                # 가만히 있던 공이 없다 -> 지금 위치를 새 기준으로 (놓는 중이거나 굴러가는 중일 수 있다)
                self._idle_ball = {"px": position, "since": now, "seen": now}
                self._launch_prev = None
                return
        elif ball is None:
            return
        if ball["seen"] - ball["since"] < UNARMED_STILL_MIN_S - TIME_EPSILON_S:
            if now - ball["seen"] > LAUNCH_SEARCH_WINDOW_S:
                self._idle_ball = None
            return
        # 가만히 있던 공이 자리를 벗어났다 (또는 안 보인다) -> 굴러 나갔는지 넓게 찾아 본다
        launch = self._find_launch(frame, now, ball["px"], ball["seen"])
        if launch is None:
            if now - ball["seen"] > LAUNCH_SEARCH_WINDOW_S:
                self._idle_ball = None  # 굴러간 공이 없다 (집어 감 등)
            return
        start = ball["px"]
        visible_state, visible_start = self.tracker.state, self.tracker.start_position
        keep = visible_state == TrackerState.FINISHED
        self._idle_ball = None
        if not (
            self.tracker.register_start_position(start[0], start[1], keep_previous=keep)
            and self.tracker.start_tracking(keep_previous=keep)
        ):
            return
        self.tracker.mark_still(ball["seen"])
        if not self.tracker.begin_tracking_from(launch["points"]):
            return
        if self._needs_confirmation():
            # 아직 시작 구역 원 안일 수 있다 -> 확정될 때까지 앱·화면에는 지금 상태(READY/FINISHED) 그대로 보인다
            self.tracker.hold_provisional(visible_state, visible_start)
            self._prepare_tracking()
            self.search.reset()
            self._continue_search_after_launch(launch, now)
            self._confirm_if_left_zone(frame)
            return
        self.auto.reset()
        self.search.reset()
        self._continue_search_after_launch(launch, now)
        start_mm = self.calibration.pixel_to_real(*start)
        if start_mm is not None:
            self.protocol_handler.on_auto_init(start_mm)
        self._announce_tracking_started(
            f"준비 전에 친 퍼팅 - 가만히 있던 자리 ({start_mm[0]:.0f}, {start_mm[1]:.0f})mm에서 "
            f"{launch['speed']:.0f}mm/s로 굴러 나감" if start_mm is not None else "준비 전에 친 퍼팅"
        )
        self.auto_changed.emit()
        self.changed.emit()

    def _check_readdress(self, reason: str) -> bool:
        """방금 끝난 추적이 '자리 고쳐 놓기'면 결과를 버리고 다시 준비한다. 그랬으면 True."""
        if not self._auto_active() or self.tracker.start_position is None:
            return False
        start_mm = self.calibration.pixel_to_real(*self.tracker.start_position)
        max_distance = 0.0
        for point in self.trajectory_to_real():
            max_distance = max(max_distance, math.hypot(point.x - start_mm[0], point.y - start_mm[1]))
        if not self.auto.is_readdress(
            reason, max_distance, self.tracker.tracking_started_at, self.tracker.stop_started_at
        ):
            return False

        stop = self.tracker.stop_position
        stop_mm = self.calibration.pixel_to_real(*stop) if stop is not None else None
        logger.info(
            "자동 흐름: 자리 고쳐 놓기로 보고 퍼팅을 취소 (최대 %.0fmm 이동, 기준 %.0fmm) - 결과를 보내지 않습니다",
            max_distance,
            self.auto.min_putt_distance_mm,
        )
        self._track_open = False
        self.protocol_handler.on_tracking_cancelled("READDRESS")
        self.auto.reset()
        if stop_mm is not None and self._ball_in_auto_zone(stop_mm):
            # 멈춘 자리가 시작 구역 안 -> 그 자리를 새 시작점으로 바로 다시 준비
            self.tracker.register_start_position(*stop)
            self.tracker.start_tracking()
            self._auto_notice = ("자리 고쳐 놓기로 보고 다시 준비합니다", self._clock_hint or time.time())
        else:
            self.tracker.reset_trajectory()
            self._auto_notice = ("자리 고쳐 놓기로 보고 취소했습니다 - 공을 시작 구역에 놓으세요", self._clock_hint or time.time())
        self.search.reset()
        self.auto_changed.emit()
        self.trajectory_updated.emit()
        return True

    def _stop_in_cup(self) -> bool:
        """43단계: 방금 '정지'로 끝난 공이 컵 안(컵 중심에서 컵 반경 안)에서 멈췄으면 홀인으로 바꾼다.

        왜: 공이 컵에 빠져도 컵 안의 공이 카메라에 보이면(얕은 컵, 카메라 흔들림으로 저장한 컵 자리가 조금 어긋남)
        '사라짐'이 아니라 '정지'로 끝났다 -> 화면에는 컵 위에 공이 남고 결과도 정지였다 (현장 2026-12-02).
        공 중심이 컵 반경 안에 있으면 공은 컵에 빠진 것이다 (테두리에 걸친 공은 중심이 컵 반경 밖).
        """
        stop = self.tracker.stop_position
        if stop is None or not self.hole_settings.get("enabled", True) or not self.calibration.is_calibrated():
            return False
        stop_mm = self.calibration.pixel_to_real(*stop)
        if stop_mm is None:
            return False
        cup_mm = float(self.hole_settings.get("cup_radius_mm", DEFAULT_HOLE_SETTINGS["cup_radius_mm"]))
        for hole in self.static_objects.holes():
            center_mm = (hole.x_mm, hole.y_mm) if hole.x_mm is not None else self.calibration.pixel_to_real(hole.x, hole.y)
            if center_mm is None:
                continue
            if hole.manual:
                radius_mm = cup_mm
            else:
                px_per_mm = (self.calibration.mm_radius_to_px((hole.x, hole.y), 100.0) or 0) / 100.0
                radius_mm = hole.radius / px_per_mm if px_per_mm > 0 else 0.0
            distance = math.hypot(stop_mm[0] - center_mm[0], stop_mm[1] - center_mm[1])
            if distance <= radius_mm and self.tracker.convert_stop_to_hole(hole.hole, (hole.x, hole.y)):
                logger.info(
                    "컵 안에서 멈춘 공 - %s번 컵 중심에서 %.0fmm (컵 반경 %.0fmm) -> 정지가 아니라 홀인",
                    hole.hole,
                    distance,
                    radius_mm,
                )
                return True
        return False

    def _check_ball_at_rim(self, frame, now: float) -> str | None:
        """홀인 확인 중: 공이 컵 테두리에 붙어 멈춘 것인지 본다. 그렇다고 판단되면 정지로 끝내고 사유를 돌려준다.

        왜 필요한가: 공과 컵 사이 간격이 약 5px보다 좁으면 블러·모폴로지 때문에 둘이 한 덩어리로 붙는다.
        그 덩어리는 공 크기가 아니라서 공이 '사라진' 것처럼 보이고, 0.5초 뒤 홀인으로 잘못 판정됐다.

        판단: 컵 자리의 덩어리를 찾아서 다음 두 가지를 모두 만족하면 '공이 붙어 있다'고 본다.
          1) 면적 >= 기억한 컵 면적 + 공 예상 면적 x stuck_ball_area_fraction(0.5)
             (컵 크기와 상관없이 '공 반 개 이상만큼 커졌는지'를 본다)
          2) 덩어리의 가장 먼 점이 컵 중심에서 (컵 반경 + 공 반경 x 0.5) 넘게 떨어져 있음
             (공이 컵 '안'으로 떨어져 컵 안이 하얗게 보이는 경우는 컵 밖으로 튀어나오지 않으므로 홀인으로 남는다)
        판정 시점: 홀인 확인 시간(0.5초)이 끝나는 순간, 바로 앞 프레임들이 '연속으로'
        RIM_STUCK_MIN_FRAMES(3)번 이상 그렇게 보였으면 정지로 끝낸다. 중간에 판정하지 않는 이유:
        공이 컵에 떨어지는 순간에도 몇 프레임은 컵 밖으로 튀어나온 덩어리처럼 보일 수 있어서다.
        (그런 경우 공이 컵 안으로 사라지면 연속 횟수가 0으로 돌아가 홀인으로 끝난다)

        끝 위치: 덩어리에서 컵 중심으로부터 가장 먼 점 = 공의 바깥쪽 끝이다. 그 방향으로 (그 거리 - 공 반경)만큼
        간 곳을 공 중심으로 본다 ('덩어리에서 컵 쪽을 뺀 바깥쪽 끝'). 계산이 안 되면 마지막으로 본 공 위치.
        """
        lost = self.tracker.lost_hole
        hole_number = lost[0]
        hole = next((h for h in self.static_objects.holes() if h.hole == hole_number), None)
        ball_area = self._expected_ball_area(hole.x, hole.y) if hole is not None else None
        if hole is None or not ball_area:
            return None
        ball_r = math.sqrt(ball_area / math.pi)
        blob = self.detector.blob_around(frame, (hole.x, hole.y), hole.radius + ball_r * 3)
        if blob is None:
            self._rim_stuck_frames = 0
            return None
        area, points = blob
        offsets = points.astype(float) - (hole.x, hole.y)
        distances = np.hypot(offsets[:, 0], offsets[:, 1])
        far_index = int(distances.argmax())
        far = float(distances[far_index])
        grown = area >= hole.area + ball_area * float(self.hole_settings["stuck_ball_area_fraction"])
        sticks_out = far >= hole.radius + ball_r * 0.5
        if not (grown and sticks_out):
            self._rim_stuck_frames = 0  # 연속으로 보여야 한다
            return None
        self._rim_stuck_frames += 1
        ux, uy = offsets[far_index] / far
        center_distance = max(0.0, far - ball_r)
        self._rim_ball_position = (hole.x + ux * center_distance, hole.y + uy * center_distance)
        if self._rim_stuck_frames < RIM_STUCK_MIN_FRAMES or not self.tracker.hole_confirm_due(now):
            return None
        position = self._rim_ball_position or self.tracker.last_seen_position
        self._rim_stuck_frames = 0
        logger.info(
            "컵 테두리에 붙어 멈춘 공 - %s번 컵 자리 덩어리 %.0fpx² (컵 %.0f + 공 %.0f), 홀인이 아니라 정지로 끝냅니다",
            hole_number,
            area,
            hole.area,
            ball_area,
        )
        return self.tracker.finish_at_rim(*position)

    # ------------------------------------------------------------------
    # 25단계: mm 기준 공 크기 · 고정 물체 · 홀인
    # ------------------------------------------------------------------
    def _load_size_settings(self) -> None:
        """ball / hole / static 설정과 저장된 고정 물체 목록을 불러온다."""
        settings = load_settings()
        self.ball = ball_settings(settings.get("ball"))
        self.hole_settings = {**DEFAULT_HOLE_SETTINGS, **(settings.get("hole") or {})}
        # 31단계: 마우스로 직접 지정한 홀컵 위치(mm). 매트 좌표라서 렌즈·캘리브레이션을 다시 해도 그대로 쓴다
        self.manual_holes_mm: list[tuple[float, float]] = _parse_points_mm(self.hole_settings.get("positions_mm"))
        self._manual_holes_version = getattr(self, "_manual_holes_version", 0) + 1
        self._manual_holes_key = None
        self.static_config = static_settings(settings.get("static"))
        self.static_objects = StaticObjectMap.from_settings(
            settings.get("static_objects"), self.static_config["rim_accept_ratio"]
        )
        # 저장 파일에 있던 목록 (처리 조건이 다시 맞으면 되살리려고 따로 기억해 둔다)
        self._saved_static_objects = self.static_objects
        self.static_collector = StaticObjectCollector(
            self.static_config["scan_duration"], self.static_config["still_tolerance_px"]
        )
        # 엔진 시작 후 첫 프레임에서 '저장된 고정 물체가 없으면 자동 수집'을 한 번만 하기 위한 표시
        self._static_checked_once = getattr(self, "_static_checked_once", False)
        # 지금 처리 중인 프레임 시각 (수집 시작 시각으로 쓴다. 프레임 처리 밖에서 불리면 현재 시각)
        self._clock_hint = getattr(self, "_clock_hint", None)

    def _expected_ball_area(self, x: float, y: float) -> float | None:
        """(x, y) 위치에서 공이 보여야 할 면적(px²). 캘리브레이션이 없으면 None (픽셀 기준 판정).

        화면 전체를 찾을 때는 덩어리(매트 잔털 등)가 많아서 매번 계산하면 느려진다. 예상 면적은
        위치에 따라 천천히 바뀌므로 16px 칸 단위로 한 번만 계산해서 기억해 둔다. 캘리브레이션이나
        공 지름·크기 보정 배율이 바뀌면 기억을 비운다.
        32단계: 계산한 면적에 공 크기 보정 배율(ball.area_scale)을 곱한다 (흰 공 빛 번짐 등).
        """
        scale = _ball_area_scale(self.ball)
        key_owner = (id(self.calibration.matrix), self.ball["diameter_mm"], scale)
        if getattr(self, "_area_cache_owner", None) != key_owner:
            self._area_cache_owner = key_owner
            self._area_cache = {}
        cell = (int(x) // AREA_CACHE_CELL_PX, int(y) // AREA_CACHE_CELL_PX)
        if cell not in self._area_cache:
            center = ((cell[0] + 0.5) * AREA_CACHE_CELL_PX, (cell[1] + 0.5) * AREA_CACHE_CELL_PX)
            area = self.calibration.expected_ball_area_px(center, self.ball["diameter_mm"])
            self._area_cache[cell] = area * scale if area else area
        return self._area_cache[cell]

    def set_ball_area_scale(self, scale: float) -> float:
        """32단계: 공 크기 보정 배율을 정하고 현장 파일(ball.area_scale)에 저장한다. 실제로 적용한 값을 돌려준다.

        색 잡기에서 공을 클릭했을 때 '실제로 잡힌 공 면적 / 계산한 공 면적'으로 부른다.
        """
        scale = min(MAX_BALL_AREA_SCALE, max(MIN_BALL_AREA_SCALE, float(scale)))
        old = _ball_area_scale(self.ball)
        self.ball["area_scale"] = round(scale, 3)
        settings = load_settings()
        settings.setdefault("ball", {})["area_scale"] = self.ball["area_scale"]
        save_settings(settings)
        logger.info("공 크기 보정 배율 x%.2f -> x%.2f (화면에서 실제로 잡히는 공 크기에 맞춤)", old, self.ball["area_scale"])
        # 35단계: 검출기도 이 기본 배율을 알고 있어야 색마다의 배율을 바르게 계산한다
        self.reload_detector()
        self.changed.emit()
        return self.ball["area_scale"]

    def _ball_radius_px(self, x: float, y: float) -> float | None:
        """(x, y) 위치에서 공 반경(px). 예상 면적에서 거꾸로 구한다 (넓이 = 원주율 x 반경²)."""
        area = self._expected_ball_area(x, y) if self.calibration.is_calibrated() else None
        return math.sqrt(area / math.pi) if area else None

    def _static_filter(self, x: float, y: float, ball_ok: bool) -> bool:
        """검출기가 후보마다 묻는다: 고정 물체 자리라서 공으로 보면 안 되는가?

        42단계: 추적 중에는 기억한 다른 공 자리도 공으로 보지 않는다 (궤적이 다른 공으로 넘어가지 않게).
        """
        if self.tracker.state == TrackerState.TRACKING:
            if self._near_parked_ball(x, y):
                return True
            if ball_ok and (self._is_unreachable(x, y) or self._was_there_before_putt(x, y)):
                return True
            struck = self._struck
            if struck is not None:
                # 43단계: 따로 따라가는 '맞은 공'의 지금 자리 -> 따라가지 않는다
                pos = struck["pos"]
                # 44단계: 맞은 공을 못 찾는 동안에는 그 자리를 더 넓게 본다 (_follow_struck이 margin을 정한다)
                margin = struck.get("margin")
                if margin is None:
                    margin = self.calibration.mm_radius_to_px((x, y), PARKED_MARGIN_MM * 2) or 0.0
                radius = (self._ball_radius_px(x, y) or 0.0) + margin
                if math.hypot(x - pos[0], y - pos[1]) <= radius:
                    return True
        if not self.static_objects.objects:
            return False
        return self.static_objects.is_static_candidate(x, y, ball_ok, self._ball_radius_px(x, y))

    def _mm_to_px(self, point, mm: float) -> float | None:
        """Tracker용: point(px) 근처에서 매트 위 mm 거리가 몇 px인지 (캘리브레이션 없으면 None)."""
        return self.calibration.mm_radius_to_px(point, mm)

    def _hole_at(self, x: float, y: float):
        """Tracker용: 공이 (x, y)(px)에서 사라졌을 때, 그 자리가 홀컵 근처면 (홀 번호, 컵 중심 px).

        '근처' = 컵 중심에서 capture_radius_mm(기본 60mm) 안. 다만 컵이 크게 보이는 현장(컵 반경 +
        공 반경이 60mm보다 큼)에서는 공이 컵 테두리에 닿는 거리까지 넓혀 준다.
        캘리브레이션이 없거나 홀인 판정이 꺼져 있으면 None (예전처럼 '화면 이탈'로 끝난다).

        42단계: 그 자리가 컵에서 멀어도, 공이 가던 길(마지막 속도로 HOLE_LOOKAHEAD_S초 동안 갈 선분)이
        컵 원(컵 반경 + 공 반경 x HOLE_PATH_BALL_RATIO)을 지나면 그 컵으로 본다.
        왜: 컵 둘레의 검출은 고정 물체 걸러내기가 빼므로 공을 '컵 옆에서 마지막으로 보는' 띠가 약 20mm뿐이다.
        처리 속도 약 16fps에서 1m/s 공은 한 장에 60mm를 가서 그 띠를 건너뛰고, 컵에서 먼 곳에서 사라진 것으로
        보여 홀인이 '화면 이탈'이 됐다 (현장 로그 2026-12-02: 홀인 판정 0번).
        """
        if not self.hole_settings.get("enabled", True) or not self.calibration.is_calibrated():
            return None
        point_mm = self.calibration.pixel_to_real(x, y)
        if point_mm is None:
            return None
        # 가던 길의 끝 (mm). 속도를 모르면 None -> 예전처럼 사라진 자리만 본다
        path_end_mm = None
        velocity = self.tracker.last_velocity_px
        if velocity is not None and (velocity[0] or velocity[1]):
            path_end_mm = self.calibration.pixel_to_real(
                x + velocity[0] * HOLE_LOOKAHEAD_S, y + velocity[1] * HOLE_LOOKAHEAD_S
            )
        best = None
        best_distance = float("inf")
        path_best = None
        path_best_along = float("inf")
        for hole in self.static_objects.holes():
            hole_mm = self.calibration.pixel_to_real(hole.x, hole.y)
            px_per_mm = (self.calibration.mm_radius_to_px((hole.x, hole.y), 100.0) or 0) / 100.0
            if hole_mm is None or px_per_mm <= 0:
                continue
            hole_radius_mm = hole.radius / px_per_mm
            capture = max(
                float(self.hole_settings["capture_radius_mm"]), hole_radius_mm + self.ball["diameter_mm"] / 2
            )
            distance = math.hypot(point_mm[0] - hole_mm[0], point_mm[1] - hole_mm[1])
            if distance <= capture and distance < best_distance:
                best_distance, best = distance, (hole.hole, (hole.x, hole.y))
            if path_end_mm is not None:
                path_radius = hole_radius_mm + self.ball["diameter_mm"] / 2 * HOLE_PATH_BALL_RATIO
                along = _segment_hits_circle(point_mm, path_end_mm, hole_mm, path_radius)
                if along is not None and along < path_best_along:
                    path_best_along = along
                    path_best = (hole.hole, (hole.x, hole.y), distance)
        if best is not None:
            return best
        if path_best is None:
            return None
        hole_number, center, distance = path_best
        speed_mm = math.hypot(path_end_mm[0] - point_mm[0], path_end_mm[1] - point_mm[1]) / HOLE_LOOKAHEAD_S
        logger.info(
            "홀인 후보 - 공이 %s번 컵 쪽으로 가다 사라짐 (마지막 위치에서 컵 중심까지 %.0fmm, 속도 %.0fmm/s)",
            hole_number,
            distance,
            speed_mm,
        )
        return (hole_number, center)

    # ------------------------------------------------------------------
    # 31단계: 마우스로 직접 지정한 홀컵
    # ------------------------------------------------------------------
    def _sync_manual_holes(self, force: bool = False) -> None:
        """직접 지정한 홀컵(mm)을 지금 캘리브레이션으로 화면 좌표(px)의 고정 물체로 만들어 넣는다.

        왜 이렇게 하나: 자동 찾기는 '공 색'으로 찾아서, 색이 있는 컵(분홍·연두)은 못 찾고 공 색과 비슷한
        다른 물체(흰 테이프 등)를 컵으로 잡기도 했다. 그래서 컵 위치는 사람이 마우스로 정하고(mm로 저장),
        엔진은 그 위치를 캘리브레이션으로 화면 좌표로 바꿔 홀컵으로 쓴다.

        - 직접 지정한 홀컵이 하나라도 있으면 자동으로 찾은 홀컵은 홀컵으로 쓰지 않는다 (hole = None).
          자동으로 찾은 물체 자체는 그대로 둔다 -> 그 자리에서 나온 후보를 공으로 보지 않는 '걸러내기'는 계속된다.
        - 컵 반경은 hole.cup_radius_mm(기본 54mm). 그 컵을 자동 찾기도 색으로 찾았다면(흰 컵) 그 면적을
          컵 면적으로 쓴다 (컵에 붙은 공 판정이 '기억한 컵 면적'을 기준으로 하기 때문). 못 찾았으면 0.
        - 매 프레임 불리지만, 고정 물체 목록·캘리브레이션·홀컵 목록이 그대로면 아무것도 하지 않는다.
        """
        calibrated = self.calibration.is_calibrated()
        key = (id(self.static_objects), id(self.calibration.matrix) if calibrated else None, self._manual_holes_version)
        if not force and key == self._manual_holes_key:
            return
        self._manual_holes_key = key
        base = [obj for obj in self.static_objects.objects if not obj.manual]
        if not self.manual_holes_mm:
            self.static_objects.objects = base
            return
        cup_radius_mm = float(self.hole_settings.get("cup_radius_mm", DEFAULT_HOLE_SETTINGS["cup_radius_mm"]))
        made = []
        if calibrated:
            for x_mm, y_mm in self.manual_holes_mm:
                center = self.calibration.real_to_pixel(x_mm, y_mm)
                radius = self.calibration.mm_radius_to_px(center, cup_radius_mm) if center is not None else None
                if not radius:
                    continue
                made.append(
                    StaticObject(
                        x=float(center[0]), y=float(center[1]), radius=float(radius) + RADIUS_MARGIN_PX,
                        area=0.0, x_mm=x_mm, y_mm=y_mm, manual=True,
                    )
                )
            number_by_position(made)
        for obj in base:
            obj.hole = None  # 자동으로 찾은 홀컵은 쓰지 않는다 (걸러내기용 고정 물체로만 남긴다)
        for hole in made:
            near = [obj for obj in base if math.hypot(obj.x - hole.x, obj.y - hole.y) <= hole.radius * MANUAL_HOLE_MATCH_RATIO]
            if near:
                hole.area = max(obj.area for obj in near)
        self.static_objects.objects = base + made

    def hole_positions_mm(self) -> list[tuple[float, float]]:
        """직접 지정한 홀컵 위치(mm) 목록 (복사본)."""
        return list(self.manual_holes_mm)

    def nearest_manual_hole(self, x_mm: float, y_mm: float, max_distance_mm: float) -> int | None:
        """(x_mm, y_mm)에서 max_distance_mm 안에 있는 가장 가까운 직접 지정 홀컵의 순번 (없으면 None)."""
        best, best_distance = None, max_distance_mm
        for index, (hx, hy) in enumerate(self.manual_holes_mm):
            distance = math.hypot(hx - x_mm, hy - y_mm)
            if distance <= best_distance:
                best, best_distance = index, distance
        return best

    def set_manual_holes(self, points) -> None:
        """37단계: 홀컵 목록을 한 번에 바꾸고 저장한다 (홀컵 지정 모드의 '적용')."""
        self.manual_holes_mm = [(float(x), float(y)) for x, y in points]
        logger.info("홀컵 %d개 저장", len(self.manual_holes_mm))
        self._save_manual_holes()

    def add_manual_hole(self, x_mm: float, y_mm: float) -> None:
        """홀컵을 하나 추가한다 (홀컵 지정 모드에서 빈 곳 클릭)."""
        self.manual_holes_mm.append((float(x_mm), float(y_mm)))
        logger.info("홀컵 추가: (%.0f, %.0f)mm - 지금 %d개", x_mm, y_mm, len(self.manual_holes_mm))
        self._save_manual_holes()

    def move_manual_hole(self, index: int, x_mm: float, y_mm: float) -> None:
        """홀컵을 옮긴다 (홀컵 지정 모드에서 끌어서 놓기)."""
        if not 0 <= index < len(self.manual_holes_mm):
            return
        self.manual_holes_mm[index] = (float(x_mm), float(y_mm))
        logger.info("홀컵 옮김: (%.0f, %.0f)mm", x_mm, y_mm)
        self._save_manual_holes()

    def remove_manual_hole(self, index: int) -> None:
        """홀컵을 지운다 (홀컵 지정 모드에서 오른쪽 클릭)."""
        if not 0 <= index < len(self.manual_holes_mm):
            return
        x_mm, y_mm = self.manual_holes_mm.pop(index)
        logger.info("홀컵 지움: (%.0f, %.0f)mm - 지금 %d개", x_mm, y_mm, len(self.manual_holes_mm))
        self._save_manual_holes()

    def _save_manual_holes(self) -> None:
        """홀컵 목록을 현장 파일(hole.positions_mm)에 저장하고 화면 좌표 홀컵을 다시 만든다."""
        settings = load_settings()
        hole = settings.setdefault("hole", {})
        hole["positions_mm"] = [[round(x, 1), round(y, 1)] for x, y in self.manual_holes_mm]
        save_settings(settings)
        self.hole_settings["positions_mm"] = hole["positions_mm"]
        self._manual_holes_version += 1
        self._sync_manual_holes()
        self.changed.emit()

    # ------------------------------------------------------------------
    # 31단계: 화면 회전 (퍼팅을 화면 왼쪽에서 하도록 180도 돌리기)
    # ------------------------------------------------------------------
    def set_rotation(self, degrees: int) -> bool:
        """화면 회전(camera.rotate)을 바꾸고 저장한다. 바뀌었으면 True.

        180도로 돌리면 화면의 왼쪽 위가 오른쪽 아래가 된다. 그래서 mm로 저장해 둔 위치들도 함께 옮긴다:
          - 시작 구역(auto.start_zone), 직접 지정한 홀컵(hole.positions_mm): (x, y) -> (매트 가로 - x, 매트 세로 - y)
          - 매트에 맞춰 확대의 모서리(camera.mat_fit_corners, 화면 비율): (x, y) -> (1 - x, 1 - y)
          - 캘리브레이션 모서리(px): 화면 가운데를 중심으로 돌려서 다시 저장한다 (아래 설명). 고정 물체는 다시 모은다.
        회전은 렌즈 조건(lens_signature)에도 들어 있어서, 캘리브레이션이 없던 경우 등은 자동으로 '다시 해야 함'이 된다.
        180도 차이가 아닌 회전(90/270도)은 위치를 옮기지 않는다 (매트 가로·세로가 바뀌어 맞출 수 없음 -> 다시 캘리브레이션).
        """
        degrees = int(degrees) % 360
        old = self.preprocessor.rotate
        if degrees == old:
            return False
        self.marker.cancel(PROCESSING_CHANGED)  # 진행 중인 마커 캘리브레이션은 더 쓸 수 없다
        flip = (degrees - old) % 360 == 180
        settings = load_settings()
        camera = settings.setdefault("camera", {})
        camera["rotate"] = degrees
        pre = self.preprocessor
        corners = pre.mat_fit_corners
        if flip and corners is not None:
            corners = [[1.0 - x, 1.0 - y] for x, y in corners]
            camera["mat_fit_corners"] = corners
        if flip:
            width_mm = float(self.calibration.mat_width_mm)
            height_mm = float(self.calibration.mat_height_mm)
            if self.auto.start_zone is not None:
                zx, zy = self.auto.start_zone
                self.auto.start_zone = (width_mm - zx, height_mm - zy)
                settings["auto"] = {**(settings.get("auto") or {}), **self.auto.to_settings()}
            if self.manual_holes_mm:
                self.manual_holes_mm = [(width_mm - x, height_mm - y) for x, y in self.manual_holes_mm]
                points = [[round(x, 1), round(y, 1)] for x, y in self.manual_holes_mm]
                settings.setdefault("hole", {})["positions_mm"] = points
                self.hole_settings["positions_mm"] = points
                self._manual_holes_version += 1
        save_settings(settings)
        pre.rotate = degrees
        pre.set_lens(pre.undistort_k1, pre.undistort_k2, pre.fit_to_mat, corners)

        # 180도 회전이면 캘리브레이션 모서리도 그대로 돌려서 쓸 수 있다: 렌즈 보정은 화면 가운데를 중심으로
        # 대칭이라, 회전한 뒤 보정한 화면 = 보정한 화면을 180도 돌린 것과 같다. 픽셀 (x, y) -> (폭-1-x, 높이-1-y).
        # 돌리면 왼쪽 위 모서리가 오른쪽 아래로 가므로 순서도 바꾼다 (새 좌상 = 예전 우하 ...).
        # 그래서 회전 뒤에 캘리브레이션을 다시 하지 않아도 된다 (고정 물체는 _save_calibration이 다시 모은다).
        moved_calibration = False
        if flip and self.calibration.is_calibrated() and self.frame_size and len(self.calibration.corners) == 4:
            width, height = self.frame_size
            old_corners = list(self.calibration.corners)
            turned = [(width - 1 - x, height - 1 - y) for x, y in old_corners]
            self.calibration.set_corners([turned[2], turned[3], turned[0], turned[1]], exact=True)
            self._save_calibration()
            moved_calibration = True
        logger.info(
            "화면 회전 %d도 -> %d도%s%s",
            old,
            degrees,
            " (시작 구역·홀컵 위치도 함께 옮김)" if flip else "",
            " - 캘리브레이션 모서리도 함께 돌렸습니다" if moved_calibration else " - 캘리브레이션을 다시 해야 합니다",
        )
        self.auto_changed.emit()
        self.changed.emit()
        return True

    def hole_list(self) -> list[dict]:
        """홀컵 목록 [{id, x_mm, y_mm}] (프로토콜 HELLO.holes·LAYOUT용, 홀 번호 순서).

        40단계: 직접 지정한 홀컵(hole.positions_mm)이 있으면 저장된 mm 값으로 바로 만든다.
        예전에는 카메라 사진을 한 장 처리한 뒤에야 홀컵 목록이 만들어져서, 엔진이 켜진 직후(약 1초 안)에
        접속한 앱은 빈 목록 []을 받았다. 번호 규칙은 홀인 판정(_sync_manual_holes)과 같은 hole_numbers_mm.
        직접 지정한 홀컵이 없으면 예전처럼 자동으로 찾은 고정 물체에서 만든다 (캘리브레이션 전이면 mm는 null).
        """
        if self.manual_holes_mm:
            numbers = hole_numbers_mm(self.manual_holes_mm)
            holes = [
                {"id": number, "x_mm": round(x, 1), "y_mm": round(y, 1)}
                for number, (x, y) in zip(numbers, self.manual_holes_mm)
            ]
            return sorted(holes, key=lambda hole: hole["id"])
        result = []
        for hole in self.static_objects.holes():
            mm = self.calibration.pixel_to_real(hole.x, hole.y)
            result.append({
                "id": hole.hole,
                "x_mm": round(mm[0], 1) if mm else None,
                "y_mm": round(mm[1], 1) if mm else None,
            })
        return result

    def _validate_static_objects(self) -> None:
        """저장된 고정 물체가 지금 처리 조건(프레임 크기·k1)에서 모은 것인지 확인한다.

        다르면(해상도·왜곡 보정이 바뀜) 화면 좌표가 맞지 않으므로 쓰지 않는다 (파일의 값은 남겨 둔다:
        조건을 되돌리면 다시 쓸 수 있게).
        """
        saved = self._saved_static_objects
        valid = saved.matches_processing(
            self.frame_size, self.preprocessor.undistort_k1, self.preprocessor.lens_signature
        )
        if valid:
            if self.static_objects is not saved:
                self.static_objects = saved
                logger.info("저장된 고정 물체 %d개를 다시 사용합니다", len(saved.objects))
            return
        if saved.objects and self.static_objects.objects:
            logger.warning(
                "처리 조건(해상도/왜곡 보정)이 바뀌어 저장된 고정 물체 %d개를 쓰지 않습니다 - "
                "'고정 물체 다시 찾기'를 하세요",
                len(saved.objects),
            )
        self.static_objects = StaticObjectMap(rim_accept_ratio=self.static_config["rim_accept_ratio"])

    def forget_static_at(self, x: float, y: float) -> int:
        """(x, y)에 있는 고정 물체 중 홀컵이 아닌 것을 지운다. 지운 개수를 돌려준다.

        사용자가 색 잡기에서 공을 클릭했다면 그 자리에는 공이 있다는 확실한 표시다. 그 자리가
        고정 물체로 기억돼 있으면(예: 공을 둔 채 '고정 물체 다시 찾기'를 눌렀던 경우) 공을 영영
        못 찾으므로 지운다. 홀컵은 공보다 확실히 커서 공과 헷갈릴 일이 없으니 지우지 않는다.
        """
        keep = []
        removed = []
        for obj in self.static_objects.objects:
            if obj.hole is None and math.hypot(x - obj.x, y - obj.y) <= obj.radius + 5:
                removed.append(obj)
            else:
                keep.append(obj)
        if not removed:
            return 0
        self.static_objects.objects = keep
        self._saved_static_objects = self.static_objects
        settings = load_settings()
        settings["static_objects"] = self.static_objects.to_settings()
        save_settings(settings)
        for obj in removed:
            logger.info(
                "공을 클릭한 자리의 고정 물체를 지움 - 위치 (%.0f, %.0f)px, 면적 %.0fpx² (공을 고정 물체로 잘못 기억했던 것)",
                obj.x,
                obj.y,
                obj.area,
            )
        self.changed.emit()
        return len(removed)

    @property
    def static_scan_active(self) -> bool:
        """고정 물체를 모으는 중인지 (화면 안내용)."""
        return self.static_collector.active

    def clear_static_objects(self) -> int:
        """37단계: 자동으로 모은 고정 물체를 모두 지우고 저장한다 (직접 지정한 홀컵은 그대로). 지운 개수를 돌려준다.

        설정 메뉴 '고정 물체 모두 지우기 (홀컵 제외)'. 직접 지정한 홀컵은 hole.positions_mm에 따로 있어서 영향이 없다.
        """
        if self.static_collector.active:
            self._cancel_static_scan("모두 지우기")
        removed = len([obj for obj in self.static_objects.objects if not obj.manual])
        empty = StaticObjectMap(
            [], self.frame_size, self.preprocessor.undistort_k1,
            self.static_config["rim_accept_ratio"], self.preprocessor.lens_signature,
        )
        self.static_objects = empty
        self._saved_static_objects = empty
        settings = load_settings()
        settings["static_objects"] = empty.to_settings()
        save_settings(settings)
        self._sync_manual_holes(force=True)
        logger.info("고정 물체 %d개를 지웠습니다 (직접 지정한 홀컵은 그대로)", removed)
        self.changed.emit()
        return removed

    def rescan_static_objects(self) -> bool:
        """'고정 물체 다시 찾기' 버튼: 공을 치운 상태에서 고정 물체를 다시 모은다.

        추적 대기·추적 중에는 할 수 없다 (False). 이 수집은 공 크기 덩어리도 모두 기억하므로
        반드시 공을 매트에서 치우고 눌러야 한다 (시작점이 등록돼 있으면 그 자리는 뺀다).
        """
        if self.tracker.state in (TrackerState.ARMED, TrackerState.TRACKING) or self.marker.active:
            return False
        return self.start_static_scan(SCAN_MANUAL, now=self._clock_hint)

    def start_static_scan(self, kind: str, now: float | None = None) -> bool:
        """고정 물체 수집을 시작한다 (scan_duration초 뒤 자동으로 끝나고 저장된다)."""
        if not self.static_config.get("enabled", True):
            return False
        if kind == SCAN_AUTO and not self.static_config.get("auto_scan", True):
            return False  # 37단계: 자동 수집 꺼짐 (설정 메뉴의 수동 수집만)
        if now is None:
            now = time.time()
        exclude = [self.tracker.start_position] if self.tracker.start_position is not None else []
        self.static_collector.start(now, kind, exclude)
        logger.info(
            "고정 물체 수집 시작 (%s, %.1f초)%s",
            "수동" if kind == SCAN_MANUAL else "자동",
            self.static_collector.duration,
            " - 시작점의 공은 뺍니다" if exclude else "",
        )
        self.static_scan_changed.emit(True)
        return True

    def _cancel_static_scan(self, why: str) -> None:
        self.static_collector.cancel()
        logger.info("고정 물체 수집 취소 (%s) - 이전 목록을 그대로 씁니다", why)
        self.static_scan_changed.emit(False)

    def _feed_static_scan(self, frame, now: float) -> None:
        """수집 중이면 이번 프레임의 화면 전체 덩어리를 넣고, 시간이 다 되면 결과를 저장한다."""
        collector = self.static_collector
        if not collector.active:
            return
        calibrated = self.calibration.is_calibrated()
        expected_fn = self._expected_ball_area if calibrated else None
        blobs = self.detector.find_blobs(frame, expected_fn)
        center_area = None
        if calibrated and self.frame_size is not None:
            center_area = self._expected_ball_area(self.frame_size[0] / 2, self.frame_size[1] / 2)
        min_area = center_area * MIN_OBJECT_AREA_RATIO if center_area else MIN_OBJECT_AREA_PX
        inside = self.calibration.is_inside if self.calibration.filter_outside_mat else None
        collector.feed(blobs, now, min_area, inside)
        if collector.done(now):
            self._finish_static_scan()

    def _finish_static_scan(self) -> None:
        objects = self.static_collector.finish(self._ball_radius_px)
        if objects is None:
            logger.warning("고정 물체 수집 실패 - 수집 중 받은 프레임이 너무 적습니다 (이전 목록 유지)")
            self.static_scan_changed.emit(False)
            return
        calibrated = self.calibration.is_calibrated()
        if calibrated:
            # 공보다 훨씬 큰 덩어리(사람 신발 등)는 기억하지 않는다 (static.max_area_ratio 설명 참고)
            max_ratio = float(self.static_config["max_area_ratio"])
            kept = []
            for obj in objects:
                expected = self._expected_ball_area(obj.x, obj.y)
                if expected and obj.area > expected * max_ratio:
                    logger.info(
                        "  고정 물체에서 뺌: 위치 (%.0f, %.0f)px, 면적 %.0fpx² (공 예상 면적의 x%.1f > x%.1f, 신발 등 큰 물체)",
                        obj.x,
                        obj.y,
                        obj.area,
                        obj.area / expected,
                        max_ratio,
                    )
                else:
                    kept.append(obj)
            objects = kept
        number_holes(
            objects,
            self._expected_ball_area if calibrated else (lambda _x, _y: None),
            self.calibration.pixel_to_real,
            float(self.hole_settings["min_area_ratio"]),
        )
        new_map = StaticObjectMap(
            objects,
            self.frame_size,
            self.preprocessor.undistort_k1,
            self.static_config["rim_accept_ratio"],
            self.preprocessor.lens_signature,
        )
        self.static_objects = new_map
        self._saved_static_objects = new_map
        settings = load_settings()
        settings["static_objects"] = new_map.to_settings()
        save_settings(settings)
        # 31단계: 직접 지정한 홀컵이 있으면 자동으로 찾은 홀컵 대신 그것을 쓴다 (아래 로그·화면 안내도 그 기준)
        self._sync_manual_holes()

        holes = new_map.holes()
        logger.info("고정 물체 수집 완료 - %d개 (그중 홀컵 %d개)", len(objects), len(holes))
        for obj in objects:
            expected = self._expected_ball_area(obj.x, obj.y) if calibrated else None
            logger.info(
                "  고정 물체%s: 위치 (%.0f, %.0f)px%s, 반경 %.1fpx, 면적 %.0fpx²%s",
                f" (홀 {obj.hole}번)" if obj.hole is not None else "",
                obj.x,
                obj.y,
                f" = ({obj.x_mm:.0f}, {obj.y_mm:.0f})mm" if obj.x_mm is not None else "",
                obj.radius,
                obj.area,
                f" (공 예상 면적의 x{obj.area / expected:.2f})" if expected else "",
            )
        # changed(화면 전체 갱신)를 먼저 보내야, 그 뒤 static_scan_changed가 띄우는 "고정 물체 N개"
        # 안내가 상태 배지 갱신에 바로 덮이지 않는다.
        self.changed.emit()
        self.static_scan_changed.emit(False)

    # ------------------------------------------------------------------
    # 설정 다시 불러오기
    # ------------------------------------------------------------------
    def reload_detector(self) -> None:
        """검출 설정(프로필)이 바뀌었을 때 검출기를 새로 만든다."""
        self.detector = BallDetector()
        self.detector.debug_enabled = self.detection_debug

    def reload_settings(self) -> None:
        """프로필·매트 설정이 바뀌었을 때 검출기와 캘리브레이션을 새로 불러온다."""
        self.marker.cancel(PROCESSING_CHANGED)  # 진행 중인 마커 캘리브레이션은 더 쓸 수 없다
        self.reload_detector()
        # 검색 영역 설정도 다시 읽는다 (search.enabled 등)
        self.search = SearchPlanner(load_settings().get("search"))
        self._load_size_settings()
        self.auto = AutoFlow(load_settings().get("auto"))
        # 핸들러는 항상 engine.calibration을 통해 접근하므로 따로 맞출 필요가 없다.
        self.calibration = Calibration()
        # 다시 불러온 캘리브레이션도 지금 처리 조건(프레임 크기·k1)에 맞는지 확인한다.
        self._validate_calibration()
        # 매트 크기가 바뀌었을 수 있으니 찍어 둔 모양과 비율이 맞는지 다시 본다 (오타 경고)
        self._update_calibration_notice()


def _roi_ratio(roi, frame_size) -> float:
    """검색 영역 넓이가 화면 넓이의 몇 배인지 (전체 검색 = 1.0). 로그의 '검색 영역 평균' 계산용."""
    if roi is None or not frame_size:
        return 1.0
    total = frame_size[0] * frame_size[1]
    return (roi[2] * roi[3]) / total if total else 1.0


def _is_positive_number(value) -> bool:
    """0보다 큰 JSON 숫자인지 (True/False는 파이썬에서 int지만 숫자로 보지 않는다)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


def _parse_points_mm(value) -> list[tuple[float, float]]:
    """설정의 [[x, y], ...] 목록을 읽는다. 형식이 틀린 항목은 건너뛴다."""
    points = []
    if not isinstance(value, (list, tuple)):
        return points
    for item in value:
        if (
            isinstance(item, (list, tuple))
            and len(item) == 2
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in item)
        ):
            points.append((float(item[0]), float(item[1])))
    return points


def _ball_area_scale(ball: dict) -> float:
    """설정의 공 크기 보정 배율 (숫자가 아니거나 0 이하면 1.0)."""
    value = ball.get("area_scale", 1.0)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return 1.0
    return float(value)


def _segment_hits_circle(start, end, center, radius: float) -> float | None:
    """42단계: 선분 start→end가 원(center, radius)을 지나면 start에서 원에 가장 가까운 점까지의 거리, 아니면 None.

    (모두 같은 단위, 예: mm) 선분 위에서 원 중심에 가장 가까운 점을 구해 그 거리가 반경 이하인지 본다.
    """
    dx, dy = end[0] - start[0], end[1] - start[1]
    length_sq = dx * dx + dy * dy
    if length_sq <= 0:
        return None
    t = ((center[0] - start[0]) * dx + (center[1] - start[1]) * dy) / length_sq
    t = min(1.0, max(0.0, t))
    nearest = (start[0] + dx * t, start[1] + dy * t)
    if math.hypot(nearest[0] - center[0], nearest[1] - center[1]) > radius:
        return None
    return t * math.sqrt(length_sq)


def _mm_text(point) -> str:
    """로그용 mm 좌표 글자."""
    return "-" if point is None else f"({point[0]:.0f}, {point[1]:.0f})mm"
