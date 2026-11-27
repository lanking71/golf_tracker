"""
29단계: 카메라 읽기 스레드 테스트.

진짜 USB 카메라 없이 시험하려고, cv2.VideoCapture 대신 '가짜 장치'(FakeCapture)를 넣는다.
FakeCapture는 read()를 부를 때마다 번호가 적힌 작은 사진을 돌려준다
(사진의 첫 픽셀 값 = 사진 번호). 그래서 '가장 최근 사진을 줬는지',
'같은 사진을 두 번 주지 않는지'를 번호로 확인할 수 있다.
"""

import threading
import time
import unittest
from unittest import mock

import numpy as np

import src.camera as camera_module
from src.camera import Camera, _FrameReader
from tests.base import EngineTestCase


class FakeCapture:
    """cv2.VideoCapture 흉내. interval초마다 사진 1장 (실제 카메라처럼 read()가 기다린다)."""

    def __init__(self, interval=0.005, fail_after=None):
        self.interval = interval
        self.fail_after = fail_after  # 이 번호 이후로는 read()가 계속 실패 (USB 뽑힘 흉내)
        self.count = 0
        self.released = False
        self.gate = threading.Event()  # set이면 read()가 사진을 내준다 (테스트가 속도를 조절)
        self.gate.set()

    def isOpened(self):
        return not self.released

    def read(self):
        time.sleep(self.interval)
        self.gate.wait(1.0)
        if self.fail_after is not None and self.count >= self.fail_after:
            return False, None
        self.count += 1
        frame = np.zeros((4, 4, 3), dtype=np.uint8)
        frame[0, 0, 0] = self.count % 256
        return True, frame

    def get(self, prop):
        return 0

    def release(self):
        self.released = True


def wait_until(condition, timeout=2.0):
    """condition()이 True가 될 때까지 잠깐씩 기다린다 (스레드가 일할 시간을 준다)."""
    end = time.time() + timeout
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.005)
    return False


class FrameReaderTests(unittest.TestCase):
    def test_gives_latest_frame_and_counts_dropped(self):
        capture = FakeCapture(interval=0.002)
        reader = _FrameReader(capture)
        reader.start()
        try:
            # 엔진이 바쁜 동안(가져가지 않는 동안) 사진이 여러 장 쌓인다
            self.assertTrue(wait_until(lambda: capture.count >= 10))
            capture.gate.clear()  # 잠시 새 사진을 멈추고
            time.sleep(0.02)
            frame, received_at = reader.take(1.0)
            # 쌓인 것 중 '가장 최근' 사진을 받는다
            self.assertEqual(frame[0, 0, 0], capture.count % 256)
            self.assertAlmostEqual(received_at, time.time(), delta=0.5)
            stats = reader.take_stats()
            self.assertEqual(stats["received"], capture.count)
            self.assertEqual(stats["dropped"], capture.count - 1)  # 마지막 1장만 가져갔다
            # 비운 뒤에는 0
            self.assertEqual(reader.take_stats(), {"received": 0, "dropped": 0})
        finally:
            capture.gate.set()
            self.assertTrue(reader.stop())

    def test_same_frame_is_not_given_twice(self):
        capture = FakeCapture(interval=0.002)
        reader = _FrameReader(capture)
        reader.start()
        try:
            first = reader.take(1.0)
            self.assertIsNotNone(first)
            capture.gate.clear()  # 새 사진이 안 오게 막는다
            time.sleep(0.02)
            reader.take(0.05)  # 막기 직전에 들어온 사진이 있으면 가져가 버린다
            started = time.perf_counter()
            self.assertIsNone(reader.take(0.1))  # 새 사진이 없으면 기다리다 None
            self.assertGreaterEqual(time.perf_counter() - started, 0.09)
        finally:
            capture.gate.set()
            reader.stop()

    def test_waits_for_next_frame_when_none_is_ready(self):
        capture = FakeCapture(interval=0.05)
        reader = _FrameReader(capture)
        reader.start()
        try:
            self.assertIsNotNone(reader.take(1.0))
            # 방금 가져갔으므로 다음 사진(약 50ms 뒤)이 올 때까지 기다렸다가 받는다
            self.assertIsNotNone(reader.take(1.0))
        finally:
            reader.stop()

    def test_repeated_read_failures_mean_disconnected(self):
        capture = FakeCapture(interval=0.001, fail_after=3)
        reader = _FrameReader(capture)
        reader.start()
        try:
            self.assertTrue(wait_until(lambda: reader.failed))
            # 끊기기 직전 사진이 남아 있으면 먼저 주고, 그다음은 기다리지 않고 바로 None
            reader.take(0.0)
            started = time.perf_counter()
            self.assertIsNone(reader.take(1.0))
            self.assertLess(time.perf_counter() - started, 0.5)
        finally:
            reader.stop()

    def test_stop_ends_the_thread(self):
        capture = FakeCapture(interval=0.002)
        reader = _FrameReader(capture)
        reader.start()
        self.assertTrue(reader.stop())
        self.assertFalse(reader._thread.is_alive())


