"""
빠른 퍼팅이 임시 추적(원 밖에서 확정) 때문에 빠지지 않는지 테스트.

초속 4.5m의 퍼팅과, 20FPS로 사진이 듬성듬성 들어오는 경우를 첫 사진이 찍히는 순간(phase)을 바꿔 가며 확인한다.
현장 설정(원 반경 150mm, 시작점 검색 반경 150mm)은 test_confirm_zone.py와 같다.
"""

from tests import test_confirm_zone
from tests.test_confirm_zone import ZONE


class FastPuttTests(test_confirm_zone.ConfirmZoneTestCase):
    def fast_putt(self, speed, dts, phase):
        """speed(mm/s)로 친 공을 dts 간격으로 찍는다. phase: 첫 사진이 출발 뒤 몇 초인지."""
        self.arm()
        t, count = 0.0, 0
        while True:
            dt = dts[count % len(dts)]
            t = phase if count == 0 else t + dt
            x = ZONE[0] + speed * t
            if x > 4300:
                break
            self.move(x, dt=dt)
            count += 1
        self.camera.ball = None
        self.wait(2.3)

    def check(self, speed, dts, phase):
        self.fast_putt(speed, dts, phase)
        detail = f"speed={speed} dts={dts} phase={phase}"
        self.assertEqual(self.engine.error_count, 0, "프레임 처리 중 오류(메모리 부족 등)가 났다")
        self.assertEqual([m["event"] for m in self.events("TRACK")], ["START", "LAUNCH"], detail)
        self.assertEqual([m["reason"] for m in self.events("RESULT")], ["LOST"], detail)
        launch = self.events("TRACK", "LAUNCH")[0]
        # 첫 사진 전의 '가만히 있던 시간'이 섞여 조금 낮게 나올 수 있다 (예전과 같은 계산)
        self.assertLessEqual(launch["speed"], speed * 1.1, detail)
        self.assertGreaterEqual(launch["speed"], speed * 0.6, detail)

    def test_4500mm_per_s_at_60_and_30_fps(self):
        for dt in (1 / 60, 1 / 30):
            for part in (0.1, 0.4, 0.7, 1.0):
                self.check(4500, [dt], dt * part)

    def test_4500mm_per_s_at_20_fps(self):
        """20FPS면 한 장에 225mm를 간다. 첫 사진이 언제 찍히든 확정돼야 한다."""
        for part in (0.1, 0.25, 0.4, 0.55, 0.7, 0.85, 1.0):
            self.check(4500, [0.05], 0.05 * part)

    def test_uneven_20_fps(self):
        """사진 간격이 들쭉날쭉해도(40~60ms) 빠른 퍼팅이 확정된다."""
        for speed in (2500, 3500, 4500):
            for part in (0.2, 0.6, 1.0):
                self.check(speed, [0.05, 0.04, 0.06], 0.05 * part)
