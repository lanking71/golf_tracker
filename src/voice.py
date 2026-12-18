"""
음성 안내 모듈 (38단계).

퍼팅하는 사람이 화면을 보지 않아도 상태를 알 수 있게, 엔진의 상태 변화를 음성으로 알려 준다.

44단계 (현장 요청): 공이 준비됐을 때 여자 아나운서 목소리로 "Ready" 한 마디만 한다.
- "Ready"는 ElevenLabs로 미리 만들어 둔 음성 파일(assets/voice/ready.wav, tools/make_voice.py)을 재생한다.
  인터넷·API 키 없이 현장 PC에서 바로 나오고, 키가 exe에 들어가지 않는다.
  파일이 없으면 예전처럼 Windows 음성으로 문구("Ready")를 읽는다.
- 추적 시작·결과 안내는 기본으로 끈다 (설정 voice.events에서 다시 켤 수 있다).

    언제                          기본           켬/끔(기본)
    공이 준비됨 (추적 대기 ARMED)   "Ready" 음성 파일   켬
    추적 시작                       "볼 추적을 합니다."  끔
    결과 - 홀인                     "홀인! 3번 홀입니다."  끔
    결과 - 정지                     "정지. 거리 2.4미터."  끔
    결과 - 이탈                     "공이 매트 밖으로 나갔습니다."  끔

어떻게 말하나
- Qt의 음성 기능(QTextToSpeech)으로 Windows에 깔린 한국어 목소리(Microsoft Heami)를 쓴다.
  새로 설치할 프로그램이 없다.
- 음성 엔진은 처음 말할 때 만든다 (음성 안내를 꺼 두면 아예 만들지 않는다).
- 말하는 중에 새 안내가 생기면 앞 말을 끊고 새 말을 한다 (결과가 늦게 나오지 않게).
- 같은 말을 1초 안에 다시 하지 않는다.
- 목소리를 못 찾거나 오류가 나도 프로그램은 계속 동작한다 (로그에만 남긴다).
- 공을 살짝 건드려 다시 놓은 것('자리 고쳐 놓기')으로 취소된 추적은 엔진이 종료 신호를 보내지 않으므로
  결과를 말하지 않는다.

설정: config/settings.json의 "voice" 항목 (아래 DEFAULT_VOICE_SETTINGS 설명).
화면: 메인 화면 위쪽 "음성: 켬/끔" 버튼, 설정창의 "음성 안내" 칸.
"""

import logging
import time
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from src.config import load_settings, save_settings
from src.paths import BASE_DIR, BUNDLE_DIR
from src.tracker import HOLE_REASON, LOST_REASON, STOP_REASON

logger = logging.getLogger("voice")

# config/settings.json의 "voice" 항목에 값이 없을 때 쓰는 기본값
DEFAULT_VOICE_SETTINGS = {
    "enabled": True,  # 음성 안내 켬/끔 (메인 화면 버튼)
    # 화면 없는 엔진 모드(게임이 띄울 때)에서도 말할지. 게임이 따로 소리를 낼 수 있어서 기본은 끔
    "engine_mode": False,
    "volume": 1.0,  # 소리 크기 0.0 ~ 1.0
    "rate": 0.0,  # 말 빠르기 -1.0(느리게) ~ 1.0(빠르게)
    # 상황별 켬/끔 (44단계: 공이 준비됐을 때 "Ready"만 말한다 - 추적 시작·결과는 끔)
    "events": {"ready": True, "tracking": False, "result": False},
    # 44단계: 문구 대신 재생할 음성 파일 (프로젝트/exe 폴더 기준 경로). 파일이 있으면 그 문구를 읽지 않고 파일을 튼다.
    # "voice_on"(음성 켬)·"test"(들어 보기)도 같은 "Ready" 소리로 확인한다.
    "sounds": {
        "ready": "assets/voice/ready.wav",
        "voice_on": "assets/voice/ready.wav",
        "test": "assets/voice/ready.wav",
    },
    # 문구 ({hole} = 홀 번호, {distance} = 굴러간 거리 m). 음성 파일이 없을 때 Windows 음성으로 읽는다
    "texts": {
        "ready": "Ready",
        "tracking": "볼 추적을 합니다.",
        "hole": "홀인! {hole}번 홀입니다.",
        "stop": "정지. 거리 {distance}미터.",
        "lost": "공이 매트 밖으로 나갔습니다.",
        "voice_on": "Ready",
        "test": "Ready",
    },
}
# 같은 문구를 이 시간(초) 안에 다시 말하지 않는다
REPEAT_GUARD_S = 1.0
# 음성 엔진 이름 (Windows: sapi = 오래 쓰던 Windows 음성, winrt = 새 방식). sapi를 먼저 쓴다
TTS_ENGINES = ("sapi", "winrt")


