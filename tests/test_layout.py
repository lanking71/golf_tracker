"""
40단계 (프로토콜 2.7): 앱에 보내는 배치(매트 크기·시작 구역·홀컵 좌표) 테스트.

- 카메라 사진이 오기 전에 접속해도 HELLO에 저장된 홀컵이 들어 있다 (예전에는 빈 목록 [])
- LAYOUT 명령: 언제든 지금 배치를 돌려준다
- LAYOUT event=CHANGED: 홀컵·시작 구역·시작 구역 크기·화면 회전이 바뀌면 접속한 모든 앱에 보낸다
- 바뀐 게 없으면 보내지 않는다
"""

import unittest

from src.engine import VisionEngine
from tests.base import EngineTestCase
from tests.fake_camera import MAT_CORNERS

HOLES = [(3000, 1500), (1000, 1520), (2000, 300)]  # 번호: (2000,300)=1, (1000,1520)=2, (3000,1500)=3
EXPECTED_HOLES = [
    {"id": 1, "x_mm": 2000.0, "y_mm": 300.0},
    {"id": 2, "x_mm": 1000.0, "y_mm": 1520.0},
    {"id": 3, "x_mm": 3000.0, "y_mm": 1500.0},
]


class LayoutTestCase(EngineTestCase):
    def setUp(self):
        super().setUp()
        self.step()
        self.assertEqual(self.engine.align_corners([list(c) for c in MAT_CORNERS]), "OK")
        self.step()
        self.handler = self.engine.protocol_handler
        self.broadcast = []
        self.direct = []
        self.handler._send = self.broadcast.append
        self.handler._send_to = lambda client, message: self.direct.append((client, message))

    def layout_events(self):
        return [m for m in self.broadcast if m["cmd"] == "LAYOUT"]

    def hello(self):
        self.direct.clear()
        self.handler.on_client_connected("A")
        return self.direct[0][1]


class HelloBeforeCameraTests(LayoutTestCase):
    def test_hello_has_saved_holes_before_first_frame(self):
        self.engine.set_manual_holes(HOLES)
        self.engine.set_start_zone((400.0, 900.0))
        # 같은 설정으로 엔진을 새로 켜고, 카메라 사진을 한 장도 처리하지 않은 채 접속
        fresh = VisionEngine(camera=self.camera)
        try:
            sent = []
            fresh.protocol_handler._send_to = lambda client, message: sent.append(message)
            fresh.protocol_handler.on_client_connected("A")
            hello = sent[0]
            self.assertEqual(hello["cmd"], "HELLO")
            self.assertEqual(hello["version"], "2.7")
            self.assertEqual(hello["holes"], EXPECTED_HOLES)
            self.assertEqual(hello["start_zone"]["x_mm"], 400.0)
        finally:
            fresh.shutdown()

    def test_hole_numbers_match_hole_in_numbers(self):
        # HELLO/LAYOUT의 번호와 홀인 판정(static_objects)의 번호가 같아야 RESULT.hole이 맞다
        self.engine.set_manual_holes(HOLES)
        self.step()
        judged = [(h.hole, h.x_mm, h.y_mm) for h in self.engine.static_objects.holes()]
        sent = [(h["id"], h["x_mm"], h["y_mm"]) for h in self.engine.hole_list()]
        self.assertEqual(judged, sent)


class CalibrationCoordinateTests(LayoutTestCase):
    def test_hello_and_layout_have_calibration_coordinates(self):
        hello = self.hello()
        cal = hello["calibration"]
        self.assertTrue(cal["valid"])
        self.assertEqual(cal["corners"], [list(c) for c in MAT_CORNERS])
        self.assertEqual((cal["frame_w"], cal["frame_h"]), tuple(self.engine.frame_size))
        self.assertEqual(len(cal["matrix"]), 3)
        # 변환표로 좌상 모서리를 바꾸면 매트 (0, 0)mm가 나온다 (앱이 직접 계산해도 엔진과 같다)
        x, y = MAT_CORNERS[0]
        m = cal["matrix"]
        w = m[2][0] * x + m[2][1] * y + m[2][2]
        self.assertAlmostEqual((m[0][0] * x + m[0][1] * y + m[0][2]) / w, 0.0, places=3)
        self.assertAlmostEqual((m[1][0] * x + m[1][1] * y + m[1][2]) / w, 0.0, places=3)
        # LAYOUT 응답에도 같은 값
        self.direct.clear()
        self.handler.handle({"cmd": "LAYOUT"}, "A")
        self.assertEqual(self.direct[0][1]["calibration"], cal)

    def test_new_calibration_is_sent_as_layout_event(self):
        self.hello()
        self.broadcast.clear()
        moved = [[x + 4, y + 3] for x, y in MAT_CORNERS]
        self.direct.clear()
        self.handler.handle({"cmd": "ALIGN", "corners": moved}, "A")
        self.assertEqual(self.direct[0][1]["result"], "OK")
        events = self.layout_events()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["calibration"]["corners"], moved)
        # 응답(ALIGN OK)이 먼저, 알림(LAYOUT)이 뒤
        self.assertEqual(events[0]["event"], "CHANGED")


