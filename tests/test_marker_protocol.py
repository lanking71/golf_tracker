"""
마커(흰 점) 캘리브레이션 5단계 시험: 통신 2.8 (docs/계획_마커캘리브레이션.md 1장, docs/PROTOCOL.md 10-14).

앱 두 대(game, other)를 흉내 내어 메시지의 모양·순서와, 시작한 앱에만 가는지를 확인한다.
"""

import json
import unittest
from unittest import mock

from src.protocol_handler import PROTOCOL_VERSION
from src.tracker import TrackerState
from tests.marker_case import MARKERS, MarkerEngineCase

START = {"cmd": "ALIGN", "type": "MARKERS", "mode": "auto", "diameter_mm": 80, "markers": MARKERS}


class ProtocolCase(MarkerEngineCase):
    """메시지를 받은 앱과 함께 순서대로 모은다. 모두에게 보낸 것은 앱 자리에 "모두"를 적는다."""

    def setUp(self):
        super().setUp()
        self.game, self.other = "game", "other"
        self.log = []
        handler = self.engine.protocol_handler
        handler.check_layout()

        def send_to(client, message):
            self.log.append((client, json.loads(json.dumps(message))))  # JSON으로 보낼 수 있는지도 확인된다
            self.sent.append((client, message))

        handler._send = lambda message: self.log.append(("모두", json.loads(json.dumps(message))))
        handler._send_to = send_to
        self.engine.marker._send_to = send_to
        # 엔진 시계를 시험의 가짜 시계에 맞춘다 (명령은 시각 없이 온다)
        clock = mock.patch("src.marker_link.time.time", lambda: self.clock)
        clock.start()
        self.addCleanup(clock.stop)

    def check_only_owner(self):
        for client, message in self.log:
            if message.get("cmd") == "MARKER" and "event" in message:
                self.assertEqual(client, self.game)

    def ask(self, message, client=None):
        """명령을 보내고 (응답, 그 뒤에 나온 것들)을 돌려준다."""
        self.log.clear()
        self.engine.protocol_handler.handle(message, client or self.game)
        (who, reply), *rest = self.log
        self.assertEqual(who, client or self.game)
        return reply, rest

    def begin(self, **extra):
        reply, _rest = self.ask({**START, **extra})
        self.assertEqual(reply["result"], "OK", reply)
        return reply["session"]

    def tell(self, kind, client=None, **extra):
        """도우미의 play_game이 쓴다: 진짜 통신으로 답한다."""
        reply, _rest = self.ask({"cmd": "MARKER", "type": kind, "session": self.session, **extra}, client)
        return reply.get("reason")

    @property
    def session(self):
        return self.engine.marker.session.session_id

    def choose(self, kind, **extra):
        return self.ask({"cmd": "MARKER", "type": kind, "session": self.session, **extra})


