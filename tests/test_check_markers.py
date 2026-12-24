"""
현장 사진 확인 도구(tools/check_markers.py) 테스트.

그린 사진과, 그 사진으로 만든 영상(mp4v = 볼트래커 영상 저장 계획의 형식, MJPG)을 한글 폴더에 저장해 읽는다.
"""

import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from tests.marker_scene import SITE, Scene, W, H
from tools import check_markers

SIZE = (960, 540)
FPS = 20
ENDS = [(150, 150), (W - 150, 150), (W - 150, H - 150), (150, H - 150)]  # 화면의 왼쪽 위, 오른쪽 위, 오른쪽 아래, 왼쪽 아래
NAMES = ["왼쪽 위", "오른쪽 위", "오른쪽 아래", "왼쪽 아래"]


class CheckMarkersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scene = Scene(SIZE, seed=5, noise=2.0, corners=[(x / 2, y / 2) for x, y in SITE])
        cls.scene.add_circle(2200, 900, 43, (238, 242, 242))  # 가만히 있는 흰 공
        cls.pictures = {}
        for lit in ((), (0,), (1,), (2,), (3,), (0, 1, 2, 3), (0, 1, 3)):
            light = np.zeros((SIZE[1], SIZE[0]), np.float32)
            for i in lit:
                light = np.maximum(light, cls.scene.light(*ENDS[i]))
            cls.pictures[lit] = cls.scene.shoot(light, count=1)[0]

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp()) / "현장 사진"
        self.folder.mkdir()
        self.addCleanup(shutil.rmtree, self.folder.parent, True)

    def photo(self, name, lit, change=None):
        path = self.folder / name
        picture = self.pictures[lit]
        check_markers.write_image(path, picture if change is None else change(picture))
        return str(path)

    def video(self, name, codec, steps, change=None):
        """steps: [(켠 점들, 초)]. 사진마다 잡티를 조금씩 다르게 넣는다."""
        path = self.folder / name
        temp = self.folder.parent / ("v" + path.suffix)  # 만드는 쪽만 영어 경로를 쓰고, 한글 경로로 옮긴다
        writer = cv2.VideoWriter(str(temp), cv2.VideoWriter_fourcc(*codec), FPS, SIZE)
        self.assertTrue(writer.isOpened())
        rng = np.random.default_rng(0)
        for lit, seconds in steps:
            for _ in range(int(seconds * FPS)):
                noise = rng.integers(-2, 3, (SIZE[1], SIZE[0], 1))
                picture = np.clip(self.pictures[lit].astype(int) + noise, 0, 255).astype(np.uint8)
                writer.write(picture if change is None else change(picture))
        writer.release()
        shutil.move(str(temp), str(path))
        return str(path)

    def run_tool(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = check_markers.main(list(args))
        return code, output.getvalue()

    def assertFourDots(self, report, delta=0.3):
        self.assertEqual(len(report.found), 4)
        for end in ENDS:
            x, y = self.scene.px(*end)
            nearest = min(np.hypot(c.spot.x - x, c.spot.y - y) for c in report.found)
            self.assertLess(nearest, delta)

    def test_photos(self):
        on, off = self.photo("켠 사진.png", (0, 1, 2, 3)), self.photo("끈 사진.png", ())
        self.assertFourDots(check_markers.check_photos([on], [off]), 0.2)
        code, text = self.run_tool("--on", on, "--off", off)
        self.assertEqual(code, 0, text)
        for name in NAMES:
            self.assertIn(f"[{name}] 찾음: 중심 (", text)
        for word in ("크기", "둥근 정도", "밝기 차이", "점으로 인정한 곳 4개"):
            self.assertIn(word, text)
        result = check_markers.read_image(self.folder / "켠 사진_찾은점.png")
        self.assertEqual(result.shape, (SIZE[1], SIZE[0], 3))
        green = np.all(result == (0, 255, 0), axis=2)
        for end in ENDS:  # 점마다 초록 동그라미가 있다
            x, y = (int(v) for v in self.scene.px(*end))
            self.assertGreater(np.count_nonzero(green[y - 20:y + 20, x - 20:x + 20]), 20)

    def test_missing_dot(self):
        code, text = self.run_tool("--on", self.photo("a.png", (0, 1, 3)), "--off", self.photo("b.png", ()))
        self.assertEqual(code, 0)
        self.assertIn("[오른쪽 아래] 못 찾음", text)
        self.assertIn("[왼쪽 위] 찾음", text)

    def test_reason_is_shown_for_bright_things_that_are_not_dots(self):
        def with_leg(picture):
            return cv2.rectangle(picture.copy(), (400, 200), (440, 215), (230, 230, 230), -1)

        on = self.photo("a.png", (0, 1, 2, 3), with_leg)
        report = check_markers.check_photos([on], [self.photo("b.png", ())])
        self.assertFourDots(report)
        self.assertEqual([c.reason for c in report.rejected], ["bad_shape"])
        self.assertIn("둥글지 않음", "\n".join(check_markers.report_lines(report)))

    def test_mp4_video_with_all_dots(self):
        path = self.video("퍼팅 녹화.mp4", "mp4v", [((), 1.5), ((0, 1, 2, 3), 1.5)])
        self.assertFourDots(check_markers.check_video(path))
        code, text = self.run_tool("--video", path)
        self.assertEqual(code, 0, text)
        self.assertTrue((self.folder / "퍼팅 녹화_찾은점.png").is_file())

    def test_video_with_one_dot_at_a_time(self):
        steps = [((), 1.2)]
        for i in range(4):
            steps += [((i,), 1.2), ((), 1.2)]
        self.assertFourDots(check_markers.check_video(self.video("하나씩.avi", "MJPG", steps)))

    def test_one_video_per_dot(self):
        """점마다 따로 찍은 영상 4개 (끔 3초 -> 켬 3초)를 한꺼번에 넣으면 네 점이 하나로 합쳐진다."""
        paths = [self.video(f"점{i + 1}.mp4", "mp4v", [((), 3), ((i,), 3)]) for i in range(4)]
        code, text = self.run_tool("--video", *paths)
        self.assertEqual(code, 0, text)
        for i, name in enumerate(NAMES):
            part = text.split(f"--- 점{i + 1}.mp4")[1].split("---")[0]
            self.assertIn(f"찾은 점 [{name}]", part)
            self.assertEqual(part.count("찾은 점"), 1)
        total = text.split("--- 모두 합친 결과")[1]
        self.assertIn("점으로 인정한 곳 4개", total)
        self.assertNotIn("못 찾음", total)
        result = check_markers.read_image(self.folder / "점1_찾은점.png")
        green = np.all(result == (0, 255, 0), axis=2)
        for end in ENDS:
            x, y = (int(v) for v in self.scene.px(*end))
            self.assertGreater(np.count_nonzero(green[y - 20:y + 20, x - 20:x + 20]), 20)

    def test_one_bad_video_does_not_hide_the_others(self):
        good = self.video("점1.mp4", "mp4v", [((), 1.5), ((0,), 1.5)])
        same = self.video("점2.mp4", "mp4v", [((), 2)])  # 점을 켜지 않은 영상
        code, text = self.run_tool("--video", good, same, str(self.folder / "없음.mp4"))
        self.assertEqual(code, 1)
        self.assertIn("[왼쪽 위] 찾음", text)
        self.assertIn("[오른쪽 위] 못 찾음", text)
        self.assertIn("읽지 못한 영상이 2개", text)

    def test_video_with_given_times(self):
        path = self.video("시간.mp4", "mp4v", [((0, 1, 2, 3), 1.5), ((), 1.5)])
        self.assertFourDots(check_markers.check_video(path, on_time=(0.2, 1.2), off_time=(1.8, 2.8)))
        code, text = self.run_tool("--video", path, "--on-time", "50-60", "--off-time", "0-1")
        self.assertEqual(code, 1)
        self.assertIn("영상 길이", text)

    def test_video_where_nothing_changes(self):
        code, text = self.run_tool("--video", self.video("그대로.mp4", "mp4v", [((), 2)]))
        self.assertEqual(code, 1)
        self.assertIn("--off-time", text)

    def test_camera_original_with_site_settings(self):
        """카메라 원본(180도 돌아간 사진)은 현장 설정을 주면 엔진 화면과 같은 좌표가 나온다."""
        settings = self.folder / "settings.json"
        settings.write_text(json.dumps({"camera": {"rotate": 180, "process_scale": 1.0, "undistort_k1": 0}}), "utf-8")

        def turned(picture):
            return cv2.rotate(picture, cv2.ROTATE_180)

        on, off = self.photo("a.png", (0,), turned), self.photo("b.png", (), turned)
        pre = check_markers.load_preprocessor(settings)
        spot = check_markers.check_photos([on], [off], pre).found[0].spot
        x, y = self.scene.px(*ENDS[0])
        self.assertLess(np.hypot(spot.x - x, spot.y - y), 0.2)

    def test_wrong_inputs_give_a_message_not_a_crash(self):
        good = self.photo("a.png", ())
        broken = self.folder / "깨짐.png"
        broken.write_bytes(b"not a picture")
        small = self.photo("small.png", (), lambda p: p[:100, :100])
        for args in (
            ["--on", str(self.folder / "없음.png"), "--off", good],
            ["--on", str(broken), "--off", good],
            ["--on", small, "--off", good],
            ["--on", good, "--off", good, "--settings", str(broken)],
            ["--on", good, "--off", good, "--out", good],
            ["--video", str(self.folder / "없음.mp4")],
            ["--video", str(broken)],
        ):
            code, text = self.run_tool(*args)
            self.assertEqual(code, 1, args)
            self.assertIn("오류:", text)
        for args in ([], ["--on", good], ["--video", "a", "--on", "b"], ["--video", "a", "--on-time", "3-1", "--off-time", "0-1"]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                check_markers.main(args)


if __name__ == "__main__":
    unittest.main()