class LayoutCommandTests(LayoutTestCase):
    def test_layout_command_returns_current_layout(self):
        self.engine.set_manual_holes(HOLES)
        self.engine.set_start_zone((400.0, 900.0))
        self.direct.clear()
        self.handler.handle({"cmd": "LAYOUT", "id": 7}, "A")
        reply = self.direct[0][1]
        self.assertEqual(self.direct[0][0], "A")  # 물어본 앱에게만
        self.assertEqual((reply["cmd"], reply["result"], reply["id"]), ("LAYOUT", "OK", 7))
        self.assertEqual(reply["holes"], EXPECTED_HOLES)
        self.assertEqual(reply["start_zone"], {"x_mm": 400.0, "y_mm": 900.0, "radius_mm": self.engine.auto.zone_radius_mm})
        self.assertEqual((reply["mat_w_mm"], reply["mat_h_mm"]),
                         (self.engine.calibration.mat_width_mm, self.engine.calibration.mat_height_mm))
        self.assertNotIn("event", reply)


class LayoutEventTests(LayoutTestCase):
    def setUp(self):
        super().setUp()
        self.hello()  # 앱이 접속해서 지금 배치를 받았다
        self.broadcast.clear()

    def test_holes_change_is_sent_to_all(self):
        self.engine.set_manual_holes(HOLES)
        events = self.layout_events()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event"], "CHANGED")
        self.assertEqual(events[0]["holes"], EXPECTED_HOLES)
        self.assertNotIn("result", events[0])
        # 한 개 옮기면 또 보낸다
        self.engine.move_manual_hole(0, 3100, 1500)
        self.assertEqual(len(self.layout_events()), 2)
        self.assertEqual(self.layout_events()[-1]["holes"][2]["x_mm"], 3100.0)

    def test_start_zone_and_radius_change_are_sent(self):
        self.engine.set_start_zone((500.0, 800.0))
        self.assertEqual(self.layout_events()[-1]["start_zone"]["x_mm"], 500.0)
        self.engine.set_zone_radius(120)
        self.assertEqual(self.layout_events()[-1]["start_zone"]["radius_mm"], 120.0)
        self.assertEqual(len(self.layout_events()), 2)

    def test_nothing_sent_when_unchanged(self):
        # 퍼팅 중 상태 변화 등 changed 알림이 많이 와도 배치가 그대로면 보내지 않는다
        for _ in range(10):
            self.step(ball=(500, 400))
        self.engine.changed.emit()
        self.assertEqual(self.layout_events(), [])

    def test_rotation_sends_moved_layout(self):
        self.engine.set_manual_holes(HOLES)
        self.engine.set_start_zone((400.0, 900.0))
        self.broadcast.clear()
        self.assertTrue(self.engine.set_rotation(180))
        last = self.layout_events()[-1]
        width = self.engine.calibration.mat_width_mm
        height = self.engine.calibration.mat_height_mm
        self.assertAlmostEqual(last["start_zone"]["x_mm"], width - 400.0, places=1)
        self.assertAlmostEqual(last["start_zone"]["y_mm"], height - 900.0, places=1)
        self.assertEqual(len(last["holes"]), 3)

    def test_hello_resets_baseline(self):
        # HELLO로 받은 배치와 같으면 그 뒤 알림에서 다시 보내지 않는다
        self.engine.auto.start_zone = (600.0, 700.0)  # 알림 없이 바꾼 뒤
        self.hello()  # 새로 접속한 앱이 HELLO로 받음
        self.broadcast.clear()
        self.engine.changed.emit()
        self.assertEqual(self.layout_events(), [])


if __name__ == "__main__":
    unittest.main()