class MessageTests(ProtocolCase):
    def test_version(self):
        self.assertEqual(PROTOCOL_VERSION, "2.8")

    def test_start_reply_then_first_show(self):
        reply, rest = self.ask({**START, "id": 31})
        number = reply["session"]
        self.assertEqual(reply, {
            "cmd": "ALIGN", "result": "OK", "method": "markers", "mode": "auto", "session": number, "id": 31,
        })
        self.assertEqual(rest, [("game", {
            "cmd": "MARKER", "event": "SHOW", "session": number, "step": 1, "on": [], "timeout_ms": 3000,
        })])

    def test_shown(self):
        number = self.begin()
        reply, rest = self.ask({"cmd": "MARKER", "type": "SHOWN", "session": number, "step": 1, "id": "a"})
        self.assertEqual(reply, {
            "cmd": "MARKER", "type": "SHOWN", "result": "OK", "session": number, "step": 1, "id": "a",
        })
        self.assertEqual(rest, [])

    def test_order_of_shows_and_result(self):
        number = self.begin()
        self.play_game()
        self.assertEqual([(e["step"], e["on"]) for e in self.events("SHOW")], [
            (1, []), (2, [1]), (3, []), (4, [2]), (5, []), (6, [3]), (7, []), (8, [4]), (9, []),
        ])
        result = self.events("RESULT")[-1]
        self.assertEqual(set(result), {
            "cmd", "event", "session", "result", "mode", "markers", "corners", "warnings", "timeout_ms",
        })
        self.assertEqual((result["session"], result["result"], result["mode"], result["timeout_ms"]),
                         (number, "OK", "auto", 120000))
        self.assertEqual([(m["no"], m["result"]) for m in result["markers"]], [(n, "OK") for n in (1, 2, 3, 4)])
        self.assertEqual(set(result["markers"][0]), {"no", "result", "x_px", "y_px"})
        self.assertUntouched()

    def test_save_order(self):
        """SAVE OK -> END saved=true -> (모든 앱에) LAYOUT CHANGED."""
        number = self.begin()
        self.play_game()
        reply, rest = self.choose("SAVE", id=5)
        self.assertEqual(reply, {"cmd": "MARKER", "type": "SAVE", "result": "OK", "session": number, "id": 5})
        self.assertEqual(rest[0], ("game", {
            "cmd": "MARKER", "event": "END", "session": number, "saved": True, "by": "game", "reason": None,
        }))
        who, layout = rest[1]
        self.assertEqual((who, layout["cmd"], layout["event"]), ("모두", "LAYOUT", "CHANGED"))
        self.assertEqual(len(rest), 2)
        corners = layout["calibration"]["corners"]  # 앱이 정수로 읽던 칸은 그대로 정수
        self.assertEqual(corners, [[round(v) for v in c] for c in self.engine.calibration.corners])
        self.assertEqual(self.engine.tracker.state, TrackerState.READY)

    def test_missing_marker_then_retry_and_cancel(self):
        number = self.begin()
        self.play_game(skip=(3,))
        result = self.events("RESULT")[-1]
        self.assertEqual((result["result"], result["reason"], result["timeout_ms"]), ("NG", "marker_not_found", 60000))
        self.assertEqual(result["markers"][2], {"no": 3, "result": "NG", "reason": "not_found"})
        self.assertNotIn("corners", result)
        reply, _rest = self.choose("SAVE")
        self.assertEqual(reply, {
            "cmd": "MARKER", "type": "SAVE", "result": "NG", "reason": "bad_state", "session": number,
        })
        reply, rest = self.choose("RETRY")
        self.assertEqual(reply["result"], "OK")
        self.assertEqual((rest[0][1]["event"], rest[0][1]["step"]), ("SHOW", 10))  # 번호는 이어서 커진다
        reply, rest = self.choose("CANCEL")
        self.assertEqual(reply["result"], "OK")
        self.assertEqual(rest[0][1], {
            "cmd": "MARKER", "event": "END", "session": number, "saved": False, "by": "game", "reason": "cancelled",
        })
        self.assertUntouched()

    def test_rotated_markers_are_refused(self):
        """게임이 180도 반대인 mm를 보내면 찾기는 되지만 저장할 수 없다."""
        wrong = [{"no": m["no"], "x_mm": 4420 - m["x_mm"], "y_mm": 1920 - m["y_mm"]} for m in MARKERS]
        self.begin(markers=wrong)
        self.play_game()
        result = self.events("RESULT")[-1]
        self.assertEqual((result["result"], result["reason"]), ("NG", "rotated_180"))
        self.assertEqual(self.choose("SAVE")[0]["reason"], "bad_state")
        self.assertUntouched()

    def test_timeout_message(self):
        number = self.begin()
        self.wait(3)
        self.assertEqual(self.events("END"), [{
            "cmd": "MARKER", "event": "END", "session": number, "saved": False, "by": "engine", "reason": "show_timeout",
        }])
        self.assertUntouched()

    def test_save_error(self):
        """저장하다 오류가 나면 internal_error로 답하고, 다시 저장할 수 있다."""
        self.begin()
        self.play_game()
        with mock.patch("src.calibration.save_settings", side_effect=OSError("시험")):
            reply, _rest = self.choose("SAVE")
        self.assertEqual((reply["cmd"], reply["reason"]), ("ERROR", "internal_error"))
        self.assertUntouched()
        self.assertEqual(self.choose("SAVE")[0]["result"], "OK")


