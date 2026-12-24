"""
가짜 게임: 마커(흰 점) 캘리브레이션을 게임 대신 진행한다 (통신 2.8, docs/PROTOCOL.md 10-14절).

두 가지로 쓴다.
1) 카메라와 게임 없이 엔진의 마커 캘리브레이션을 처음부터 끝까지 시험한다.
2) 게임 담당이 통신을 붙일 때 따라 할 본보기. FakeMarkerGame 클래스의 순서를 그대로 옮기면 된다.
   (_draw_points와 _choose만 진짜 화면과 버튼으로 바꾼다)

먼저 run_sim.bat으로 시뮬레이터를 켠 뒤 다른 창에서 실행한다.
    python tools/fake_marker_game.py                 정상 (결과를 보고 저장할지 물어본다)
    python tools/fake_marker_game.py --manual        수동 (엔진 화면에서 점 4개를 클릭한다)
    python tools/fake_marker_game.py --skip 3        3번 점이 안 켜짐
    python tools/fake_marker_game.py --no-answer 4   4번째 SHOW부터 답하지 않음
    python tools/fake_marker_game.py --disconnect 4  4번째 SHOW를 받고 연결을 끊음
    python tools/fake_marker_game.py --wrong-mm      180도 반대인 mm를 보냄
    --choice save / cancel  묻지 않고 고른다 (자동 시험용, 시뮬레이터에서만 된다)
    --host 192.168.0.10 --port 9000  다른 주소의 엔진

끝나면 캘리브레이션이 바뀌었는지 엔진에 물어보고 알려 준다.
종료 코드: 0 = 저장함, 1 = 저장하지 않고 끝남, 2 = 시작하지 못함.
"""

import argparse
import json
import socket
import sys
import time

try:
    import msvcrt  # 윈도우: 키를 눌렀는지 기다리지 않고 알아본다
except ImportError:
    msvcrt = None

# 점을 매트 끝에서 안쪽으로 옮기는 거리 (끝에 두면 점이 바닥으로 넘어간다).
# 가로가 더 긴 이유: 현장은 매트 오른쪽 끝에 흰 홀컵이 있어서, 150이면 점이 컵과 겹쳐 찾을 수 없다
INSET_X_MM = 400
INSET_Y_MM = 150
DIAMETER_MM = 80
SILENCE_S = 10.0  # 자동으로 찾는 중 엔진에서 이만큼 소식이 없으면 게임이 취소한다 (10-14절)
DRAW_S = 0.05  # 그림이 화면에 나타날 때까지 걸리는 시간 흉내

FAIL_TEXT = {
    "marker_not_found": "못 찾은 점이 있습니다",
    "rotated_180": "점의 mm가 180도 반대입니다 (게임의 '매트 180도 돌리기' 설정 확인)",
    "mirrored": "좌우 또는 상하가 뒤집혔습니다",
    "bad_corners": "계산한 매트가 올바른 사각형이 아닙니다",
    "corners_out_of_frame": "계산한 매트 끝이 카메라 화면 밖입니다",
}


START_FAIL_TEXT = {
    "no_ui": "수동은 엔진 화면이 있어야 합니다 (화면이 있는 엔진으로 다시 켜세요)",
}


class GameError(Exception):
    """시작하지 못했거나 연결에 문제가 생김."""


def marker_points(mat_w: float, mat_h: float, inset_x: float = INSET_X_MM, inset_y: float = INSET_Y_MM) -> list[dict]:
    """점 4개의 번호와 중심 mm.

    게임의 '매트 180도 돌리기'가 켜져 있을 때의 번호다. 진짜 게임은 이 표를 외워 쓰지 말고,
    각 번호의 점이 실제로 비치는 자리의 mm를 보내야 한다.
    """
    right, bottom = mat_w - inset_x, mat_h - inset_y
    spots = [(right, bottom), (inset_x, bottom), (inset_x, inset_y), (right, inset_y)]
    return [{"no": no, "x_mm": x, "y_mm": y} for no, (x, y) in enumerate(spots, start=1)]


def supports_markers(version) -> bool:
    """HELLO.version이 2.8 이상인지. 글자가 아니라 숫자로 비교한다 (2.10은 2.8보다 새 버전)."""
    try:
        major, minor = (int(part) for part in str(version).split(".")[:2])
    except ValueError:
        return False
    return major == 2 and minor >= 8


