"""
추적이 끝날 때마다 결과가 딱 한 번 저장·전송되는지, 끝낸 이유가 로그에 남는지 (현장 2026-12-24 14:47:50).

현장에서는 퍼팅이 결과도 취소 로그도 없이 끝났다. 미뤄 둔 점을 궤적에 넣는 순간 '정지'로 판정됐는데 그 판정을 버렸기 때문이다.
"""

import unittest

from src.tracker import HOLE_REASON, LOST_REASON, STOP_REASON, TrackerState
from tests.base import qt_app
from tests.site_scene import FPS, START, path
from tests.test_picture_ball import PictureTestCase

CODES = {STOP_REASON: "STOP", LOST_REASON: "LOST", HOLE_REASON: "HOLE_IN"}


class TrackEndTestCase(PictureTestCase):
    def setUp(self):
        super().setUp()
        self.sent, self.saved = [], []
        handler, storage = self.engine.protocol_handler, self.engine.storage
        send, save = handler._send, storage.save_result

        def record_send(message):
            self.sent.append(message)
            return send(message)

        def record_save(*args, **kwargs):
            self.saved.append(1)
            return save(*args, **kwargs)

        handler._send, storage.save_result = record_send, record_save

    def results(self):
        return [m for m in self.sent if m["cmd"] == "RESULT"]

    def forget(self):
        self.sent.clear()
        self.saved.clear()
        self.finished.clear()

    def assertEndedOnce(self, reason):
        """끝난 신호·앱 전송·자동 저장이 모두 한 번씩이고, 이유 없이 끝났다는 경고가 없다."""
        self.assertEqual(self.finished, [reason])
        self.assertEqual([m["reason"] for m in self.results()], [CODES[reason]])
        self.assertEqual(len(self.saved), 1)
        self.assertEqual(self.logged("추적이 이유 없이 끝남"), [])


class HeldPointTests(TrackEndTestCase):
    """미뤄 둔 점을 넣는 두 곳에서 추적이 끝나는 경우."""

    def test_picture_search(self):
        """그림 위의 공 찾기: 멈춘 공이 1초가 되기 직전에 안 보였다가, 사진 비교로 다시 찾는 순간 '정지'가 된다."""
        for seen_s in (0.7, 0.85, 0.95):
            with self.subTest(seen_s=seen_s):
                goal = (3300.0, 985.0)
                self.shine()
                self.ready()
                self.forget()
                self.roll(path(START, goal, 2900))
                self.show(goal, int(seen_s * FPS))
                self.show(None, 7)
                self.shine((goal, 40, 0.6))
                self.show(None, 6)
                self.shine((goal, 40, 0.6))
                self.show(goal, 2 * FPS)
                self.assertEqual(self.engine.tracker.state, TrackerState.FINISHED)
                self.assertEndedOnce(STOP_REASON)
                self.assertNear(self.end_mm, goal, 12)

    def test_side_jump(self):
        """옆으로 튄 공 확인: 미뤄 둔 점에서 1초가 채워져 '정지'가 된다.

        현장 설정(stop_threshold 3px)에서는 튄 거리(공 지름 넘게)가 항상 '움직였다'에 들어가 이 자리에서 끝날 수 없다.
        그래서 stop_threshold를 크게 해서, 여기서 끝나도 결과가 나가는지만 확인한다.
        """
        self.engine.tracker._stop_threshold = 90
        ended_here = 0
        for frames in range(17, 24):
            with self.subTest(frames=frames):
                self.camera.ball = None
                self.engine.reset()
                self.ready()
                self.forget()
                line = [(START[0] + 90 * i, START[1]) for i in range(1, frames + 1)]
                self.roll(line)
                before = len(self.logged("공의 방향이 갑자기 바뀜"))
                x, y = line[-1]
                self.roll([(x + 20 * i, y + 90 * i) for i in range(1, 8)])
                self.show(None, 3 * FPS)
                turned = len(self.logged("공의 방향이 갑자기 바뀜")) > before
                self.assertEqual(self.engine.tracker.state, TrackerState.FINISHED)
                self.assertEqual(len(self.finished), 1)
                self.assertEndedOnce(self.finished[0])
                ended_here += turned and self.finished == [STOP_REASON]
        self.assertGreater(ended_here, 0)  # 확인하려던 장면이 정말 있었는지


