"""
38-1단계: 음성 안내 테스트.

실제 스피커로 말하지 않도록 가짜 음성 엔진(FakeTTS)·가짜 음성 파일 재생기(FakeSound)를 넣고,
'무슨 말(어떤 소리)을 하려 했는지'만 확인한다.
44단계: 공이 준비되면 "Ready" 음성 파일만 튼다 (추적 시작·결과 안내는 기본으로 끔).
"""

import unittest
from unittest import mock

from src.config import load_settings
from src.tracker import HOLE_REASON, LOST_REASON, STOP_REASON
from src.voice import VoiceAnnouncer, find_sound_file, voice_settings
from tests.base import EngineTestCase, qt_app
from tests.fake_camera import MAT_CORNERS


class FakeTTS:
    """QTextToSpeech 흉내: 말한 문구를 모아 둔다."""

    def __init__(self):
        self.said: list[str] = []
        self.stops = 0
        self.volume = None
        self.rate = None

    def say(self, text):
        self.said.append(text)

    def stop(self):
        self.stops += 1

    def setVolume(self, value):
        self.volume = value

    def setRate(self, value):
        self.rate = value


class FakeSound:
    """44단계: 음성 파일 재생기 흉내. 재생한 파일 이름과 소리 크기를 모아 둔다 (played는 여러 재생기가 함께 쓴다)."""

    def __init__(self, path, played):
        self.path = path
        self.played = played
        self.stops = 0

    def play(self, volume):
        self.played.append((self.path.name, volume))

    def stop(self):
        self.stops += 1


class VoiceTestCase(EngineTestCase):
    # 38단계 문구 안내를 시험하려고 추적 시작·결과 안내를 켠다 (44단계 기본값은 끔 - DefaultTests 참고)
    settings_overrides = {"voice": {"enabled": True, "volume": 0.6, "events": {"tracking": True, "result": True}}}

    def setUp(self):
        super().setUp()
        self.tts = FakeTTS()
        self.played = []
        self.announcer = VoiceAnnouncer(
            self.engine, tts_factory=lambda: self.tts, sound_factory=lambda path: FakeSound(path, self.played)
        )


class DefaultTests(VoiceTestCase):
    """44단계: 기본 설정 - 공이 준비되면 'Ready' 음성 파일만, 추적 시작·결과는 말하지 않는다."""

    settings_overrides = {"voice": {"enabled": True, "volume": 0.6}}

    def test_only_ready_sound(self):
        self.engine.armed.emit()
        self.engine.tracking_started.emit()
        self.engine.tracking_finished.emit(LOST_REASON)
        self.assertEqual(self.played, [("ready.wav", 0.6)])  # 설정의 소리 크기 적용
        self.assertEqual(self.tts.said, [])

    def test_ready_file_is_in_project(self):
        self.assertIsNotNone(find_sound_file(voice_settings(None)["sounds"]["ready"]))

    def test_missing_file_reads_text(self):
        """음성 파일이 없으면 Windows 음성으로 'Ready'를 읽는다."""
        self.announcer.update_settings({"sounds": {"ready": "assets/voice/없는파일.wav"}})
        self.engine.armed.emit()
        self.assertEqual(self.played, [])
        self.assertEqual(self.tts.said, ["Ready"])

    def test_sound_player_failure_reads_text(self):
        broken = VoiceAnnouncer(self.engine, tts_factory=lambda: self.tts, sound_factory=lambda path: None)
        self.engine.armed.disconnect(self.announcer._on_armed)
        broken._on_armed()
        self.assertEqual(self.tts.said, ["Ready"])

    def test_no_quick_repeat(self):
        self.engine.armed.emit()
        self.engine.armed.emit()  # 1초 안에 같은 소리 -> 다시 내지 않음
        self.assertEqual(len(self.played), 1)


