"""
시뮬레이터 조작판 (28단계). 시뮬레이터 모드일 때만 메인 창 오른쪽에 나타난다.

버튼 (누르면 src/simulator.py의 Simulator를 부른다):
    공 놓기             가상 공을 시작 구역에 놓는다 -> 자동 흐름이 약 1초 뒤 INIT AUTO -> ARMED
    가상 퍼팅: 홀인      공이 컵(아래에서 고른 컵, '무작위'면 아무 컵)에 들어가게 친다
    가상 퍼팅: 정지      매트 안 무작위 위치에서 멈추게 친다
    가상 퍼팅: 이탈      매트 밖으로 나가게 세게 친다
    가상 퍼팅: 취소      퍼터로 살짝 건드린 것처럼 30~60mm만 움직였다 멈춘다 -> 신호 없이 다시 ARMED
    공 치우기           공을 매트에서 없앤다 (공을 집어 감)
체크박스:
    결과 후 자동으로 공 다시 놓기 (기본 켬): 결과 2초 뒤 공을 시작 구역에 다시 놓는다
    굴러가는 중 잠깐 가리기: 0.2~0.5초 동안 공이 안 보인다 -> STATUS의 x/y가 null (게임 예외 처리 시험용)
    굴러가는 중 카메라 끊김: CAMERA LOST -> OK가 나온다 (게임 예외 처리 시험용)

28단계 보완 - 마우스 끌어 치기 설정 (값은 시뮬레이터 설정 파일 settings.sim.json의 sim에 저장):
    끌기 세기 배율 슬라이더 (x2 ~ x10, 기본 x6): 속도(mm/s) = 끈 길이(mm) x 배율
    끄는 방식: 당기기(끈 반대 방향, 당구 큐) / 밀기(끈 방향 그대로)

마우스로 치기는 메인 창이 처리한다 (카메라 화면의 공을 끌었다 놓기, 영상 밖·창 밖까지 끌 수 있음).
끄는 동안의 방향선·세기 막대는 draw_aim()으로 그린다.
"""

import math

import cv2
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

from src.sim_physics import OUTCOME_CANCEL, OUTCOME_HOLE_IN, OUTCOME_LOST, OUTCOME_STOP
from src.simulator import DRAG_PULL, DRAG_PUSH, DRAG_SPEED_MAX, DRAG_SPEED_MIN, DRAG_SPEED_PER_MM

# 화면에 보여줄 결과 이름
OUTCOME_TEXTS = {
    OUTCOME_HOLE_IN: "홀인",
    OUTCOME_STOP: "정지",
    OUTCOME_LOST: "이탈",
    OUTCOME_CANCEL: "취소",
}
# 마우스로 끄는 동안 그리는 방향선 색 (BGR)
AIM_LINE_COLOR_BGR = (0, 140, 255)  # 주황: 칠 방향
AIM_DRAG_COLOR_BGR = (200, 200, 200)  # 회색: 끈 선 (공 -> 마우스)
AIM_TEXT_COLOR_BGR = (255, 255, 255)
# 칠 방향선 길이: 속도 1mm/s당 이 길이(mm)만큼 (1500mm/s면 600mm)
AIM_LINE_MM_PER_SPEED = 0.4
# 공을 '잡았다'고 볼 거리 (mm). 공 중심에서 이 안을 누르면 끌어서 칠 수 있다
GRAB_RADIUS_MM = 80.0
# 세기 막대 (끄는 동안 속도 글자 옆): 크기(px)와 색 (BGR)
POWER_BAR_WIDTH = 90
POWER_BAR_HEIGHT = 10
POWER_BAR_BACK_BGR = (60, 60, 60)
POWER_BAR_FILL_BGR = (0, 140, 255)  # 주황
POWER_BAR_FULL_BGR = (0, 0, 255)  # 최대 속도에 닿으면 빨강
# 슬라이더는 정수만 다루므로 배율 x 10을 값으로 쓴다 (x6.0 = 60)
SLIDER_SCALE = 10


