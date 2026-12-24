"""
마커(흰 점) 캘리브레이션을 엔진에 연결하는 모듈 (docs/계획_마커캘리브레이션.md 4단계).

진행 순서와 시간 초과는 src/marker_session.py가 맡는다. 이 모듈은 그것을 엔진과 이어 준다:
시작할 수 있는지 확인, 사진 넘기기, 시작한 앱에만 메시지 보내기, 저장, 끝난 뒤 원래 상태로 되돌리기.

가장 중요한 규칙: **저장(SAVE)을 받기 전에는 기존 캘리브레이션과 settings.json을 바꾸지 않는다.**
계산한 모서리는 MarkerSession 안에만 있고, 엔진의 calibration은 _save()에서만 바꾼다. 진행 중에는
Tracker를 잠가서(calibration_locked) 다른 버튼·명령이 캘리브레이션이나 시작점을 바꾸지 못하게 한다.

쓰는 순서 (src/protocol_handler.py가 이렇게 부른다):
    result = marker.start(...)        # 숫자 = 세션 번호, 글자 = 거절 이유
    (앱에 응답을 보낸 뒤) marker.flush()    # 모아 둔 SHOW/RESULT/END를 보낸다
    reason = marker.command(message, client)  # None = 됨, 글자 = 거절 이유
    (앱에 응답을 보낸 뒤) marker.flush()
flush를 잊어도 다음 사진 때 tick()이 보낸다. 마커 기능을 쓰지 않을 때(session이 None)는 하는 일이 없다.
"""

import copy
import logging
import math
import time

import src.config
from src.marker_calibration import HoleNear, check_markers, markers_near_holes
from src.marker_session import AUTO, MANUAL, MarkerSession, MarkerTimeouts

logger = logging.getLogger("engine")

PROCESSING_CHANGED = "processing_changed"  # 도중에 회전·렌즈·해상도·매트 설정이 바뀜
DEFAULT_CUP_RADIUS_MM = 54.0  # 규격 홀컵 지름 108mm의 절반 (설정 hole.cup_radius_mm이 없을 때)
CLIENT_DISCONNECTED = "client_disconnected"  # 시작한 앱의 연결이 끊김