def read_key() -> str | None:
    """눌린 키 하나. 안 눌렸으면 기다리지 않고 None."""
    return msvcrt.getwch().lower() if msvcrt is not None and msvcrt.kbhit() else None


class Connection:
    """엔진과의 TCP 연결. 한 줄에 JSON 하나를 주고받는다."""

    def __init__(self, host: str, port: int):
        self._sock = socket.create_connection((host, port), timeout=5)
        self._buffer = b""

    def send(self, message: dict) -> None:
        self._sock.sendall(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")

    def receive(self, timeout: float) -> dict | None:
        """메시지 하나를 받는다. timeout초 안에 안 오면 None, 연결이 끊겼으면 GameError."""
        end = time.monotonic() + timeout
        while b"\n" not in self._buffer:
            left = end - time.monotonic()
            if left <= 0:
                return None
            self._sock.settimeout(left)
            try:
                data = self._sock.recv(65536)
            except TimeoutError:
                return None
            except OSError as error:
                raise GameError(f"연결이 끊겼습니다: {error}") from None
            if not data:
                raise GameError("엔진과의 연결이 끊겼습니다")
            self._buffer += data
        line, self._buffer = self._buffer.split(b"\n", 1)
        return json.loads(line)

    def wait_for(self, wanted, timeout: float = 5.0) -> dict:
        """wanted(message)가 참인 메시지가 올 때까지 다른 메시지(STATUS 등)는 넘긴다."""
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            message = self.receive(left)
            if message is not None and wanted(message):
                return message
        raise GameError("엔진의 답이 오지 않습니다")

    def ask(self, message: dict) -> dict:
        """명령을 보내고 응답(result가 있고 event는 없음)을 받는다."""
        self.send(message)
        names = (message["cmd"], "ERROR")
        return self.wait_for(lambda m: m.get("cmd") in names and "event" not in m)

    def close(self) -> None:
        self._sock.close()


class FakeMarkerGame:
    def __init__(self, host: str = "127.0.0.1", port: int = 9000, choice: str | None = None, skip=(),
                 no_answer: int | None = None, disconnect: int | None = None, wrong_mm: bool = False, out=print,
                 mode: str = "auto", read_key=read_key):
        """choice: "save"/"cancel"이면 묻지 않는다. no_answer, disconnect: 몇 번째 SHOW에서 고장을 낼지."""
        self.address = (host, port)
        self.choice, self.skip = choice, list(skip)
        self.no_answer, self.disconnect, self.wrong_mm = no_answer, disconnect, wrong_mm
        self.out = out
        self.mode, self.read_key = mode, read_key
        self._keys: dict[str, str] = {}  # 지금 누를 수 있는 키 -> 보낼 명령 (비어 있으면 고를 때가 아님)
        self.link: Connection | None = None
        self.session = None
        self.result: dict | None = None  # 마지막 RESULT
        self.end: dict | None = None  # END (연결을 끊었으면 없다)
        self.calibration_changed: bool | None = None

    # --- 처음부터 끝까지 ---------------------------------------------------
    def run(self) -> bool:
        """마커 캘리브레이션을 한 번 진행한다. 저장했으면 True."""
        self.link = Connection(*self.address)
        try:
            hello = self.link.wait_for(lambda m: m.get("cmd") == "HELLO")
            before = self._calibration()
            self._start(hello)
            try:
                self._play()
            finally:
                if self.end is None:  # 연결을 끊었거나 끊겼거나 소식이 없었다 -> 다시 접속해서 확인한다
                    self.link.close()
                    self.link = Connection(*self.address)
            self.calibration_changed = self._calibration() != before
            self.out("캘리브레이션: " + ("새 값으로 바뀜" if self.calibration_changed else "시작 전과 똑같음"))
            if hello.get("sim"):
                self.link.ask({"cmd": "SIM_PLACE"})  # 치워 둔 가상 공을 다시 놓는다
        finally:
            self.link.close()
        return bool(self.end and self.end["saved"])

    def _calibration(self) -> dict:
        return self.link.ask({"cmd": "LAYOUT"})["calibration"]

    def _start(self, hello: dict) -> None:
        """버전을 확인하고 시작 명령을 보낸다."""
        self.out(f"접속함 - 통신 {hello.get('version')}, 시뮬레이터 {hello.get('sim')}")
        if not supports_markers(hello.get("version")):
            raise GameError("엔진이 오래된 버전이라 마커 캘리브레이션을 할 수 없습니다 (2.8 이상 필요)")
        simulator = bool(hello.get("sim"))
        if not simulator and (self.choice == "save" or self.skip or self.wrong_mm):
            # SAVE는 사람이 눌렀을 때만 보내야 한다. 묻지 않고 저장하는 것은 가상 매트에서만 허용한다
            raise GameError("--choice save, --skip, --wrong-mm는 시뮬레이터에서만 쓸 수 있습니다")
        mat_w, mat_h = hello["mat_w_mm"], hello["mat_h_mm"]
        markers = marker_points(mat_w, mat_h)
        if self.wrong_mm:
            for marker in markers:  # 점은 제자리에 비치는데 mm만 180도 반대로 보내는 게임
                marker.update(x_mm=mat_w - marker["x_mm"], y_mm=mat_h - marker["y_mm"])
        if self.skip or self.wrong_mm:
            self.link.ask({"cmd": "SIM_MARKERS", "skip": self.skip, "rotated": self.wrong_mm})
        if simulator:
            # 공이 놓여 있으면(ARMED) 시작할 수 없다. 진짜 게임은 "공을 치워 주세요"라고 안내한다
            self._clear_ball()
        reply = self.link.ask({
            "cmd": "ALIGN", "type": "MARKERS", "mode": self.mode, "diameter_mm": DIAMETER_MM, "markers": markers, "id": 1,
        })
        if reply.get("result") != "OK":
            reason = reply.get("reason")
            raise GameError(f"엔진이 시작을 거절했습니다: {START_FAIL_TEXT.get(reason, reason)}")
        self.session = reply["session"]
        self.out(f"시작함 (session {self.session})")

    def _clear_ball(self) -> None:
        """시뮬레이터: 가상 공을 치우고 추적 대기가 풀릴 때까지 기다린다."""
        self.link.ask({"cmd": "SIM_REMOVE"})
        for _ in range(50):
            if self.link.ask({"cmd": "STATUS"})["state"] not in ("ARMED", "TRACKING"):
                return
            time.sleep(0.1)
        raise GameError("추적 대기가 풀리지 않습니다")

    def _play(self) -> None:
        """END가 올 때까지 엔진의 MARKER 이벤트에 답한다."""
        searching, silent_since = True, time.monotonic()
        while self.end is None:
            message = self.link.receive(0.1 if self._keys else 0.5)
            self._check_key()
            if message is None or message.get("cmd") != "MARKER":
                # 자동으로 찾는 중에 마커 소식이 없으면 게임이 스스로 취소한다 (STATUS 등은 소식으로 치지 않는다)
                if searching and time.monotonic() - silent_since > SILENCE_S:
                    # 답을 더 기다리지 않는다: 엔진이 멈췄어도 게임은 원래 화면으로 돌아가야 한다
                    self.out("엔진에서 소식이 없어 취소하고 원래 화면으로 돌아갑니다")
                    self._send("CANCEL")
                    self._draw_points([])
                    return
                continue
            if message.get("session") != self.session:
                continue  # 지난번 대화의 늦은 메시지
            silent_since = time.monotonic()
            event = message.get("event")
            if event == "SHOW":
                # 점을 모두 켜 달라고 하면 수동이다: 사람이 천천히 클릭하므로 10초 규칙을 쓰지 않는다.
                # (엔진 화면에서 '수동'을 눌러 도중에 바뀔 수도 있어서, 시작한 mode가 아니라 on을 본다)
                searching = len(message["on"]) <= 1
                self._keys = {}
                if not self._show(message):
                    return  # 일부러 연결을 끊음 (고장 흉내)
            elif event == "RESULT":
                # 점은 끄지 않는다: 다음 SHOW나 END가 올 때까지 그대로 둔다 (수동에서 점을 끌어 고칠 때 보여야 한다)
                searching = False
                self.result = message
                self._print_result(message)
                self._choose(message)
            elif event == "END":
                self.end = message
                self._draw_points([])  # 무조건 원래 화면으로 돌아간다
                self.out("끝: " + ("저장함" if message["saved"] else f"저장하지 않음 ({message['reason']})"))
            elif message.get("result") == "NG":
                self.out(f"엔진이 거절함: {message.get('type')} - {message.get('reason')}")

    def _send(self, kind: str, **extra) -> None:
        self.link.send({"cmd": "MARKER", "type": kind, "session": self.session, **extra})

    # --- SHOW: 점 켜기 -----------------------------------------------------
    def _show(self, message: dict) -> bool:
        step = message["step"]
        if self.disconnect is not None and step >= self.disconnect:
            self.out(f"[고장 흉내] {step}번째에서 연결을 끊습니다")
            return False
        self._draw_points(message["on"])
        if self.no_answer is not None and step >= self.no_answer:
            self.out(f"[고장 흉내] {step}번째에서 답하지 않습니다")
            return True
        self._send("SHOWN", step=step)
        return True

    def _draw_points(self, on: list[int]) -> None:
        """on에 적힌 점만 켜고, 그림이 화면에 나타날 때까지 기다린다.

        진짜 게임: 점을 그린 프레임이 실제로 화면에 나온 뒤에 돌아와야 한다. 명령을 받자마자 답하면 엔진이 이전 그림을 찍는다.
        시뮬레이터에서는 SHOWN을 받은 엔진이 가상 매트에 점을 그려 준다.
        """
        self.out(f"  화면: {', '.join(f'{no}번' for no in on)} 점 켬" if on else "  화면: 모두 끔")
        time.sleep(DRAW_S)

    # --- RESULT: 사람에게 물어보기 --------------------------------------------
    def _print_result(self, message: dict) -> None:
        if message["result"] == "OK":
            self.out(f"찾음 - 매트 모서리(px) {message['corners']}, 경고 {message['warnings'] or '없음'}")
            return
        self.out("실패: " + FAIL_TEXT.get(message["reason"], message["reason"]))
        for marker in message["markers"]:
            if marker["result"] == "NG":
                self.out(f"  {marker['no']}번 점: {marker['reason']}")

    def _choose(self, message: dict) -> None:
        """저장·다시·수동·취소. SAVE는 사람이 골랐을 때만 보낸다.

        키를 기다리며 멈추지 않는다: 사람이 엔진 화면에서 '다시 하기'나 '수동'을 누르면 SHOW가 오므로 바로 답해야 한다.
        """
        found = message["result"] == "OK"
        if self.choice is not None:
            self._select("SAVE" if found and self.choice == "save" else "CANCEL")
            return
        while self.read_key() is not None:
            pass  # 결과가 나오기 전에 누른 키는 버린다
        self._keys = {**({"s": "SAVE"} if found else {}), "r": "RETRY", "m": "MANUAL", "c": "CANCEL"}
        self.out(("s=저장, " if found else "") + "r=다시, m=수동, c=취소 키를 누르세요 (엔진 화면의 버튼을 눌러도 됩니다)")

    def _check_key(self) -> None:
        """고를 때이고 키가 눌렸으면 그 명령을 보낸다."""
        kind = self._keys.get(self.read_key()) if self._keys else None
        if kind is not None:
            self._keys = {}
            self._select(kind)

    def _select(self, kind: str) -> None:
        self.out(f"선택: {kind}")
        self._send(kind)


def main() -> int:
    parser = argparse.ArgumentParser(description="마커 캘리브레이션용 가짜 게임")
    parser.add_argument("--host", default="127.0.0.1", help="엔진 주소")
    parser.add_argument("--port", type=int, default=9000, help="통신 포트 (기본 9000)")
    parser.add_argument("--choice", choices=("save", "cancel"), help="결과가 나오면 묻지 않고 고름")
    parser.add_argument("--skip", type=int, choices=(1, 2, 3, 4), action="append", default=[], help="안 켜지는 점 번호")
    parser.add_argument("--no-answer", type=int, metavar="N", help="N번째 SHOW부터 답하지 않음")
    parser.add_argument("--disconnect", type=int, metavar="N", help="N번째 SHOW에서 연결을 끊음")
    parser.add_argument("--wrong-mm", action="store_true", help="180도 반대인 mm를 보냄")
    parser.add_argument("--manual", action="store_true", help="수동으로 시작 (엔진 화면에서 점을 클릭)")
    args = parser.parse_args()
    game = FakeMarkerGame(args.host, args.port, args.choice, args.skip, args.no_answer, args.disconnect, args.wrong_mm,
                          mode="manual" if args.manual else "auto")
    try:
        return 0 if game.run() else 1
    except (GameError, OSError) as error:
        print(f"[중단] {error}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
