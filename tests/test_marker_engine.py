"""
마커(흰 점) 캘리브레이션 4단계 시험: 엔진 연결과 기존 값 보호 (src/marker_link.py).

가장 중요한 확인: 저장(SAVE)을 받기 전에는 기존 캘리브레이션과 settings.json이 전혀 바뀌지 않는다.
가짜 카메라가 '게임이 켜 달라고 받은 점'을 비춘 매트 사진을 준다.
"""

import json
import math
import socket
import time
import unittest
from unittest import mock

import src.config
from src.engine import VisionEngine
from src.marker_session import FRAMES_PER_STEP, Phase
from src.tracker import TrackerState
from tests import marker_scene
from tests.base import EngineTestCase, qt_app
from tests.fake_camera import FakeCamera
from tests.site_scene import SITE_SETTINGS, SiteCamera

# 게임이 보내는 점 4개 (매트 끝에서 150mm 안쪽, 180도 켬일 때의 번호)
MARKERS = [
    {"no": 1, "x_mm": 4270, "y_mm": 1770}, {"no": 2, "x_mm": 150, "y_mm": 1770},
    {"no": 3, "x_mm": 150, "y_mm": 150}, {"no": 4, "x_mm": 4270, "y_mm": 150},
]
TRUTH = marker_scene.SITE  # 진짜 매트 끝점 (px)
# 전에 저장돼 있던 캘리브레이션. 진짜와 몇 px 다르게 해서 바뀌었는지 알아볼 수 있게 한다
OLD_CORNERS = [(190, 220), (1825, 200), (1840, 915), (160, 935)]


class MarkerCamera(FakeCamera):
    """on에 적힌 번호의 점을 켠 매트 사진. 같은 사진은 한 번만 그린다 (큰 사진이라 그리는 데 오래 걸린다)."""

    pictures: dict = {}
    on = ()

    def read_frame(self):
        if not self._opened or not self.available:
            return None
        key = tuple(self.on)
        if key not in self.pictures:
            scene = marker_scene.Scene(seed=len(self.pictures))
            light = sum((scene.light(m["x_mm"], m["y_mm"]) for m in MARKERS if m["no"] in key), 0 * scene.reflect)
            self.pictures[key] = scene.shoot(light, count=1)[0]
        return self.pictures[key].copy()


class MarkerEngineCase(EngineTestCase):
    settings_overrides = {**SITE_SETTINGS, "protocol": {"enabled": False}}
    calibrated = True

    def setUp(self):
        super().setUp()
        self.camera = self.engine.camera = MarkerCamera()
        self.step()
        if self.calibrated:
            self.assertEqual(self.engine.align_corners([list(c) for c in OLD_CORNERS]), "OK")
        self.engine.static_collector.cancel()
        self.step()
        self.sent = []
        self.game = object()  # 시작한 앱 (소켓 대신)
        self.engine.marker._send_to = lambda client, message: self.sent.append((client, message))
        self.before = self.snapshot()
        self.addCleanup(self.check_only_owner)

    def check_only_owner(self):
        self.assertTrue(all(client is self.game for client, _message in self.sent))

    # --- 기존 값 ---
    def snapshot(self):
        """캘리브레이션과 관련된 모든 값 + 설정 파일의 내용(바이트 그대로)."""
        c = self.engine.calibration
        return {
            "corners": list(c.corners), "matrix": None if c.matrix is None else c.matrix.tolist(),
            "mat": (c.mat_width_mm, c.mat_height_mm), "frame": c.frame_size, "k1": c.undistort_k1,
            "lens": c.lens_signature, "zone": self.engine.auto.start_zone,
            "holes": list(self.engine.manual_holes_mm), "file": src.config.SETTINGS_PATH.read_bytes(),
        }

    def assertUntouched(self):
        self.assertEqual(self.snapshot(), self.before)

    # --- 진행 ---
    def begin(self, mode="auto"):
        number = self.engine.marker.start(MARKERS, mode, client=self.game, now=self.clock)
        self.assertIsInstance(number, int)
        self.engine.marker.flush()
        return number

    def tell(self, kind, client=None, **extra):
        marker = self.engine.marker
        message = {"cmd": "MARKER", "type": kind, "session": extra.pop("session", marker.session and marker.session.session_id)}
        result = marker.command({**message, **extra}, client or self.game, now=self.clock)
        marker.flush()
        return result

    def events(self, name):
        return [m for _client, m in self.sent if m.get("event") == name]

    def play_game(self, skip=(), until=None):
        """게임 역할: SHOW를 받으면 점을 켜고 SHOWN으로 답한다. 결과가 나오거나 until 단계가 되면 멈춘다."""
        session, answered = self.engine.marker.session, 0
        for _ in range(400):
            if session.phase not in (Phase.WAIT_SHOWN, Phase.COLLECT):
                return
            show = self.events("SHOW")[-1]
            if show["step"] != answered:
                if show["step"] == until:
                    return
                answered = show["step"]
                self.camera.on = [no for no in show["on"] if no not in skip]
                self.assertIsNone(self.tell("SHOWN", step=answered))
            self.step(dt=0.1)
        self.fail("끝나지 않음")

    def wait(self, seconds):
        for _ in range(int(seconds) + 1):
            self.step(dt=1.0)

    def assertEnded(self, reason, saved=False):
        self.assertFalse(self.engine.marker.active)
        self.assertEqual([(e["saved"], e["reason"]) for e in self.events("END")], [(saved, reason)])
        self.assertFalse(self.engine.tracker.calibration_locked)


