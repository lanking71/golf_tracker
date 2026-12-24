"""
앱(Flutter) <-> 비전엔진 통신용 TCP 서버 모듈.

규칙 (한 줄 = JSON 메시지 1개):
- 메시지 하나는 JSON 객체 한 개이고, 끝에 줄바꿈('\\n')을 붙여 구분한다.
  예) {"cmd":"STATUS"}\\n
- 받은 데이터는 '\\n' 단위로 잘라 JSON으로 해석한다.
  해석에 실패하면 {"cmd":"ERROR","reason":"bad_json"} 으로 응답한다.

Qt의 QTcpServer를 쓰기 때문에 별도 스레드가 필요 없다 (Qt 이벤트
루프가 소켓 입출력을 알아서 처리해 준다).

이 모듈은 '통신'만 담당한다. 받은 명령을 어떻게 처리할지는
command_received 시그널을 받는 쪽(protocol_handler)이 정한다.
"""

import json
import logging
import socket
import time

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QAbstractSocket, QHostAddress, QTcpServer, QTcpSocket

from src.config import load_settings

# config/settings.json에 "protocol" 항목이 없을 때 쓸 기본값
DEFAULT_ENABLED = True
DEFAULT_PORT = 9000
# 포트를 못 열었을 때, 그 포트를 쓰는 프로그램이 비전엔진인지 확인하며 기다리는 최대 시간(초)
PROBE_TIMEOUT_S = 1.5
PROBE_MAX_BYTES = 1024 * 1024  # 인사말(HELLO) 한 줄로는 충분히 큰 크기 (상대가 끝없이 보내도 멈추게)


def is_vision_engine_on_port(port: int, timeout_s: float = PROBE_TIMEOUT_S) -> bool:
    """이 PC의 port를 이미 쓰고 있는 프로그램이 비전엔진이면 True.

    비전엔진은 접속하자마자 {"cmd": "HELLO", ...} 한 줄을 보낸다 (docs/PROTOCOL.md).
    그래서 한 번 접속해 보고 첫 줄이 HELLO인지 본다. 접속이 안 되거나, 시간 안에 답이 없거나,
    다른 내용이 오면 비전엔진이라고 확인할 수 없으므로 False.
    """
    deadline = time.monotonic() + timeout_s
    data = b""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout_s) as sock:
            while b"\n" not in data and len(data) < PROBE_MAX_BYTES:
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                sock.settimeout(left)
                chunk = sock.recv(65536)
                if not chunk:
                    return False
                data += chunk
        message = json.loads(data.split(b"\n", 1)[0].decode("utf-8"))
    except (OSError, ValueError):  # ValueError: JSON이 아니거나 글자가 깨짐
        return False
    return isinstance(message, dict) and message.get("cmd") == "HELLO"

logger = logging.getLogger("protocol")