class RefuseTests(ProtocolCase):
    def refuse(self, reason, message, client=None):
        reply, rest = self.ask({"id": 9, **message}, client)
        self.assertEqual((reply["result"], reply["reason"], reply["id"]), ("NG", reason, 9))
        self.assertEqual(rest, [])
        self.assertUntouched()

    def test_start(self):
        self.refuse("bad_option", {**START, "corners": [[1, 1]] * 4})
        self.refuse("bad_option", {**START, "use_saved": True})
        self.refuse("bad_option", {**START, "mode": "fast"})
        self.refuse("bad_option", {k: v for k, v in START.items() if k != "mode"})
        self.refuse("bad_option", {**START, "diameter_mm": "80"})
        self.refuse("bad_markers", {**START, "markers": MARKERS[:3]})
        self.refuse("bad_markers", {**START, "markers": None})
        self.refuse("no_ui", {**START, "mode": "manual"})
        self.refuse("bad_type", {**START, "type": "MARKER"})
        self.refuse("bad_type", {**START, "type": ["MARKERS"]})
        self.engine.last_raw_frame = None
        self.refuse("no_frame", START)

    def test_start_while_waiting_for_a_putt(self):
        x, y = (int(v) for v in self.engine.calibration.real_to_pixel(300, 948))
        self.assertTrue(self.engine.tracker.register_start_position(x, y) and self.engine.tracker.start_tracking())
        self.refuse("bad_state", START)

    def test_diameter_can_be_left_out(self):
        reply, _rest = self.ask({k: v for k, v in START.items() if k != "diameter_mm"})
        self.assertEqual(reply["result"], "OK")
        self.assertEqual(self.engine.marker.session.diameter_mm, 80)

    def test_commands(self):
        self.refuse("no_session", {"cmd": "MARKER", "type": "CANCEL", "session": 1})
        number = self.begin()
        base = {"cmd": "MARKER", "session": number}
        self.refuse("busy", START, "other")
        self.refuse("busy", START)
        for kind in ("SHOWN", "SAVE", "CANCEL", "RETRY", "MANUAL"):
            self.refuse("not_owner", {**base, "type": kind, "step": 1}, "other")
        self.refuse("bad_session", {**base, "type": "CANCEL", "session": number + 1})
        self.refuse("bad_session", {"cmd": "MARKER", "type": "CANCEL"})
        self.refuse("bad_step", {**base, "type": "SHOWN", "step": 2})
        self.refuse("bad_step", {**base, "type": "SHOWN"})
        self.refuse("bad_type", {**base, "type": "HELLO"})
        self.refuse("bad_type", {**base, "type": ["SAVE"]})
        self.refuse("bad_type", base)
        self.refuse("bad_state", {**base, "type": "SAVE"})
        self.refuse("bad_state", {**base, "type": "RETRY"})
        self.refuse("no_ui", {**base, "type": "MANUAL"})
        # 진행 중에는 다른 명령도 캘리브레이션·추적을 바꾸지 못한다
        self.refuse("bad_state", {"cmd": "ALIGN", "use_saved": True}, "other")
        self.refuse("bad_state", {"cmd": "ALIGN"}, "other")
        for message in ({"cmd": "INIT"}, {"cmd": "ADD"}, {"cmd": "RESET"}, {"cmd": "ABORT"}):
            self.assertEqual(self.ask(message, "other")[0]["result"], "NG")
        self.assertUntouched()
        self.assertTrue(self.engine.marker.active)

    def test_other_app_can_start_after_the_end(self):
        first = self.begin()
        self.assertEqual(self.choose("CANCEL")[0]["result"], "OK")
        reply, rest = self.ask(START, "other")
        self.assertEqual((reply["result"], reply["session"]), ("OK", first + 1))
        self.assertEqual(rest[0][0], "other")
        self.game = "other"  # 이제 시작한 앱은 other다 (끝에서 확인하는 check_only_owner용)
        self.log.pop(), self.engine.marker.cancel("cancelled")


if __name__ == "__main__":
    unittest.main()