def voice_settings(loaded: dict | None) -> dict:
    """설정 파일의 voice 항목과 기본값을 합친다 (events·texts는 안쪽까지 합친다)."""
    loaded = loaded or {}
    merged = {**DEFAULT_VOICE_SETTINGS, **loaded}
    merged["events"] = {**DEFAULT_VOICE_SETTINGS["events"], **(loaded.get("events") or {})}
    merged["texts"] = {**DEFAULT_VOICE_SETTINGS["texts"], **(loaded.get("texts") or {})}
    merged["sounds"] = {**DEFAULT_VOICE_SETTINGS["sounds"], **(loaded.get("sounds") or {})}
    return merged


def find_sound_file(relative: str | None) -> Path | None:
    """44단계: 음성 파일 경로를 찾는다. exe(또는 프로젝트) 폴더에 있으면 그것을, 없으면 exe 안에 담긴 것을 쓴다.

    (exe 옆 assets/voice/ready.wav를 바꿔 넣으면 exe를 다시 만들지 않아도 목소리를 바꿀 수 있다)
    """
    if not relative:
        return None
    path = Path(relative)
    candidates = [path] if path.is_absolute() else [BASE_DIR / path, BUNDLE_DIR / path]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


class QtSoundPlayer:
    """44단계: 짧은 WAV 파일 재생기 (Qt의 QSoundEffect - 짧은 효과음용이라 바로 소리가 난다)."""

    def __init__(self, path: Path):
        from PySide6.QtCore import QUrl
        from PySide6.QtMultimedia import QSoundEffect

        self._effect = QSoundEffect()
        self._effect.setSource(QUrl.fromLocalFile(str(path)))  # 파일을 미리 읽어 둔다 (처음 재생도 늦지 않게)

    def play(self, volume: float) -> None:
        self._effect.setVolume(volume)
        self._effect.stop()  # 이전 재생이 남아 있으면 처음부터 다시
        self._effect.play()  # 아직 읽는 중이면 다 읽은 뒤 바로 재생된다

    def stop(self) -> None:
        self._effect.stop()


def create_qt_sound(path: Path):
    """음성 파일 재생기를 만든다. QtMultimedia를 못 쓰면 None (그때는 문구를 Windows 음성으로 읽는다)."""
    try:
        return QtSoundPlayer(path)
    except Exception:
        logger.exception("음성 파일 재생기를 만들지 못했습니다 (%s) - 문구를 읽는 방식으로 안내합니다", path)
        return None


def create_qt_tts():
    """Qt 음성 엔진을 만든다. 한국어 목소리가 있으면 그것을 고른다. 못 만들면 None."""
    try:
        from PySide6.QtCore import QLocale
        from PySide6.QtTextToSpeech import QTextToSpeech
    except ImportError:
        logger.warning("음성 기능(QtTextToSpeech)을 불러오지 못해 음성 안내를 쓸 수 없습니다")
        return None
    available = QTextToSpeech.availableEngines()
    for name in TTS_ENGINES:
        if name not in available:
            continue
        tts = QTextToSpeech(name)
        if tts.state() == QTextToSpeech.State.Error:
            continue
        korean = QLocale(QLocale.Korean, QLocale.SouthKorea)
        tts.setLocale(korean)
        voices = tts.allVoices(korean) if hasattr(tts, "allVoices") else tts.availableVoices()
        if voices:
            tts.setVoice(voices[0])
            logger.info("음성 안내 준비: %s 엔진, 목소리 %s", name, voices[0].name())
        else:
            logger.warning("한국어 목소리를 찾지 못했습니다 (%s 엔진의 기본 목소리로 말합니다)", name)
        return tts
    logger.warning("쓸 수 있는 음성 엔진이 없어 음성 안내를 쓸 수 없습니다 (있는 엔진: %s)", available)
    return None


