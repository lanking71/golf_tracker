"""
42단계: 도착 지점 근처에 다른 공이 놓여 있어도 궤적이 그 공으로 넘어가지 않는다.

현장: 퍼팅한 공이 가는 곳에 다른 공이 있으면, 공을 잠깐 놓칠 때 그 공을 다음 위치로 잡아 궤적이 넘어갔다.
-> 추적 대기(ARMED) 동안 매트 위에 가만히 있는 다른 공 위치를 기억하고, 추적 중에는 그 자리를 공으로 보지 않는다.
"""

from src.tracker import TrackerState
from tests.base import EngineTestCase
from tests.fake_camera import BALL_RADIUS, MAT_CORNERS

START = (300, 400)
PARKED = (700, 400)


class ParkedBallTests(EngineTestCase):
    def setUp(self):
        super().setUp()
        self.step()
        self.assertEqual(self.engine.align_corners([list(c) for c in MAT_CORNERS]), "OK")
        self.engine.static_collector.cancel()
        self.step(ball=START)
        self.assertEqual(self.engine.register_start(), "OK")
        self.assertTrue(self.engine.start_tracking())
        self.camera.decoys = [PARKED]  # 매트 위에 가만히 놓인 다른 공
        with self.assertLogs("engine", level="INFO") as logs:
            for _ in range(25):  # 0.5초마다 매트를 나눠서 보고, 두 번 보여야 기억한다
                self.step(ball=START)
        self.assertEqual(self.engine.tracker.state, TrackerState.ARMED)
        self.assertTrue(any("다른 공 1개 위치 기억" in line for line in logs.output))

    def test_remembers_only_other_ball(self):
        self.assertEqual(len(self.engine._parked_balls), 1)
        x, y = self.engine._parked_balls[0]
        self.assertLess(abs(x - PARKED[0]) + abs(y - PARKED[1]), 4)

    def test_track_does_not_jump_to_other_ball(self):
        for x in range(320, 601, 20):
            self.step(ball=(x, 400))
        self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)
        self.camera.ball = None  # 공을 잠깐 놓침 (그림자·빛 반사 등)
        for _ in range(8):
            self.step()
        xs = [p.x for p in self.engine.tracker.trajectory]
        self.assertLess(max(xs), PARKED[0] - BALL_RADIUS)  # 다른 공 자리로 넘어가지 않음

    def test_ball_stopping_next_to_other_ball(self):
        """다른 공 바로 옆(거의 닿을 만큼)에 멈춘 공은 정상으로 추적·정지된다."""
        touching = PARKED[0] - BALL_RADIUS * 2 - 10  # 가짜 영상에서 두 원이 한 덩어리로 붙지 않을 만큼만 띄움
        for x in list(range(320, touching, 20)) + [touching]:
            self.step(ball=(x, 400))
        for _ in range(15):
            self.step(ball=(touching, 400))
        self.assertEqual(self.engine.tracker.state, TrackerState.FINISHED)
        self.assertEqual(self.engine.tracker.stop_position[0], touching)

    def test_memory_handed_over_after_finish(self):
        """끝난 뒤에도 놓인 공을 기억하고, 방금 멈춘 공의 자리도 다음 퍼팅으로 넘긴다."""
        self.test_ball_stopping_next_to_other_ball()
        self.step()
        xs = sorted(x for x, _y in self.engine._parked_balls)
        self.assertEqual(len(xs), 2)
        self.assertLess(abs(xs[0] - self.engine.tracker.stop_position[0]), 4)
        self.assertLess(abs(xs[1] - PARKED[0]), 4)


