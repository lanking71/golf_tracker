"""마커 캘리브레이션 8단계: 엔진 화면에서 점을 직접 클릭하는 수동.

마우스는 진짜 사용자처럼 카메라 화면(라벨) 위에서 누르고 끌고 놓는다 (QTest).
"""

import math
import time
import unittest
from unittest import mock

import numpy as np
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest

import src.config
from src.marker_session import CLICKED, DRAGGED, Phase
from src.ui.main_window import MainWindow
from src.ui.marker_panel import PLACED_COLOR_BGR, UNDO
from tests import marker_scene
from tests.base import qt_app
from tests.marker_case import MARKERS, TRUTH, MarkerEngineCase
from tests.test_sim_markers import FakeGameTests

SCENE = marker_scene.Scene(size=(10, 10))  # mm -> 화면 px 계산에만 쓴다
DOTS = {m["no"]: tuple(SCENE.px(m["x_mm"], m["y_mm"])) for m in MARKERS}


class Mouse:
    """카메라 화면 위의 마우스. 좌표는 처리 프레임의 픽셀."""

    def __init__(self, window):
        self.label = window.camera_label

    def _at(self, point):
        return QPoint(*(int(round(v)) for v in self.label.to_label_point(point)))

    def press(self, point):
        QTest.mousePress(self.label, Qt.LeftButton, pos=self._at(point))

    def move(self, point):
        # QTest.mouseMove는 버튼을 누른 상태를 전하지 않으므로 이벤트를 직접 만든다
        where = QPointF(self._at(point))
        event = QMouseEvent(QEvent.MouseMove, where, where, Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
        qt_app.sendEvent(self.label, event)

    def release(self, point):
        QTest.mouseRelease(self.label, Qt.LeftButton, pos=self._at(point))

    def click(self, point):
        self.press(point)
        self.release(point)

    def drag(self, start, end):
        self.press(start)
        self.move(((start[0] + end[0]) / 2, (start[1] + end[1]) / 2))
        self.move(end)
        self.release(end)

    def right_click(self):
        QTest.mouseClick(self.label, Qt.RightButton)


class WindowCase(MarkerEngineCase):
    def setUp(self):
        super().setUp()
        self.window = MainWindow(self.engine)
        self.window.resize(1300, 900)
        self.window.show()
        self.panel = self.window.marker_panel
        self.step()
        self.mouse = Mouse(self.window)
        self.before = self.snapshot()
        patcher = mock.patch("src.marker_link.time.time", lambda: self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        qt_app.processEvents()
        super().tearDown()

    @property
    def session(self):
        return self.engine.marker.session

    def press(self, kind):
        self.panel.buttons[kind].click()

    def visible(self, kind):
        return not self.panel.buttons[kind].isHidden()

    def ready_to_click(self, skip=()):
        self.begin("manual")
        self.play_game(skip=skip)
        self.step()
        self.assertEqual(self.session.phase, Phase.CLICK)

    def click_dots(self, *numbers, shift=(7, -6)):
        for no in numbers:
            self.mouse.click((DOTS[no][0] + shift[0], DOTS[no][1] + shift[1]))
        self.step()

    def guide(self):
        return self.window.guide_label.text()

    def assertNear(self, got, want, limit):
        self.assertLess(math.dist(got, want), limit)


class ManualTests(WindowCase):
    def test_click_four_dots_and_save(self):
        self.ready_to_click()
        for no in (1, 2, 3, 4):
            self.assertIn(f"{no}번 점을 클릭하세요", self.guide())
            self.assertIn("font-size:24px", self.guide())
            self.assertIn(f"{no}번 점: <b>클릭하세요</b>", self.panel.info_label.text())
            self.click_dots(no)
            self.assertNear(self.session.points[no], DOTS[no], 0.5)  # 조금 빗나가게 눌러도 점의 중심에 붙는다
        self.assertIn("점을 모두 찍었습니다", self.guide())
        self.assertEqual(self.events("RESULT")[-1]["warnings"], [])
        self.assertUntouched()  # 저장을 누르기 전에는 그대로
        self.press("SAVE")
        self.assertEnded(None, saved=True)
        for got, truth in zip(self.engine.calibration.corners, TRUTH):
            self.assertNear(got, truth, 1.5)

    def test_no_dot_near_the_click(self):
        self.ready_to_click(skip=[2])
        self.click_dots(1)
        where = DOTS[2]
        self.mouse.click(where)
        self.assertIn("흰 점을 못 찾아 클릭한 위치", self.window.status_label.text())
        self.step()
        self.assertEqual(self.session.placed, {2: CLICKED})
        self.assertNear(self.session.points[2], where, 2.5)
        self.assertIn("2번은 근처에서 흰 점을 못 찾아", self.guide())
        self.assertIn("<b>2번 점</b>: 근처에서 흰 점을 못 찾아", self.panel.info_label.text())
        self.assertTrue((self.window._last_view_frame == np.array(PLACED_COLOR_BGR, np.uint8)).all(axis=2).any())
        self.click_dots(3, 4)
        self.assertEqual(self.events("RESULT")[-1]["warnings"], ["click_used"])
        self.assertIn("2번 점", self.panel.info_label.text())

    def test_drag_a_point(self):
        self.ready_to_click()
        self.click_dots(1, 2)
        # 찍는 도중에도 고칠 수 있다
        self.mouse.drag(self.session.points[1], (DOTS[1][0] - 40, DOTS[1][1] - 30))
        self.assertNear(self.session.points[1], (DOTS[1][0] - 40, DOTS[1][1] - 30), 2.5)
        self.assertEqual((self.session.placed, self.session.next_click), ({1: DRAGGED}, 3))
        self.click_dots(3, 4)
        first = self.events("RESULT")
        self.mouse.drag(self.session.points[1], DOTS[1])
        self.assertEqual(len(self.events("RESULT")), len(first) + 1)
        self.assertNear(self.session.points[1], DOTS[1], 2.5)
        self.assertIn("1번 점: 끌어서 옮긴 위치", self.panel.info_label.text())
        self.assertUntouched()

    def test_small_shake_does_not_move_the_point(self):
        self.ready_to_click()
        self.click_dots(1)
        x, y = before = self.session.points[1]
        self.mouse.drag(before, (x + 2, y + 1))
        self.assertEqual((self.session.points[1], self.session.placed), (before, {}))

    def test_drag_is_shown_before_release_and_right_click_stops_it(self):
        self.ready_to_click()
        self.click_dots(1)
        before = self.session.points[1]
        self.mouse.press(before)
        self.mouse.move((before[0] - 100, before[1] - 100))
        self.step()
        self.assertTrue((self.window._last_view_frame == np.array(PLACED_COLOR_BGR, np.uint8)).all(axis=2).any())
        self.mouse.right_click()
        self.mouse.release((before[0] - 100, before[1] - 100))
        self.assertEqual(self.session.points, {1: before})

    def test_undo_button_and_right_click(self):
        self.ready_to_click()
        self.assertFalse(self.panel.buttons[UNDO].isEnabled())
        self.click_dots(1, 2, 3)
        self.press(UNDO)
        self.assertEqual(sorted(self.session.points), [1, 2])
        self.assertIn("3번 점을 클릭하세요", self.guide())
        self.mouse.right_click()
        self.assertEqual(sorted(self.session.points), [1])
        self.click_dots(2, 3, 4)
        self.assertEqual(self.session.phase, Phase.CONFIRM)
        self.press(UNDO)  # 다 찍은 뒤에도 된다. 다시 찍을 때까지 저장할 수 없다
        self.assertIn("4번 점을 클릭하세요", self.guide())
        self.assertFalse(self.panel.buttons["SAVE"].isEnabled())
        self.click_dots(4)
        self.assertTrue(self.panel.buttons["SAVE"].isEnabled())
        self.assertUntouched()

    def test_magnifier(self):
        self.ready_to_click()
        self.mouse.move(DOTS[1])
        self.assertFalse(self.window.magnifier.isHidden())
        self.assertFalse(self.window.magnifier.pixmap().isNull())
        self.press("CANCEL")
        self.step()
        self.assertTrue(self.window.magnifier.isHidden())

    def test_auto_failure_continues_in_manual(self):
        self.begin()
        self.play_game(skip=[3])
        self.step()
        self.assertTrue(self.visible("MANUAL") and not self.visible(UNDO))
        self.mouse.move(DOTS[1])
        self.assertTrue(self.window.magnifier.isHidden())  # 자동에서는 클릭할 것이 없다
        self.press("MANUAL")
        self.assertIn("수동 캘리브레이션 준비 중", self.guide())
        self.assertTrue(self.visible(UNDO) and not self.visible("MANUAL"))
        self.click_dots(1)  # 준비 중의 클릭은 무시한다
        self.assertEqual(self.session.points, {})
        self.play_game()
        self.assertEqual(self.events("SHOW")[-1]["on"], [1, 2, 3, 4])
        self.step()
        self.click_dots(1, 2, 3, 4)
        self.press("SAVE")
        self.assertEnded(None, saved=True)

    def test_retry_stays_manual(self):
        self.ready_to_click()
        self.click_dots(1, 2, 3, 4)
        self.press("RETRY")
        self.assertEqual((self.session.mode, self.session.points), ("manual", {}))
        self.play_game()
        self.step()
        self.assertIn("1번 점을 클릭하세요", self.guide())

    def test_timeout_and_cancel_keep_the_old_values(self):
        self.ready_to_click()
        self.click_dots(1, 2, 3, 4)
        self.press(UNDO)
        self.wait(200)
        self.assertEnded("manual_timeout")
        self.assertIn("오래 클릭하지 않음", self.window.marker_hint.text())
        self.assertUntouched()

    def test_lens_change_stops_it(self):
        self.ready_to_click()
        with mock.patch.object(self.engine.marker, "_same_processing", return_value=False):
            self.mouse.click(DOTS[1])
        self.assertEnded("processing_changed")
        self.assertUntouched()

    def test_window_closed_means_no_ui(self):
        self.assertTrue(self.engine.marker.manual_allowed)
        self.window.close()
        self.assertEqual(self.engine.marker.start(MARKERS, "manual", client=self.game, now=self.clock), "no_ui")
        self.assertFalse(self.engine.marker.active)


class OldCornerClickTests(WindowCase):
    """기존 방식(매트 모서리 네 곳을 직접 찍기)이 마우스로 처음부터 끝까지 그대로 되는지."""

    def corners_by_mouse(self):
        engine, window = self.engine, self.window
        window._buttons["캘리브레이션"].click()
        self.step()
        self.assertEqual(engine.calibration.corners, [])
        self.assertIn("모서리를 클릭하세요", window.guide_label.text())
        self.mouse.move(TRUTH[0])
        self.assertFalse(window.magnifier.isHidden())
        for corner in TRUTH[:3]:
            self.mouse.click(corner)
        self.mouse.right_click()  # 마지막 점 취소
        self.assertEqual(len(engine.calibration.corners), 2)
        for corner in TRUTH[2:]:
            self.mouse.click(corner)
        self.assertEqual(len(engine.calibration.corners), 4)
        # 끌어서 고치기
        moved = (TRUTH[1][0] - 20, TRUTH[1][1] + 12)
        self.mouse.drag(engine.calibration.corners[1], moved)
        self.assertNear(engine.calibration.corners[1], moved, 2.5)
        self.assertEqual([tuple(c) for c in src.config.load_settings()["calibration"]["corners"]],
                         [tuple(c) for c in engine.calibration.corners])
        for got, want in zip(engine.calibration.corners, [TRUTH[0], moved, TRUTH[2], TRUTH[3]]):
            self.assertNear(got, want, 2.5)
        window._calibration_buttons["캘리브레이션 완료"].click()
        self.step()
        self.assertTrue(engine.calibration.is_calibrated())

    def test_corners(self):
        self.corners_by_mouse()

    def test_corners_after_a_manual_marker_session(self):
        self.ready_to_click()
        self.click_dots(1, 2)
        self.press("CANCEL")
        self.assertUntouched()
        self.corners_by_mouse()


class FakeGameManualTests(FakeGameTests):
    """시뮬레이터 + 가짜 게임(진짜 통신): 자동 실패 -> 엔진 화면의 '수동' -> 클릭 -> 저장."""

    port = 19381

    def setUp(self):
        super().setUp()
        self.window = MainWindow(self.engine)
        self.window.resize(1300, 900)
        self.window.show()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        qt_app.processEvents()
        super().tearDown()

    def user(self):
        """사람 역할: 화면을 보고 할 일을 한다 (매 프레임 불린다)."""
        session = self.engine.marker.session
        if session is None:
            return
        if session.phase == Phase.CHOICE and session.mode == "auto":
            self.window.marker_panel.buttons["MANUAL"].click()
        elif session.phase == Phase.CLICK:
            marker = next(m for m in session.markers if m["no"] == session.next_click)
            x, y = self.sim.layout.mm_to_px(marker["x_mm"], marker["y_mm"])
            Mouse(self.window).click((x + 5, y - 4))
        elif session.phase == Phase.CONFIRM:
            self.window.marker_panel.buttons["SAVE"].click()

    def play_with_user(self, **options):
        process = self.engine.process_frame

        def frame():
            process()
            self.user()

        with mock.patch.object(self.engine, "process_frame", frame):
            return self.play(read_key=lambda: None, **options)

    def assertSaved(self, game):
        self.assertEqual((game.end["saved"], game.end["by"], game.result["mode"]), (True, "user", "manual"))
        for got, truth in zip(self.engine.calibration.corners, self.truth):
            self.assertLess(math.dist(got, truth), 1.5)

    def test_manual_button_after_failure(self):
        game = self.play_with_user(skip=[3])
        # 고장 흉내로 3번 점은 수동에서도 안 켜져 있어서, 클릭한 위치를 쓴다
        self.assertEqual(game.result["warnings"], ["click_used"])
        self.assertEqual((game.end["saved"], game.end["by"]), (True, "user"))

    def test_start_in_manual(self):
        self.assertSaved(self.play_with_user(mode="manual"))

    def test_slow_clicking_is_not_cancelled(self):
        """클릭하는 동안 소식이 없어도 게임이 10초 규칙으로 취소하지 않는다."""
        until = []
        user = self.user

        def slow_user():
            session = self.engine.marker.session
            if session is not None and session.phase == Phase.CLICK:
                until.append(time.time())
                if time.time() - until[0] < 1.5:
                    return
            user()

        with mock.patch("tools.fake_marker_game.SILENCE_S", 0.7), mock.patch.object(self, "user", slow_user):
            self.assertSaved(self.play_with_user(mode="manual"))

    def test_game_key_chooses(self):
        """게임 쪽에서 m 키로 수동을 고른다. 관계없는 키(x)는 무시한다."""
        keys = iter([None, "x", "m"])  # 처음 None: 결과가 나오기 전에 눌린 키가 없음
        reached = []

        def cancel_when_clicking():
            session = self.engine.marker.session
            if session is not None and session.phase == Phase.CLICK:
                reached.append(session.mode)
                self.engine.marker.press("CANCEL")

        process = self.engine.process_frame

        def frame():
            process()
            cancel_when_clicking()

        with mock.patch.object(self.engine, "process_frame", frame):
            game = self.play(read_key=lambda: next(keys, None))
        self.assertEqual(reached, ["manual"])
        self.assertEqual(game.end["reason"], "cancelled")


# 물려받은 시험(자동)은 원래 파일에서 돌므로 여기서는 새 시험만 돌린다
for _name in [n for n in dir(FakeGameTests) if n.startswith("test_")]:
    setattr(FakeGameManualTests, _name, None)

del MarkerEngineCase, FakeGameTests, WindowCase

if __name__ == "__main__":
    unittest.main()