class EventTests(VoiceTestCase):
    def test_armed_and_tracking_started(self):
        self.engine.armed.emit()
        self.engine.tracking_started.emit()
        self.assertEqual(self.played, [("ready.wav", 0.6)])
        self.assertEqual(self.tts.said, ["볼 추적을 합니다."])
        self.assertEqual(self.tts.volume, 0.6)  # 설정의 소리 크기 적용

    def test_results(self):
        self.engine.tracker.finish_hole = 3
        self.engine.tracking_finished.emit(HOLE_REASON)
        self.engine.tracking_finished.emit(LOST_REASON)
        self.assertEqual(self.tts.said, ["홀인! 3번 홀입니다.", "공이 매트 밖으로 나갔습니다."])

    def test_stop_says_distance(self):
        with mock.patch.object(self.engine, "current_stats", return_value=(mock.Mock(total_distance=2437.0), [], None, None)):
            self.engine.tracking_finished.emit(STOP_REASON)
        self.assertEqual(self.tts.said, ["정지. 거리 2.4미터."])

    def test_stop_without_stats(self):
        self.engine.tracking_finished.emit(STOP_REASON)  # 캘리브레이션 없음 -> 거리 모름
        self.assertEqual(self.tts.said, ["정지."])

    def test_new_message_interrupts_and_no_quick_repeat(self):
        self.engine.tracking_started.emit()
        self.engine.tracking_started.emit()  # 1초 안에 같은 말 -> 다시 하지 않음
        self.assertEqual(len(self.tts.said), 1)
        self.engine.tracking_finished.emit(LOST_REASON)
        self.assertGreaterEqual(self.tts.stops, 2)  # 말할 때마다 앞 말을 끊는다

    def test_event_switches(self):
        self.announcer.update_settings({"events": {"tracking": False}})
        self.engine.tracking_started.emit()
        self.engine.armed.emit()
        self.assertEqual(self.tts.said, [])
        self.assertEqual(self.played, [("ready.wav", 0.6)])
        self.assertFalse(load_settings()["voice"]["events"]["tracking"])


class EnableTests(VoiceTestCase):
    def test_disable_stops_and_saves(self):
        changes = []
        self.announcer.enabled_changed.connect(changes.append)
        self.announcer.set_enabled(False)
        self.engine.armed.emit()
        self.assertEqual(self.played, [])
        self.assertFalse(load_settings()["voice"]["enabled"])
        self.announcer.set_enabled(True)  # 켜면 확인 소리 ("Ready")
        self.assertEqual(self.played, [("ready.wav", 0.6)])
        self.assertEqual(changes, [False, True])

    def test_test_button_speaks_even_when_off(self):
        self.announcer.set_enabled(False)
        self.announcer.test()
        self.assertEqual(self.played, [("ready.wav", 0.6)])

    def test_tts_failure_does_not_crash(self):
        broken = VoiceAnnouncer(self.engine, tts_factory=lambda: None, sound_factory=lambda path: None)
        broken.test()
        self.engine.armed.emit()  # 예외 없이 지나간다

    def test_settings_merge(self):
        merged = voice_settings({"events": {"ready": False}, "texts": {"lost": "나감"}})
        self.assertFalse(merged["events"]["ready"])
        self.assertFalse(merged["events"]["result"])  # 44단계: 결과 안내는 기본으로 끔
        self.assertEqual(merged["texts"]["lost"], "나감")
        self.assertIn("{hole}", merged["texts"]["hole"])


class EngineArmedSignalTests(EngineTestCase):
    def test_start_tracking_emits_armed(self):
        armed = []
        self.engine.armed.connect(lambda: armed.append(1))
        self.step()
        self.assertEqual(self.engine.align_corners([list(c) for c in MAT_CORNERS]), "OK")
        self.step(ball=(300, 400))
        self.assertEqual(self.engine.register_start(), "OK")
        self.assertTrue(self.engine.start_tracking())
        self.assertEqual(armed, [1])


class MainWindowVoiceButtonTests(EngineTestCase):
    def setUp(self):
        super().setUp()
        from src.ui.main_window import VOICE_OFF_TEXT, VOICE_ON_TEXT, MainWindow

        self.on_text, self.off_text = VOICE_ON_TEXT, VOICE_OFF_TEXT
        self.window = MainWindow(self.engine)
        self.tts = FakeTTS()
        self.played = []
        self.window.voice._tts_factory = lambda: self.tts
        self.window.voice._sound_factory = lambda path: FakeSound(path, self.played)

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        qt_app.processEvents()
        super().tearDown()

    def test_button_toggles_voice_and_settings_dialog(self):
        window = self.window
        self.assertEqual(window.voice_button.text(), self.off_text)  # 테스트 설정은 꺼짐
        window._open_settings_dialog()
        window.voice_button.click()  # 켬
        self.assertTrue(window.voice.enabled)
        self.assertEqual(window.voice_button.text(), self.on_text)
        self.assertTrue(window.settings_dialog.voice_enabled_checkbox.isChecked())
        self.assertEqual([name for name, _volume in self.played], ["ready.wav"])
        # 설정창 체크박스로 끄면 메인 버튼도 꺼짐
        window.settings_dialog.voice_enabled_checkbox.setChecked(False)
        self.assertFalse(window.voice.enabled)
        self.assertEqual(window.voice_button.text(), self.off_text)

    def test_settings_dialog_test_button(self):
        self.window._open_settings_dialog()
        self.window.settings_dialog.voice_test_requested.emit()
        self.assertEqual([name for name, _volume in self.played], ["ready.wav"])


if __name__ == "__main__":
    unittest.main()
