"""
마커 캘리브레이션 시험 도우미: 가짜 카메라와 게임 역할 (테스트 파일이 아니다).

가짜 카메라가 '게임이 켜 달라고 받은 점'을 비춘 매트 사진을 준다.
"""

import src.config
from src.marker_session import Phase
from tests import marker_scene
from tests.base import EngineTestCase
from tests.fake_camera import FakeCamera
from tests.site_scene import SITE_SETTINGS

# 게임이 보내는 점 4개 (매트 끝에서 가로 400mm, 세로 150mm 안쪽, 180도 켬일 때의 번호)
MARKERS = [
    {"no": 1, "x_mm": 4020, "y_mm": 1770}, {"no": 2, "x_mm": 400, "y_mm": 1770},
    {"no": 3, "x_mm": 400, "y_mm": 150}, {"no": 4, "x_mm": 4020, "y_mm": 150},
]
TRUTH = marker_scene.SITE  # 진짜 매트 끝점 (px)
# 전에 저장돼 있던 캘리브레이션. 진짜와 몇 px 다르게 해서 바뀌었는지 알아볼 수 있게 한다
OLD_CORNERS = [(190, 220), (1825, 200), (1840, 915), (160, 935)]


class MarkerCamera(FakeCamera):
    """on에 적힌 번호의 점을 켠 매트 사진. 같은 사진은 한 번만 그린다 (큰 사진이라 그리는 데 오래 걸린다)."""

    pictures: dict = {}
    on = ()

    def read_frame(self):
        if not self._opened or not self.available:
            return None
        key = tuple(self.on)
        if key not in self.pictures:
            scene = marker_scene.Scene(seed=len(self.pictures))
            light = sum((scene.light(m["x_mm"], m["y_mm"]) for m in MARKERS if m["no"] in key), 0 * scene.reflect)
            self.pictures[key] = scene.shoot(light, count=1)[0]
        return self.pictures[key].copy()


class MarkerEngineCase(EngineTestCase):
    settings_overrides = {**SITE_SETTINGS, "protocol": {"enabled": False}}
    calibrated = True

    def setUp(self):
        super().setUp()
        self.camera = self.engine.camera = MarkerCamera()
        self.step()
        if self.calibrated:
            self.assertEqual(self.engine.align_corners([list(c) for c in OLD_CORNERS]), "OK")
        self.engine.static_collector.cancel()
        self.step()
        self.sent = []
        self.game = object()  # 시작한 앱 (소켓 대신)
        self.engine.marker._send_to = lambda client, message: self.sent.append((client, message))
        self.before = self.snapshot()
        self.addCleanup(self.check_only_owner)

    def check_only_owner(self):
        self.assertTrue(all(client is self.game for client, _message in self.sent))

    # --- 기존 값 ---
    def snapshot(self):
        """캘리브레이션과 관련된 모든 값 + 설정 파일의 내용(바이트 그대로)."""
        c = self.engine.calibration
        return {
            "corners": list(c.corners), "matrix": None if c.matrix is None else c.matrix.tolist(),
            "mat": (c.mat_width_mm, c.mat_height_mm), "frame": c.frame_size, "k1": c.undistort_k1,
            "lens": c.lens_signature, "zone": self.engine.auto.start_zone,
            "holes": list(self.engine.manual_holes_mm), "file": src.config.SETTINGS_PATH.read_bytes(),
        }

    def assertUntouched(self):
        self.assertEqual(self.snapshot(), self.before)

    # --- 진행 ---
    def begin(self, mode="auto"):
        number = self.engine.marker.start(MARKERS, mode, client=self.game, now=self.clock)
        self.assertIsInstance(number, int)
        self.engine.marker.flush()
        return number

    def tell(self, kind, client=None, **extra):
        marker = self.engine.marker
        message = {"cmd": "MARKER", "type": kind, "session": extra.pop("session", marker.session and marker.session.session_id)}
        result = marker.command({**message, **extra}, client or self.game, now=self.clock)
        marker.flush()
        return result

    def events(self, name):
        return [m for _client, m in self.sent if m.get("event") == name]

    def play_game(self, skip=(), until=None):
        """게임 역할: SHOW를 받으면 점을 켜고 SHOWN으로 답한다. 결과가 나오거나 until 단계가 되면 멈춘다."""
        session, answered = self.engine.marker.session, 0
        for _ in range(400):
            if session.phase not in (Phase.WAIT_SHOWN, Phase.COLLECT):
                return
            show = self.events("SHOW")[-1]
            if show["step"] != answered:
                if show["step"] == until:
                    return
                answered = show["step"]
                self.camera.on = [no for no in show["on"] if no not in skip]
                self.assertIsNone(self.tell("SHOWN", step=answered))
            self.step(dt=0.1)
        self.fail("끝나지 않음")

    def wait(self, seconds):
        for _ in range(int(seconds) + 1):
            self.step(dt=1.0)

    def assertEnded(self, reason, saved=False):
        self.assertFalse(self.engine.marker.active)
        self.assertEqual([(e["saved"], e["reason"]) for e in self.events("END")], [(saved, reason)])
        self.assertFalse(self.engine.tracker.calibration_locked)
