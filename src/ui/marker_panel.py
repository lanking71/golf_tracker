"""
마커(흰 점) 캘리브레이션 화면 (7단계): 오른쪽의 안내·버튼 묶음과, 카메라 화면 위에 그리는 표시.

시작은 게임이 한다. 엔진 화면은 진행을 보여 주고, 사람이 저장 / 다시 하기 / 수동 / 취소를 누르게 한다.
- 수동: 화면에서 1~4번 점을 차례로 클릭한다 (마우스 처리는 main_window.py, 흰 점에 붙이는 일은 marker_session.py)
- MarkerPanel: 진행 중에만 보이는 버튼 묶음. 실제 일은 엔진의 marker.press()가 한다.
- guide_html(): 위쪽 안내 띠에 큰 글씨로 보여 줄 말
- draw_markers(): 찾은 점과 계산한 매트 테두리 그리기
이 파일은 저장을 스스로 하지 않는다. 저장은 사람이 '저장' 버튼을 눌렀을 때만 한다.
"""

import logging
import time

import cv2
import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from src.marker_session import CLICKED, MANUAL, Phase

logger = logging.getLogger("ui")

# 게임이 시작한다는 안내 (평소에 '캘리브레이션' 버튼 아래에 보인다)
START_HINT = "흰 점(마커) 캘리브레이션은<br><b>게임에서 시작하세요</b>"
MANUAL_HELP = "클릭 = 점 찍기<br>찍은 점 끌기 = 고치기<br>오른쪽 클릭 = 마지막 점 되돌리기"
UNDO = "UNDO"  # '마지막 점 되돌리기' 버튼

# 점을 못 찾은 이유 -> 쉬운 말
DOT_FAIL_TEXTS = {
    "not_found": "점이 보이지 않습니다. 점이 켜졌는지, 사람이나 물건에 가려지지 않았는지 확인하세요",
    "ambiguous": "밝아진 곳이 여러 군데입니다. 매트 위에서 움직이지 말고, 다른 그림이 비치지 않게 하세요",
    "bad_size": "밝아진 곳의 크기가 점과 다릅니다. 점이 잘리거나 번지지 않는지 확인하세요",
}
# 점은 다 찾았지만 쓸 수 없는 이유
RESULT_FAIL_TEXTS = {
    "rotated_180": "점의 위치가 180도 반대입니다. 게임의 '매트 180도 돌리기' 설정을 확인하세요",
    "mirrored": "점의 위치가 좌우나 상하로 뒤집혔습니다. 게임의 화면 설정을 확인하세요",
    "bad_corners": "계산한 매트가 올바른 사각형이 아닙니다. 점이 제자리에 비치는지 확인하세요",
    "corners_out_of_frame": "계산한 매트 끝이 카메라 화면 밖입니다. 카메라 방향을 확인하세요",
}
WARNING_TEXTS = {
    "dot_not_round": "둥글지 않은 점이 있습니다 (잘렸을 수 있음)",
    "dot_size_mismatch": "점의 크기가 서로 맞지 않습니다",
    "aspect_mismatch": "매트의 가로세로 비율이 설정과 다릅니다",
}
END_TEXTS = {
    "show_timeout": "게임이 점을 켰다고 답하지 않음",
    "camera_lost": "카메라 영상이 오지 않음",
    "auto_timeout": "점을 찾는 시간이 너무 오래 걸림",
    "choice_timeout": "오래 고르지 않음",
    "manual_timeout": "오래 클릭하지 않음",
    "confirm_timeout": "오래 저장을 누르지 않음",
    "processing_changed": "도중에 카메라·렌즈·매트 설정이 바뀜",
    "client_disconnected": "게임과의 연결이 끊김",
}
CANCELLED_TEXTS = {"game": "게임에서 취소함", "user": "취소함", "engine": "프로그램을 끔"}

# 카메라 화면 위의 표시 (OpenCV는 BGR 순서)
DOT_COLOR_BGR = (255, 200, 0)  # 찾은 점: 하늘색 (녹색 매트·흰 점과 잘 구분됨)
PLACED_COLOR_BGR = (0, 140, 255)  # 흰 점에 붙지 않은 점 (클릭한 위치·끌어서 옮긴 위치): 주황
OUTLINE_COLOR_BGR = (23, 160, 212)  # 저장할 수 있는 매트 테두리: 골드
BAD_OUTLINE_COLOR_BGR = (0, 0, 255)  # 쓸 수 없는 매트 테두리: 빨강
MAX_DRAW_PX = 20000  # 화면에서 아주 먼 끝점은 그리지 않는다


def end_text(end: dict) -> str:
    """끝난 결과를 한 줄로."""
    if end["saved"]:
        return "새 캘리브레이션을 저장했습니다"
    reason = CANCELLED_TEXTS.get(end["by"]) if end["reason"] == "cancelled" else END_TEXTS.get(end["reason"])
    return f"저장하지 않음 - {reason or end['reason']}"