class CollisionTests(ParkedBallTests):
    """43단계: 친 공이 다른 공을 맞히면 맞은 공으로 추적이 넘어가지 않는다."""

    def test_struck_ball_is_not_followed(self):
        contact = PARKED[0] - BALL_RADIUS * 2 - 4  # 부딪친 자리 (가짜 영상에서 두 원이 붙지 않을 만큼)
        with self.assertLogs("engine", level="INFO") as logs:
            for x in list(range(320, contact, 20)) + [contact]:
                self.step(ball=(x, 400))
            self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)
            # 맞은 공이 원래 공이 가던 방향으로 굴러가고, 친 공은 부딪친 자리에 멈춘다
            for x in range(PARKED[0] + 30, PARKED[0] + 300, 30):
                self.camera.decoys = [(x, 400)]
                self.step(ball=(contact, 400))
        self.assertTrue(any("다른 공을 맞힘" in line for line in logs.output))
        for _ in range(15):
            self.step(ball=(contact, 400))
        self.assertEqual(self.engine.tracker.state, TrackerState.FINISHED)
        self.assertLess(max(p.x for p in self.engine.tracker.trajectory), PARKED[0])
        self.assertEqual(self.engine.tracker.stop_position[0], contact)

    def test_passing_by_other_ball_is_not_collision(self):
        """옆을 지나가기만 하면(그 공이 제자리) 충돌이 아니고 끝까지 추적한다."""
        for x in range(320, 901, 20):
            self.step(ball=(x, 400 - BALL_RADIUS * 3))
        self.assertIsNone(self.engine._struck)
        self.assertGreater(self.engine.tracker.trajectory[-1].x, 880)

    def test_hitter_rolling_on_behind_struck_ball(self):
        """친 공이 맞은 공 뒤를 따라 천천히 계속 굴러가도, 추적은 친 공을 따라간다 (맞은 공은 빠르게 앞서 감)."""
        contact = PARKED[0] - BALL_RADIUS * 2 - 4
        for x in list(range(320, contact, 40)) + [contact]:
            self.step(ball=(x, 400))
        hitter = contact
        struck = PARKED[0]
        for _ in range(10):
            hitter += 10
            struck += 40
            self.camera.decoys = [(struck, 400)]
            self.step(ball=(hitter, 400))
        self.assertIsNotNone(self.engine._struck)
        last = self.engine.tracker.trajectory[-1]
        self.assertLess(abs(last.x - hitter), 12)  # 친 공 자리 (맞은 공은 훨씬 앞)
        self.assertLess(max(p.x for p in self.engine.tracker.trajectory), hitter + 12)


class MergedCollisionTests(ParkedBallTests):
    """44단계: 부딪치는 순간 두 공이 한 덩어리로 붙어 보여도(현장에서는 거의 항상 그렇다) 맞은 공으로 넘어가지 않는다.

    현장 (2026-12-14): 앞서 친 공과 부딪히면 '부딪친 궤적'(맞은 공이 굴러간 길)이 그려졌다.
    원인: 맞은 공을 몇 장 못 찾으면 3장 뒤 속도를 0으로 만들어 굴러가는 맞은 공을 놓쳤고, 친 공의 검색 예상 위치는
    충돌 전 속도로 계속 앞으로 나가서 바로 그 자리로 굴러가는 맞은 공을 골랐다.
    """

    def roll_into_parked(self, step=40):
        """친 공이 기억한 공 바로 앞까지 굴러온다. 반환: 마지막으로 보인 친 공 x."""
        x = START[0]
        while x + step < PARKED[0] - 2 * BALL_RADIUS:
            x += step
            self.step(ball=(x, 400))
        self.assertEqual(self.engine.tracker.state, TrackerState.TRACKING)
        return x

    def finish_and_check(self, hitter_x):
        for _ in range(30):
            self.step()
        self.assertEqual(self.engine.tracker.state, TrackerState.FINISHED)
        self.assertLess(max(p.x for p in self.engine.tracker.trajectory), PARKED[0])
        self.assertLess(abs(self.engine.tracker.stop_position[0] - hitter_x), 6)

    def collide_merged(self, merge_frames, struck_step):
        contact = PARKED[0] - 2 * BALL_RADIUS + 2  # 두 원이 닿음 -> 한 덩어리 (공 크기가 아니라서 둘 다 안 보임)
        struck = PARKED[0]
        with self.assertLogs("engine", level="INFO") as logs:
            self.roll_into_parked()
            self.step(ball=(contact, 400))
            for _ in range(merge_frames - 1):
                struck += 4
                self.camera.decoys = [(struck, 400)]
                self.step(ball=(contact, 400))
            # 맞은 공은 원래 공이 가던 방향으로 굴러가고, 친 공은 부딪친 자리에 멈춘다
            for _ in range(12):
                struck += struck_step
                self.camera.decoys = [(struck, 400)]
                self.step(ball=(contact, 400))
        self.assertTrue(any("다른 공을 맞힘" in line for line in logs.output))
        self.finish_and_check(contact)

    def test_merged_for_three_frames(self):
        self.collide_merged(3, 40)

    def test_fast_struck_ball(self):
        self.collide_merged(2, 60)

    def test_both_hidden_after_contact(self):
        """부딪친 뒤 두 공이 몇 장 동안 아예 안 보여도(그림자·몸에 가림), 다시 보일 때 친 공을 잡는다."""
        self.roll_into_parked()
        contact = PARKED[0] - 2 * BALL_RADIUS - 4
        self.step(ball=(contact, 400))
        struck = PARKED[0]
        self.camera.decoys = []
        self.camera.ball = None
        for _ in range(5):
            struck += 40
            self.step()
        for _ in range(10):
            struck += 40
            self.camera.decoys = [(struck, 400)]
            self.step(ball=(contact, 400))
        self.finish_and_check(contact)