class SaveTests(MarkerEngineCase):
    def test_auto_then_save(self):
        self.begin()
        self.assertEqual(self.engine.tracker.state, TrackerState.CALIBRATING)
        self.play_game()
        result = self.events("RESULT")[-1]
        self.assertEqual(result["result"], "OK", result)
        self.assertUntouched()  # 결과가 나와도 저장 전에는 그대로다
        self.wait(5)
        self.assertUntouched()
        self.assertIsNone(self.tell("SAVE"))
        self.assertEnded(None, saved=True)
        self.assertEqual(self.engine.tracker.state, TrackerState.READY)
        self.assertNewCorners(self.engine)

        # 엔진을 다시 만들어도 (프로그램을 껐다 켜도) 새 값이 남아 있다
        again = VisionEngine(camera=MarkerCamera())
        self.addCleanup(again.shutdown)
        again.process_frame(now=self.clock + 1)
        self.assertIsNone(again.calibration_warning)
        self.assertNewCorners(again)
        self.assertEqual(again.calibration.corners, self.engine.calibration.corners)

    def assertNewCorners(self, engine):
        self.assertTrue(engine.calibration.is_calibrated())
        for got, truth in zip(engine.calibration.corners, TRUTH):
            self.assertLess(math.dist(got, truth), 1.5)
        self.assertTrue(any(isinstance(v, float) for corner in engine.calibration.corners for v in corner))

    def test_save_changes_only_the_calibration(self):
        """공 색, 홀컵, 시작 구역 등 다른 설정은 저장해도 그대로다."""
        old = json.loads(self.before["file"])
        self.begin()
        self.play_game()
        self.assertIsNone(self.tell("SAVE"))
        new = json.loads(src.config.SETTINGS_PATH.read_bytes())
        self.assertNotEqual(old["calibration"]["corners"], new["calibration"]["corners"])
        old.pop("calibration"), new.pop("calibration")
        self.assertEqual(old, new)

    def test_failed_save_keeps_everything(self):
        """디스크 오류로 쓰다가 멈춰도 기존 값이 남고, 다시 저장할 수 있다."""
        self.begin()
        self.play_game()

        def broken(_settings):
            src.config.SETTINGS_PATH.write_text("{", encoding="utf-8")
            raise OSError("디스크 가득 참")

        with mock.patch("src.calibration.save_settings", broken), self.assertRaises(OSError):
            self.tell("SAVE")
        self.assertUntouched()
        self.assertTrue(self.engine.marker.active)
        self.assertIsNone(self.tell("SAVE"))
        self.assertEnded(None, saved=True)

    def test_retry_after_missing_marker(self):
        self.begin()
        self.play_game(skip=(3,))
        result = self.events("RESULT")[-1]
        self.assertEqual((result["result"], result["reason"]), ("NG", "marker_not_found"))
        self.assertEqual(self.tell("SAVE"), "bad_state")
        self.assertUntouched()
        self.assertIsNone(self.tell("RETRY"))
        self.play_game()
        self.assertEqual(self.events("RESULT")[-1]["result"], "OK")
        self.assertUntouched()