class SimPanel(QWidget):
    """시뮬레이터 버튼·체크박스 묶음. 동작이 끝나면 message(안내 문구)를 보낸다."""

    # 상태 배지에 잠깐 보여줄 안내 문구
    message = Signal(str)

    def __init__(self, simulator, parent=None):
        super().__init__(parent)
        self.simulator = simulator

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        title = QLabel("시뮬레이터")
        title.setObjectName("section")
        title.setStyleSheet("color: white;")
        layout.addWidget(title)

        place = QPushButton("공 놓기")
        place.setObjectName("primary")
        place.clicked.connect(self._place)
        layout.addWidget(place)

        for outcome in (OUTCOME_HOLE_IN, OUTCOME_STOP, OUTCOME_LOST, OUTCOME_CANCEL):
            button = QPushButton(f"가상 퍼팅: {OUTCOME_TEXTS[outcome]}")
            button.setObjectName("sim")
            button.clicked.connect(lambda _checked=False, o=outcome: self._putt(o))
            layout.addWidget(button)

        # 홀인할 컵 고르기 (무작위 / H1 / H2 / H3 ...)
        self.hole_combo = QComboBox()
        self.hole_combo.addItem("컵: 무작위", None)
        for number in range(1, len(simulator.config["holes"]) + 1):
            self.hole_combo.addItem(f"컵: H{number}", number)
        layout.addWidget(self.hole_combo)

        remove = QPushButton("공 치우기")
        remove.setObjectName("sim")
        remove.clicked.connect(self._remove)
        layout.addWidget(remove)

        self.auto_replace_check = QCheckBox("결과 후 자동으로\n공 다시 놓기")
        self.auto_replace_check.setChecked(simulator.auto_replace)
        self.auto_replace_check.toggled.connect(self._set_auto_replace)
        layout.addWidget(self.auto_replace_check)

        self.occlude_check = QCheckBox("굴러가는 중\n잠깐 가리기")
        self.occlude_check.setChecked(simulator.occlude)
        self.occlude_check.toggled.connect(lambda on: setattr(self.simulator, "occlude", bool(on)))
        layout.addWidget(self.occlude_check)

        self.drop_check = QCheckBox("굴러가는 중\n카메라 끊김")
        self.drop_check.setChecked(simulator.camera_drop)
        self.drop_check.toggled.connect(lambda on: setattr(self.simulator, "camera_drop", bool(on)))
        layout.addWidget(self.drop_check)

        # 28단계 보완: 마우스 끌어 치기 설정
        self.drag_speed_label = QLabel("")
        self.drag_speed_label.setStyleSheet("color: white;")
        layout.addWidget(self.drag_speed_label)
        self.drag_speed_slider = QSlider(Qt.Horizontal)
        self.drag_speed_slider.setRange(int(DRAG_SPEED_MIN * SLIDER_SCALE), int(DRAG_SPEED_MAX * SLIDER_SCALE))
        self.drag_speed_slider.setSingleStep(5)  # 키보드 화살표 한 번 = x0.5
        self.drag_speed_slider.setPageStep(10)
        current = float(simulator.config.get("drag_speed_per_mm", DRAG_SPEED_PER_MM))
        self.drag_speed_slider.setValue(int(round(current * SLIDER_SCALE)))
        self._update_drag_speed_label()
        # 움직이는 동안은 글자만 바꾸고, 놓았을 때 저장한다 (값마다 파일을 쓰지 않게)
        self.drag_speed_slider.valueChanged.connect(self._on_drag_speed_changed)
        self.drag_speed_slider.sliderReleased.connect(self._save_drag_options)
        layout.addWidget(self.drag_speed_slider)

        self.drag_mode_combo = QComboBox()
        self.drag_mode_combo.addItem("끄는 방식: 당기기", DRAG_PULL)  # 끈 반대 방향 (당구 큐)
        self.drag_mode_combo.addItem("끄는 방식: 밀기", DRAG_PUSH)  # 끈 방향 그대로
        self.drag_mode_combo.setCurrentIndex(1 if simulator.config.get("drag_mode") == DRAG_PUSH else 0)
        self.drag_mode_combo.currentIndexChanged.connect(self._on_drag_mode_changed)
        layout.addWidget(self.drag_mode_combo)

        self.drag_hint = QLabel("")
        self.drag_hint.setWordWrap(True)
        self.drag_hint.setStyleSheet("color: #B7E4C7; font-size: 12px;")
        self.drag_hint.setAlignment(Qt.AlignLeft)
        self._update_drag_hint()
        layout.addWidget(self.drag_hint)
        layout.addStretch(1)

    # ------------------------------------------------------------------
    def _place(self) -> None:
        try:
            x, y = self.simulator.place()
        except ValueError:
            self.message.emit("공이 굴러가는 중입니다")
            return
        self.message.emit(f"공 놓기 ({x:.0f}, {y:.0f})mm")

    def _remove(self) -> None:
        try:
            self.simulator.remove()
        except ValueError:
            self.message.emit("공이 굴러가는 중입니다")
            return
        self.message.emit("공을 치웠습니다")

    def _putt(self, outcome: str) -> None:
        hole = self.hole_combo.currentData() if outcome == OUTCOME_HOLE_IN else None
        try:
            putt = self.simulator.request_putt(outcome=outcome, hole=hole)
        except ValueError as error:
            self.message.emit(_error_text(str(error)))
            return
        text = f"가상 퍼팅({OUTCOME_TEXTS[outcome]}): {putt['speed']:.0f}mm/s, {putt['angle']:.1f}도"
        if putt["pending"]:
            text += " - 공이 준비되면 칩니다"
        self.message.emit(text)

    def _set_auto_replace(self, enabled: bool) -> None:
        self.simulator.auto_replace = bool(enabled)

    # 28단계 보완: 끌기 세기 배율 · 끄는 방식 ------------------------------------
    def _on_drag_speed_changed(self, value: int) -> None:
        """슬라이더를 움직이는 중: 바로 적용하고 글자를 바꾼다 (파일 저장은 놓을 때)."""
        self.simulator.config["drag_speed_per_mm"] = value / SLIDER_SCALE
        self._update_drag_speed_label()
        if not self.drag_speed_slider.isSliderDown():
            # 키보드·클릭으로 바꾼 경우(끌지 않음)는 sliderReleased가 오지 않으므로 바로 저장한다
            self._save_drag_options()

    def _on_drag_mode_changed(self, _index: int) -> None:
        self.simulator.config["drag_mode"] = self.drag_mode_combo.currentData()
        self._update_drag_hint()
        self._save_drag_options()

    def _save_drag_options(self) -> None:
        """시뮬레이터 설정 파일(settings.sim.json)에 저장한다 (현장 파일은 건드리지 않음)."""
        self.simulator.set_drag_options(
            self.drag_speed_slider.value() / SLIDER_SCALE, self.drag_mode_combo.currentData()
        )

    def _update_drag_speed_label(self) -> None:
        per_mm = self.drag_speed_slider.value() / SLIDER_SCALE
        self.drag_speed_label.setText(f"끌기 세기 배율: x{per_mm:.1f}\n(300mm 끌면 {300 * per_mm:.0f}mm/s)")

    def _update_drag_hint(self) -> None:
        if self.drag_mode_combo.currentData() == DRAG_PUSH:
            text = "마우스: 공을 끌었다 놓으면\n끈 방향으로 굴러갑니다"
        else:
            text = "마우스: 공을 끌었다 놓으면\n반대쪽으로 굴러갑니다"
        self.drag_hint.setText(text + "\n(창 밖까지 끌어도 됩니다)")


