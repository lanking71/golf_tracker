"""
현장 버그(2026-12-24 12:40:06, id 2484) 재현: 궤적이 앞 퍼팅의 공이 놓인 자리로 넘어갔다.

앞 퍼팅(id 2483)의 공이 (3682, 896)mm에 멈춰 있었고, 다음 퍼팅의 공은 그 옆을 지나 매트 끝까지 갔다.
그런데 궤적은 (3681, 902)mm에서 '정지'로 끝났다.
원인: 자동 준비 때는 화면에 보여 주려고 앞 퍼팅의 궤적을 남겨 두는데, 다른 공 찾기가 그 마지막 점을
'추적 중인 공'으로 착각해 둘레 150mm를 기억에서 뺐다 -> 방금 멈춘 공만 기억하지 못했다.

(현장 기록이 아직 없어서 공이 지나간 길과 안 보인 순간은 알려진 좌표에 맞춰 만든 것이다)
"""

import unittest

from src.tracker import STOP_REASON
from tests.site_scene import START, SiteTestCase, path

PREVIOUS_STOP = (3682.0, 896.0)  # id 2483이 멈춘 자리
OTHER = (2500.0, 1500.0)  # 멀리 놓인 다른 공
MAT_END = (4350.0, 1000.0)  # id 2484의 실제 공이 간 매트 끝


class HandoverTests(SiteTestCase):
    def first_putt(self):
        """id 2483: 공이 PREVIOUS_STOP에 멈춘다. 그 공은 그대로 두고 새 공을 시작점에 놓는다."""
        self.ready()
        self.roll(path(START, PREVIOUS_STOP, 2900))
        self.rest(PREVIOUS_STOP)
        self.assertEqual(self.reason, STOP_REASON)
        self.assertNear(self.end_mm, PREVIOUS_STOP, 6)
        self.place_others(PREVIOUS_STOP, OTHER)
        self.ready()

    def test_ball_that_just_stopped_is_remembered(self):
        self.first_putt()
        self.assertEqual(len(self.remembered()), 2)
        for spot in (PREVIOUS_STOP, OTHER):
            self.assertLess(min(abs(x - spot[0]) + abs(y - spot[1]) for x, y in self.remembered()), 12)

    def test_id_2484_track_does_not_move_to_previous_ball(self):
        """id 2484: 놓인 공 옆을 지날 때 공이 잠깐 안 보여도, 끝까지 간 진짜 공을 따라간다."""
        self.first_putt()
        self.roll(path(START, MAT_END, 2910, hidden=(3260, 3400)))
        self.rest(MAT_END)
        self.assertEqual(self.reason, STOP_REASON)
        self.assertNear(self.end_mm, MAT_END, 12)


if __name__ == "__main__":
    unittest.main()