class UntouchedTests(MarkerEngineCase):
    """저장하지 않고 끝나면 모두 그대로이고, 다시 공을 기다린다."""

    def assertBackToNormal(self):
        self.assertUntouched()
        self.assertEqual(self.engine.tracker.state, TrackerState.READY)

    def test_cancel_at_every_phase(self):
        for until in (1, 2, 9, None):  # 첫 SHOW, 점 켜기, 마지막, 결과 확인 중
            with self.subTest(until=until):
                self.sent.clear()
                self.begin()
                self.play_game(until=until)
                self.assertIsNone(self.tell("CANCEL"))
                self.assertEnded("cancelled")
                self.assertBackToNormal()

    def test_cancel_after_a_putt_waits_for_the_next_ball(self):
        """퍼팅이 끝난 상태에서 시작했다가 취소하면, 끝난 상태에 멈추지 않고 다음 공을 기다린다."""
        self.engine.tracker.state = TrackerState.FINISHED
        self.begin()
        self.assertIsNone(self.tell("CANCEL"))
        self.assertBackToNormal()

    def test_show_timeout(self):
        self.begin()
        self.wait(3)
        self.assertEnded("show_timeout")
        self.assertBackToNormal()

    def test_camera_lost(self):
        self.begin()
        self.assertIsNone(self.tell("SHOWN", step=1))
        self.camera.available = False
        self.wait(6)
        self.assertEnded("camera_lost")
        self.assertUntouched()

    def test_auto_timeout(self):
        self.begin()
        self.engine.marker.session._auto_deadline = self.clock + 2.5
        self.play_game_slowly()
        self.assertEnded("auto_timeout")
        self.assertBackToNormal()

    def play_game_slowly(self):
        for _ in range(60):
            if not self.engine.marker.active:
                return
            self.tell("SHOWN", step=self.events("SHOW")[-1]["step"])
            self.step(dt=0.2)

    def test_choice_timeout(self):
        self.begin()
        self.play_game(skip=(1,))
        self.wait(60)
        self.assertEnded("choice_timeout")
        self.assertBackToNormal()

    def test_confirm_timeout(self):
        self.begin()
        self.play_game()
        self.wait(120)
        self.assertEnded("confirm_timeout")
        self.assertBackToNormal()

    def test_timeouts_go_on_after_frame_errors(self):
        self.begin()
        with mock.patch.object(self.engine.preprocessor, "process", side_effect=RuntimeError("시험")):
            self.wait(3)
        self.assertEnded("show_timeout")
        self.assertUntouched()

    def test_disconnect(self):
        self.begin()
        self.play_game(until=4)
        self.engine.protocol_server.client_disconnected.emit(object())  # 다른 앱: 계속한다
        self.assertTrue(self.engine.marker.active)
        self.engine.protocol_server.client_disconnected.emit(self.game)
        self.assertEnded("client_disconnected")
        self.assertBackToNormal()

    def test_processing_changed(self):
        """도중에 렌즈 설정이 바뀌면, 다음 사진이 오기 전에 저장을 눌러도 저장하지 않는다."""
        self.begin()
        self.play_game()
        self.engine.preprocessor.undistort_k1 = -0.2
        self.assertEqual(self.tell("SAVE"), "no_session")
        self.assertEnded("processing_changed")
        self.engine.preprocessor.undistort_k1 = 0.0
        self.assertUntouched()

    def test_shutdown(self):
        self.begin()
        self.play_game()
        self.engine.shutdown()
        self.assertEnded("cancelled")
        self.assertUntouched()

    def test_other_buttons_and_commands_are_blocked(self):
        """진행 중에는 다른 버튼·명령이 캘리브레이션이나 시작점을 바꾸지 못한다."""
        engine = self.engine
        self.begin()
        self.play_game(until=3)
        engine.start_calibration()
        self.assertFalse(engine.add_calibration_corner(100, 100))
        self.assertFalse(engine.undo_last_corner())
        self.assertFalse(engine.finish_calibration())
        self.assertEqual(engine.move_calibration_corner(0, 300, 300), "bad_state")
        self.assertEqual(engine.align_saved(), "bad_state")
        self.assertEqual(engine.align_corners([list(c) for c in TRUTH]), "bad_state")
        self.assertFalse(engine.reset())
        self.assertFalse(engine.abort())
        self.assertFalse(engine.start_tracking())
        self.assertFalse(engine.tracker.register_start_position(500, 500))
        self.assertUntouched()
        self.assertTrue(engine.marker.active)
        self.assertEqual(engine.tracker.state, TrackerState.CALIBRATING)

    def test_wrong_client_or_number(self):
        number = self.begin()
        self.assertEqual(self.tell("CANCEL", client=object()), "not_owner")
        self.assertEqual(self.tell("CANCEL", session=number + 1), "bad_session")
        self.assertEqual(self.engine.marker.start(MARKERS, client=object()), "busy")
        self.assertTrue(self.engine.marker.active)


class NoCalibrationTests(MarkerEngineCase):
    """캘리브레이션이 없던 엔진: 취소하면 없는 채로, 처음 상태로 돌아간다."""

    calibrated = False

    def test_cancel(self):
        state = self.engine.tracker.state
        self.begin()
        self.play_game(until=2)
        self.assertIsNone(self.tell("CANCEL"))
        self.assertUntouched()
        self.assertEqual(self.engine.tracker.state, state)
        self.assertFalse(self.engine.calibration.is_calibrated())