def _error_text(reason: str) -> str:
    return {
        "busy": "공이 굴러가는 중입니다",
        "no_solution": "그 결과가 나오는 퍼팅을 찾지 못했습니다",
        "bad_hole": "그 번호의 컵이 없습니다",
    }.get(reason, f"가상 퍼팅을 할 수 없습니다 ({reason})")


def draw_aim(frame, ball_px, mouse_px, to_px, ball_mm, speed: float, angle: float, max_speed: float = 4000.0) -> None:
    """마우스로 공을 끄는 동안의 표시: 끈 선(회색), 칠 방향선(주황, 세기만큼 길게), 세기 글자 + 세기 막대.

    칠 방향선은 실제로 공이 갈 방향(angle)을 가리킨다 (당기기·밀기 어느 방식이든).
    세기 막대: 최대 속도(max_speed) 대비 지금 속도의 비율(%). 최대에 닿으면 빨강.

    ball_px / mouse_px: 그림 위 공·마우스 위치. to_px(mm 점): 매트 mm -> 그림 위 좌표 (방향선 끝 계산용).
    """
    bx, by = int(round(ball_px[0])), int(round(ball_px[1]))
    cv2.line(frame, (bx, by), (int(mouse_px[0]), int(mouse_px[1])), AIM_DRAG_COLOR_BGR, 1, cv2.LINE_AA)
    length = speed * AIM_LINE_MM_PER_SPEED
    rad = math.radians(angle)
    tip_mm = (ball_mm[0] + math.cos(rad) * length, ball_mm[1] + math.sin(rad) * length)
    tip = to_px(tip_mm)
    if tip is not None:
        cv2.arrowedLine(frame, (bx, by), (int(round(tip[0])), int(round(tip[1]))), AIM_LINE_COLOR_BGR, 3,
                        cv2.LINE_AA, tipLength=0.08)
    ratio = min(1.0, speed / max_speed) if max_speed > 0 else 0.0
    text = f"{speed:.0f} mm/s ({ratio * 100:.0f}%)"
    cv2.putText(frame, text, (bx + 14, by - 14), cv2.FONT_HERSHEY_SIMPLEX, 0.6, AIM_TEXT_COLOR_BGR, 2, cv2.LINE_AA)
    # 세기 막대: 글자 바로 아래. 테두리 + 채운 부분
    x0, y0 = bx + 14, by - 8
    cv2.rectangle(frame, (x0, y0), (x0 + POWER_BAR_WIDTH, y0 + POWER_BAR_HEIGHT), POWER_BAR_BACK_BGR, -1)
    filled = int(round(POWER_BAR_WIDTH * ratio))
    if filled > 0:
        color = POWER_BAR_FULL_BGR if ratio >= 1.0 else POWER_BAR_FILL_BGR
        cv2.rectangle(frame, (x0, y0), (x0 + filled, y0 + POWER_BAR_HEIGHT), color, -1)
    cv2.rectangle(frame, (x0, y0), (x0 + POWER_BAR_WIDTH, y0 + POWER_BAR_HEIGHT), AIM_TEXT_COLOR_BGR, 1)
