"""
프로그램 실행 모드를 담당하는 모듈 (main.py가 부른다).

- run_headless(): 화면 없이 엔진만 실행한다. 메인 컨트롤 프로그램이 이
  프로그램을 띄우고 JSON(TCP)으로 명령을 보내는 평소 운영 방식이다.
  Ctrl+C(SIGINT)로 깨끗하게 종료할 수 있다.
- run_ui(): 같은 엔진에 설정·확인용 화면(MainWindow)을 얹어서 실행한다.
  카메라 설치, 공 색(HSV) 조정, 매트 캘리브레이션 확인 같은 현장 작업용이다.
  화면이 떠 있어도 TCP 서버는 그대로 동작해서 컨트롤 프로그램이 접속할 수 있다.

28단계: 두 함수 모두 sim=True(실행 옵션 --sim)를 받으면 시뮬레이터 모드로 시작한다.
카메라를 열지 않고 가상 공(src/simulator.py)을 쓴다. 현장 설정 파일(config/settings.json)은 건드리지 않고
시뮬레이터 전용 설정 파일(config/settings.sim.json)을 쓴다.

두 모드 모두 시작할 때 로그를 설정한다 (logs/engine.log + 콘솔, src/log_setup.py).
엔진이 하는 일(시작·접속·명령·추적·카메라 끊김·오류)은 모두 이 로그에 남는다.

종료 코드: 0 = 정상, 2 = 통신 서버를 열지 못함(포트가 이미 사용 중 등).
"""

import logging
import os
import signal
import sys

from PySide6.QtCore import QCoreApplication, QTimer

from src.config import load_settings
from src.engine import VisionEngine
from src.voice import VoiceAnnouncer, voice_settings
from src.log_setup import setup_logging
from src.paths import BASE_DIR

logger = logging.getLogger("app")

# 헤드리스에서 Python의 시그널(Ctrl+C) 처리가 돌 기회를 주는 주기(ms).
# Qt 이벤트 루프가 C++ 안에서 돌고 있으면 Python이 Ctrl+C를 바로 알아채지 못해서,
# 아무 일도 안 하는 타이머를 돌려 주기적으로 Python 코드가 실행되게 한다.
SIGNAL_CHECK_INTERVAL_MS = 200


def _create_engine(sim: bool) -> VisionEngine:
    """엔진을 만든다. sim=True면 시뮬레이터 설정 파일로 바꾸고 가상 카메라를 쓰는 엔진을 만든다."""
    if not sim:
        return VisionEngine()
    from src.config import load_settings
    from src.simulator import Simulator, prepare_sim_settings

    sim_path = prepare_sim_settings()  # 이 뒤로는 설정을 config/settings.sim.json에서 읽고 쓴다
    logger.info(
        "시뮬레이터 모드로 시작 - 카메라를 열지 않고 가상 공을 씁니다 (설정 파일: %s, 현장 settings.json은 그대로)",
        sim_path,
    )
    simulator = Simulator(load_settings())
    engine = VisionEngine(simulator=simulator)
    simulator.start()
    return engine


def run_headless(sim: bool = False) -> int:
    """화면 없이 엔진만 실행한다. 종료 코드를 돌려준다."""
    log_path = setup_logging()
    logger.info("볼 트래커 엔진 실행 (화면 없음) - 로그 파일: %s", log_path)

    app = QCoreApplication(sys.argv)
    engine = _create_engine(sim)
    app.aboutToQuit.connect(engine.shutdown)
    # 38단계: 화면 없는 엔진 모드는 게임이 소리를 낼 수 있어서, voice.engine_mode를 켰을 때만 음성 안내를 한다
    announcer = None
    if voice_settings(load_settings().get("voice")).get("engine_mode"):
        announcer = VoiceAnnouncer(engine)
        logger.info("음성 안내: 엔진 모드에서도 켬 (voice.engine_mode)")
    app.voice_announcer = announcer  # 프로그램이 도는 동안 사라지지 않게 붙잡아 둔다

    # 통신 포트를 못 열었으면 컨트롤이 접속할 수 없으므로 의미가 없다.
    # 원인은 엔진이 이미 로그에 남겼으니(engine.start) 여기서는 종료 코드만 돌려준다.
    if not engine.start():
        engine.shutdown()
        return 2

    signal.signal(signal.SIGINT, lambda *_: app.quit())
    keepalive = QTimer()
    keepalive.timeout.connect(lambda: None)
    keepalive.start(SIGNAL_CHECK_INTERVAL_MS)

    return app.exec()