class StartTests(MarkerEngineCase):
    def refuse(self, reason, *args, **kwargs):
        state = self.engine.tracker.state
        self.assertEqual(self.engine.marker.start(*(args or (MARKERS,)), client=self.game, now=self.clock, **kwargs), reason)
        self.assertFalse(self.engine.marker.active)
        self.assertEqual(self.engine.tracker.state, state)
        self.assertEqual(self.sent, [])
        self.assertUntouched()

    def test_refused_while_armed_or_tracking(self):
        tracker = self.engine.tracker
        x, y = (int(v) for v in self.engine.calibration.real_to_pixel(300, 948))
        self.assertTrue(tracker.register_start_position(x, y) and tracker.start_tracking())
        self.refuse("bad_state")
        self.assertEqual(tracker.state, TrackerState.ARMED)
        tracker.update_detection(x, y, self.clock)
        tracker.update_detection(x + 80, y, self.clock + 0.1)
        self.assertEqual(tracker.state, TrackerState.TRACKING)
        self.refuse("bad_state")

    def test_other_reasons(self):
        self.refuse("bad_markers", MARKERS[:3])
        self.refuse("bad_option", mode="other")
        self.refuse("bad_option", diameter_mm=0)
        self.refuse("no_ui", mode="manual")  # 클릭할 화면은 8단계에서 만든다
        self.camera.available = False
        self.step()
        self.refuse("no_frame")

    def test_running_static_scan_is_stopped(self):
        """진행 중에 고정 물체 수집이 끝나 settings.json이 바뀌지 않게 한다."""
        self.engine.start_static_scan("auto", now=self.clock)
        self.begin()
        self.assertFalse(self.engine.static_scan_active)
        self.play_game()
        self.assertUntouched()

    def test_timeouts_from_settings(self):
        settings = src.config.load_settings()
        settings["marker"] = {"timeouts_s": {"show": 7, "confirm": -1}}
        src.config.save_settings(settings)
        self.begin()
        timeouts = self.engine.marker.session.timeouts
        self.assertEqual((timeouts.show, timeouts.confirm), (7, 120.0))


class RealSocketTests(MarkerEngineCase):
    """진짜 접속으로: 메시지는 시작한 앱에만 가고, 그 앱이 끊기면 취소된다."""

    PORT = 19377
    settings_overrides = {**SITE_SETTINGS, "protocol": {"enabled": True, "port": PORT}}

    def pump(self, done, seconds=3.0):
        end = time.time() + seconds
        while time.time() < end and not done():
            qt_app.processEvents()
            time.sleep(0.005)
        self.assertTrue(done())

    def connect(self):
        server, clients = self.engine.protocol_server, []
        server.client_connected.connect(clients.append)
        sock = socket.create_connection(("127.0.0.1", self.PORT), timeout=2)
        self.addCleanup(sock.close)
        self.pump(lambda: clients)
        server.client_connected.disconnect(clients.append)
        return sock, clients[0]

    def test_disconnect_cancels(self):
        server = self.engine.protocol_server
        if not server.is_listening():
            self.assertTrue(server.start())
        self.engine.marker._send_to = server.send_to
        (game, self.game), (other, _) = self.connect(), self.connect()
        self.engine.marker.start(MARKERS, client=self.game, now=self.clock)
        self.engine.marker.flush()
        game.settimeout(0.05), other.settimeout(0.05)
        received = {game: b"", other: b""}

        def read():
            for sock in received:
                try:
                    received[sock] += sock.recv(65536)
                except TimeoutError:
                    pass
            return b'"SHOW"' in received[game]

        self.pump(read)
        self.assertNotIn(b"MARKER", received[other])
        other.close()
        self.pump(lambda: server.client_count() == 1)
        self.assertTrue(self.engine.marker.active)
        game.close()
        self.pump(lambda: not self.engine.marker.active)
        self.assertUntouched()
        self.assertEqual(self.engine.tracker.state, TrackerState.READY)


class NotUsedTests(EngineTestCase):
    """마커 기능을 쓰지 않으면 매 사진에서 하는 일이 없다."""

    settings_overrides = SITE_SETTINGS

    def test_nothing_happens(self):
        self.engine.camera = SiteCamera()
        marker = self.engine.marker
        with mock.patch.object(marker, "tick") as tick, mock.patch.object(marker, "add_frame") as add:
            for _ in range(FRAMES_PER_STEP):
                self.step()
        tick.assert_not_called()
        add.assert_not_called()
        self.assertFalse(marker.active or self.engine.tracker.calibration_locked)
        for reason in ("processing_changed", "cancelled"):
            marker.cancel(reason)
        self.assertEqual(marker.command({"type": "SAVE", "session": 1}), "no_session")


del MarkerEngineCase

if __name__ == "__main__":
    unittest.main()
