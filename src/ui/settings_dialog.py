"""
설정 다이얼로그: 검출 프로필 관리 + 매트 크기/필터 설정.

HSV 슬라이더로 실시간 튜닝하는 TuningDialog와 달리, 이 다이얼로그는
- 검출 프로필 목록 관리(선택·추가·삭제·이름 변경)
- 매트 실제 크기(mat_width_mm/mat_height_mm)
- 매트 밖 필터(filter_outside_mat) on/off
- 앱 통신(TCP 서버) 사용 여부와 포트
- 렌즈 왜곡 보정(k1) 슬라이더 + 격자선·검출 디버그 표시 (22단계)
- 왜곡 자동 맞추기(k1·k2) + k2 슬라이더 + 매트에 맞춰 확대 (30단계)
- 화면 180도 회전 (31단계, 바로 저장)
- 검출 색 여러 개 함께 쓰기(목록 체크박스) · 지운 기본 프로필 기억 (35단계)
- 음성 안내: 켬/끔, 상황별, 소리 크기, 들어 보기 (38단계, 바로 저장)
같은 '폼' 형태의 설정을 다룬다. 실시간 카메라 미리보기는 필요 없다.

프로필 목록 조작(선택·추가·삭제·이름 변경)은 클릭하는 즉시
config/settings.json에 저장된다. 매트 설정은 '매트 설정 저장' 버튼을
눌러야 저장된다. 렌즈 왜곡 보정은 슬라이더를 움직이면 메인 화면 카메라 영상에
바로 반영되고(미리보기), '저장'을 눌러야 settings.json에 저장된다. '취소'를 누르거나
저장하지 않고 창을 닫으면 이전 값으로 되돌린다. 뭔가 저장될 때마다 settings_changed 시그널을 보내서,
메인 창이 검출기(BallDetector)·캘리브레이션(Calibration)을 새로
불러오게 한다.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from src.calibration import (
    DEFAULT_FILTER_OUTSIDE_MAT,
    DEFAULT_AUTO_DETECT,
    DEFAULT_MAT_HEIGHT_MM,
    DEFAULT_MAT_WIDTH_MM,
    MAT_HEIGHT_RANGE_MM,
    MAT_WIDTH_RANGE_MM,
    Calibration,
)
from src.config import load_settings, save_settings
from src.detector import (
    detect_profile_keys,
    profiles_from_settings,
    DEFAULT_DETECTION_SETTINGS,
    DEFAULT_MAX_AREA,
    DEFAULT_MIN_AREA,
    DEFAULT_MIN_CIRCULARITY,
)
from src.lens import DEFAULT_UNDISTORT_K1, DEFAULT_UNDISTORT_K2, parse_fit_corners
from src.protocol_server import DEFAULT_ENABLED, DEFAULT_PORT
from src.voice import voice_settings

PROFILE_KEY_ROLE = Qt.UserRole

# 렌즈 왜곡 보정 슬라이더: 정수 슬라이더 값 / 1000 = k (0.001 단위).
# 30단계: 자동 맞추기가 찾은 값(예: k1 -0.702)이 반올림되지 않게 0.01 -> 0.001 단위로 바꿨다.
# 22단계에는 k1 하나만 써서 약 -0.59보다 작으면 화면 끝이 접혔지만, k2(+)를 함께 쓰면 k1이 더 작아도
# 접히지 않는다 (현장 자동 맞추기 결과 k1 -0.70, k2 +0.43). 그래서 범위를 넓혔다.
# 38단계: 음성 안내 상황별 체크박스 (설정 키, 글자)
VOICE_EVENT_LABELS = (
    ("ready", "준비 완료 - \"공이 준비되었습니다. 퍼팅하세요.\""),
    ("tracking", "추적 시작 - \"볼 추적을 합니다.\""),
    ("result", "결과 - 홀인 번호 / 정지 거리 / 매트 밖"),
)
# 37단계: 설정창 기본 높이(px). 화면이 이보다 작으면 화면 높이에 맞춘다 (_fitting_height)
SETTINGS_DIALOG_HEIGHT = 860
# 화면 위아래(작업 표시줄·창 제목줄)에 남길 여유(px)
SCREEN_MARGIN_PX = 80
K_SLIDER_STEPS_PER_UNIT = 1000
# 33단계: 시작 구역 지름 입력 범위(mm)
ZONE_DIAMETER_MIN_MM = 60
ZONE_DIAMETER_MAX_MM = 1000
K1_SLIDER_MIN = -1500
K1_SLIDER_MAX = 500
K2_SLIDER_MIN = -1000
K2_SLIDER_MAX = 2000


class SettingsDialog(QDialog):
    """검출 프로필 관리 + 매트 설정 화면."""

    # 프로필/매트 설정이 저장돼서 메인 창이 detector·calibration을 다시 불러와야 할 때
    settings_changed = Signal()
    # 앱 통신(TCP 서버) 설정이 저장됐을 때. 서버를 다시 시작해야 하므로 별도 시그널로 뺐다
    # (프로필을 클릭할 때마다 서버가 재시작되면 앱 접속이 끊기기 때문).
    protocol_settings_changed = Signal()
    # 렌즈 값을 바꿨을 때 (미리보기용, 아직 저장 안 됨).
    # 값 = {"k1", "k2", "fit_to_mat", "mat_fit_corners"} (30단계: k1 하나 -> 렌즈 값 묶음)
    lens_preview = Signal(dict)
    # 슬라이더를 놓았거나 저장·취소함 (엔진이 미뤄 둔 '처리 조건 바뀜' 로그를 한 번만 남긴다)
    lens_preview_finished = Signal()
    # 30단계: '왜곡 자동 맞추기' 버튼. 메인 창이 엔진에 맡기고 결과를 show_autofit_result()로 돌려준다
    lens_autofit_requested = Signal()
    # 38단계: 음성 안내 설정을 바꿨을 때 (바꾼 값만 담은 dict: enabled / events / volume)
    voice_changed = Signal(dict)
    # 38단계: '들어 보기' 버튼
    voice_test_requested = Signal()
    # 31단계: '화면 180도 회전' 체크박스. 값 = 회전 각도(0 또는 180). 메인 창이 엔진에 맡겨 바로 저장한다
    rotation_requested = Signal(int)
    # 카메라 화면에 가로·세로 격자선을 그릴지 (직선이 곧은지 보기 쉽게)
    grid_toggled = Signal(bool)
    # 검출된 덩어리의 면적·지름을 카메라 화면에 글자로 보여줄지 (min_area/max_area 맞출 때)
    detection_debug_toggled = Signal(bool)
    # 26단계: '자동 흐름' 체크박스를 바꿨을 때 (켬/끔)
    auto_toggled = Signal(bool)
    # 33단계: '시작 구역 지름(mm)'을 바꿨을 때. 값 = 지름(mm)
    zone_size_changed = Signal(int)
    # 27단계: '카메라 화면에 궤적 표시' 체크박스를 바꿨을 때
    trajectory_toggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("설정")
        # 37단계: 화면이 작으면 창이 화면 밖으로 나가지 않게 높이를 줄인다 (내용은 스크롤로 본다)
        self.resize(480, _fitting_height(SETTINGS_DIALOG_HEIGHT))
        # settings.json에 저장돼 있는 렌즈 값 (취소할 때 이 값으로 되돌린다)
        self._saved_lens: dict = _lens_dict(DEFAULT_UNDISTORT_K1, DEFAULT_UNDISTORT_K2, False, None)
        # 매트에 맞춰 확대에 쓸 매트 네 모서리 (자동 맞추기가 찾거나 저장돼 있던 것, 원본 대비 비율)
        self._fit_corners: list | None = None

        self._profiles: dict = {}
        self._active_profile_key: str = DEFAULT_DETECTION_SETTINGS["active_profile"]
        # 35단계: 공 인식에 함께 쓰는 검출 색(체크한 프로필), 지운 프로필(기본 프로필이 다시 생기지 않게)
        self._detect_keys: list[str] = []
        self._deleted: list[str] = []

        # 37단계: 내용이 화면보다 길어서 아래(저장·닫기 등)가 안 보였다 -> 내용은 스크롤 영역 안에 넣고,
        # '닫기' 버튼만 스크롤 밖 맨 아래에 고정한다.
        outer = QVBoxLayout(self)
        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("settings_scroll")
        self.scroll_area.setWidgetResizable(True)  # 창 폭에 맞춰 내용 폭이 늘어나게
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("settings_content")
        layout = QVBoxLayout(content)
        layout.addLayout(self._build_profile_section())
        layout.addLayout(self._build_mat_section())
        layout.addLayout(self._build_protocol_section())
        layout.addLayout(self._build_lens_section())
        layout.addLayout(self._build_voice_section())
        layout.addStretch(1)
        self.scroll_area.setWidget(content)
        outer.addWidget(self.scroll_area, 1)

        close_button = QPushButton("닫기")
        close_button.clicked.connect(self.close)
        outer.addWidget(close_button)

        self.reload_from_settings()

    # ------------------------------------------------------------------
    # 화면 구성
    # ------------------------------------------------------------------
    def _build_profile_section(self) -> QVBoxLayout:
        layout = QVBoxLayout()

        title = QLabel("<b>검출 프로필</b>")
        layout.addWidget(title)

        self.active_profile_label = QLabel("현재 활성 프로필: -")
        layout.addWidget(self.active_profile_label)

        self.profile_list = QListWidget()
        self.profile_list.itemClicked.connect(self._on_profile_clicked)
        self.profile_list.itemChanged.connect(self._on_profile_check_changed)
        layout.addWidget(self.profile_list)

        button_row = QHBoxLayout()
        add_button = QPushButton("추가")
        add_button.clicked.connect(self._on_add_profile)
        rename_button = QPushButton("이름 변경")
        rename_button.clicked.connect(self._on_rename_profile)
        delete_button = QPushButton("삭제")
        delete_button.clicked.connect(self._on_delete_profile)
        for button in (add_button, rename_button, delete_button):
            button_row.addWidget(button)
        layout.addLayout(button_row)

        hint = QLabel(
            "목록에서 클릭하면 바로 활성 프로필로 전환됩니다. "
            "체크한 색은 모두 함께 공으로 인식합니다 (예: 흰 공 + 빨강 + 분홍)."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)

        return layout

    def _build_mat_section(self) -> QVBoxLayout:
        layout = QVBoxLayout()

        title = QLabel("<b>매트 설정</b>")
        layout.addWidget(title)

        size_row = QHBoxLayout()
        size_row.addWidget(QLabel("가로(mm):"))
        self.mat_width_input = QSpinBox()
        # 오타(예: 1000을 10000으로)를 줄이려고 현실적인 범위로 제한한다 (가로 500~10000mm)
        self.mat_width_input.setRange(*MAT_WIDTH_RANGE_MM)
        size_row.addWidget(self.mat_width_input)
        size_row.addWidget(QLabel("세로(mm):"))
        self.mat_height_input = QSpinBox()
        self.mat_height_input.setRange(*MAT_HEIGHT_RANGE_MM)  # 세로 300~5000mm
        size_row.addWidget(self.mat_height_input)
        layout.addLayout(size_row)

        self.filter_checkbox = QCheckBox("매트 영역 밖에서 검출된 공은 무시")
        layout.addWidget(self.filter_checkbox)

        # 23단계: 녹색 매트 자동 검출은 매트 모양에 따라 틀릴 수 있어 기본은 꺼 둔다.
        # 켜도 결과를 바로 저장하지 않고 화면에 '제안'으로만 보여준다.
        self.auto_detect_checkbox = QCheckBox("캘리브레이션 때 녹색 매트 자동 검출 제안 보기")
        layout.addWidget(self.auto_detect_checkbox)

        save_button = QPushButton("매트 설정 저장")
        save_button.setObjectName("primary")
        save_button.clicked.connect(self._on_save_mat_settings)
        layout.addWidget(save_button)

        return layout

    def _build_protocol_section(self) -> QVBoxLayout:
        layout = QVBoxLayout()

        title = QLabel("<b>앱 통신 설정</b>")
        layout.addWidget(title)

        self.protocol_enabled_checkbox = QCheckBox("앱(Flutter)과 통신 사용")
        layout.addWidget(self.protocol_enabled_checkbox)

        port_row = QHBoxLayout()
        port_row.addWidget(QLabel("포트:"))
        self.protocol_port_input = QSpinBox()
        # 1024 미만은 시스템 예약 포트라 쓰지 않는다
        self.protocol_port_input.setRange(1024, 65535)
        port_row.addWidget(self.protocol_port_input)
        port_row.addStretch(1)
        layout.addLayout(port_row)

        save_button = QPushButton("앱 통신 설정 저장")
        save_button.setObjectName("primary")
        save_button.clicked.connect(self._on_save_protocol_settings)
        layout.addWidget(save_button)

        hint = QLabel("저장하면 통신 서버가 바로 다시 시작되고, 접속 중인 앱은 연결이 끊깁니다.")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        return layout

    def _build_lens_section(self) -> QVBoxLayout:
        layout = QVBoxLayout()
        layout.setSpacing(8)

        title = QLabel("렌즈 왜곡 보정")
        title.setObjectName("section")
        layout.addWidget(title)

        hint = QLabel(
            "매트 위를 비우고 '왜곡 자동 맞추기'를 누르면 매트 테두리가 곧게 펴지는 값을 찾습니다. "
            "결과를 화면에서 확인하고 '저장'을 누르세요. 슬라이더로 손으로 다듬을 수도 있습니다."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)

        # 31단계: 화면 180도 회전 (퍼팅을 화면 왼쪽에서 하도록). 바꾸면 바로 저장되고 캘리브레이션을 다시 해야 한다
        self.rotate_checkbox = QCheckBox("화면 180도 회전 (퍼팅을 화면 왼쪽에서)")
        self.rotate_checkbox.toggled.connect(lambda checked: self.rotation_requested.emit(180 if checked else 0))
        layout.addWidget(self.rotate_checkbox)

        # 30단계: 왜곡 자동 맞추기
        self.autofit_button = QPushButton("왜곡 자동 맞추기 (매트 테두리)")
        self.autofit_button.clicked.connect(self.lens_autofit_requested.emit)
        layout.addWidget(self.autofit_button)
        self.autofit_result_label = QLabel("")
        self.autofit_result_label.setWordWrap(True)
        layout.addWidget(self.autofit_result_label)

        # k1 슬라이더 (가운데가 부풀어 보이는 정도)
        self.k1_slider, self.k1_value_label = self._add_k_slider(layout, K1_SLIDER_MIN, K1_SLIDER_MAX, "k1")
        # k2 슬라이더 (가장자리로 갈수록 휘는 정도, 30단계)
        self.k2_slider, self.k2_value_label = self._add_k_slider(layout, K2_SLIDER_MIN, K2_SLIDER_MAX, "k2")

        # 30단계: 매트에 맞춰 확대. 자동 맞추기로 매트 모서리를 찾아야 켤 수 있다
        self.fit_checkbox = QCheckBox("매트에 맞춰 확대 (매트가 화면을 꽉 채움)")
        self.fit_checkbox.setEnabled(False)
        self.fit_checkbox.toggled.connect(lambda _checked: self._emit_lens_preview(finished=True))
        layout.addWidget(self.fit_checkbox)

        self.grid_checkbox = QCheckBox("카메라 화면에 격자선 표시")
        self.grid_checkbox.toggled.connect(self.grid_toggled.emit)
        layout.addWidget(self.grid_checkbox)

        # 27단계: 카메라 화면(과 전체 보기)에 궤적을 직접 그릴지. 바로 적용되고 ui.show_trajectory에 저장된다
        self.trajectory_checkbox = QCheckBox("카메라 화면에 궤적 표시")
        self.trajectory_checkbox.setChecked(True)
        self.trajectory_checkbox.toggled.connect(self.trajectory_toggled.emit)
        layout.addWidget(self.trajectory_checkbox)

        self.debug_checkbox = QCheckBox("검출 디버그 표시 (면적·비율·고정 물체·검색 영역)")
        self.debug_checkbox.toggled.connect(self.detection_debug_toggled.emit)
        layout.addWidget(self.debug_checkbox)

        # 26단계: 자동 흐름. 바꾸는 즉시 적용되고 config/settings.json의 auto.enabled에 저장된다
        self.auto_checkbox = QCheckBox("자동 흐름 (버튼 없이 공을 시작 구역에 놓고 퍼팅)")
        self.auto_checkbox.toggled.connect(self.auto_toggled.emit)
        layout.addWidget(self.auto_checkbox)

        # 33단계: 시작 구역 크기 (지름). 바꾸면 바로 적용·저장된다
        zone_row = QHBoxLayout()
        zone_row.addWidget(QLabel("시작 구역 지름(mm):"))
        self.zone_size_input = QSpinBox()
        self.zone_size_input.setRange(ZONE_DIAMETER_MIN_MM, ZONE_DIAMETER_MAX_MM)
        self.zone_size_input.setSingleStep(10)
        self.zone_size_input.setValue(100)
        # 글자를 칠 때마다가 아니라 입력을 끝냈을 때(엔터·다른 곳 클릭·화살표) 적용한다
        self.zone_size_input.setKeyboardTracking(False)
        self.zone_size_input.valueChanged.connect(self.zone_size_changed.emit)
        zone_row.addWidget(self.zone_size_input)
        zone_row.addStretch(1)
        layout.addLayout(zone_row)

        button_row = QHBoxLayout()
        button_row.setSpacing(12)
        cancel_button = QPushButton("취소")
        cancel_button.clicked.connect(self._on_cancel_lens)
        save_button = QPushButton("저장")
        save_button.setObjectName("primary")
        save_button.clicked.connect(self._on_save_lens)
        button_row.addWidget(cancel_button)
        button_row.addWidget(save_button)
        layout.addLayout(button_row)

        lens_hint = QLabel("값을 바꿔 저장하면 화면 좌표가 달라지므로 캘리브레이션을 다시 해야 합니다.")
        lens_hint.setWordWrap(True)
        layout.addWidget(lens_hint)

        return layout

    def _build_voice_section(self) -> QVBoxLayout:
        """38단계: 음성 안내 칸. 바꾸는 즉시 적용·저장된다 (메인 화면 '음성' 버튼과 서로 맞춰진다)."""
        layout = QVBoxLayout()
        layout.setSpacing(8)
        title = QLabel("음성 안내")
        title.setObjectName("section")
        layout.addWidget(title)

        self.voice_enabled_checkbox = QCheckBox("음성 안내 켜기 (메인 화면 '음성' 버튼과 같음)")
        self.voice_enabled_checkbox.toggled.connect(lambda on: self.voice_changed.emit({"enabled": on}))
        layout.addWidget(self.voice_enabled_checkbox)

        self.voice_event_checkboxes: dict[str, QCheckBox] = {}
        for key, text in VOICE_EVENT_LABELS:
            checkbox = QCheckBox(text)
            checkbox.toggled.connect(lambda on, k=key: self.voice_changed.emit({"events": {k: on}}))
            layout.addWidget(checkbox)
            self.voice_event_checkboxes[key] = checkbox

        volume_row = QHBoxLayout()
        volume_row.addWidget(QLabel("소리 크기:"))
        self.voice_volume_slider = QSlider(Qt.Horizontal)
        self.voice_volume_slider.setRange(0, 100)
        # 슬라이더를 놓았을 때만 저장한다 (끄는 동안 매번 저장하지 않게)
        self.voice_volume_slider.sliderReleased.connect(
            lambda: self.voice_changed.emit({"volume": self.voice_volume_slider.value() / 100})
        )
        volume_row.addWidget(self.voice_volume_slider, 1)
        layout.addLayout(volume_row)

        test_button = QPushButton("들어 보기")
        test_button.clicked.connect(self.voice_test_requested.emit)
        layout.addWidget(test_button)
        return layout

    def set_voice_enabled(self, enabled: bool) -> None:
        """메인 화면 버튼으로 바꿨을 때 체크박스를 맞춘다 (시그널은 보내지 않는다)."""
        self.voice_enabled_checkbox.blockSignals(True)
        self.voice_enabled_checkbox.setChecked(enabled)
        self.voice_enabled_checkbox.blockSignals(False)

    def _load_voice_widgets(self, settings: dict) -> None:
        voice = voice_settings(settings.get("voice"))
        self.set_voice_enabled(bool(voice["enabled"]))
        for key, checkbox in self.voice_event_checkboxes.items():
            checkbox.blockSignals(True)
            checkbox.setChecked(bool(voice["events"].get(key, True)))
            checkbox.blockSignals(False)
        self.voice_volume_slider.blockSignals(True)
        self.voice_volume_slider.setValue(int(round(float(voice.get("volume", 1.0)) * 100)))
        self.voice_volume_slider.blockSignals(False)

    # ------------------------------------------------------------------
    # 불러오기 / 새로고침
    # ------------------------------------------------------------------
    def reload_from_settings(self) -> None:
        """config/settings.json에서 최신 프로필·매트 설정을 다시 불러온다.

        메인 창이 이 다이얼로그를 다시 열 때마다 호출해서, 그 사이에
        다른 곳(예: HSV 튜닝 창)에서 바뀐 내용도 반영되게 한다.
        """
        settings = load_settings()

        detection = settings.get("detection", {})
        self._profiles = profiles_from_settings(detection)
        self._active_profile_key = detection.get(
            "active_profile", DEFAULT_DETECTION_SETTINGS["active_profile"]
        )
        self._detect_keys = detect_profile_keys(detection, self._profiles)
        self._deleted = list(detection.get("deleted_profiles") or [])

        calibration = settings.get("calibration", {})
        self.mat_width_input.setValue(calibration.get("mat_width_mm", DEFAULT_MAT_WIDTH_MM))
        self.mat_height_input.setValue(calibration.get("mat_height_mm", DEFAULT_MAT_HEIGHT_MM))
        self.auto_detect_checkbox.setChecked(bool(calibration.get("auto_detect", DEFAULT_AUTO_DETECT)))
        self.filter_checkbox.setChecked(
            calibration.get("filter_outside_mat", DEFAULT_FILTER_OUTSIDE_MAT)
        )

        protocol = settings.get("protocol", {})
        self.protocol_enabled_checkbox.setChecked(protocol.get("enabled", DEFAULT_ENABLED))
        self.protocol_port_input.setValue(protocol.get("port", DEFAULT_PORT))

        camera = settings.get("camera", {})
        self._saved_lens = _lens_dict(
            _number(camera.get("undistort_k1"), DEFAULT_UNDISTORT_K1),
            _number(camera.get("undistort_k2"), DEFAULT_UNDISTORT_K2),
            bool(camera.get("fit_to_mat", False)),
            parse_fit_corners(camera.get("mat_fit_corners")),
        )
        self._set_lens_widgets(self._saved_lens)
        self.rotate_checkbox.blockSignals(True)
        self.rotate_checkbox.setChecked(camera.get("rotate", 0) == 180)
        self.rotate_checkbox.blockSignals(False)

        self._load_voice_widgets(settings)
        self._refresh_profile_list()

    def _refresh_profile_list(self) -> None:
        self.profile_list.blockSignals(True)
        self.profile_list.clear()
        active_item = None
        for key, profile in self._profiles.items():
            name = profile.get("name", key)
            item = QListWidgetItem(name)
            item.setData(PROFILE_KEY_ROLE, key)
            # 35단계: 체크 = 공 인식에 사용 (체크한 색은 모두 함께 찾는다)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if key in self._detect_keys else Qt.Unchecked)
            if key == self._active_profile_key:
                font = item.font()
                font.setBold(True)
                item.setFont(font)
                active_item = item
            self.profile_list.addItem(item)
        if active_item is not None:
            # setSelected()만으로는 currentItem()이 갱신되지 않아서, 새로고침 직후
            # 바로 '이름 변경'/'삭제'를 누르면 아무 항목도 선택 안 된 것처럼 동작하는
            # 문제가 있었다. setCurrentItem()으로 실제 '현재 항목'까지 맞춰준다.
            self.profile_list.setCurrentItem(active_item)
            active_item.setSelected(True)
        self.profile_list.blockSignals(False)

        active_name = self._profiles.get(self._active_profile_key, {}).get(
            "name", self._active_profile_key
        )
        self.active_profile_label.setText(f"현재 활성 프로필: {active_name}")

    # ------------------------------------------------------------------
    # 프로필 목록 조작 (클릭 즉시 저장)
    # ------------------------------------------------------------------
    def _on_profile_check_changed(self, item: QListWidgetItem) -> None:
        """35단계: 목록의 체크박스 = 이 색으로 공을 인식할지. 바꾸는 즉시 저장한다."""
        key = item.data(PROFILE_KEY_ROLE)
        checked = item.checkState() == Qt.Checked
        if checked and key not in self._detect_keys:
            self._detect_keys.append(key)
        elif not checked and key in self._detect_keys:
            if len(self._detect_keys) <= 1:
                # 하나도 없으면 공을 찾을 수 없다 -> 마지막 하나는 끌 수 없다
                QMessageBox.information(self, "공 인식 색", "공 인식에 쓰는 색이 최소 1개는 있어야 합니다.")
                self.profile_list.blockSignals(True)
                item.setCheckState(Qt.Checked)
                self.profile_list.blockSignals(False)
                return
            self._detect_keys.remove(key)
        self._save_detection_settings()
        self.settings_changed.emit()

    def _on_profile_clicked(self, item: QListWidgetItem) -> None:
        key = item.data(PROFILE_KEY_ROLE)
        if key == self._active_profile_key:
            return
        self._active_profile_key = key
        self._save_detection_settings()
        self._refresh_profile_list()
        self.settings_changed.emit()

    def _on_add_profile(self) -> None:
        name, ok = QInputDialog.getText(self, "프로필 추가", "새 프로필 이름:")
        name = name.strip()
        if not ok or not name:
            return
        if name in [p.get("name", k) for k, p in self._profiles.items()]:
            QMessageBox.warning(self, "프로필 추가", "이미 있는 이름입니다.")
            return

        # 현재 활성 프로필의 HSV 값을 복사해서 시작점으로 삼는다.
        # ('설정 > 검출 설정...'에서 마스크 미리보기를 보며 다시 튜닝하면 된다)
        template = self._profiles.get(
            self._active_profile_key, DEFAULT_DETECTION_SETTINGS["profiles"]["practice"]
        )
        self._profiles[name] = {
            "name": name,
            "hsv_lower": list(template.get("hsv_lower", [0, 0, 0])),
            "hsv_upper": list(template.get("hsv_upper", [179, 255, 255])),
            "min_area": template.get("min_area", DEFAULT_MIN_AREA),
            "max_area": template.get("max_area", DEFAULT_MAX_AREA),
            "min_circularity": template.get("min_circularity", DEFAULT_MIN_CIRCULARITY),
        }
        self._active_profile_key = name
        self._save_detection_settings()
        self._refresh_profile_list()
        self.settings_changed.emit()

    def _on_rename_profile(self) -> None:
        item = self.profile_list.currentItem()
        if item is None:
            QMessageBox.information(self, "이름 변경", "이름을 바꿀 프로필을 목록에서 선택해주세요.")
            return

        key = item.data(PROFILE_KEY_ROLE)
        old_name = self._profiles[key].get("name", key)
        new_name, ok = QInputDialog.getText(self, "이름 변경", "새 이름:", text=old_name)
        new_name = new_name.strip()
        if not ok or not new_name or new_name == old_name:
            return

        self._profiles[key]["name"] = new_name
        self._save_detection_settings()
        self._refresh_profile_list()
        self.settings_changed.emit()

    def _on_delete_profile(self) -> None:
        item = self.profile_list.currentItem()
        if item is None:
            QMessageBox.information(self, "삭제", "삭제할 프로필을 목록에서 선택해주세요.")
            return

        if len(self._profiles) <= 1:
            QMessageBox.warning(self, "삭제", "프로필은 최소 1개가 있어야 합니다.")
            return

        key = item.data(PROFILE_KEY_ROLE)
        name = self._profiles[key].get("name", key)
        reply = QMessageBox.question(
            self, "삭제", f"'{name}' 프로필을 삭제할까요?"
        )
        if reply != QMessageBox.Yes:
            return

        del self._profiles[key]
        # 35단계: 기본 프로필(흰 공 등)이 다시 생기지 않도록 지운 키를 기억한다
        if key not in self._deleted:
            self._deleted.append(key)
        if key in self._detect_keys:
            self._detect_keys.remove(key)
        if self._active_profile_key == key:
            self._active_profile_key = next(iter(self._profiles))

        self._save_detection_settings()
        self._refresh_profile_list()
        self.settings_changed.emit()

    def _save_detection_settings(self) -> None:
        settings = load_settings()
        detection = settings.setdefault("detection", {})
        detection["active_profile"] = self._active_profile_key
        detection["profiles"] = self._profiles
        # 35단계: 함께 쓰는 색 / 지운 프로필 (예전에는 detection 전체를 새로 써서 다른 항목이 지워졌다)
        detection["detect_profiles"] = [key for key in self._detect_keys if key in self._profiles]
        detection["deleted_profiles"] = list(self._deleted)
        save_settings(settings)

    # ------------------------------------------------------------------
    # 매트 설정 ('저장' 버튼을 눌러야 반영)
    # ------------------------------------------------------------------
    def _on_save_mat_settings(self) -> None:
        # 기존에 저장된 모서리·변환 행렬을 그대로 불러온 뒤 크기만 바꾼다 -
        # 모서리가 이미 있으면 재캘리브레이션 없이 새 크기로 행렬이 다시 계산된다.
        calibration = Calibration()
        calibration.set_mat_size(self.mat_width_input.value(), self.mat_height_input.value())
        calibration.filter_outside_mat = self.filter_checkbox.isChecked()
        calibration.auto_detect = self.auto_detect_checkbox.isChecked()
        calibration.save()

        # 오타 방지: 이미 찍어 둔 4점 모양과 입력한 크기의 비율이 크게 다르면 알려 준다.
        # (카메라가 비스듬하면 실제로도 조금 다를 수 있으므로 저장은 그대로 한다)
        warning = calibration.aspect_warning()
        if warning:
            QMessageBox.warning(self, "매트 크기 확인", warning)

        self.settings_changed.emit()

    # ------------------------------------------------------------------
    # 앱 통신 설정 ('저장' 버튼을 눌러야 반영)
    # ------------------------------------------------------------------
    def _on_save_protocol_settings(self) -> None:
        # 기존 protocol 항목(addr_radius_mm, status_hz 등)은 그대로 두고
        # 사용 여부와 포트만 바꾼다.
        settings = load_settings()
        protocol = settings.setdefault("protocol", {})
        protocol["enabled"] = self.protocol_enabled_checkbox.isChecked()
        protocol["port"] = self.protocol_port_input.value()
        save_settings(settings)

        self.protocol_settings_changed.emit()

    # ------------------------------------------------------------------
    # 렌즈 왜곡 보정 (슬라이더·자동 맞추기는 실시간 미리보기, '저장'을 눌러야 반영)
    # ------------------------------------------------------------------
    def _add_k_slider(self, layout: QVBoxLayout, minimum: int, maximum: int, name: str):
        """k1/k2 슬라이더 한 줄(슬라이더 + 값 글자)을 만들어 layout에 붙인다."""
        row = QHBoxLayout()
        slider = QSlider(Qt.Horizontal)
        slider.setRange(minimum, maximum)
        slider.setSingleStep(5)  # 화살표 키 1칸 = 0.005
        slider.setPageStep(50)
        slider.valueChanged.connect(lambda _value: self._emit_lens_preview())
        # 슬라이더를 놓으면 '움직이는 중'이 끝났다고 알린다 (로그를 한 번만 남기게)
        slider.sliderReleased.connect(self.lens_preview_finished.emit)
        row.addWidget(slider, 1)
        label = QLabel(f"{name} = 0.000")
        label.setMinimumWidth(100)
        row.addWidget(label)
        layout.addLayout(row)
        return slider, label

    def _current_lens(self) -> dict:
        """지금 화면(슬라이더·체크박스)의 렌즈 값."""
        return _lens_dict(
            self.k1_slider.value() / K_SLIDER_STEPS_PER_UNIT,
            self.k2_slider.value() / K_SLIDER_STEPS_PER_UNIT,
            self.fit_checkbox.isChecked(),
            self._fit_corners,
        )

    def _set_lens_widgets(self, lens: dict) -> None:
        """렌즈 값에 맞게 슬라이더·체크박스·값 글자를 맞춘다 (이때는 미리보기 시그널을 보내지 않는다)."""
        self._fit_corners = lens["mat_fit_corners"]
        for slider, value, low, high in (
            (self.k1_slider, lens["k1"], K1_SLIDER_MIN, K1_SLIDER_MAX),
            (self.k2_slider, lens["k2"], K2_SLIDER_MIN, K2_SLIDER_MAX),
        ):
            slider.blockSignals(True)
            slider.setValue(max(low, min(high, round(value * K_SLIDER_STEPS_PER_UNIT))))
            slider.blockSignals(False)
        self.fit_checkbox.blockSignals(True)
        self.fit_checkbox.setEnabled(self._fit_corners is not None)
        self.fit_checkbox.setChecked(bool(lens["fit_to_mat"]) and self._fit_corners is not None)
        self.fit_checkbox.blockSignals(False)
        self._update_lens_labels()

    def _update_lens_labels(self, suffix: str = "") -> None:
        lens = self._current_lens()
        self.k1_value_label.setText(f"k1 = {lens['k1']:+.3f}{suffix}")
        self.k2_value_label.setText(f"k2 = {lens['k2']:+.3f}{suffix}")

    def _emit_lens_preview(self, finished: bool = False) -> None:
        """지금 값을 메인 화면에 미리보기로 보낸다 (엔진의 전처리 값을 바로 바꾼다, 저장은 안 함)."""
        self._update_lens_labels()
        self.lens_preview.emit(self._current_lens())
        if finished:
            self.lens_preview_finished.emit()

    def show_autofit_result(self, result, mat_w_mm: float, mat_h_mm: float) -> None:
        """30단계: 엔진의 자동 맞추기 결과(LensFitResult)를 받아 화면에 보여주고 미리보기로 적용한다."""
        if not result.ok:
            self.autofit_result_label.setText(f"자동 맞추기 실패: {result.reason}")
            return
        before = result.bend_mm(result.bend_before, mat_w_mm, mat_h_mm)
        after = result.bend_mm(result.bend_after, mat_w_mm, mat_h_mm)
        self.autofit_result_label.setText(
            f"찾음: k1 {result.k1:+.3f}, k2 {result.k2:+.3f}\n"
            f"매트 테두리 휨(평균): 가로 변 {max(before[0], before[2]):.1f}mm → {max(after[0], after[2]):.1f}mm, "
            f"세로 변 {max(before[1], before[3]):.1f}mm → {max(after[1], after[3]):.1f}mm\n"
            "화면에서 확인하고 '저장'을 누르세요."
        )
        # 처음 맞출 때는 '매트에 맞춰 확대'도 켜 둔다 (끄려면 체크를 풀면 된다)
        self._set_lens_widgets(_lens_dict(result.k1, result.k2, True, result.corners))
        self._emit_lens_preview(finished=True)

    def _has_unsaved_lens(self) -> bool:
        return self._current_lens() != self._saved_lens

    def _on_save_lens(self) -> None:
        """'저장': 지금 렌즈 값을 config/settings.json의 camera 항목에 저장한다."""
        lens = self._current_lens()
        settings = load_settings()
        camera = settings.setdefault("camera", {})
        camera["undistort_k1"] = lens["k1"]
        camera["undistort_k2"] = lens["k2"]
        camera["fit_to_mat"] = lens["fit_to_mat"]
        camera["mat_fit_corners"] = lens["mat_fit_corners"]
        save_settings(settings)
        self._saved_lens = lens
        self.lens_preview_finished.emit()
        self._update_lens_labels(" (저장됨)")

    def _on_cancel_lens(self) -> None:
        """'취소': 저장된 값으로 슬라이더와 화면을 되돌린다."""
        self._set_lens_widgets(self._saved_lens)
        self.autofit_result_label.setText("")
        self._emit_lens_preview(finished=True)

    def closeEvent(self, event) -> None:
        """저장하지 않고 창을 닫으면 렌즈 미리보기를 저장된 값으로 되돌린다.

        격자선·디버그 표시는 저장하는 값이 아니라 '보기 옵션'이라 창을 닫아도 그대로 둔다
        (창을 닫고 공을 여기저기 옮겨 가며 면적을 재기 편하게). 다시 열어서 끄면 된다.
        """
        if self._has_unsaved_lens():
            self._on_cancel_lens()
        super().closeEvent(event)


def _number(value, default: float) -> float:
    """설정값을 실수로 (숫자가 아니면 기본값)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return float(value)


def _lens_dict(k1: float, k2: float, fit_to_mat: bool, mat_fit_corners) -> dict:
    """렌즈 값 묶음 (엔진 set_lens의 인자 이름과 같다). 모서리가 없으면 매트 맞춤은 꺼진다."""
    return {
        "k1": float(k1),
        "k2": float(k2),
        "fit_to_mat": bool(fit_to_mat) and mat_fit_corners is not None,
        "mat_fit_corners": mat_fit_corners,
    }


def _fitting_height(preferred: int) -> int:
    """37단계: 창 높이를 화면(작업 표시줄 제외) 안에 들어오게 줄인다. 화면 정보를 모르면 preferred 그대로."""
    screen = QGuiApplication.primaryScreen()
    if screen is None:
        return preferred
    available = screen.availableGeometry().height() - SCREEN_MARGIN_PX
    return max(400, min(preferred, available))