def run_ui(sim: bool = False) -> int:
    """엔진 + 설정·확인용 화면을 함께 실행한다. 종료 코드를 돌려준다."""
    # 화면 관련 모듈은 여기서 가져온다 (헤드리스 실행에서는 QtWidgets를 불러오지 않는다).
    from PySide6.QtWidgets import QApplication, QMessageBox

    from src.ui.main_window import MainWindow

    log_path = setup_logging()
    logger.info("볼 트래커 엔진 실행 (설정·확인용 화면과 함께) - 로그 파일: %s", log_path)

    app = QApplication(sys.argv)
    engine = _create_engine(sim)
    window = MainWindow(engine)
    app.aboutToQuit.connect(engine.shutdown)

    # 통신 포트를 못 열었으면 화면 모드도 종료한다. 예전에는 화면만 떠 있어서, 먼저 켜진 엔진이 카메라까지
    # 잡고 있으면 이유를 모른 채 '카메라 영상 없음' 화면만 보였다 (현장 2026-12-24).
    # 창이 말없이 사라지면 이유를 알 수 없으므로 안내 창을 먼저 보여준다.
    if not engine.start():
        engine.shutdown()
        QMessageBox.critical(None, "볼 트래커를 시작할 수 없습니다", engine.start_error or "통신 포트를 열 수 없습니다.")
        return 2
    window.show()
    return app.exec()


def restart_command(sim: bool) -> tuple[str, list[str], str]:
    """화면의 '시뮬레이터 모드' 전환용: 프로그램을 다시 시작할 (실행 파일, 인자 목록, 작업 폴더).

    지금 받은 실행 옵션에서 --sim만 넣거나 빼고, 화면 모드(--ui)는 유지한다.
    exe로 실행 중이면 exe를 다시 실행하고, 개발 중(python main.py)이면 같은 파이썬으로 main.py를 실행한다.
    """
    arguments = [arg for arg in sys.argv[1:] if arg != "--sim"]
    if "--ui" not in arguments:
        arguments.insert(0, "--ui")
    if sim:
        arguments.append("--sim")
    if getattr(sys, "frozen", False):
        return sys.executable, arguments, str(BASE_DIR)
    return sys.executable, [str(BASE_DIR / "main.py"), *arguments], str(BASE_DIR)


def prepare_restart_environment() -> None:
    """36단계: exe가 자기 자신을 다시 실행하기 직전에 부른다 (화면의 '시뮬레이터 모드' 전환).

    한 파일짜리 exe(PyInstaller onefile)는 켜질 때 내용물을 임시 폴더(_MEIxxxx)에 풀어서 실행한다.
    exe가 새 exe를 띄우면 새 exe는 환경 변수를 물려받아 '부모가 풀어 둔 임시 폴더를 그대로 쓰는'
    자식 프로세스로 착각한다. 그런데 부모는 곧바로 꺼지면서 그 임시 폴더를 지우므로, 새 exe가
    `No module named 'cv2.load_config_py3'` 오류로 멈췄다 (현장: 시뮬레이터 모드를 끄면 오류).

    PYINSTALLER_RESET_ENVIRONMENT=1을 넣어 두면 새 exe가 '처음 켜진 독립 프로그램'으로 시작해서
    자기 임시 폴더를 새로 푼다 (PyInstaller 6.9 이상). 개발 중(python main.py)에는 필요 없다.
    """
    if getattr(sys, "frozen", False):
        os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
