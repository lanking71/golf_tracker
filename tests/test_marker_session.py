"""
마커 캘리브레이션 3단계 테스트: 진행 순서와 시간 초과 (src/marker_session.py).

가짜 시계와 가짜 게임을 쓴다. 가짜 게임은 엔진이 켜라는 점을 켜고(그림에 그리고) '켰다'고 답한다.
작은 화면(960x540)에 현장과 같은 모양의 매트를 그려서, 실제로 점을 찾아 모서리까지 계산한다.
"""

import unittest

import numpy as np

from src.marker_session import AUTO, CLICKED, DRAGGED, FRAMES_PER_STEP, MANUAL, MarkerSession, MarkerTimeouts, Phase
from tests.marker_scene import SITE, Scene, W, H

SIZE = (960, 540)
CORNERS = [(x / 2, y / 2) for x, y in SITE]
ENDS = [(150, 150), (W - 150, 150), (W - 150, H - 150), (150, H - 150)]


def make_markers(order=(2, 3, 0, 1)):
    return [{"no": n, "x_mm": ENDS[i][0], "y_mm": ENDS[i][1]} for n, i in enumerate(order, start=1)]


class Pictures:
    """켠 점 목록 -> 사진. 같은 사진은 한 번만 그린다 (테스트를 빠르게)."""

    def __init__(self, prepare=None):
        self.scene = Scene(SIZE, seed=3, noise=2.0, corners=CORNERS)
        if prepare:
            prepare(self.scene)
        self.cache = {}

    def get(self, points_mm):
        key = tuple(sorted(points_mm))
        if key not in self.cache:
            light = np.zeros((SIZE[1], SIZE[0]), np.float32)
            for x, y in key:
                light = np.maximum(light, self.scene.light(x, y))
            self.cache[key] = self.scene.shoot(light, count=1)[0]
        return self.cache[key]


PICTURES = Pictures()