def _distance_text(engine) -> str:
    """방금 끝난 퍼팅이 굴러간 거리(m, 소수 한 자리). 모르면 빈 글자."""
    current = engine.current_stats()
    if current is None:
        return ""
    stats = current[0]
    return f"{stats.total_distance / 1000.0:.1f}"


class VoiceAnnouncer(QObject):
    """엔진 신호를 받아 음성으로 알려 주는 클래스.

    사용법:
        announcer = VoiceAnnouncer(engine)       # 화면 모드 (src/ui/main_window.py가 만든다)
        announcer.set_enabled(False)              # 메인 화면 '음성' 버튼

    tts_factory: 음성 엔진을 만드는 함수 (테스트에서는 가짜를 넣어 '무슨 말을 하려 했는지'만 본다).
    """

    # 음성 켬/끔이 바뀌었을 때 (메인 화면 버튼·설정창 체크박스를 서로 맞춘다)
    enabled_changed = Signal(bool)

    def __init__(self, engine, tts_factory=create_qt_tts, sound_factory=create_qt_sound, parent=None):
        super().__init__(parent)
        self._engine = engine
        self._tts_factory = tts_factory
        self._tts = None
        self._tts_failed = False
        # 44단계: 음성 파일 재생기 (파일 경로 -> 재생기). 테스트에서는 가짜를 넣는다
        self._sound_factory = sound_factory
        self._sounds: dict[Path, object] = {}
        self.settings = voice_settings(load_settings().get("voice"))
        self._last_text: str | None = None
        self._last_time = float("-inf")
        engine.armed.connect(self._on_armed)
        engine.tracking_started.connect(self._on_tracking_started)
        engine.tracking_finished.connect(self._on_tracking_finished)

    # ------------------------------------------------------------------
    # 켬/끔 · 설정
    # ------------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return bool(self.settings.get("enabled", True))

    def set_enabled(self, enabled: bool) -> None:
        """음성 안내를 켜거나 끄고 저장한다. 끄면 말하던 것도 멈추고, 켜면 '켰습니다'라고 한 번 말한다."""
        enabled = bool(enabled)
        self.settings["enabled"] = enabled
        self._save({"enabled": enabled})
        logger.info("음성 안내 %s", "켬" if enabled else "끔")
        if enabled:
            self._announce("voice_on", force=True)
        else:
            self.stop()
        self.enabled_changed.emit(enabled)

    def update_settings(self, changes: dict) -> None:
        """설정창에서 바꾼 값(events·volume·rate 등)을 적용하고 저장한다."""
        for key, value in changes.items():
            if key in ("events", "texts", "sounds"):
                self.settings[key] = {**self.settings[key], **value}
            else:
                self.settings[key] = value
        self._save(changes)
        self._apply_voice_options()
        if "enabled" in changes:
            self.enabled_changed.emit(self.enabled)

    def test(self) -> None:
        """설정창 '들어 보기': 켬/끔과 상관없이 시험 문구를 말한다."""
        self._announce("test", force=True, ignore_enabled=True)

    def stop(self) -> None:
        for sound in self._sounds.values():
            try:
                sound.stop()
            except Exception:
                logger.exception("음성 파일 멈추기 실패")
        if self._tts is not None:
            try:
                self._tts.stop()
            except Exception:  # 음성 엔진 오류로 프로그램이 멈추지 않게
                logger.exception("음성 멈추기 실패")

    def _save(self, changes: dict) -> None:
        settings = load_settings()
        voice = settings.setdefault("voice", {})
        for key, value in changes.items():
            if key in ("events", "texts", "sounds"):
                voice[key] = {**(voice.get(key) or {}), **value}
            else:
                voice[key] = value
        save_settings(settings)

    # ------------------------------------------------------------------
    # 엔진 신호 -> 문구
    # ------------------------------------------------------------------
    def _event_on(self, event: str) -> bool:
        return bool(self.settings["events"].get(event, True))

    def _on_armed(self) -> None:
        if self._event_on("ready"):
            self._announce("ready")

    def _on_tracking_started(self) -> None:
        if self._event_on("tracking"):
            self._say(self.settings["texts"]["tracking"])

    def _on_tracking_finished(self, reason: str) -> None:
        if not self._event_on("result"):
            return
        text = self.result_text(reason)
        if text:
            self._say(text)

    def result_text(self, reason: str) -> str:
        """종료 사유 -> 결과 문구 (홀 번호·거리를 채운다)."""
        texts = self.settings["texts"]
        if reason == HOLE_REASON:
            hole = self._engine.tracker.finish_hole
            return texts["hole"].format(hole=hole if hole is not None else "")
        if reason == STOP_REASON:
            distance = _distance_text(self._engine)
            if not distance:
                return "정지."
            return texts["stop"].format(distance=distance)
        if reason == LOST_REASON:
            return texts["lost"]
        return ""

    # ------------------------------------------------------------------
    # 말하기
    # ------------------------------------------------------------------
    def _ensure_tts(self):
        if self._tts is None and not self._tts_failed:
            try:
                self._tts = self._tts_factory()
            except Exception:
                logger.exception("음성 엔진을 만들지 못했습니다")
                self._tts = None
            if self._tts is None:
                self._tts_failed = True  # 매번 다시 만들려고 하지 않는다
            else:
                self._apply_voice_options()
        return self._tts

    def _apply_voice_options(self) -> None:
        if self._tts is None:
            return
        try:
            self._tts.setVolume(max(0.0, min(1.0, float(self.settings.get("volume", 1.0)))))
            self._tts.setRate(max(-1.0, min(1.0, float(self.settings.get("rate", 0.0)))))
        except Exception:
            logger.exception("음성 크기·빠르기 설정 실패")

    def _announce(self, key: str, force: bool = False, ignore_enabled: bool = False) -> None:
        """44단계: key(ready·voice_on·test)에 음성 파일이 있으면 그 파일을 틀고, 없으면 문구를 읽는다."""
        if not ignore_enabled and not self.enabled:
            return
        path = find_sound_file(self.settings.get("sounds", {}).get(key))
        if path is not None and self._play_sound(path, force):
            return
        self._say(self.settings["texts"].get(key, ""), force=force, ignore_enabled=ignore_enabled)

    def _play_sound(self, path: Path, force: bool) -> bool:
        """음성 파일을 재생한다. 재생기를 만들 수 없으면 False (문구를 대신 읽는다)."""
        now = time.monotonic()
        label = f"sound:{path}"
        if not force and label == self._last_text and now - self._last_time < REPEAT_GUARD_S:
            return True  # 같은 소리를 1초 안에 다시 내지 않는다
        if path not in self._sounds:
            self._sounds[path] = self._sound_factory(path) if self._sound_factory is not None else None
        sound = self._sounds[path]
        if sound is None:
            return False
        self._last_text, self._last_time = label, now
        try:
            if self._tts is not None:
                self._tts.stop()  # 읽던 문구가 있으면 끊는다
            sound.play(max(0.0, min(1.0, float(self.settings.get("volume", 1.0)))))
        except Exception:
            logger.exception("음성 파일 재생 실패: %s", path)
            return False
        return True

    def _say(self, text: str, force: bool = False, ignore_enabled: bool = False) -> None:
        """text를 말한다. 말하던 것은 끊는다. 같은 문구를 1초 안에 다시 말하지 않는다(force면 예외)."""
        if not text or (not ignore_enabled and not self.enabled):
            return
        now = time.monotonic()
        if not force and text == self._last_text and now - self._last_time < REPEAT_GUARD_S:
            return
        tts = self._ensure_tts()
        if tts is None:
            return
        self._last_text, self._last_time = text, now
        try:
            tts.stop()
            tts.say(text)
        except Exception:
            logger.exception("음성 안내 실패: %s", text)
