"""마커 캘리브레이션 7단계: 엔진 화면 (안내, 찾은 점·테두리 그리기, 저장/다시 하기/수동/취소 버튼, 실패 이유)."""

import unittest
from unittest import mock

import numpy as np

import src.config
from src.marker_session import Phase
from src.ui.main_window import EDIT_HOLES, MainWindow
from src.ui.marker_panel import BAD_OUTLINE_COLOR_BGR, DOT_COLOR_BGR, DOT_FAIL_TEXTS, OUTLINE_COLOR_BGR
from tests.base import qt_app
from tests.marker_case import TRUTH, MarkerEngineCase


class MarkerWindowTests(MarkerEngineCase):
    def setUp(self):
        super().setUp()
        self.window = MainWindow(self.engine)
        self.window.resize(1300, 900)
        self.window.show()
        self.panel = self.window.marker_panel
        self.step()
        self.before = self.snapshot()
        # 시험의 가짜 시계와 맞춘다 (버튼은 진짜 시각을 쓴다)
        patcher = mock.patch("src.marker_link.time.time", lambda: self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        qt_app.processEvents()
        super().tearDown()

    def enabled(self):
        return [kind for kind, button in self.panel.buttons.items() if button.isEnabled()]

    def press(self, kind):
        self.panel.buttons[kind].click()

    def guide(self):
        return self.window.guide_label.text()

    def has_color(self, color):
        return bool((self.window._last_view_frame == np.array(color, np.uint8)).all(axis=2).any())

    def fail_at(self, *skip):
        self.begin()
        self.play_game(skip=skip)
        self.step()

    def test_idle_says_start_from_game(self):
        self.assertIn("게임에서 시작하세요", self.window.marker_hint.text())
        self.assertFalse(self.window.marker_hint.isHidden())
        self.assertTrue(self.panel.isHidden())

    def test_guide_tells_which_dot(self):
        self.begin()
        self.step()
        self.assertIn("1번 점을 찾는 중", self.guide())
        self.assertIn("font-size:24px", self.guide())
        self.assertFalse(self.window.guide_label.isHidden())
        self.assertFalse(self.panel.isHidden())
        self.assertTrue(all(button.isHidden() for button in self.window._buttons.values()))
        self.assertTrue(all(button.isHidden() for button in self.window._calibration_buttons.values()))
        self.assertEqual(self.enabled(), ["CANCEL"])
        # 단계 1(끔) 2(1번) 3(끔) 4(2번) 5(끔) 6(3번)
        self.play_game(until=6)
        self.step()
        self.assertIn("3번 점을 찾는 중", self.guide())
        self.assertIn("찾은 점 2개 / 4개", self.guide())
        self.assertIn("1번 점: 찾음", self.panel.info_label.text())
        self.assertIn("4번 점: 대기", self.panel.info_label.text())
        self.assertTrue(self.has_color(DOT_COLOR_BGR))
        self.assertFalse(self.has_color(OUTLINE_COLOR_BGR))

    def test_nothing_is_saved_until_button(self):
        self.begin()
        self.play_game()
        self.step()
        self.assertIn("점을 모두 찾았습니다", self.guide())
        self.assertTrue(self.has_color(OUTLINE_COLOR_BGR))
        self.assertEqual(self.enabled(), ["SAVE", "RETRY", "CANCEL"])
        self.wait(5)
        self.window._on_camera_clicked(900, 500)  # 화면을 눌러도 아무 일도 없다
        self.assertUntouched()
        self.press("SAVE")
        self.assertEnded(None, saved=True)
        self.assertEqual(self.events("END")[0]["by"], "user")
        for got, truth in zip(self.engine.calibration.corners, TRUTH):
            self.assertLess(np.hypot(got[0] - truth[0], got[1] - truth[1]), 1.5)
        self.assertNotEqual(self.snapshot()["file"], self.before["file"])
        # 평소 화면으로 돌아온다
        self.assertTrue(self.panel.isHidden())
        self.assertFalse(any(button.isHidden() for button in self.window._buttons.values()))
        self.assertIn("저장했습니다", self.window.marker_hint.text())
        self.assertIn("저장했습니다", self.window.status_label.text())
        self.assertEqual((self.window.width(), self.window.height()), (1300, 900))  # 창 크기가 바뀌지 않는다

    def test_failure_is_explained(self):
        self.fail_at(3)
        self.assertIn("3번 점을 못 찾았습니다", self.guide())
        text = self.panel.info_label.text()
        self.assertIn("3번 점: <b>못 찾음</b>", text)
        self.assertIn(DOT_FAIL_TEXTS["not_found"], text)
        qt_app.processEvents()
        label = self.panel.info_label
        self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))  # 글이 잘리지 않는다
        self.assertEqual(self.enabled(), ["RETRY", "CANCEL"])
        self.assertUntouched()

    def test_manual_is_blocked_with_reason(self):
        self.fail_at(3)
        self.assertFalse(self.panel.buttons["MANUAL"].isEnabled())
        self.assertFalse(self.panel.manual_label.isHidden())
        self.assertIn("아직 쓸 수 없습니다", self.panel.manual_label.text())
        self.press("MANUAL")  # 막힌 버튼은 눌러도 그대로
        self.assertEqual(self.engine.marker.session.phase, Phase.CHOICE)

    def test_retry(self):
        self.fail_at(3)
        self.press("RETRY")
        self.assertIn("1번 점을 찾는 중", self.guide())
        self.play_game()
        self.step()
        self.assertEqual(self.enabled(), ["SAVE", "RETRY", "CANCEL"])
        self.assertUntouched()

    def test_cancel(self):
        self.begin()
        self.play_game()
        self.step()
        self.press("CANCEL")
        self.assertEnded("cancelled")
        self.assertEqual(self.events("END")[0]["by"], "user")
        self.assertUntouched()
        self.assertIn("저장하지 않음 - 취소함", self.window.marker_hint.text())

    def test_timeout_reason_is_shown(self):
        self.begin()
        self.wait(30)
        self.assertEnded("show_timeout")
        self.assertIn("게임이 점을 켰다고 답하지 않음", self.window.marker_hint.text())
        self.assertIn("게임에서 시작하세요", self.window.marker_hint.text())
        self.assertUntouched()

    def test_unusable_result(self):
        self.begin()
        self.play_game()
        session = self.engine.marker.session
        session.phase, session.problem = Phase.CHOICE, "rotated_180"
        self.step()
        self.assertIn("180도 반대", self.panel.info_label.text())
        self.assertTrue(self.has_color(BAD_OUTLINE_COLOR_BGR))
        self.assertNotIn("SAVE", self.enabled())

    def test_save_error_can_be_tried_again(self):
        self.begin()
        self.play_game()
        self.step()
        with mock.patch.object(self.engine, "_save_calibration", side_effect=OSError("disk")), \
                self.assertLogs("ui", "ERROR"):
            self.press("SAVE")
        self.assertIn("저장하지 못했습니다", self.window.status_label.text())
        self.assertUntouched()
        self.assertIn("SAVE", self.enabled())
        self.press("SAVE")
        self.assertEnded(None, saved=True)

    def test_hole_overlap_is_shown(self):
        self.engine.set_manual_holes([(4040, 160)])
        self.begin()
        self.step()
        self.assertIn("4번 점이 1번 홀컵과 겹칩니다", self.panel.info_label.text())
        self.play_game(skip=[4])
        self.step()
        self.assertIn("1번 홀컵과 겹쳐서 찾을 수 없습니다", self.panel.info_label.text())

    def test_editing_is_dropped(self):
        self.window._start_hole_edit()
        self.assertEqual(self.window._edit_mode, EDIT_HOLES)
        self.window._hole_draft = [(1000, 1000)]
        self.begin()
        self.assertIsNone(self.window._edit_mode)
        self.assertFalse(self.window.hole_edit_button.isVisible())
        self.assertUntouched()

    def test_camera_lost_is_shown(self):
        self.begin()
        self.camera.available = False
        self.wait(30)
        self.assertFalse(self.engine.marker.active)
        self.assertTrue(self.panel.isHidden())
        self.assertUntouched()


del MarkerEngineCase

if __name__ == "__main__":
    unittest.main()