class EveryEndTests(TrackEndTestCase):
    """정지·이탈·홀인이 이어져도 퍼팅마다 결과가 한 번씩이다."""

    CUP = (3300.0, 985.0)

    def putt(self, goal, leave):
        self.ready()
        self.forget()
        self.roll(path(START, goal, 2900))
        if leave:
            self.show(None, 3 * FPS)
        else:
            self.rest(goal, 2.0)
        qt_app.processEvents()

    def test_stop_and_lost(self):
        for _ in range(2):
            self.putt((2900.0, 700.0), leave=False)
            self.assertEndedOnce(STOP_REASON)
            self.putt((3000.0, 1300.0), leave=True)
            self.assertEndedOnce(LOST_REASON)

    def test_hole_in(self):
        self.engine.set_manual_holes([self.CUP])
        self.putt((self.CUP[0] - 45, self.CUP[1]), leave=True)
        self.assertEndedOnce(HOLE_REASON)
        self.assertEqual(self.results()[0]["hole"], 1)

    def test_stop_inside_the_cup(self):
        """컵 안에서 멈춘 공이 '미뤄 둔 점'에서 끝나도 홀인으로 한 번만 나간다."""
        self.engine.set_manual_holes([self.CUP])
        self.ready()
        self.forget()
        self.roll(path(START, (3000.0, 975.0), 2900))
        tracker = self.engine.tracker
        x, y = self.px(*self.CUP)
        tracker.stop_position = (int(x), int(y))
        tracker.finish_reason = tracker._finish_with_reason(STOP_REASON)
        self.engine._held_finish = STOP_REASON
        self.show(None, FPS)
        self.assertEndedOnce(HOLE_REASON)

    def test_camera_lost_while_tracking(self):
        self.ready()
        self.forget()
        self.roll(path(START, (3300.0, 985.0), 2900)[:20])
        self.camera.available = False
        self.show(None, 3 * FPS)
        self.assertEndedOnce(LOST_REASON)


class ManualEndTests(TrackEndTestCase):
    """버튼·앱 명령으로 끝내면 이유가 남고, 결과는 나가지 않는다."""

    def rolling(self):
        self.ready()
        self.forget()
        self.roll(path(START, (3300.0, 985.0), 2900)[:12])
        self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)

    def test_app_commands(self):
        for command in ("ABORT", "RESET"):
            with self.subTest(command=command):
                self.camera.ball = None
                self.rolling()
                self.engine.protocol_handler.handle({"cmd": command})
                self.show(None, 5)
                self.assertEqual(len(self.logged(f"추적을 끝냄 (이유: 앱 명령 {command})")), 1)
                self.assertEqual((self.finished, self.results(), self.saved), ([], [], []))
                self.assertEqual(self.logged("추적이 이유 없이 끝남"), [])

    def test_screen_buttons(self):
        from src.ui.main_window import MainWindow

        window = MainWindow(self.engine)
        self.addCleanup(window.deleteLater)
        for name in ("추적 중지", "궤적 초기화"):
            with self.subTest(name=name):
                self.camera.ball = None
                self.rolling()
                window._on_button_clicked(name)
                self.show(None, 5)
                self.assertEqual(len(self.logged(f"추적을 끝냄 (이유: 화면 '{name}' 버튼)")), 1)
                self.assertEqual((self.finished, self.results(), self.saved), ([], [], []))
                self.assertEqual(self.logged("추적이 이유 없이 끝남"), [])

    def test_waiting_only(self):
        self.ready()
        self.engine.protocol_handler.handle({"cmd": "ABORT"})
        self.assertEqual(len(self.logged("추적 대기를 끝냄 (이유: 앱 명령 ABORT)")), 1)

    def test_shutdown(self):
        self.rolling()
        self.engine.shutdown()
        self.assertEqual(len(self.logged("추적을 끝냄 (이유: 프로그램 종료)")), 1)

    def test_warns_when_nobody_explains(self):
        """앞으로 이런 버그가 또 생기면 로그에 경고가 남는다."""
        self.rolling()
        self.engine.tracker.finish_tracking()
        self.show(None, 5)
        self.assertEqual(len(self.logged("추적이 이유 없이 끝남")), 1)


del PictureTestCase, TrackEndTestCase

if __name__ == "__main__":
    unittest.main()