class ProtocolServer(QObject):
    """TCP로 앱과 JSON 메시지를 주고받는 서버."""

    # 앱에서 JSON 명령이 한 개 도착할 때마다 발생.
    # (dict로 해석된 명령, 그 명령을 보낸 앱의 소켓) - 소켓은 send_to()로 그 앱에만 응답할 때 쓴다.
    command_received = Signal(dict, object)
    # 새 앱이 접속했을 때 발생 (그 앱의 소켓). 인사(HELLO)를 보내는 데 쓴다.
    client_connected = Signal(object)
    # 앱의 접속이 끊겼을 때 발생 (그 앱의 소켓). 어느 앱이 끊겼는지 알아야 하는 기능(마커 캘리브레이션)이 쓴다.
    client_disconnected = Signal(object)
    # 앱이 접속하거나 끊겨서 접속자 수가 바뀔 때 발생 (현재 접속자 수)
    client_count_changed = Signal(int)

    def __init__(self, settings: dict | None = None, parent=None):
        super().__init__(parent)
        loaded = settings if settings is not None else load_settings().get("protocol", {})
        self.enabled: bool = loaded.get("enabled", DEFAULT_ENABLED)
        self.port: int = loaded.get("port", DEFAULT_PORT)

        self._server = QTcpServer(self)
        self._server.newConnection.connect(self._on_new_connection)
        # 소켓별로 아직 줄바꿈이 오지 않은 '반쪽짜리' 데이터를 모아두는 버퍼
        self._buffers: dict[QTcpSocket, bytes] = {}
        # 소켓별 상대 주소 문구 (로그용)
        self._peers: dict[QTcpSocket, str] = {}

    def start(self) -> bool:
        """서버를 시작한다. 사용 안 함 설정이거나 포트가 이미 사용 중이면 False."""
        if not self.enabled:
            return False
        # 모든 네트워크 인터페이스(Any)에서 받아야 다른 기기(폰 앱)가 접속할 수 있다.
        return self._server.listen(QHostAddress.Any, self.port)

    def stop(self) -> None:
        """서버를 멈추고 모든 접속을 끊는다."""
        for sock in list(self._buffers):
            sock.disconnectFromHost()
        self._server.close()

    def apply_settings(self, enabled: bool, port: int) -> bool:
        """사용 여부/포트가 바뀌었으면 서버를 새 설정으로 다시 시작한다.

        바뀐 게 없고 이미 원하는 상태면 아무 것도 하지 않는다 (접속 유지).
        반환값은 '지금 켜져 있어야 하는 상태와 실제 상태가 같은지'이다 -
        켜야 하는데 포트가 이미 사용 중이라 못 켠 경우 False.
        """
        unchanged = enabled == self.enabled and port == self.port
        if not (unchanged and self.is_listening() == enabled):
            self.stop()
            self.enabled = enabled
            self.port = port
            self.start()
        return self.is_listening() == self.enabled

    def is_listening(self) -> bool:
        return self._server.isListening()

    def client_count(self) -> int:
        return len(self._buffers)

    def send(self, message: dict) -> None:
        """접속해 있는 모든 앱에 JSON 메시지를 한 줄로 보낸다."""
        data = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
        for sock in list(self._buffers):
            sock.write(data)

    def send_to(self, sock: QTcpSocket, message: dict) -> None:
        """특정 앱 한 대에게만 보낸다 (그 앱이 보낸 명령에 대한 응답용).

        이미 접속이 끊긴 소켓이면 조용히 무시한다 (명령을 처리하는 사이 끊길 수 있다).
        """
        if sock not in self._buffers:
            return
        sock.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))

    def _on_new_connection(self) -> None:
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            # 작은 메시지를 모아서 늦게 보내지 않고 바로 보내게 한다 (TCP_NODELAY).
            # 실시간 좌표를 보낼 때 지연이 생기지 않도록 하기 위해서다.
            sock.setSocketOption(QAbstractSocket.LowDelayOption, 1)
            self._buffers[sock] = b""
            # 접속이 끊긴 뒤에는 상대 주소를 알 수 없으니, 로그에 남길 주소를 미리 적어 둔다.
            self._peers[sock] = f"{sock.peerAddress().toString()}:{sock.peerPort()}"
            sock.readyRead.connect(lambda s=sock: self._on_ready_read(s))
            sock.disconnected.connect(lambda s=sock: self._on_disconnected(s))
            logger.info("컨트롤 접속: %s (현재 %d대)", self._peers[sock], len(self._buffers))
            self.client_count_changed.emit(len(self._buffers))
            self.client_connected.emit(sock)

    def _on_disconnected(self, sock: QTcpSocket) -> None:
        self._buffers.pop(sock, None)
        peer = self._peers.pop(sock, "?")
        self.client_disconnected.emit(sock)
        sock.deleteLater()
        logger.info("컨트롤 접속 끊김: %s (현재 %d대)", peer, len(self._buffers))
        self.client_count_changed.emit(len(self._buffers))

    def _on_ready_read(self, sock: QTcpSocket) -> None:
        """데이터가 도착하면 줄 단위로 잘라 JSON으로 해석한다."""
        if sock not in self._buffers:
            return
        self._buffers[sock] += bytes(sock.readAll())
        # 줄바꿈이 올 때까지는 남겨 두고, 완성된 줄만 꺼내서 처리한다.
        while b"\n" in self._buffers[sock]:
            line, self._buffers[sock] = self._buffers[sock].split(b"\n", 1)
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line.decode("utf-8"))
                if not isinstance(message, dict):
                    raise ValueError("JSON 객체가 아님")
            except (ValueError, UnicodeDecodeError):
                logger.warning("JSON이 아닌 입력을 받음: %s (%r)", self._peers.get(sock, "?"), line[:80])
                self.send_to(sock, {"cmd": "ERROR", "reason": "bad_json"})
                continue
            self.command_received.emit(message, sock)
