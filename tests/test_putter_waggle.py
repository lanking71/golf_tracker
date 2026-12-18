"""
44단계: 퍼터가 공 앞뒤로 왔다 갔다 해도 퍼팅으로 보지 않는다 (현장 2026-12-14).

현장: 퍼터가 공을 가린 순간 공 색의 퍼터 덩어리가 시작점에서 조금 떨어진 곳에 보여 추적이 시작됐다.
그 뒤 퍼터가 비키면 시작점에 그대로 있는 진짜 공을 '추적 중인 공'으로 잡아서 궤적이 시작점과 퍼터 사이를
왔다 갔다 하다가, 시작점에서 '정지'(또는 퍼터가 공에 붙어 '화면 이탈')로 끝나고 결과가 나갔다.
-> 추적 중인 공이 시작점 바로 그 자리에서 3번 보이거나, 추적이 시작점 그 자리에서 끝나면 가짜 출발로 취소한다.
"""

from src.tracker import TrackerState
from tests.base import EngineTestCase
from tests.fake_camera import BALL_RADIUS, MAT_CORNERS

START = (300, 400)
# 퍼터(공 색 덩어리)가 공 뒤(-x)에서 공을 덮었다 떨어졌다 하는 위치 한 번 왕복
WAGGLE = [START[0] - 10, START[0] - 50, START[0] - 100, START[0] - 150, START[0] - 100, START[0] - 50, START[0] - 10]


class PutterWaggleTests(EngineTestCase):
    def setUp(self):
        super().setUp()
        self.sent = []
        self.engine.protocol_handler._send = self.sent.append
        self.step()
        self.assertEqual(self.engine.align_corners([list(c) for c in MAT_CORNERS]), "OK")
        self.engine.static_collector.cancel()
        self.step(ball=START)
        self.assertEqual(self.engine.register_start(), "OK")
        self.assertTrue(self.engine.start_tracking())
        self.step(ball=START)
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)

    def cancels(self):
        return [m.get("reason") for m in self.sent if m.get("cmd") == "TRACK" and m.get("event") == "CANCEL"]

    def waggle(self, cycles=3):
        """퍼터가 cycles번 왕복한다. 퍼터가 공 위에 오면 공은 가려져 안 보인다."""
        for px in WAGGLE * cycles:
            covering = abs(px - START[0]) < 2 * BALL_RADIUS
            self.camera.ball = None if covering else START
            self.camera.decoys = [(px, 400)]
            self.step()

    def assert_no_result(self):
        self.assertEqual(self.finished, [])
        self.assertFalse(any(m.get("cmd") == "RESULT" for m in self.sent))
        self.assertNotEqual(self.engine.tracker.state, TrackerState.FINISHED)

    def test_waggle_then_putter_away(self):
        """왕복한 뒤 퍼터를 치우면: 결과 없이 시작점에서 다시 추적 대기."""
        with self.assertLogs("engine", level="INFO") as logs:
            self.waggle()
        self.assertTrue(any("가짜 출발" in line for line in logs.output))
        self.camera.decoys = []
        for _ in range(60):
            self.step(ball=START)
        self.assert_no_result()
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)
        self.assertEqual(self.engine.tracker.start_position, START)
        self.assertTrue(self.cancels())
        self.assertTrue(all(reason == "FALSE_START" for reason in self.cancels()))

    def test_waggle_then_putter_rests_on_ball(self):
        """왕복한 뒤 퍼터가 공에 붙어 멈추면(둘이 한 덩어리 -> 공이 안 보임): '화면 이탈' 결과도 내지 않는다."""
        self.waggle()
        for _ in range(80):  # 4초 (이탈 판정 2초보다 길게)
            self.camera.ball = START
            self.camera.decoys = [(START[0] - 2 * BALL_RADIUS - 4, 400)]
            self.step()
        self.assert_no_result()

    def test_real_putt_after_waggle_is_tracked(self):
        """왕복 뒤 진짜로 치면 평소처럼 추적되고 결과가 1번 나간다."""
        self.waggle()
        self.camera.decoys = []
        for _ in range(5):
            self.step(ball=START)
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)
        for x in (330, 370, 420, 480, 540, 590, 630, 660, 680, 690):
            self.step(ball=(x, 400))
        self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)
        for _ in range(30):
            self.step(ball=(690, 400))
        self.assertEqual(self.engine.tracker.state, TrackerState.FINISHED)
        self.assertEqual(len(self.finished), 1)
        self.assertEqual(self.engine.tracker.stop_position[0], 690)

    def test_slow_real_putt_is_not_cancelled(self):
        """느린 진짜 퍼팅: 시작점을 떠난 공은 그 자리로 돌아오지 않으므로 취소하지 않는다."""
        for x in range(310, 461, 10):
            self.step(ball=(x, 400))
        self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)
        for _ in range(30):
            self.step(ball=(460, 400))
        self.assertEqual(self.engine.tracker.state, TrackerState.FINISHED)
        self.assertEqual(self.cancels(), [])
        self.assertEqual(len(self.finished), 1)