class MarkerLink:
    """엔진 하나에 하나씩 있다. 진행 중인 MarkerSession과 그것을 시작한 앱을 기억한다."""

    def __init__(self, engine, send_to):
        """send_to(client, dict): 앱 한 대에만 보내는 함수 (이미 끊긴 앱이면 조용히 무시한다)."""
        self._engine = engine
        self._send_to = send_to
        self.session: MarkerSession | None = None
        self._owner = None  # 시작한 앱의 소켓. 다른 앱의 명령은 받지 않는다
        self._last_id = 0
        # 수동 클릭을 받을 엔진 화면이 있는지. 메인 창이 열릴 때 True로 바꾼다 (화면 없는 엔진은 False -> no_ui)
        self.manual_allowed = False
        # 홀컵과 겹치거나 가까운 점들 (진행 중일 때만. 화면이 보여 준다)
        self.hole_warnings: list[HoleNear] = []
        # 마지막으로 끝난 결과: {"saved", "by", "reason", "at"(시각)}. 화면이 왜 끝났는지 보여 준다
        self.last_end: dict | None = None

    @property
    def active(self) -> bool:
        return self.session is not None

    # ------------------------------------------------------------------
    # 시작·명령
    # ------------------------------------------------------------------
    def start(self, markers, mode: str = AUTO, diameter_mm=80, client=None, now: float | None = None):
        """마커 캘리브레이션을 시작한다. 반환: 세션 번호(숫자) 또는 거절 이유(글자).

        거절 이유: "busy", "bad_state", "bad_option", "bad_markers", "no_frame", "no_ui".
        거절되면 아무것도 바뀌지 않는다.
        """
        engine = self._engine
        if self.active:
            return "busy"
        if not engine.tracker.can("calibrate"):
            return "bad_state"  # 추적 대기·추적 중
        if mode not in (AUTO, MANUAL) or not _is_positive(diameter_mm):
            return "bad_option"
        mat_size = (engine.calibration.mat_width_mm, engine.calibration.mat_height_mm)
        problem = check_markers(markers, *mat_size)
        if problem is not None:
            return problem
        if engine.last_raw_frame is None:
            return "no_frame"
        if mode == MANUAL and not self.manual_allowed:
            return "no_ui"
        timeouts = MarkerTimeouts.from_settings((src.config.load_settings().get("marker") or {}).get("timeouts_s"))

        if engine.static_scan_active:
            # 그대로 두면 진행 중에 수집이 끝나 settings.json을 바꾸고, 비춘 점을 컵으로 기억할 수 있다
            engine._cancel_static_scan("마커 캘리브레이션 시작")
        engine.tracker.lock_for_markers()
        engine._idle_ball = None  # 시작 전에 보던 공의 위치를 끝난 뒤의 공과 이어서 보지 않게
        engine._launch_prev = None
        self._last_id += 1
        self._owner = client
        self.session = MarkerSession(
            self._last_id, mode, markers, mat_size, self._save,
            diameter_mm=diameter_mm, manual_allowed=self.manual_allowed, timeouts=timeouts,
        )
        self.session.start(time.time() if now is None else now)
        logger.info("마커 캘리브레이션 시작 (%s, 세션 %d)", "자동" if mode == AUTO else "수동", self._last_id)
        self._check_holes(markers, diameter_mm)
        engine.changed.emit()
        return self._last_id

    def _check_holes(self, markers, diameter_mm: float) -> None:
        """점이 등록된 홀컵과 겹치거나 가까우면 로그에 남긴다. 시작을 막지는 않는다."""
        cup_radius = float(self._engine.hole_settings.get("cup_radius_mm", DEFAULT_CUP_RADIUS_MM))
        self.hole_warnings = markers_near_holes(markers, self._engine.hole_list(), diameter_mm, cup_radius)
        for near in self.hole_warnings:
            logger.warning(
                "마커: %d번 점이 %d번 홀컵과 %s (중심 거리 %.0fmm)%s", near.no, near.hole,
                "겹칩니다" if near.overlap else "가깝습니다", near.distance_mm,
                " - 점을 못 찾거나 위치가 틀어질 수 있습니다" if near.overlap else "",
            )

    def command(self, message: dict, client=None, now: float | None = None) -> str | None:
        """앱의 MARKER 명령을 처리한다. 반환: None = 됨, 글자 = 거절 이유.

        저장하다 오류가 나면 예외를 그대로 올린다 (기존 값은 그대로이고, 다시 저장을 누를 수 있다).
        """
        if not self.active:
            return "no_session"
        if client is not self._owner:
            return "not_owner"
        self._stop_if_processing_changed(time.time())
        return self.session.command(message, time.time() if now is None else now)

    def press(self, kind: str, now: float | None = None) -> str | None:
        """엔진 화면의 버튼 (사람이 누름): "SAVE", "RETRY", "MANUAL", "CANCEL". 반환: None = 됨, 글자 = 거절 이유.

        게임 명령과 같은 규칙이고, END에는 by="user"로 나간다. 저장하다 오류가 나면 예외를 그대로 올린다.
        """
        if not self.active:
            return "no_session"
        now = time.time() if now is None else now
        session = self.session
        self._stop_if_processing_changed(now)
        logger.info("마커: 엔진 화면에서 %s 버튼을 누름", kind)
        try:
            if kind == "SAVE":
                return session.save(now, by="user")
            if kind == "CANCEL":
                return session.cancel(now, by="user")
            return {"RETRY": session.retry, "MANUAL": session.manual}[kind](now)
        finally:
            self.flush()

    def _stop_if_processing_changed(self, now: float) -> None:
        """렌즈 설정 등을 바꾼 직후, 다음 사진이 오기 전에 버튼·클릭이 온 경우도 막는다."""
        if not self._same_processing():
            self.session.cancel(now, by="engine", reason=PROCESSING_CHANGED)

    # ------------------------------------------------------------------
    # 수동: 엔진 화면에서 점 찍기 (좌표는 처리 프레임의 픽셀). 저장된 캘리브레이션은 바뀌지 않는다
    # ------------------------------------------------------------------
    def click(self, x: float, y: float):
        """다음 번호의 점을 찍는다. 반환: (점 번호, 흰 점에 붙었는지) 또는 찍을 차례가 아니면 None."""
        if not self.active:
            return None
        now, session = time.time(), self.session
        self._stop_if_processing_changed(now)
        no = session.next_click
        result = session.click(x, y, now)
        if result is not None:
            logger.info("마커 수동: %d번 점 클릭 (%.0f, %.0f)px -> %s", no, x, y, (
                f"흰 점에 붙임 ({result.spot.x:.1f}, {result.spot.y:.1f})" if result.spot is not None
                else f"흰 점을 못 찾아({result.reason}) 클릭한 위치를 씀"
            ))
        self.flush()
        return None if result is None else (no, result.spot is not None)

    def undo(self) -> bool:
        """마지막으로 찍은 점 하나를 되돌린다."""
        return self._edit("마지막 점 되돌리기", lambda session, now: session.undo_click(now))

    def move(self, no: int, x: float, y: float) -> bool:
        """찍은 점을 (x, y)로 옮긴다."""
        return self._edit(f"{no}번 점을 ({x:.0f}, {y:.0f})px로 옮김", lambda session, now: session.move_point(no, x, y, now))

    def _edit(self, text: str, action) -> bool:
        if not self.active:
            return False
        now = time.time()
        self._stop_if_processing_changed(now)
        done = action(self.session, now)
        if done:
            logger.info("마커 수동: %s", text)
        self.flush()
        return done

    # ------------------------------------------------------------------
    # 진행 (엔진이 부른다)
    # ------------------------------------------------------------------
    def add_frame(self, frame, now: float) -> None:
        """전처리가 끝난 사진 한 장을 넘긴다."""
        if self.active:
            self.session.add_frame(frame, now, now)

    def tick(self, now: float) -> None:
        """시간 초과를 검사하고 메시지를 보낸다. 카메라가 끊겨도 계속 불러야 한다."""
        if self.active:
            self.session.tick(now)
            self.flush()

    def cancel(self, reason: str) -> None:
        """엔진이 스스로 멈춘다. 저장하지 않고 원래 상태로 돌아간다."""
        if self.active:
            self.session.cancel(time.time(), by="engine", reason=reason)
            self.flush()

    def on_client_disconnected(self, client) -> None:
        """앱의 연결이 끊겼다. 시작한 앱이면 바로 취소한다 (다른 앱이면 계속한다)."""
        if self.active and client is self._owner:
            self.cancel(CLIENT_DISCONNECTED)

    def flush(self) -> None:
        """모아 둔 메시지를 시작한 앱에 보내고, 끝났으면 뒷정리를 한다."""
        session = self.session
        if session is None:
            return
        for event in session.take_events():
            self._log(event)
            if self._owner is not None:
                self._send_to(self._owner, event)
        if session.ended:
            self._finish(session)

    def _same_processing(self) -> bool:
        pre, checked = self._engine.preprocessor, self._engine._checked_processing
        return checked is not None and checked[1:] == (pre.undistort_k1, pre.lens_signature)

    # ------------------------------------------------------------------
    # 저장·끝
    # ------------------------------------------------------------------
    def _save(self, corners: list) -> None:
        """사용자가 확인했다: 새 모서리를 적용하고 settings.json에 저장한다.

        기존 calibration은 고치지 않고 복사본에 적용한다. 저장이 실패하면 메모리와 파일을 모두 원래대로 돌린다.
        """
        engine = self._engine
        old, path = engine.calibration, src.config.SETTINGS_PATH
        old_warning = engine.calibration_warning
        old_file = path.read_bytes() if path.exists() else None
        new = copy.copy(old)
        new.set_corners(corners, exact=True)  # 소수까지 저장한다 (정수로 자르면 몇 mm 틀어진다)
        engine.calibration = new
        try:
            engine._save_calibration()
        except Exception:
            engine.calibration, engine.calibration_warning = old, old_warning
            engine._update_calibration_notice()
            try:
                if old_file is not None:
                    path.write_bytes(old_file)  # 쓰다가 멈춘 파일이 남지 않게
            except OSError:
                logger.exception("설정 파일을 원래대로 돌리지 못했습니다: %s", path)
            raise
        engine.calibration_proposal = None
        engine.corner_problem = None

    def _finish(self, session: MarkerSession) -> None:
        engine = self._engine
        self.session, self._owner = None, None
        self.hole_warnings = []
        # 전에 캘리브레이션이 있던 자동 흐름이면 READY로 가서 바로 공을 기다린다. 아니면 시작 전 상태로
        engine.tracker.unlock_after_markers(saved=session.saved, ready=engine._auto_active())
        engine.search.reset()
        engine.auto.reset()
        if not (session.saved and engine.finish_calibration()):
            engine.auto_changed.emit()
            engine.changed.emit()

    def _log(self, event: dict) -> None:
        """현장 로그로 원인을 찾을 수 있게 결과와 끝난 이유를 남긴다."""
        session, kind = self.session, event["event"]
        if kind == "SHOW":
            logger.info("마커: 점 %s 켜기 요청 (단계 %d)", event["on"] or "모두 끔", event["step"])
        elif kind == "RESULT":
            logger.info(
                "마커 결과: %s%s, 경고 %s, 모서리 %s", event["result"],
                f" ({event['reason']})" if "reason" in event else "", event["warnings"] or "없음", session.corners,
            )
            for marker in event["markers"]:
                spot = session.spots.get(marker["no"])
                logger.info("  점 %d: %s", marker["no"], marker.get("reason") if marker["result"] == "NG" else (
                    spot if spot is not None else f"({marker['x_px']}, {marker['y_px']})px 클릭한 위치"
                ))
        elif kind == "END":
            self.last_end = {key: event[key] for key in ("saved", "by", "reason")} | {"at": time.time()}
            logger.info(
                "마커 캘리브레이션 끝 (세션 %d): %s", session.session_id,
                "저장함" if event["saved"] else f"저장하지 않음 - {event['reason']}, 기존 캘리브레이션 유지",
            )


def _is_positive(value) -> bool:
    """0보다 큰 보통 숫자인지 (True/False, 글자, 무한대, NaN은 아님)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0
