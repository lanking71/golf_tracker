"""
시작 실패 테스트 (현장 2026-12-24 08:24: 포트 9000 사용 중 + 카메라 실패).

- 포트가 이미 사용 중이면 누가 쓰는지 확인해서 남기고, 카메라를 열지 않고 종료한다 (화면 모드도)
- 카메라를 못 열면 이유와 횟수를 INFO로 남긴다
"""

import socket
import threading
import unittest
from unittest import mock

from src import app
from src.camera import Camera
from src.engine import CAMERA_FAIL_LOG_EVERY, CAMERA_FAIL_LOG_FIRST
from src.protocol_server import is_vision_engine_on_port
from tests.base import EngineTestCase


class PortOwner:
    """포트를 먼저 차지한 다른 프로그램 역할. 접속하면 greeting을 보낸다 (None이면 아무 말도 안 함)."""

    def __init__(self, greeting: bytes | None):
        self.greeting = greeting
        # 진짜 엔진(Qt)처럼 IPv4·IPv6를 함께 연다. (IPv4만 열면 Windows에서는 두 프로그램이 같은 번호를 쓸 수 있다)
        self.sock = socket.create_server(("", 0), family=socket.AF_INET6, dualstack_ipv6=True)
        self.port = self.sock.getsockname()[1]
        self.clients = []
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            try:
                client, _ = self.sock.accept()
            except OSError:
                return  # 닫힘
            self.clients.append(client)
            if self.greeting is not None:
                client.sendall(self.greeting)

    def close(self):
        self.sock.close()
        for client in self.clients:
            client.close()


HELLO = b'{"cmd": "HELLO", "version": "2.7"}\n{"cmd": "STATUS"}\n'


class ProbeTests(unittest.TestCase):
    def probe(self, greeting):
        owner = PortOwner(greeting)
        self.addCleanup(owner.close)
        return is_vision_engine_on_port(owner.port, timeout_s=0.3)

    def test_vision_engine(self):
        self.assertTrue(self.probe(HELLO))

    def test_other_programs(self):
        self.assertFalse(self.probe(None))  # 말이 없는 프로그램
        self.assertFalse(self.probe(b"SSH-2.0-OpenSSH\r\n"))
        self.assertFalse(self.probe(b'["HELLO"]\n'))
        self.assertFalse(self.probe(b"\xff\xfe\n"))


class PortInUseTests(EngineTestCase):
    settings_overrides = {"protocol": {"enabled": True, "port": 0, "status_hz": 30}}

    def use_port_of(self, greeting):
        owner = PortOwner(greeting)
        self.addCleanup(owner.close)
        self.engine.protocol_server.port = owner.port

    def test_other_engine_running(self):
        self.use_port_of(HELLO)
        with self.assertLogs("engine", level="ERROR") as logs:
            self.assertFalse(self.engine.start())
        self.assertIn("다른 비전엔진이 이미 실행 중", logs.output[0])
        self.assertIn("다른 비전엔진이 이미 실행 중", self.engine.start_error)
        self.assertFalse(self.engine._timer.isActive())  # 프레임 처리를 시작하지 않는다
        self.assertEqual(self.camera.open_calls, 0)  # 카메라도 건드리지 않는다

    def test_other_program_uses_port(self):
        self.use_port_of(b"hi\n")
        with self.assertLogs("engine", level="ERROR") as logs:
            self.assertFalse(self.engine.start())
        self.assertIn("다른 프로그램이 이 포트를 쓰고 있습니다", logs.output[0])
        self.assertNotIn("비전엔진이 이미", logs.output[0])

    def run_app(self, run):
        """실제 로그 파일·앱 객체는 만들지 않고 실행 함수만 부른다."""
        self.use_port_of(HELLO)
        with mock.patch.object(app, "setup_logging"), mock.patch.object(
            app, "_create_engine", return_value=self.engine
        ):
            return run()

    def test_headless_exits_with_code_2(self):
        with mock.patch.object(app, "QCoreApplication"):
            self.assertEqual(self.run_app(app.run_headless), 2)

    def test_ui_shows_message_and_exits_with_code_2(self):
        with mock.patch("PySide6.QtWidgets.QApplication"), mock.patch(
            "src.ui.main_window.MainWindow"
        ) as window, mock.patch("PySide6.QtWidgets.QMessageBox.critical") as message:
            self.assertEqual(self.run_app(app.run_ui), 2)
        self.assertIn("다른 비전엔진이 이미 실행 중", message.call_args.args[2])
        window.return_value.show.assert_not_called()


class CameraFailureLogTests(EngineTestCase):
    def test_reason_and_count_are_logged_without_flooding(self):
        self.camera.available = False
        self.camera.last_error = "시험용 이유"
        with self.assertLogs("engine", level="INFO") as logs:
            for _ in range(CAMERA_FAIL_LOG_EVERY + 5):
                self.step()
        lines = [line for line in logs.output if "카메라 연결 실패" in line]
        self.assertEqual(len(lines), CAMERA_FAIL_LOG_FIRST + 1)
        self.assertIn("INFO", lines[0])
        self.assertIn("1번째 - 시험용 이유", lines[0])
        self.assertIn(f"{CAMERA_FAIL_LOG_EVERY}번째", lines[-1])

        self.camera.available = True
        with self.assertLogs("engine", level="INFO") as logs:
            self.step()
        self.assertTrue(any(f"실패 {CAMERA_FAIL_LOG_EVERY + 5}번 뒤" in line for line in logs.output))
        self.assertEqual(self.engine._camera_failures, 0)


class CameraErrorTextTests(unittest.TestCase):
    def open_with(self, **capture_values):
        capture = mock.MagicMock()
        capture.configure_mock(**capture_values)
        capture.get.return_value = 0
        camera = Camera(settings={"threaded": False})
        with mock.patch("src.camera.cv2.VideoCapture", return_value=capture):
            return camera, camera.open()

    def test_cannot_open(self):
        camera, opened = self.open_with(**{"isOpened.return_value": False})
        self.assertFalse(opened)
        self.assertIn("장치를 열 수 없음", camera.last_error)

    def test_no_first_frame_and_lost_during_use(self):
        camera, opened = self.open_with(**{"isOpened.return_value": True, "read.return_value": (False, None)})
        self.assertTrue(opened)
        self.assertIsNone(camera.read_frame())
        self.assertIn("첫 사진이 오지 않음", camera.last_error)
        camera._capture.read.return_value = (True, "사진")
        self.assertEqual(camera.read_frame(), "사진")
        camera._capture.read.return_value = (False, None)
        self.assertIsNone(camera.read_frame())
        self.assertIn("사용 중에 사진이 끊김", camera.last_error)


if __name__ == "__main__":
    unittest.main()
