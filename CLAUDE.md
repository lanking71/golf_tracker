# 볼 트래커 프로젝트
- 퍼팅 골프공 궤적 추적 프로그램 (상세: PROJECT_PLAN.md 참조)
- 기술: Python, OpenCV, NumPy, PySide6, SQLite
- 개발자는 초보자입니다. 코드에 한국어 주석을 자세히 달아주세요.
- 한 번에 한 단계씩만 구현합니다 (PROJECT_PLAN.md의 12단계 순서대로)
- 각 단계 완료 후 실행 방법을 알려주세요.

## 개발 환경과 작업 방식
- 이 PC(D:\golf_tracker): 코드 개발용. **카메라가 없다.** GitHub에서 clone해서 옮겨왔다 (2026-12-18).
  - 카메라 없이 확인하는 방법: 자동 테스트(`venv\Scripts\python.exe -m unittest discover -s tests`), 시뮬레이터 모드(`run_sim.bat`)
- 현장 PC: 카메라가 설치되어 실제 비전엔진이 돌아가는 운영 환경.
  - 현장 PC에는 소스 코드가 없고 exe만 있다. 개발 PC에서 빌드한 볼트래커.exe만 교체해서 배포한다.
  - 현장의 config, data, logs 폴더는 덮어쓰지 않는다.
- 볼트래커에는 영상 저장 기능이 아직 없다.
  현장 영상은 윈도우 카메라 앱으로 찍고 tools/check_markers.py로 확인한다.
- 작업 흐름 (앞으로도 이 방식으로 진행):
  1. 현장 PC에서 비전엔진을 실행한다.
  2. 현장 PC의 로그(`logs/engine.log`)를 이 PC의 `field_logs/` 폴더로 가져온다.
  3. 로그를 분석해 문제(에러, 경고, 오검출, 끊김 등)를 찾고, 원인이 되는 코드 위치를 짚는다.
  4. 문제 목록과 수정 계획을 먼저 보여주고, 승인을 받은 뒤 코드를 고친다.
  5. 이 PC에서 테스트·시뮬레이터로 확인하고 커밋한다. 현장 PC에서 다시 실행해 로그로 결과를 확인한다.
- 로그를 분석할 때는 로그 날짜와 커밋 날짜를 비교해서, 이미 고친 코드에서 나온 로그인지 먼저 확인한다.
- 현장 PC의 설정(`config/settings.json`: 캘리브레이션, 홀컵, 공 색 등)은 git에 올리지 않는다. 이 PC에는 기본값(`settings.default.json`)만 있다.

## 디렉토리 구조 규칙
- main.py는 프로그램 시작만 담당 (짧게 유지)
- 기능별로 src/ 아래 모듈로 분리:
  - src/camera.py (영상 입력)
  - src/detector.py (공 검출)
  - src/tracker.py (상태 관리·추적·정지 판정)
  - src/calibration.py (모서리 지정·원근 변환)
  - src/storage.py (결과 저장)
  - src/ui/ (main_window.py, styles.py)
- 설정값(HSV, 캘리브레이션)은 config/settings.json에 저장
- 새 기능은 반드시 해당 모듈에 추가하고, main.py에 로직을 넣지 않는다

UI 디자인은 골프 테마로: 배경 
#1B4332(짙은 그린), 버튼은 
#D4A017(골드) 포인트, 둥근 모서리, 깔끔하고 심플하게. QSS(스타일시트)로 적용해줘. 버튼은 아이콘 없이 텍스트만, 여백 넉넉하게.