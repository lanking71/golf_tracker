"""
41단계: '가짜 출발' 테스트 (현장 로그 2026-12-02).

공은 시작점에 그대로 있는데 퍼터·신발 같은 공 색 물체가 공을 잠깐 가린 채 한 줄로 움직이면
추적이 시작되고, 점 3~7개짜리 궤적·시작 원 밖 검출·잘못된 결과가 나왔다.
-> 추적 시작 뒤 1.5초 안에 시작점에 공이 그대로 보이면(3장 연속) 추적을 취소하고 다시 추적 대기한다.
"""

from src.tracker import TrackerState
from tests.base import EngineTestCase
from tests.fake_camera import MAT_CORNERS

START = (300, 400)


class FalseStartTests(EngineTestCase):
    def setUp(self):
        super().setUp()
        self.sent = []
        self.engine.protocol_handler._send = self.sent.append

    def arm_at(self, start=START):
        self.step()
        self.assertEqual(self.engine.align_corners([list(c) for c in MAT_CORNERS]), "OK")
        self.step(ball=start)
        self.assertEqual(self.engine.register_start(), "OK")
        self.assertTrue(self.engine.start_tracking())
        self.step(ball=start)
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)

    def cancels(self):
        return [m for m in self.sent if m.get("cmd") == "TRACK" and m.get("event") == "CANCEL"]

    def start_false_tracking(self):
        """공이 가려진 사이 공과 같은 색 물체가 한 줄로 빠르게 움직여 추적이 시작된다 (예전 동작 그대로)."""
        self.arm_at()
        self.camera.ball = None  # 퍼터·몸이 공을 가림
        self.camera.decoys = [(440, 400)]
        self.step(dt=0.14)
        self.camera.decoys = [(580, 400)]
        self.step(dt=0.14)
        self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)

    def test_ball_still_at_start_cancels_tracking(self):
        self.start_false_tracking()
        self.camera.ball = START  # 가린 것이 지나가니 공이 그 자리에 그대로 있다
        with self.assertLogs("engine", level="INFO") as logs:
            for x in (600, 610, 615, 615):
                self.camera.decoys = [(x, 400)]
                self.step(dt=0.05)
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)
        self.assertEqual(self.engine.tracker.start_position, START)
        self.assertTrue(any("가짜 출발" in line for line in logs.output))
        self.assertEqual([m["reason"] for m in self.cancels()], ["FALSE_START"])
        self.assertEqual(self.finished, [])  # 결과(RESULT)는 없다
        self.assertFalse(any(m.get("cmd") == "RESULT" for m in self.sent))

    def test_after_cancel_real_putt_is_tracked(self):
        """취소 뒤 진짜로 치면 평소처럼 추적된다."""
        self.test_ball_still_at_start_cancels_tracking()
        self.camera.decoys = []
        self.step(ball=START)
        for x in (330, 370, 420, 480):
            self.step(ball=(x, 400))
        self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)

    def test_one_frame_glimpse_does_not_cancel(self):
        """시작점에 한 장만 보이면(오검출 한 번) 취소하지 않는다."""
        self.start_false_tracking()
        self.camera.ball = START
        self.camera.decoys = [(600, 400)]
        self.step(dt=0.05)
        self.camera.ball = None
        for x in (620, 640, 660):
            self.camera.decoys = [(x, 400)]
            self.step(dt=0.05)
        self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)
        self.assertEqual(self.cancels(), [])

    def test_real_putt_is_not_cancelled(self):
        """진짜 퍼팅: 공이 시작점을 떠났으니 시작점에 아무것도 없다 -> 끝까지 추적, 결과 1번."""
        self.arm_at()
        for x in (330, 380, 440, 500, 560, 610, 650, 680, 700, 710):
            self.step(ball=(x, 400))
        self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)
        for _ in range(60):
            self.step(ball=(710, 400))
        self.assertEqual(self.engine.tracker.state, TrackerState.FINISHED)
        self.assertEqual(self.cancels(), [])
        self.assertEqual(len(self.finished), 1)

    def test_check_window_expires(self):
        """1.5초가 지난 뒤 시작점에 공이 놓이면(다음 공) 지금 추적을 취소하지 않는다."""
        self.arm_at()
        for x in (330, 380, 440, 500, 560, 620, 680, 740, 800):
            self.step(ball=(x, 400))
        self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)
        for i in range(32):  # 1.6초 동안 계속 굴러감
            self.step(ball=(800 + i * 5, 400))
        self.camera.decoys = [START]  # 다음 공을 시작점에 놓음
        for i in range(5):
            self.step(ball=(960 + i * 5, 400))
        self.assertEqual(self.cancels(), [])
