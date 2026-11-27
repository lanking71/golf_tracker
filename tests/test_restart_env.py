"""
36단계: exe가 자기 자신을 다시 실행할 때(시뮬레이터 모드 전환) 새 exe가 깨끗하게 시작하는지 테스트.

exe(PyInstaller onefile)에서만 필요한 설정이라, sys.frozen을 흉내 내서 확인한다.
"""

import os
import sys
import unittest
from unittest import mock

from src.app import prepare_restart_environment


class RestartEnvironmentTests(unittest.TestCase):
    def setUp(self):
        self._saved = os.environ.pop("PYINSTALLER_RESET_ENVIRONMENT", None)

    def tearDown(self):
        os.environ.pop("PYINSTALLER_RESET_ENVIRONMENT", None)
        if self._saved is not None:
            os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = self._saved

    def test_exe_restart_resets_pyinstaller_environment(self):
        with mock.patch.object(sys, "frozen", True, create=True):
            prepare_restart_environment()
        self.assertEqual(os.environ.get("PYINSTALLER_RESET_ENVIRONMENT"), "1")

    def test_development_run_changes_nothing(self):
        with mock.patch.object(sys, "frozen", False, create=True):
            prepare_restart_environment()
        self.assertNotIn("PYINSTALLER_RESET_ENVIRONMENT", os.environ)


if __name__ == "__main__":
    unittest.main()
