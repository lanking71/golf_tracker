"""
마커 캘리브레이션 한 번의 '진행 순서'를 맡는 모듈 (docs/계획_마커캘리브레이션.md 3단계, 1-2 ~ 1-5장).

자동:  끈 사진 -> 1번 켠 사진 -> 끈 사진 -> 2번 ... -> 끈 사진 -> 결과 -> 확인(저장/취소)
수동:  끈 사진 -> 네 점을 모두 켠 사진 -> 사용자가 1~4번을 차례로 클릭 -> 결과 -> 확인(저장/취소)

이 모듈은 카메라·화면(Qt)·통신을 모른다. 엔진(4단계)이 다음처럼 부른다.
- 시작할 때 start(now), 매 프레임 add_frame(frame, taken_at, now), 카메라가 끊겨도 계속 tick(now)
- 게임이 보낸 MARKER 명령은 command(message, now), 엔진 화면 버튼은 save()/retry()/manual()/cancel()에 by="user"
- 그때마다 take_events()로 게임에 보낼 메시지를 꺼내 보낸다. 명령의 OK/NG 응답을 먼저 보내고 꺼낸 메시지를 보낸다.

기존 캘리브레이션은 전혀 건드리지 않는다. 계산한 모서리는 corners에만 있고, 저장은 사용자가 확인했을 때
엔진이 넘겨준 save_corners 함수로만 한다. now와 taken_at은 같은 시계(초)여야 한다.
"""

import enum
from collections.abc import Callable
from dataclasses import dataclass, fields

import numpy as np

from src.marker_calibration import compute_mat_corners, dot_warnings
from src.marker_finder import (
    NOT_FOUND,
    FindResult,
    MarkerSpot,
    combine_frames,
    find_marker,
    marker_diameter_range,
    snap_to_marker,
)

AUTO = "auto"
MANUAL = "manual"
FRAMES_PER_STEP = 10  # 한 단계에서 모을 사진 수
CLICK_USED = "click_used"  # 경고: 흰 점을 못 찾아 클릭(끌어 놓은) 위치를 그대로 씀
MARKER_NOT_FOUND = "marker_not_found"


@dataclass
class MarkerTimeouts:
    """기다리는 시간(초). 계획서 1-4장."""

    show: float = 3.0  # SHOW 뒤 게임의 SHOWN
    settle: float = 0.5  # SHOWN 뒤 화면·카메라 밝기가 안정되기를 기다림 (이 뒤에 찍힌 사진만 쓴다)
    collect: float = 5.0  # 그 뒤 한 단계에 필요한 사진 모으기
    auto_total: float = 60.0  # 자동 찾기 전체
    choice: float = 60.0  # 실패한 뒤 사용자의 선택
    click: float = 180.0  # 수동에서 마지막 클릭 뒤
    confirm: float = 120.0  # 성공한 결과 확인(저장/취소)

    @classmethod
    def from_settings(cls, settings: dict | None) -> "MarkerTimeouts":
        """설정 dict에서 읽는다. 없거나 잘못된 값(글자, 0 이하)은 기본값을 쓴다."""
        values = {}
        for item in fields(cls):
            value = (settings or {}).get(item.name)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value < float("inf"):
                values[item.name] = float(value)
        return cls(**values)


# 수동에서 흰 점에 붙지 않은 점의 위치를 어떻게 정했는지 (화면에 알려 준다)
CLICKED = "clicked"
DRAGGED = "dragged"


class Phase(enum.Enum):
    """지금 무엇을 기다리는지."""

    NEW = "new"
    WAIT_SHOWN = "wait_shown"  # 게임이 '켰다'고 하기를
    COLLECT = "collect"  # 사진이 모이기를
    CLICK = "click"  # 사용자가 점을 클릭하기를 (수동)
    CHOICE = "choice"  # 실패: 다시 하기/수동/취소
    CONFIRM = "confirm"  # 성공: 저장/취소
    ENDED = "ended"


