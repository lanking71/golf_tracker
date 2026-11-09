"""
시뮬레이터 조작판 (28단계). 시뮬레이터 모드일 때만 메인 창 오른쪽에 나타난다.

버튼 (누르면 src/simulator.py의 Simulator를 부른다):
    공 놓기             가상 공을 시작 구역에 놓는다 -> 자동 흐름이 약 1초 뒤 INIT AUTO -> ARMED
    가상 퍼팅: 홀인      공이 컵(아래에서 고른 컵, '무작위'면 아무 컵)에 들어가게 친다
    가상 퍼팅: 정지      매트 안 무작위 위치에서 멈추게 친다
    가상 퍼팅: 이탈      매트 밖으로 나가게 세게 친다
    가상 퍼팅: 취소      퍼터로 살짝 건드린 것처럼 30~60mm만 움직였다 멈춘다 -> TRACK CANCEL
    공 치우기           공을 매트에서 없앤다 (공을 집어 감)
체크박스:
    결과 후 자동으로 공 다시 놓기 (기본 켬): 결과 2초 뒤 공을 시작 구역에 다시 놓는다
    굴러가는 중 잠깐 가리기: 0.2~0.5초 동안 공이 안 보인다 -> STATUS의 x/y가 null (게임 예외 처리 시험용)
    굴러가는 중 카메라 끊김: CAMERA LOST -> OK가 나온다 (게임 예외 처리 시험용)

마우스로 치기는 메인 창이 처리한다 (카메라 화면의 공을 끌었다 놓기). 끄는 동안의 방향선은
draw_aim()으로 그린다.
"""

import math

import cv2
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QPushButton, QVBoxLayout, QWidget

from src.sim_physics import OUTCOME_CANCEL, OUTCOME_HOLE_IN, OUTCOME_LOST, OUTCOME_STOP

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

        hint = QLabel("마우스: 공을 끌었다 놓으면\n반대쪽으로 굴러갑니다")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #B7E4C7; font-size: 12px;")
        hint.setAlignment(Qt.AlignLeft)
        layout.addWidget(hint)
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


def _error_text(reason: str) -> str:
    return {
        "busy": "공이 굴러가는 중입니다",
        "no_solution": "그 결과가 나오는 퍼팅을 찾지 못했습니다",
        "bad_hole": "그 번호의 컵이 없습니다",
    }.get(reason, f"가상 퍼팅을 할 수 없습니다 ({reason})")


def draw_aim(frame, ball_px, mouse_px, to_px, ball_mm, speed: float, angle: float) -> None:
    """마우스로 공을 끄는 동안의 표시: 끈 선(회색), 칠 방향선(주황, 세기만큼 길게), 세기 글자.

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
    cv2.putText(frame, f"{speed:.0f} mm/s", (bx + 14, by - 14), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                AIM_TEXT_COLOR_BGR, 2, cv2.LINE_AA)