def hint_html(last_end: dict | None) -> str:
    """진행 중이 아닐 때의 안내: 게임에서 시작하세요 + 지난 결과."""
    if last_end is None:
        return START_HINT
    clock = time.strftime("%H:%M", time.localtime(last_end["at"]))
    return f"{START_HINT}<br>{clock} {end_text(last_end)}"


def guide_html(session) -> str:
    """위쪽 안내 띠의 큰 글씨."""
    if session.searching is not None:
        found = len(session.points)
        text = f"{session.searching}번 점을 찾는 중입니다"
        detail = f"찾은 점 {found}개 / {len(session.markers)}개 - 매트 위에서 비켜 주세요"
    elif session.phase == Phase.CLICK:
        text = f"{session.next_click}번 점을 클릭하세요"
        last = max(session.points, default=None)  # 바로 앞에 찍은 점
        if last is not None and session.placed.get(last) == CLICKED:
            detail = f"{last}번은 근처에서 흰 점을 못 찾아 <u>클릭한 위치</u>를 썼습니다"
        else:
            detail = "흰 점 근처를 누르면 점의 중심에 자동으로 맞춥니다"
    elif session.phase == Phase.CONFIRM:
        text = "점을 모두 찍었습니다" if session.mode == MANUAL else "점을 모두 찾았습니다"
        detail = "골드 테두리가 실제 매트와 맞으면 오른쪽 '저장'을 누르세요"
    elif session.phase == Phase.CHOICE:
        missing = [f"{no}번" for no in sorted(session.failures)]
        text = f"{', '.join(missing)} 점을 못 찾았습니다" if missing else "저장할 수 없는 결과입니다"
        if session.mode == MANUAL:
            detail = "점을 끌어서 고치거나 '다시 하기'를 누르세요"
        else:
            detail = "오른쪽의 이유를 확인하고 '다시 하기'나 '수동'을 누르세요"
    else:
        name = "수동" if session.mode == MANUAL else "마커"
        text, detail = f"{name} 캘리브레이션 준비 중입니다", "매트 위에서 비켜 주세요"
    return f'<span style="font-size:24px">{text}</span> &nbsp; <span style="font-size:14px">{detail}</span>'


def dot_lines(session) -> list[str]:
    """점마다 한 줄. 자동: 찾음 / 찾는 중 / 대기 / 못 찾음, 수동: 찍음 / 클릭하세요 / 대기."""
    lines = []
    manual = session.mode == MANUAL
    for marker in session.markers:
        no = marker["no"]
        if no in session.points:
            state = "찍음" if manual else "찾음"
        elif no in session.failures:
            state = "<b>못 찾음</b>"
        else:
            state = "대기"
            if no == session.searching:
                state = "<b>찾는 중</b>"
            elif no == session.next_click:
                state = "<b>클릭하세요</b>"
        lines.append(f"{no}번 점: {state}")
    return lines


def detail_lines(session, hole_warnings) -> list[str]:
    """실패한 이유와 경고를 쉬운 말로."""
    overlaps = {near.no: near for near in hole_warnings if near.overlap}
    lines = []
    for no, reason in sorted(session.failures.items()):
        if no in overlaps:
            text = f"{overlaps[no].hole}번 홀컵과 겹쳐서 찾을 수 없습니다. 게임에서 점 위치를 옮기세요"
        else:
            text = DOT_FAIL_TEXTS.get(reason, reason)
        lines.append(f"<b>{no}번 점</b>: {text}")
    if session.phase == Phase.CHOICE and not session.failures:
        lines.append(RESULT_FAIL_TEXTS.get(session.problem, session.problem or ""))
    for near in hole_warnings:
        if near.no not in session.failures:
            lines.append(f"주의: {near.no}번 점이 {near.hole}번 홀컵과 {'겹칩니다' if near.overlap else '가깝습니다'}")
    for no, how in sorted(session.placed.items()):
        if how == CLICKED:
            lines.append(f"<b>{no}번 점</b>: 근처에서 흰 점을 못 찾아 클릭한 위치를 썼습니다. 맞지 않으면 끌어서 고치세요")
        else:
            lines.append(f"{no}번 점: 끌어서 옮긴 위치입니다")
    # 흰 점에 붙지 않은 점은 바로 위에서 번호까지 알렸으므로 click_used는 되풀이하지 않는다
    lines += [f"주의: {WARNING_TEXTS.get(code, code)}" for code in session.warnings if code != "click_used"]
    return lines