class SessionTestCase(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.saved = []
        self.events = []  # 게임이 받은 메시지 전부
        self.lit = []  # 게임이 지금 켜 둔 점 번호
        self.broken = set()  # 켜라고 해도 안 켜지는 점
        self.pictures = PICTURES
        self.true_markers = {m["no"]: m for m in make_markers()}  # 점이 실제로 비치는 자리

    def begin(self, mode=AUTO, **kwargs):
        kwargs.setdefault("markers", make_markers())
        self.session = MarkerSession(7, mode, mat_size_mm=(W, H), save_corners=self.saved.append, **kwargs)
        self.session.start(self.now)
        self.receive()

    def receive(self):
        new = self.session.take_events()
        self.events += new
        return new

    def last(self, event):
        return [m for m in self.events if m["event"] == event][-1]

    def send(self, kind, **values):
        """게임이 명령을 보낸다. 거절 이유(None = OK)를 돌려준다."""
        reason = self.session.command({"cmd": "MARKER", "type": kind, "session": 7, **values}, self.now)
        self.receive()
        return reason

    def frame(self, dt=0.05):
        self.now += dt
        on = [no for no in self.lit if no not in self.broken]
        picture = self.pictures.get([(self.true_markers[n]["x_mm"], self.true_markers[n]["y_mm"]) for n in on])
        self.session.add_frame(picture, self.now, self.now)
        self.receive()

    def answer_show(self):
        """마지막 SHOW대로 점을 켜고 '켰다'고 답한 뒤, 그 단계가 끝날 때까지 사진을 보낸다."""
        show = self.last("SHOW")
        self.lit = show["on"]
        self.assertIsNone(self.send("SHOWN", step=show["step"]))
        for _ in range(60):
            if self.session.phase != Phase.COLLECT:
                return
            self.frame()
        self.fail("사진을 충분히 보냈는데 단계가 끝나지 않음")

    def play(self):
        """켜라는 신호가 더 없을 때까지 게임이 답한다."""
        while self.session.phase == Phase.WAIT_SHOWN:
            self.answer_show()

    def click_all(self, shift=(3, -4)):
        for no in (1, 2, 3, 4):
            self.assertEqual(self.session.next_click, no)
            m = self.true_markers[no]
            x, y = self.pictures.scene.px(m["x_mm"], m["y_mm"])
            result = self.session.click(x + shift[0], y + shift[1], self.now)
            self.assertIsNotNone(result.spot)
        self.receive()

    def assertCornersNear(self, corners, delta=0.4):
        for got, want in zip(corners, CORNERS):
            self.assertLess(np.hypot(got[0] - want[0], got[1] - want[1]), delta)

    def assertEnded(self, reason, by="engine", saved=False):
        """END를 한 번만 보냈고, 저장하지 않았으며, 그 뒤에는 아무 일도 일어나지 않는지."""
        ends = [m for m in self.events if m["event"] == "END"]
        self.assertEqual(ends, [
            {"cmd": "MARKER", "event": "END", "session": 7, "saved": saved, "by": by, "reason": reason}
        ])
        self.assertTrue(self.session.ended)
        self.assertEqual(len(self.saved), 1 if saved else 0)
        for kind in ("SHOWN", "SAVE", "RETRY", "MANUAL", "CANCEL"):
            self.assertEqual(self.send(kind, step=self.session.step), "no_session")
        self.session.tick(self.now + 1000)
        self.assertEqual(self.receive(), [])
        self.assertEqual(len(self.saved), 1 if saved else 0)


class AutoOrderTests(SessionTestCase):
    def test_normal_order_and_save(self):
        self.begin()
        self.assertEqual(self.events, [{
            "cmd": "MARKER", "event": "SHOW", "session": 7, "step": 1, "on": [], "timeout_ms": 3000,
        }])
        self.play()
        shows = [m for m in self.events if m["event"] == "SHOW"]
        self.assertEqual([m["on"] for m in shows], [[], [1], [], [2], [], [3], [], [4], []])
        self.assertEqual([m["step"] for m in shows], list(range(1, 10)))

        result = self.events[-1]
        self.assertEqual(
            {k: result[k] for k in ("cmd", "event", "session", "result", "mode", "warnings", "timeout_ms")},
            {"cmd": "MARKER", "event": "RESULT", "session": 7, "result": "OK", "mode": "auto", "warnings": [],
             "timeout_ms": 120000},
        )
        self.assertNotIn("reason", result)
        self.assertEqual([(m["no"], m["result"]) for m in result["markers"]], [(n, "OK") for n in (1, 2, 3, 4)])
        self.assertCornersNear(result["corners"])
        self.assertEqual(self.saved, [])  # 확인하기 전에는 저장하지 않는다

        self.assertIsNone(self.send("SAVE"))
        self.assertCornersNear(self.saved[0])
        self.assertEnded(None, by="game", saved=True)

    def test_save_from_engine_screen(self):
        self.begin()
        self.play()
        self.assertIsNone(self.session.save(self.now, by="user"))
        self.receive()
        self.assertEnded(None, by="user", saved=True)

    def test_save_error_does_not_end_the_session(self):
        self.begin()
        self.play()

        def broken(_corners):
            raise OSError("디스크 오류")

        self.session._save_corners = broken
        with self.assertRaises(OSError):
            self.send("SAVE")
        self.assertEqual(self.session.phase, Phase.CONFIRM)
        self.assertFalse(self.session.saved)

    def test_normal_run_takes_about_ten_seconds(self):
        self.begin()
        self.play()
        self.assertLess(self.now - 100.0, 12)

    def test_pictures_before_the_light_settles_are_not_used(self):
        """켠 직후의 사진(아직 이전 그림일 수 있음)은 버린다. 받은 시각이 아니라 찍은 시각으로 본다."""
        self.begin()
        self.send("SHOWN", step=1)
        shown_at = self.now
        picture = self.pictures.get([])
        for _ in range(FRAMES_PER_STEP * 2):
            self.now += 0.05
            self.session.add_frame(picture, shown_at + 0.49, self.now)  # 늦게 도착한 옛날 사진
        self.assertEqual(self.session.phase, Phase.COLLECT)
        for _ in range(FRAMES_PER_STEP):
            self.session.add_frame(picture, shown_at + 0.5, self.now)
        self.assertEqual(self.session.phase, Phase.WAIT_SHOWN)
        self.assertEqual(self.session.step, 2)

    def test_missing_dot_reports_its_number(self):
        self.begin()
        self.broken = {3}
        self.play()
        result = self.events[-1]
        self.assertEqual((result["result"], result["reason"]), ("NG", "marker_not_found"))
        self.assertEqual(result["timeout_ms"], 60000)
        self.assertNotIn("corners", result)
        self.assertEqual(result["markers"][2], {"no": 3, "result": "NG", "reason": "not_found"})
        self.assertEqual([m["result"] for m in result["markers"]], ["OK", "OK", "NG", "OK"])
        self.assertEqual(self.send("SAVE"), "bad_state")
        self.assertEqual(self.saved, [])

    def test_mm_rotated_180_is_reported_and_cannot_be_saved(self):
        self.begin(markers=make_markers(order=(0, 1, 2, 3)))  # 점이 비치는 자리(true_markers)와 180도 반대
        self.play()
        self.assertEqual(self.events[-1]["reason"], "rotated_180")
        self.assertEqual([m["result"] for m in self.events[-1]["markers"]], ["OK"] * 4)
        self.assertEqual(self.send("SAVE"), "bad_state")

    def test_picture_size_change_stops_the_session(self):
        self.begin()
        self.answer_show()
        self.send("SHOWN", step=2)
        self.now += 1
        self.session.add_frame(np.zeros((100, 200, 3), np.uint8), self.now, self.now)
        self.receive()
        self.assertEnded("processing_changed")


class ManualOrderTests(SessionTestCase):
    def test_off_picture_first_then_four_dots_then_clicks(self):
        self.begin(MANUAL)
        self.play()
        self.assertEqual([m["on"] for m in self.events], [[], [1, 2, 3, 4]])
        self.click_all()
        result = self.events[-1]
        self.assertEqual((result["event"], result["result"], result["mode"]), ("RESULT", "OK", "manual"))
        self.assertEqual(result["warnings"], [])
        self.assertCornersNear(result["corners"])
        self.assertIsNone(self.send("SAVE"))
        self.assertEnded(None, by="game", saved=True)

    def test_shadow_edges_on_the_dots(self):
        """그림자 경계가 점 위를 지나도 끈 사진 덕분에 클릭으로 정확히 찾는다."""
        def shadows(scene):
            scene.add_shadow(offset=scene.px(150, 150)[0] / scene.width)
            scene.add_shadow(offset=scene.px(W - 150, 150)[0] / scene.width)

        self.pictures = Pictures(shadows)
        self.begin(MANUAL)
        self.play()
        self.click_all()
        self.assertEqual(self.events[-1]["warnings"], [])
        self.assertCornersNear(self.events[-1]["corners"])

    def test_click_position_is_used_when_no_dot_is_there(self):
        self.begin(MANUAL)
        self.broken = {2}
        self.play()
        for no in (1, 2, 3, 4):
            x, y = self.pictures.scene.px(self.true_markers[no]["x_mm"], self.true_markers[no]["y_mm"])
            result = self.session.click(x, y, self.now)
            self.assertEqual(result.spot is None, no == 2)
            if no == 2:
                self.assertEqual(self.session.points[2], (x, y))
        self.receive()
        self.assertEqual(self.events[-1]["result"], "OK")
        self.assertEqual(self.events[-1]["warnings"], ["click_used"])

    def test_clicks_are_ignored_when_not_asked(self):
        self.begin(MANUAL)
        self.assertIsNone(self.session.click(100, 100, self.now))  # 아직 사진을 찍기 전
        self.play()
        self.assertIsNone(self.session.click(-1, 100, self.now))  # 화면 밖
        self.assertIsNone(self.session.click(100, SIZE[1], self.now))
        self.assertEqual(self.session.next_click, 1)
        self.click_all()
        self.assertIsNone(self.session.click(100, 100, self.now))  # 다 찍은 뒤

    def test_undo_last_click(self):
        self.begin(MANUAL)
        self.play()
        self.assertFalse(self.session.undo_click(self.now))
        self.session.click(300, 300, self.now)
        self.assertEqual(self.session.next_click, 2)
        self.assertTrue(self.session.undo_click(self.now))
        self.click_all()
        self.assertEqual(self.events[-1]["warnings"], [])

    def test_undo_after_the_result(self):
        """네 점을 다 찍은 뒤에도 마지막 점 하나를 되돌리고 다시 찍을 수 있다. 그동안은 저장할 수 없다."""
        self.begin(MANUAL)
        self.play()
        self.click_all()
        x, y = self.session.points[4]
        self.assertTrue(self.session.undo_click(self.now))
        self.assertEqual((self.session.phase, self.session.next_click), (Phase.CLICK, 4))
        self.assertIsNone(self.session.corners)
        self.assertEqual(self.receive(), [])
        self.assertEqual(self.send("SAVE"), "bad_state")
        self.assertIsNotNone(self.session.click(x + 2, y, self.now).spot)
        self.assertEqual([m["result"] for m in self.receive()], ["OK"])
        self.assertIsNone(self.send("SAVE"))

    def test_dragging_before_all_points_are_clicked(self):
        self.begin(MANUAL)
        self.play()
        self.session.click(300, 300, self.now)
        self.assertEqual(self.session.placed, {1: CLICKED})
        self.assertTrue(self.session.move_point(1, 320, 310, self.now))
        self.assertEqual((self.session.points[1], self.session.placed), ((320.0, 310.0), {1: DRAGGED}))
        self.assertFalse(self.session.move_point(2, 320, 310, self.now))  # 아직 안 찍은 점
        self.assertEqual((self.session.phase, self.session.next_click), (Phase.CLICK, 2))
        self.assertEqual(self.receive(), [])
        self.assertTrue(self.session.undo_click(self.now))
        self.assertEqual(self.session.placed, {})

    def test_points_found_automatically_cannot_be_edited(self):
        self.begin()
        self.play()
        self.assertFalse(self.session.can_edit)
        self.assertFalse(self.session.undo_click(self.now))
        self.assertFalse(self.session.move_point(1, *self.session.points[1], self.now))
        self.assertIsNone(self.send("SAVE"))

    def test_dragging_a_point_sends_a_new_result(self):
        self.begin(MANUAL)
        self.play()
        self.assertFalse(self.session.move_point(1, 10, 10, self.now))
        self.click_all()
        before = self.events[-1]
        x, y = self.session.points[1]
        self.assertTrue(self.session.move_point(1, x + 6, y, self.now))
        new = self.receive()
        self.assertEqual([m["event"] for m in new], ["RESULT"])
        self.assertEqual(new[0]["warnings"], ["click_used"])
        self.assertNotEqual(new[0]["corners"], before["corners"])
        # 엉뚱한 곳으로 끌면 저장할 수 없고, 되돌리면 다시 저장할 수 있다
        self.assertTrue(self.session.move_point(1, *self.session.points[3], self.now))
        self.assertEqual(self.receive()[0]["reason"], "bad_corners")
        self.assertEqual(self.send("SAVE"), "bad_state")
        self.assertTrue(self.session.move_point(1, x, y, self.now))
        self.assertEqual(self.receive()[0]["result"], "OK")
        self.assertFalse(self.session.move_point(9, x, y, self.now))
        self.assertIsNone(self.send("SAVE"))


class TimeoutTests(SessionTestCase):
    """시간 초과 전부. 제한 직전에는 끝나지 않고, 제한이 되면 저장 없이 끝난다."""

    def assertTimesOut(self, seconds, reason):
        start = self.now
        self.now = start + seconds - 0.01
        self.session.tick(self.now)
        self.assertFalse(self.session.ended, reason)
        self.assertEqual(self.receive(), [])
        self.now = start + seconds
        self.session.tick(self.now)
        self.receive()
        self.assertEnded(reason)

    def test_show_timeout(self):
        for mode in (AUTO, MANUAL):
            with self.subTest(mode=mode):
                self.setUp()
                self.begin(mode)
                self.answer_show()  # 1단계는 답하고 2단계에서 답이 없다
                self.assertTimesOut(3, "show_timeout")

    def test_camera_lost_without_any_picture(self):
        self.begin()
        self.send("SHOWN", step=1)
        self.assertTimesOut(0.5 + 5, "camera_lost")

    def test_camera_lost_when_pictures_stop_halfway(self):
        self.begin(MANUAL)
        self.send("SHOWN", step=1)
        shown_at = self.now
        while len(self.session._frames) < FRAMES_PER_STEP - 1:
            self.frame()
        self.now = shown_at
        self.assertTimesOut(0.5 + 5, "camera_lost")

    def test_auto_timeout(self):
        """단계마다 제한 시간 안에 답해도, 전체가 60초를 넘으면 끝난다."""
        self.begin(timeouts=MarkerTimeouts(show=50))
        self.now += 40
        self.answer_show()
        self.now = 100.0
        self.assertTimesOut(60, "auto_timeout")

    def test_auto_timeout_does_not_apply_after_the_result(self):
        self.begin()
        self.play()
        self.now = 100.0 + 90
        self.session.tick(self.now)
        self.assertFalse(self.session.ended)

    def test_choice_timeout(self):
        self.begin()
        self.broken = {1}
        self.play()
        self.assertTimesOut(60, "choice_timeout")

    def test_manual_timeout_counts_from_the_last_click(self):
        self.begin(MANUAL)
        self.play()
        self.now += 170
        self.assertIsNotNone(self.session.click(300, 300, self.now))
        self.assertTimesOut(180, "manual_timeout")

    def test_confirm_timeout(self):
        for mode in (AUTO, MANUAL):
            with self.subTest(mode=mode):
                self.setUp()
                self.begin(mode)
                self.play()
                if mode == MANUAL:
                    self.click_all()
                self.assertTimesOut(120, "confirm_timeout")

    def test_answer_that_arrives_after_the_limit_is_refused(self):
        """tick이 불리기 전에 늦은 답이 먼저 와도, 시간 초과가 이긴다."""
        self.begin()
        self.now += 3
        self.assertEqual(self.send("SHOWN", step=1), "no_session")
        self.assertEnded("show_timeout")
        self.setUp()
        self.begin()
        self.play()
        self.now += 120
        self.assertEqual(self.send("SAVE"), "no_session")
        self.assertEnded("confirm_timeout")

    def test_limits_from_settings(self):
        limits = MarkerTimeouts.from_settings({"show": 7, "click": "x", "confirm": -1, "choice": True, "settle": 0})
        self.assertEqual(limits, MarkerTimeouts(show=7.0))
        self.assertEqual(MarkerTimeouts.from_settings(None), MarkerTimeouts())
        self.begin(timeouts=limits)
        self.assertEqual(self.events[0]["timeout_ms"], 7000)
        self.assertTimesOut(7, "show_timeout")


class CommandTests(SessionTestCase):
    def test_late_or_wrong_step(self):
        self.begin()
        self.answer_show()
        self.assertEqual(self.session.step, 2)
        for step in (1, 3, None, "2", True):
            self.assertEqual(self.send("SHOWN", step=step), "bad_step", step)
        self.assertEqual(self.session.phase, Phase.WAIT_SHOWN)  # 늦은 답 때문에 사진을 찍기 시작하지 않는다
        self.play()
        self.assertEqual(self.events[-1]["result"], "OK")

    def test_same_answer_twice_does_not_restart_the_wait(self):
        self.begin()
        self.send("SHOWN", step=1)
        self.now += 5
        self.assertIsNone(self.send("SHOWN", step=1))
        self.now += 0.5
        self.session.tick(self.now)
        self.receive()
        self.assertEnded("camera_lost")

    def test_wrong_session_or_type(self):
        self.begin()
        for session in (6, None, "7", True):
            message = {"cmd": "MARKER", "type": "CANCEL", "session": session}
            self.assertEqual(self.session.command(message, self.now), "bad_session", session)
        for kind in ("FOO", None, 3, [], "shown"):
            self.assertEqual(self.send(kind), "bad_type", kind)
        self.assertFalse(self.session.ended)

    def test_cancel_in_every_phase(self):
        def to_wait():
            self.begin()

        def to_collect():
            self.begin()
            self.send("SHOWN", step=1)

        def to_click():
            self.begin(MANUAL)
            self.play()

        def to_choice():
            self.begin()
            self.broken = {4}
            self.play()

        def to_confirm():
            self.begin()
            self.play()

        for prepare, phase in (
            (to_wait, Phase.WAIT_SHOWN), (to_collect, Phase.COLLECT), (to_click, Phase.CLICK),
            (to_choice, Phase.CHOICE), (to_confirm, Phase.CONFIRM),
        ):
            with self.subTest(phase=phase):
                self.setUp()
                prepare()
                self.assertEqual(self.session.phase, phase)
                self.assertIsNone(self.send("CANCEL"))
                self.assertEnded("cancelled", by="game")

    def test_cancel_by_user_and_by_engine(self):
        self.begin()
        self.session.cancel(self.now, by="user")
        self.receive()
        self.assertEnded("cancelled", by="user")
        self.setUp()
        self.begin()
        self.session.cancel(self.now, by="engine", reason="processing_changed")
        self.receive()
        self.assertEnded("processing_changed")

    def test_choices_are_refused_before_the_result(self):
        for mode in (AUTO, MANUAL):
            self.setUp()
            self.begin(mode)
            for kind in ("SAVE", "RETRY", "MANUAL"):
                self.assertEqual(self.send(kind), "bad_state")
            self.answer_show()
            for kind in ("SAVE", "RETRY", "MANUAL"):
                self.assertEqual(self.send(kind), "bad_state")
            self.assertFalse(self.session.ended)

    def test_retry_after_failure(self):
        self.begin()
        self.broken = {2}
        self.play()
        self.assertEqual(self.events[-1]["result"], "NG")
        self.broken = set()
        count = len(self.events)
        self.now += 50
        self.assertIsNone(self.send("RETRY"))
        self.assertEqual((self.last("SHOW")["step"], self.last("SHOW")["on"]), (10, []))  # 번호는 이어서 커진다
        self.assertEqual(self.send("SHOWN", step=1), "bad_step")  # 지난번 1단계의 늦은 답
        self.play()
        steps = [m["step"] for m in self.events[count:] if m["event"] == "SHOW"]
        self.assertEqual(steps, list(range(10, 19)))
        self.assertEqual(self.events[-1]["result"], "OK")
        self.assertCornersNear(self.events[-1]["corners"])
        self.assertIsNone(self.send("SAVE"))

    def test_retry_after_success_forgets_the_old_result(self):
        self.begin()
        self.play()
        self.assertIsNone(self.send("RETRY"))
        self.assertIsNone(self.session.corners)
        self.assertEqual(self.send("SAVE"), "bad_state")
        self.broken = {1}
        self.play()
        self.assertEqual(self.events[-1]["reason"], "marker_not_found")

    def test_retry_in_manual_starts_with_the_off_picture(self):
        self.begin(MANUAL)
        self.play()
        self.click_all()
        self.assertIsNone(self.send("RETRY"))
        self.play()
        self.assertEqual([m["on"] for m in self.events if m["event"] == "SHOW"], [[], [1, 2, 3, 4]] * 2)
        self.assertEqual(self.session.next_click, 1)

    def test_manual_after_auto_failure(self):
        self.begin()
        self.broken = {3}
        self.play()
        self.broken = set()
        self.assertIsNone(self.send("MANUAL"))
        self.assertEqual((self.last("SHOW")["step"], self.last("SHOW")["on"]), (10, []))
        self.play()
        self.assertEqual((self.last("SHOW")["step"], self.last("SHOW")["on"]), (11, [1, 2, 3, 4]))
        self.now += 70  # 수동에서는 자동의 60초 제한이 없다
        self.session.tick(self.now)
        self.assertFalse(self.session.ended)
        self.click_all()
        self.assertEqual((self.events[-1]["result"], self.events[-1]["mode"]), ("OK", "manual"))
        self.assertCornersNear(self.events[-1]["corners"])
        self.assertIsNone(self.send("SAVE"))
        self.assertEnded(None, by="game", saved=True)

    def test_manual_without_engine_screen(self):
        self.begin(manual_allowed=False)
        self.broken = {3}
        self.play()
        self.assertEqual(self.send("MANUAL"), "no_ui")
        self.assertEqual(self.session.phase, Phase.CHOICE)
        self.assertIsNone(self.send("RETRY"))


if __name__ == "__main__":
    unittest.main()
