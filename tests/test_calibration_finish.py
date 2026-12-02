"""
41단계: 캘리브레이션 '다시 지정' 뒤 4점을 찍으면 CALIBRATING에 갇히던 문제 테스트.

예전: 안내 띠는 "다음 단계: '시작 위치 등록'"이라고 했지만 그 버튼은 캘리브레이션 중에 꺼져 있었고,
      자동 흐름도 CALIBRATING에서는 아무것도 하지 않아서 공을 놓아도 반응이 없었다.
지금: 4점이 저장되면 '캘리브레이션 완료' 버튼이 보이고, 누르면 READY → 공을 놓으면 추적 대기(ARMED).
      '시작 위치 등록'·'홀컵 지정'도 눌리며, 누르면 캘리브레이션을 끝내고 지정 모드로 들어간다.
"""

from src.tracker import TrackerState
from src.ui.main_window import CALIBRATION_DONE_TEXT, EDIT_ZONE, VIEW_CAMERA, MainWindow
from tests.base import EngineTestCase, qt_app
from tests.fake_camera import MAT_CORNERS


class CalibrationFinishEngineTests(EngineTestCase):
    def test_finish_needs_four_corners(self):
        self.step()
        self.engine.start_calibration()
        self.assertFalse(self.engine.finish_calibration())  # 아직 0점
        for x, y in MAT_CORNERS:
            self.engine.add_calibration_corner(x, y)
        self.assertTrue(self.engine.finish_calibration())
        self.assertEqual(self.engine.tracker.state, TrackerState.READY)

    def test_cannot_start_calibration_while_armed_keeps_corners(self):
        self.step()
        self.assertEqual(self.engine.align_corners([list(c) for c in MAT_CORNERS]), "OK")
        self.engine.tracker.state = TrackerState.ARMED
        self.engine.start_calibration()
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)
        self.assertTrue(self.engine.calibration.is_calibrated())  # 저장된 모서리를 지우지 않는다


class CalibrationFinishWindowTests(EngineTestCase):
    def setUp(self):
        super().setUp()
        self.window = MainWindow(self.engine)
        self.window.resize(1300, 850)
        self.window.show()
        self.window._set_view_mode(VIEW_CAMERA)
        self.step()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        qt_app.processEvents()
        super().tearDown()

    def recalibrate(self):
        self.window._on_button_clicked("캘리브레이션")
        self.window._restart_calibration()  # '다시 지정'
        self.assertEqual(self.engine.tracker.state, TrackerState.CALIBRATING)
        done = self.window._calibration_buttons[CALIBRATION_DONE_TEXT]
        self.assertTrue(done.isHidden())  # 4점 전에는 안 보인다
        for x, y in MAT_CORNERS:
            self.window._on_camera_clicked(x, y)
        self.assertTrue(self.engine.calibration.is_calibrated())
        return done

    def test_done_button_leaves_calibrating(self):
        done = self.recalibrate()
        self.assertFalse(done.isHidden())
        self.assertIn(CALIBRATION_DONE_TEXT, self.window.guide_label.text())
        done.click()
        self.assertEqual(self.engine.tracker.state, TrackerState.READY)
        self.assertTrue(done.isHidden())

    def test_zone_button_works_after_four_corners(self):
        self.recalibrate()
        zone_button = self.window._buttons["시작 위치 등록"]
        self.assertTrue(zone_button.isEnabled())
        zone_button.click()
        self.assertEqual(self.engine.tracker.state, TrackerState.READY)
        self.assertEqual(self.window._edit_mode, EDIT_ZONE)