class CameraThreadedTests(unittest.TestCase):
    """Camera 클래스가 읽기 스레드를 쓰는 흐름 (cv2.VideoCapture를 가짜로 바꿔서)."""

    def make_camera(self, capture, threaded=True):
        patch = mock.patch.object(camera_module.cv2, "VideoCapture", return_value=capture)
        patch.start()
        self.addCleanup(patch.stop)
        camera = Camera(settings={"threaded": threaded})
        self.addCleanup(camera.release)
        return camera

    def test_threaded_read_sets_frame_time(self):
        capture = FakeCapture(interval=0.002)
        camera = self.make_camera(capture)
        self.assertTrue(camera.open())
        self.assertIsNotNone(camera._reader)
        frame = camera.read_frame()
        self.assertIsNotNone(frame)
        self.assertAlmostEqual(camera.last_frame_time, time.time(), delta=0.5)
        self.assertIsNotNone(camera.take_stats())

    def test_disconnect_is_reported_and_release_stops_thread(self):
        capture = FakeCapture(interval=0.001, fail_after=2)
        camera = self.make_camera(capture)
        self.assertTrue(camera.open())
        reader = camera._reader
        self.assertTrue(wait_until(lambda: not camera.is_opened()))
        camera.read_frame()  # 남은 사진이 있으면 가져감
        self.assertIsNone(camera.read_frame())  # 그다음은 None = 끊김
        camera.release()
        self.assertFalse(reader._thread.is_alive())
        self.assertTrue(capture.released)
        self.assertIsNone(camera.read_frame())

    def test_unthreaded_mode_reads_directly(self):
        capture = FakeCapture(interval=0.001)
        camera = self.make_camera(capture, threaded=False)
        self.assertTrue(camera.open())
        self.assertIsNone(camera._reader)
        self.assertIsNotNone(camera.read_frame())
        self.assertEqual(capture.count, 1)  # 부를 때만 읽는다
        self.assertIsNotNone(camera.last_frame_time)
        self.assertIsNone(camera.take_stats())


class EngineUsesFrameTimeTests(EngineTestCase):
    """엔진은 시각을 직접 받지 않았을 때 카메라의 '사진 받은 시각'을 쓴다."""

    def test_frame_time_is_used_when_now_not_given(self):
        self.camera.last_frame_time = 12345.0
        self.engine.process_frame()
        self.assertEqual(self.frames[-1].now, 12345.0)

    def test_explicit_now_wins(self):
        self.camera.last_frame_time = 12345.0
        self.engine.process_frame(now=99.0)
        self.assertEqual(self.frames[-1].now, 99.0)

    def test_camera_stats_in_summary(self):
        self.camera.take_stats = lambda: {"received": 10, "dropped": 2}
        self.engine.process_frame(now=1.0)
        summary = self.engine.log_stats()
        self.assertEqual(summary["dropped"], 2)
        self.assertGreater(summary["camera_fps"], 0)


if __name__ == "__main__":
    unittest.main()