class MarkerSession:
    """마커 캘리브레이션 한 번. 끝나면(ended) 버리고 다음에는 새로 만든다."""

    def __init__(
        self,
        session_id: int,
        mode: str,
        markers: list[dict],
        mat_size_mm: tuple[float, float],
        save_corners: Callable[[list], None],
        diameter_mm: float = 80.0,
        manual_allowed: bool = True,
        timeouts: MarkerTimeouts | None = None,
    ):
        """markers는 check_markers()를 통과한 것이어야 한다. manual_allowed: 엔진 화면이 없으면 False."""
        self.session_id = session_id
        self.mode = mode
        self.markers = sorted(markers, key=lambda m: m["no"])
        self.mat_size_mm = mat_size_mm
        self.diameter_mm = diameter_mm
        self.manual_allowed = manual_allowed
        self.timeouts = timeouts or MarkerTimeouts()
        self._save_corners = save_corners

        self.phase = Phase.NEW
        self.step = 0  # SHOW마다 1씩 커진다. 다시 하기를 해도 이어서 커진다 (늦은 답을 걸러 내려고)
        self.points: dict[int, tuple[float, float]] = {}  # 점 번호 -> 픽셀 중심
        self.spots: dict[int, MarkerSpot] = {}  # 찾은 점의 자세한 값 (클릭 위치를 그대로 쓴 점은 없다)
        self.failures: dict[int, str] = {}  # 점 번호 -> 못 찾은 이유
        self.placed: dict[int, str] = {}  # 흰 점에 붙지 않은 점 번호 -> CLICKED(클릭한 위치) / DRAGGED(끌어서 옮김)
        self.corners: list | None = None  # 계산한 매트 끝점 (화면에 테두리를 그리는 데 쓴다)
        self.problem: str | None = None
        self.warnings: list[str] = []
        self.saved = False
        self.end_reason: str | None = None

        self._events: list[dict] = []
        self._plan: list[list[int]] = []  # 앞으로 켤 점 목록들
        self._on: list[int] = []  # 지금 켜 달라고 한 점들
        self.lit: list[int] = []  # 게임이 '켰다'고 답한 점들 (다음 답이 올 때까지 매트에 비치고 있다. 시뮬레이터가 그린다)
        self._deadline = float("inf")
        self._auto_deadline = float("inf")
        self._use_after = float("inf")  # 이 시각 뒤에 찍은 사진만 쓴다
        self._frames: list[np.ndarray] = []
        self._frame_shape: tuple | None = None
        self._off: np.ndarray | None = None  # 바로 앞의 끈 사진
        self._lit: tuple[int, np.ndarray] | None = None  # (켠 점 번호, 사진) - 뒤의 끈 사진을 기다리는 중
        self._all_on: np.ndarray | None = None  # 수동: 네 점을 모두 켠 사진

    # ------------------------------------------------------------------
    # 밖에서 보는 상태
    # ------------------------------------------------------------------
    @property
    def ended(self) -> bool:
        return self.phase == Phase.ENDED

    @property
    def next_click(self) -> int | None:
        """수동에서 지금 클릭할 점 번호. 클릭할 차례가 아니면 None."""
        if self.phase != Phase.CLICK:
            return None
        return next(m["no"] for m in self.markers if m["no"] not in self.points)

    @property
    def searching(self) -> int | None:
        """자동에서 지금 찾고 있는 점 번호. 찾는 중이 아니면 None (앞뒤의 끈 사진을 찍는 때도 그 점을 찾는 중으로 본다)."""
        if self.mode != AUTO or self.phase not in (Phase.WAIT_SHOWN, Phase.COLLECT):
            return None
        done = self.points.keys() | self.failures.keys()
        return next((m["no"] for m in self.markers if m["no"] not in done), None)

    @property
    def can_edit(self) -> bool:
        """수동에서 지금 점을 찍거나 고칠 수 있는지 (결과가 나온 뒤에도 끝내기 전까지는 고칠 수 있다)."""
        return self.mode == MANUAL and self.phase in (Phase.CLICK, Phase.CONFIRM, Phase.CHOICE)

    def seconds_left(self, now: float) -> float:
        """지금 기다리는 것의 남은 시간(초). 화면에 보여 주는 데 쓴다."""
        return max(0.0, self._deadline - now)

    def take_events(self) -> list[dict]:
        """게임에 보낼 메시지를 순서대로 꺼낸다 (꺼낸 것은 비워진다)."""
        events, self._events = self._events, []
        return events

    # ------------------------------------------------------------------
    # 진행
    # ------------------------------------------------------------------
    def start(self, now: float) -> None:
        """처음 시작하거나(NEW) 처음부터 다시 한다. 끈 사진부터 찍는다."""
        self.points, self.spots, self.failures, self.placed = {}, {}, {}, {}
        self.corners, self.problem, self.warnings = None, None, []
        self._off = self._lit = self._all_on = None
        numbers = [m["no"] for m in self.markers]
        if self.mode == AUTO:
            self._plan = [[]]
            for no in numbers:
                self._plan += [[no], []]
            self._auto_deadline = now + self.timeouts.auto_total
        else:
            self._plan = [[], numbers]
            self._auto_deadline = float("inf")
        self._show_next(now)

    def _show_next(self, now: float) -> None:
        self._on = self._plan.pop(0)
        self.step += 1
        self._frames = []
        self.phase = Phase.WAIT_SHOWN
        self._deadline = now + self.timeouts.show
        self._emit("SHOW", step=self.step, on=list(self._on), timeout_ms=self._ms(self.timeouts.show))

    def tick(self, now: float) -> None:
        """시간 초과를 검사한다. 카메라가 끊겨 사진이 없어도 계속 불러야 한다."""
        if self.phase in (Phase.NEW, Phase.ENDED):
            return
        if now >= self._auto_deadline:
            return self._end("auto_timeout")
        if now >= self._deadline:
            self._end({
                Phase.WAIT_SHOWN: "show_timeout",
                Phase.COLLECT: "camera_lost",
                Phase.CLICK: "manual_timeout",
                Phase.CHOICE: "choice_timeout",
                Phase.CONFIRM: "confirm_timeout",
            }[self.phase])

    def add_frame(self, frame: np.ndarray, taken_at: float, now: float) -> None:
        """전처리(회전·렌즈 보정)가 끝난 사진 한 장. taken_at: 찍은 시각. 필요 없는 때의 사진은 무시한다."""
        self.tick(now)
        if self.phase != Phase.COLLECT or taken_at < self._use_after:
            return
        if self._frame_shape is None:
            self._frame_shape = frame.shape[:2]
        elif self._frame_shape != frame.shape[:2]:
            return self._end("processing_changed")  # 도중에 화면 크기가 바뀌면 앞의 사진과 비교할 수 없다
        # 한 장씩 흑백으로 바꿔 둔다 (메모리 1/3)
        self._frames.append(combine_frames([frame]).astype(np.uint8))
        if len(self._frames) >= FRAMES_PER_STEP:
            picture, self._frames = combine_frames(self._frames), []
            self._step_done(picture, now)

    def _step_done(self, picture: np.ndarray, now: float) -> None:
        """한 단계의 사진이 다 모였다."""
        if self.mode == MANUAL:
            if not self._on:
                self._off = picture
                return self._show_next(now)
            self._all_on = picture
            self.phase = Phase.CLICK
            self._deadline = now + self.timeouts.click
            return None
        if self._on:
            self._lit = (self._on[0], picture)
        else:
            if self._lit is not None:
                no, lit = self._lit
                self._remember(no, find_marker(lit, [self._off, picture], self._diameter_range()))
                self._lit = None
            self._off = picture
        if self._plan:
            return self._show_next(now)
        self._auto_deadline = float("inf")
        return self._finish(now)

    def _diameter_range(self) -> tuple[float, float]:
        return marker_diameter_range(self._frame_shape[1], self.mat_size_mm[0], self.diameter_mm)

    def _remember(self, no: int, result: FindResult) -> None:
        if result.spot is None:
            self.failures[no] = result.reason or NOT_FOUND
        else:
            self.spots[no] = result.spot
            self.points[no] = (result.spot.x, result.spot.y)

    def _finish(self, now: float) -> None:
        """점 찾기가 끝났다: 매트 끝점을 계산하고 결과를 알린다. (수동에서 점을 끌어 고친 뒤에도 부른다)"""
        self.corners, self.problem, self.warnings = None, None, []
        if self.failures:
            self.problem = MARKER_NOT_FOUND
        else:
            height, width = self._frame_shape
            result = compute_mat_corners(self.markers, self.points, *self.mat_size_mm, (width, height))
            self.corners, self.problem = result.corners, result.problem
            if self.problem is None:
                self.warnings = result.warnings + dot_warnings(
                    self.markers, self.spots, self.corners, *self.mat_size_mm, self.diameter_mm
                )
                if len(self.spots) < len(self.points):
                    self.warnings.append(CLICK_USED)
        limit = self.timeouts.confirm if self.problem is None else self.timeouts.choice
        self.phase = Phase.CONFIRM if self.problem is None else Phase.CHOICE
        self._deadline = now + limit
        self._emit("RESULT", **self._result_fields(), timeout_ms=self._ms(limit))

    def _result_fields(self) -> dict:
        markers = []
        for marker in self.markers:
            no = marker["no"]
            if no in self.points:
                x, y = self.points[no]
                markers.append({"no": no, "result": "OK", "x_px": round(x, 2), "y_px": round(y, 2)})
            else:
                markers.append({"no": no, "result": "NG", "reason": self.failures[no]})
        result = {"result": "OK" if self.problem is None else "NG", "mode": self.mode}
        if self.problem is not None:
            result["reason"] = self.problem
        result["markers"] = markers
        if self.problem is None:
            result["corners"] = [[round(x, 2), round(y, 2)] for x, y in self.corners]
        result["warnings"] = list(self.warnings)
        return result

    # ------------------------------------------------------------------
    # 수동: 엔진 화면에서 클릭·끌기
    # ------------------------------------------------------------------
    def click(self, x: float, y: float, now: float) -> FindResult | None:
        """next_click번 점을 클릭했다. 근처의 흰 점 중심에 붙이고, 못 찾으면 클릭한 위치를 쓴다.

        반환: 클릭할 차례가 아니면 None, 아니면 찾기 결과 (spot이 None이면 클릭 위치를 썼다고 화면에 알려 준다).
        """
        self.tick(now)
        no = self.next_click
        if no is None or not self._inside_picture(x, y):
            return None
        result = snap_to_marker(self._all_on, (x, y), self._diameter_range(), off=self._off)
        if result.spot is None:
            self.points[no] = (float(x), float(y))
            self.placed[no] = CLICKED
        else:
            self._remember(no, result)
        self._deadline = now + self.timeouts.click
        if len(self.points) == len(self.markers):
            self._finish(now)
        return result

    def undo_click(self, now: float) -> bool:
        """마지막으로 찍은 점 하나를 되돌린다. 네 점을 다 찍어 결과가 나온 뒤에도 되며, 다시 클릭할 차례가 된다."""
        self.tick(now)
        if not self.can_edit or not self.points:
            return False
        no = max(self.points)  # 번호 순서대로 찍으므로 가장 큰 번호가 마지막이다
        del self.points[no]
        self.spots.pop(no, None)
        self.placed.pop(no, None)
        self.corners, self.problem, self.warnings = None, None, []  # 앞의 결과는 이제 쓸 수 없다
        self.phase = Phase.CLICK
        self._deadline = now + self.timeouts.click
        return True

    def move_point(self, no: int, x: float, y: float, now: float) -> bool:
        """찍은 점을 끌어서 고친다. 사람이 고른 위치이므로 흰 점에 다시 붙이지 않는다.

        네 점을 다 찍은 뒤면 다시 계산해서 결과를 새로 보낸다. 아직 찍는 중이면 위치만 바꾼다.
        """
        self.tick(now)
        if not self.can_edit:
            return False
        if no not in self.points or not self._inside_picture(x, y):
            return False
        self.points[no] = (float(x), float(y))
        self.spots.pop(no, None)
        self.placed[no] = DRAGGED
        if self.phase == Phase.CLICK:
            self._deadline = now + self.timeouts.click
        else:
            self._finish(now)
        return True

    def _inside_picture(self, x: float, y: float) -> bool:
        height, width = self._frame_shape
        return 0 <= x < width and 0 <= y < height

    # ------------------------------------------------------------------
    # 명령 (게임의 MARKER 명령, 엔진 화면의 버튼). 반환: None = 됨, 글자 = 거절 이유
    # ------------------------------------------------------------------
    def command(self, message: dict, now: float) -> str | None:
        """게임이 보낸 {"cmd":"MARKER","type":...,"session":...}를 처리한다."""
        self.tick(now)
        if self.ended:
            return "no_session"
        session = message.get("session")
        if isinstance(session, bool) or session != self.session_id:
            return "bad_session"
        kind = message.get("type")
        if kind == "SHOWN":
            return self._shown(message.get("step"), now)
        actions = {"SAVE": self.save, "RETRY": self.retry, "MANUAL": self.manual, "CANCEL": self.cancel}
        if not isinstance(kind, str) or kind not in actions:
            return "bad_type"
        return actions[kind](now)

    def _shown(self, step, now: float) -> str | None:
        if isinstance(step, bool) or step != self.step:
            return "bad_step"  # 지난 SHOW의 늦은 답
        if self.phase == Phase.WAIT_SHOWN:
            self.lit = list(self._on)
            self.phase = Phase.COLLECT
            self._use_after = now + self.timeouts.settle
            self._deadline = self._use_after + self.timeouts.collect
        return None  # 같은 답이 두 번 와도 문제없다 (기다리는 시간은 처음 받은 때부터 그대로 센다)

    def save(self, now: float, by: str = "game") -> str | None:
        """사용자가 확인했다: 저장하고 끝낸다. 저장 함수가 오류를 내면 끝내지 않고 오류를 그대로 올린다."""
        self.tick(now)
        if self.ended:
            return "no_session"
        if self.phase != Phase.CONFIRM:
            return "bad_state"
        self._save_corners(list(self.corners))
        self.saved = True
        self._end(None, by)
        return None

    def retry(self, now: float) -> str | None:
        """같은 방법으로 처음부터 다시 한다."""
        return self._restart(self.mode, now)

    def manual(self, now: float) -> str | None:
        """수동으로 바꿔 처음부터 다시 한다."""
        if not self.ended and not self.manual_allowed:
            return "no_ui"
        return self._restart(MANUAL, now)

    def _restart(self, mode: str, now: float) -> str | None:
        self.tick(now)
        if self.ended:
            return "no_session"
        if self.phase not in (Phase.CHOICE, Phase.CONFIRM):
            return "bad_state"
        self.mode = mode
        self.start(now)
        return None

    def cancel(self, now: float, by: str = "game", reason: str = "cancelled") -> str | None:
        """취소한다. 엔진이 스스로 멈출 때(processing_changed 등)는 by="engine"과 이유를 준다."""
        if self.ended:
            return "no_session"
        self._end(reason, by)
        return None

    def _end(self, reason: str | None, by: str = "engine") -> None:
        self.phase = Phase.ENDED
        self.end_reason = reason
        self._frames, self._off, self._lit, self._all_on = [], None, None, None  # 사진 메모리를 바로 비운다
        self._emit("END", saved=self.saved, by=by, reason=reason)

    def _emit(self, event: str, **values) -> None:
        self._events.append({"cmd": "MARKER", "event": event, "session": self.session_id, **values})

    @staticmethod
    def _ms(seconds: float) -> int:
        return int(round(seconds * 1000))