def draw_markers(frame, session, drag=None) -> None:
    """찾은 점(하늘색 원 + 번호, 흰 점에 붙지 않은 점은 주황)과 계산한 매트 테두리를 그린다. (frame을 그 자리에서 수정)

    drag: 끄는 중인 점 (번호, (x, y)). 놓기 전이라 아직 반영되지 않은 위치를 미리 보여 준다.
    """
    corners = session.corners
    if corners is not None and all(abs(value) < MAX_DRAW_PX for corner in corners for value in corner):
        color = OUTLINE_COLOR_BGR if session.phase == Phase.CONFIRM else BAD_OUTLINE_COLOR_BGR
        points = np.round(np.array(corners)).astype(np.int32)
        cv2.polylines(frame, [points], True, color, 3, cv2.LINE_AA)
    for no, (x, y) in session.points.items():
        spot = session.spots.get(no)
        if drag is not None and drag[0] == no:
            (x, y), spot = drag[1], None
        color = DOT_COLOR_BGR if spot is not None else PLACED_COLOR_BGR
        radius = int(round(spot.diameter_px / 2)) + 5 if spot is not None else 18
        center = (int(round(x)), int(round(y)))
        cv2.circle(frame, center, radius, color, 2, cv2.LINE_AA)
        cv2.circle(frame, center, 2, color, -1)
        # 번호: 검은 테두리를 먼저 그려서 어떤 배경에서도 읽히게
        place = (center[0] + radius + 6, center[1] + 12)
        cv2.putText(frame, str(no), place, cv2.FONT_HERSHEY_SIMPLEX, 1.3, (0, 0, 0), 7, cv2.LINE_AA)
        cv2.putText(frame, str(no), place, cv2.FONT_HERSHEY_SIMPLEX, 1.3, color, 3, cv2.LINE_AA)


class MarkerPanel(QWidget):
    """마커 캘리브레이션 중에만 보이는 안내와 버튼 (저장 / 다시 하기 / 수동 / 취소).

    수동에서는 '수동' 자리에 '마지막 점 되돌리기'가 나온다.
    """

    message = Signal(str)  # 상태 배지에 잠깐 보여 줄 말
    pressed = Signal()  # 버튼을 눌러 상태가 바뀌었다 (창이 큰 글씨 안내를 바로 고친다)

    def __init__(self, marker):
        """marker: 엔진의 MarkerLink."""
        super().__init__()
        self._marker = marker
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self.buttons: dict[str, QPushButton] = {}
        for kind, text in (("SAVE", "저장"), ("RETRY", "다시 하기"), ("MANUAL", "수동"),
                           (UNDO, "마지막 점 되돌리기"), ("CANCEL", "취소")):
            button = QPushButton(text)
            # 화면에 나타나자마자 Enter·스페이스 키로 눌리는 일이 없게, 마우스로만 누를 수 있게 한다
            button.setFocusPolicy(Qt.NoFocus)
            button.clicked.connect(lambda _checked=False, k=kind: self._press(k))
            layout.addWidget(button)
            self.buttons[kind] = button
        self.buttons["SAVE"].setObjectName("primary")

        self.manual_label = QLabel(MANUAL_HELP)
        self.manual_label.setObjectName("hint")
        self.manual_label.setWordWrap(True)
        layout.insertWidget(layout.indexOf(self.buttons["CANCEL"]) + 1, self.manual_label)

        # 글은 버튼 아래에 두고 남는 자리를 모두 준다: 글이 길어져도 잘리지 않고, 버튼이 움직여 잘못 누르는 일도 없다
        self.info_label = QLabel("")
        self.info_label.setObjectName("stats_card")
        self.info_label.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.info_label.setWordWrap(True)
        self.info_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        layout.addWidget(self.info_label, 1)

    def refresh(self) -> None:
        """지금 진행 상태에 맞게 글자와 버튼을 고친다 (매 프레임 불려도 바뀐 것만 고친다)."""
        session = self._marker.session
        if session is None:
            return
        lines = ["<b>마커 캘리브레이션</b>", "", *dot_lines(session)]
        details = detail_lines(session, self._marker.hole_warnings)
        for detail in details:
            lines += ["", detail]
        deciding = session.phase in (Phase.CONFIRM, Phase.CHOICE)
        if deciding or session.phase == Phase.CLICK:
            lines += ["", f"남은 시간 {session.seconds_left(time.time()):.0f}초 (지나면 저장하지 않고 끝남)"]
        text = "<br>".join(lines)
        if self.info_label.text() != text:
            self.info_label.setText(text)
        manual = session.mode == MANUAL
        for kind, enabled in (
            ("SAVE", session.phase == Phase.CONFIRM), ("RETRY", deciding), ("MANUAL", deciding and session.manual_allowed),
            (UNDO, session.can_edit and bool(session.points)), ("CANCEL", True),
        ):
            if self.buttons[kind].isEnabled() != enabled:
                self.buttons[kind].setEnabled(enabled)
        # 숨길 것을 먼저 숨긴다 (둘 다 보이는 순간이 있으면 창이 커질 수 있다)
        for widget, visible in sorted(
            ((self.buttons["MANUAL"], not manual), (self.buttons[UNDO], manual), (self.manual_label, manual)),
            key=lambda pair: pair[1],
        ):
            if widget.isHidden() == visible:
                widget.setVisible(visible)

    def _press(self, kind: str) -> None:
        if kind == UNDO:
            self._marker.undo()
            self.pressed.emit()
            return
        try:
            reason = self._marker.press(kind)
        except Exception:
            logger.exception("마커 캘리브레이션을 저장하지 못했습니다")
            self.message.emit("저장하지 못했습니다 - 기존 값 그대로. 다시 눌러 주세요")
            return
        if reason is not None and self._marker.active:  # 끝났으면 창이 끝난 이유를 대신 보여 준다
            self.message.emit("지금은 할 수 없습니다")
        self.pressed.emit()
