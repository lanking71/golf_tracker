# 볼 트래커 통신 규격 (프로토콜 v2.8)

**메인 컨트롤(Flutter 앱·게임) 개발자에게 전달하는 문서입니다. 이 문서만 보면 연동하고, 문제가 생겼을 때 원인을 찾을 수 있습니다.**

- **비전 엔진**(이 프로그램, `볼트래커.exe`): PC에서 카메라로 공을 보고 좌표·거리·속도를 계산해 보내 줍니다. **서버**입니다.
- **메인 컨트롤**(Flutter 앱·게임): 엔진에 접속해서 명령을 보내고 결과를 받습니다. **클라이언트**입니다.

> 문서 고침: 2026-12-01. 화면 180도 회전(31단계)·매트 4420x1920(30단계)·홀컵 직접 지정(31·37단계)·시작 구역 밖 공 무시(39단계) 이후 상황을 반영했습니다.
> **2.8 (2026-12-24)**: 흰 점(마커) 캘리브레이션 추가 — 10-14, 11-11. 기존 명령·필드는 그대로라 2.7용 앱도 고치지 않고 동작합니다.
> **2.7 (2026-12-02, 엔진 40단계)**: 기존 명령·필드는 그대로라 2.6용 앱도 동작합니다. 추가·변경:
> - `LAYOUT` 명령(매트 크기·시작 구역·홀컵·캘리브레이션 좌표를 언제든 조회)과 `LAYOUT` `event:"CHANGED"` 알림(바뀌면 모든 앱에 자동 전송) — 10-13, 11-10
> - `HELLO.calibration`: 캘리브레이션 좌표값(매트 네 모서리 픽셀·화면 크기·픽셀→mm 변환표·유효 여부) — 11-1
> - `HELLO.holes`: 엔진이 켜진 직후(카메라 사진이 오기 전)에 접속해도 저장된 홀컵이 들어 있음 (예전에는 빈 목록 `[]`)
> - **버그 수정**: 자동 흐름에서 앱이 `ALIGN`을 보내면 엔진이 `CALIBRATING`에 머물러 **공을 놓아도 준비·추적이 안 되던 문제** → 이제 `ALIGN` 성공 뒤 바로 `READY`가 되어 자동 흐름이 계속됩니다 (10-1)

---

## 목차
1. [통신이 안 될 때 먼저 보기 (문제 해결)](#1-통신이-안-될-때-먼저-보기-문제-해결)
2. [화면 180도 회전으로 바뀐 것](#2-화면-180도-회전으로-바뀐-것)
3. [한눈에 보기](#3-한눈에-보기)
4. [연결하기](#4-연결하기)
5. [메시지 기본 규칙](#5-메시지-기본-규칙)
6. [좌표·단위·방향](#6-좌표단위방향)
7. [엔진 상태(state)](#7-엔진-상태state)
8. [흐름 A: 자동 흐름 (지금 현장 기본)](#8-흐름-a-자동-흐름-지금-현장-기본)
9. [흐름 B: 컨트롤이 직접 조종](#9-흐름-b-컨트롤이-직접-조종)
10. [컨트롤 → 엔진 명령](#10-컨트롤--엔진-명령)
11. [엔진 → 컨트롤 메시지 (이벤트)](#11-엔진--컨트롤-메시지-이벤트)
12. [시뮬레이터 모드](#12-시뮬레이터-모드)
13. [오류 응답과 NG 이유 전체 표](#13-오류-응답과-ng-이유-전체-표)
14. [시험 도구 (test_client.py)](#14-시험-도구-test_clientpy)
15. [연동 예제 (Dart)](#15-연동-예제-dart)
16. [엔진 쪽 설정과 로그](#16-엔진-쪽-설정과-로그)
17. [변경 이력 · 초기 손그림 규격 대응표](#17-변경-이력--초기-손그림-규격-대응표)

---

## 1. 통신이 안 될 때 먼저 보기 (문제 해결)

"통신이 안 된다"는 크게 **두 경우**입니다. 먼저 어느 쪽인지 구분하세요.

| 증상 | 경우 | 볼 곳 |
|---|---|---|
| 앱이 엔진에 **접속 자체를 못 함** (연결 실패·시간 초과, `HELLO`가 안 옴) | **A. 연결 문제** | 1-1 |
| 접속은 되고 `HELLO`·`STATUS`는 오는데 **공 좌표·`TRACK`·`RESULT`가 안 옴**, 또는 좌표가 엉뚱함 | **B. 설정값 문제** (화면 회전 이후 대부분 이쪽) | 1-2 |

### 1-1. A. 접속이 안 될 때 (순서대로 확인)

1. **엔진이 켜져 있나?** `볼트래커.exe`(엔진 모드) 또는 `run_ui.bat`(화면 모드) 중 **하나만** 켜져 있어야 합니다.
   - 둘 다 켜면 두 번째 것은 **포트 9000을 열지 못합니다** (같은 포트는 한 프로그램만 씀). 카메라도 한 프로그램만 쓸 수 있습니다.
   - 두 번째 것은 바로 종료됩니다 (화면 모드는 안내 창을 보여준 뒤 종료). 로그에 `엔진 시작 실패 - 통신 포트 9000을(를) 열 수 없습니다`가 남습니다.
   - 작업 관리자에서 `볼트래커`가 2개 이상이면 모두 끄고 하나만 켜세요.
2. **엔진 로그에 "통신 대기 중"이 있나?** 엔진 PC의 `logs\engine.log` (exe면 `dist\logs\engine.log`)에서
   `엔진 시작 - 통신 대기 중 (TCP 포트 9000)` 줄을 찾습니다. 없으면 `config\settings.json`의 `protocol.enabled`가 `true`인지 봅니다.
3. **같은 PC에서 접속되나?** 엔진 PC에서 시험 도구로 접속해 봅니다 (14절):
   ```
   venv\Scripts\python.exe tools\test_client.py 127.0.0.1 9000
   ```
   `<- {"cmd":"HELLO",...}` 가 나오면 엔진은 정상입니다. → 문제는 네트워크(4·5번).
4. **IP 주소가 맞나?** 엔진 PC에서 `ipconfig` → "IPv4 주소" (예: `192.168.0.10`). 앱에 이 주소를 넣습니다.
   공유기가 IP를 바꿀 수 있으니, 접속이 갑자기 안 되면 IP부터 다시 확인하세요.
5. **방화벽**: Windows 방화벽에서 **TCP 9000 받는 연결 허용**이 필요합니다.
   - **exe를 새로 빌드했거나 다른 폴더로 옮기면** Windows가 "새 프로그램"으로 보고 다시 허용을 물어봅니다. 그때 "허용"을 안 누르면 다른 PC에서 접속이 안 됩니다.
   - 확실한 방법 (관리자 PowerShell에서 한 번):
     ```
     New-NetFirewallRule -DisplayName "BallTracker 9000" -Direction Inbound -Protocol TCP -LocalPort 9000 -Action Allow
     ```
   - 앱 PC에서 확인: `Test-NetConnection 192.168.0.10 -Port 9000` → `TcpTestSucceeded : True`면 연결 가능.
6. **같은 네트워크인가?** 앱 기기와 엔진 PC가 같은 공유기(같은 와이파이/유선)에 있어야 합니다. 게스트 와이파이는 기기끼리 통신을 막는 경우가 많습니다.
7. **Flutter 특이사항**: Flutter Web은 일반 TCP를 못 씁니다 (4절). Android 에뮬레이터에서 같은 PC의 엔진은 `10.0.2.2`.

### 1-2. B. 접속은 되는데 공·결과가 안 올 때 (화면 회전 이후 가장 흔함)

엔진 화면(`run_ui.bat`)에서는 공이 잘 잡히는데 앱에서만 안 된다면, **앱이 예전(회전 전·예전 매트)의 값을 엔진에 보내서 엔진 설정을 덮어쓰고 있는 것**일 가능성이 큽니다.
아래 표에서 **앱이 접속 후에 보내는 명령**을 하나씩 확인하세요.

| 앱이 보내는 것 | 무엇이 잘못되나 | 고치는 법 |
|---|---|---|
| `ALIGN` + `"corners":[...]` (앱이 예전에 저장해 둔 모서리) | 모서리는 **화면 픽셀 좌표**라 화면을 180도 돌리면 완전히 다른 자리를 가리킵니다. 엔진의 올바른 캘리브레이션이 **틀린 사각형으로 덮어써져** 공이 "매트 밖"이 되거나 좌표가 뒤집힙니다 | **`{"cmd":"ALIGN","use_saved":true}`** 로 바꾸세요 (엔진 화면에서 맞춘 캘리브레이션을 그대로 씀). 앱에 저장된 예전 `corners`는 지우세요 |
| `ALIGN` (옵션 없음 = 자동 검출) | 녹색 매트 자동 검출은 틀린 4점으로 "성공"할 수 있고, 엔진 화면에서 맞춘 캘리브레이션을 **덮어씁니다** | 위와 같이 `use_saved:true` |
| `ALIGN` + `"width_mm":4500,"height_mm":2000` (또는 3003×1000 등 예전 크기) | 지금 매트는 **4420 × 1920mm**. 다른 크기를 보내면 엔진 매트 크기가 바뀌어 좌표·거리가 모두 늘어나거나 줄어듭니다 | `width_mm`/`height_mm`를 **빼고** 보내세요. 크기는 `HELLO`의 `mat_w_mm`/`mat_h_mm`로 받아서 씁니다 |
| `SET_ADDR` + 예전 좌표 (예: 회전 전 위치, 예전 매트 기준 위치) | **39단계부터 엔진은 공을 기다릴 때 시작 구역 원 안만 찾습니다.** `SET_ADDR`을 보내면 그 위치가 시작 구역이 되므로, 위치가 틀리면 **공을 아무리 놓아도 검출·준비가 안 되고 `TRACK`·`RESULT`가 오지 않습니다.** `SET_ADDR` 값은 **엔진을 다시 켤 때까지** 남습니다 | `SET_ADDR`을 **보내지 마세요** (엔진 화면의 "시작 위치 등록"으로 정한 `HELLO.start_zone`을 씀). 꼭 보내야 하면 `HELLO.start_zone`의 `x_mm`/`y_mm`를 그대로 보냅니다. 잘못 보냈으면 **엔진을 껐다 켜세요** |
| 앱에 고정해 둔 홀컵 번호·위치 | 홀컵은 이제 엔진 화면에서 **직접 9개 지정**합니다. 번호는 엔진이 자리로 정합니다 (6-3) | `HELLO.holes`를 받아서 그대로 쓰세요 |
| `AUTO enabled:false` 를 보내고 `INIT`/`ADD`를 안 보냄 | 자동 흐름이 꺼져서 엔진이 스스로 준비하지 않습니다 | 8절 자동 흐름을 쓰거나, 9절 순서대로 `INIT`→`ADD`를 보내세요 |

**그 밖에 확인할 것**

- `HELLO`의 **`calibrated`가 `false`** 면 엔진에 쓸 수 있는 캘리브레이션이 없습니다 → 엔진 화면(`run_ui.bat`)에서 캘리브레이션을 다시 하세요. (`use_saved`는 `not_calibrated`로 거절됩니다.)
- `HELLO`의 **`start_zone`이 `null`** 이면 시작 구역이 없어서 **엔진이 공을 찾지 않습니다** (39단계) → 엔진 화면에서 "시작 위치 등록"을 하세요.
- `STATUS`의 **`camera`가 `"LOST"`** 면 카메라 영상이 안 들어옵니다 (USB 연결, 다른 프로그램이 카메라 사용 중).
- 엔진 화면의 아래 안내 띠·로그에 `명령 거절: ALIGN -> NG (...)` 같은 줄이 있으면, 그 명령의 NG 이유를 13절 표에서 찾으세요.
- exe로 쓸 때는 **exe 폴더의 설정**(`dist\config\settings.json`)을 씁니다. 개발 폴더에서 맞춘 캘리브레이션·시작 구역·홀컵은 `copy_settings_to_exe.bat`으로 복사해야 exe에도 적용됩니다. 다른 PC로 옮길 때도 `config` 폴더를 함께 옮기세요.

### 1-3. 지금 현장에 맞는 접속 순서 (권장)

```
1. 접속 (TCP 9000)
2. HELLO 받기 → 확인: calibrated=true, start_zone≠null, camera="OK", mat_w_mm=4420, mat_h_mm=1920
   (홀컵 9개 = HELLO.holes, 캘리브레이션 좌표 = HELLO.calibration)
3. (필요할 때만) {"cmd":"ALIGN","use_saved":true}     ← corners·width_mm·height_mm는 보내지 않음
4. SET_ADDR는 보내지 않음                              ← 시작 구역은 엔진 것을 씀
5. 기다리기: 공을 원에 놓으면 INIT(event AUTO) → STATUS(ARMED)
             치면 TRACK START → TRACK LAUNCH → STATUS(TRACKING)... → STATUS(FINISHED) → RESULT
             엔진 화면에서 홀컵·시작 구역·캘리브레이션을 바꾸면 → LAYOUT(event CHANGED)
```
앱은 3번까지만 하고 나머지는 **받기만** 하면 됩니다.

---

## 2. 화면 180도 회전으로 바뀐 것

새 카메라를 달면서 엔진 화면을 **180도 돌렸습니다** (31단계, 설정 `camera.rotate = 180`). 지금은 **화면 왼쪽에서 오른쪽(홀컵 쪽)으로 퍼팅**합니다.

### 2-1. 좌표는 "엔진 화면에 보이는 대로"
통신의 mm 좌표는 **엔진 화면에 보이는 매트**를 기준으로 합니다.
원점 (0, 0)은 **화면에 보이는 매트의 왼쪽 위**, x는 오른쪽(홀컵 쪽), y는 아래쪽입니다.

```
화면 회전 전 (예전)                          화면 회전 후 (지금, rotate=180)
┌──────────────────────┐                      (0,0)───────────────────────► x
│ 홀컵    ...   시작 ● │                      │ ● 시작               홀컵 │
└──────────────────────┘                      ▼ y
(카메라가 반대쪽을 향해 있어 화면이 뒤집혀 보였음)   (퍼팅 방향 = +x = 0도)
```

- 엔진은 회전할 때 **엔진 안에 저장된 값은 함께 옮겼습니다**: 시작 구역, 직접 지정한 홀컵, 캘리브레이션 모서리.
  공식: mm는 (x, y) → (매트 가로 − x, 매트 세로 − y), 픽셀은 (x, y) → (화면 폭 − 1 − x, 화면 높이 − 1 − y).
- **앱이 따로 저장해 둔 값은 엔진이 옮길 수 없습니다.** 앱에 저장된 예전 `corners`(픽셀), 예전 어드레스 위치(mm), 예전 홀컵 위치는 **모두 버리고 `HELLO`에서 다시 받으세요.**

### 2-2. 앱이 저장해 두면 안 되는 값 / 매번 엔진에서 받는 값

| 값 | 어디서 받나 | 앱이 저장해도 되나 |
|---|---|---|
| 매트 크기 (지금 4420 × 1920mm) | `HELLO.mat_w_mm`, `mat_h_mm` | 안 됨 (매번 받기) |
| 시작 구역 (지금 약 (375, 956)mm, 반경 150mm) | `HELLO.start_zone` | 안 됨 |
| 홀컵 9개 위치·번호 | `HELLO.holes` | 안 됨 |
| 캘리브레이션 좌표 (모서리 픽셀·화면 크기·변환표) | `HELLO.calibration`, `LAYOUT` (2.7) | 참고용으로 받기만. **`ALIGN corners`로 되돌려 보내지 말 것** (`use_saved` 사용) |
| 바뀐 배치 | `LAYOUT` `event:"CHANGED"` (2.7) | 받으면 화면의 그린·홀컵·시작 위치를 다시 그리기 |
| 처리 화면 크기 (지금 1920 × 1080) | `HELLO.frame_w`, `frame_h` | 참고용 |

### 2-3. 회전을 또 바꾸면?
엔진 화면의 "화면 180도 회전" 버튼을 누르면 위 값들이 다시 바뀝니다. 앱이 `HELLO`에서 값을 받아 쓰면 앱은 고칠 것이 없습니다. **앱을 다시 접속(재연결)** 하면 새 `HELLO`가 옵니다.

---

## 3. 한눈에 보기

```
앱(클라이언트)                             엔진(서버, 볼트래커.exe)
   │ ── TCP 접속 (포트 9000) ──────────────▶ │
   │ ◀────────────── HELLO (엔진 정보) ───── │
   │ ◀────────────── STATUS (현재 상태) ──── │
   │ ── {"cmd":"ALIGN","use_saved":true} ──▶ │   (필요할 때만)
   │ ◀──────── {"cmd":"ALIGN","result":"OK"} │
   │                                          │   … 사람이 공을 시작 구역 원에 놓음
   │ ◀──────── INIT (event AUTO) ──────────── │   공 준비 완료
   │ ◀──────── STATUS (ARMED) ─────────────── │
   │                                          │   … 퍼팅
   │ ◀──────── TRACK START ────────────────── │
   │ ◀──────── STATUS (TRACKING) × 많이 ───── │   실시간 좌표 (초당 최대 30번)
   │ ◀──────── TRACK LAUNCH ───────────────── │   출발 속도·방향
   │ ◀──────── STATUS (FINISHED) ──────────── │
   │ ◀──────── RESULT ─────────────────────── │   거리·속도·궤적·홀인 번호
```

- 메시지는 모두 **JSON 한 줄 + 줄바꿈(`\n`)**.
- 지금 현장은 **자동 흐름**이라 앱은 거의 **받기만** 하면 됩니다 (8절).

---

## 4. 연결하기

| 항목 | 값 |
|---|---|
| 방식 | TCP 소켓 (엔진 = 서버, 앱 = 클라이언트) |
| 주소 | 엔진 PC의 IP (같은 PC면 `127.0.0.1`) |
| 포트 | **9000** (엔진 `config/settings.json`의 `protocol.port`, 엔진 설정창에서도 변경 가능) |
| 인코딩 | UTF-8 |
| 메시지 구분 | 줄바꿈 `\n` (JSON 객체 하나가 한 줄) |
| 동시 접속 | 여러 앱이 동시에 접속 가능 |

- **엔진을 켜는 두 가지 방법** (둘 다 포트 9000을 엽니다. 동시에 켜지 마세요)
  - `볼트래커.exe` 더블클릭 / 게임이 실행: **화면 없는 엔진 모드**
  - `run_ui.bat`: **엔진 + 확인용 화면** (설정·캘리브레이션을 할 때, 공이 잘 잡히는지 볼 때)
- 접속하면 엔진이 먼저 **`HELLO`와 현재 `STATUS`** 를 그 앱에만 보냅니다. 앱은 묻지 않아도 엔진 상태를 바로 압니다.
- **응답과 이벤트가 가는 곳**
  - 명령에 대한 **응답**: 그 명령을 보낸 앱에게만
  - **이벤트**(`STATUS` 실시간, `TRACK`, `ADDR`, `INIT` AUTO, `RESULT`, `CAMERA`): 접속한 **모든** 앱에게
- **연결이 끊기면**: 엔진은 계속 동작합니다. 다시 접속하면 `HELLO`·`STATUS`가 다시 오고, 놓친 결과는 `GET_RESULT`로 받습니다.
- **Flutter 주의**
  - **Flutter Web은 안 됩니다** (브라우저는 일반 TCP를 못 씀). Android·iOS·Windows·macOS·Linux 앱은 됩니다.
  - Android: `AndroidManifest.xml`에 `INTERNET` 권한. iOS: 로컬 네트워크 허용(`NSLocalNetworkUsageDescription`).
  - Android 에뮬레이터에서 같은 PC의 엔진: 주소 `10.0.2.2`.

---

## 5. 메시지 기본 규칙

### 5-1. 모양
```json
{"cmd":"STATUS"}
```
- 모든 메시지에 **`cmd`** (메시지 이름)가 있습니다. 대문자입니다.
- 한 줄에 JSON 객체 **하나**. 끝에 반드시 `\n`. 한 번에 여러 줄을 보내도 되고, 한 줄이 쪼개져 도착해도 엔진이 이어 붙여 처리합니다.

### 5-2. 응답: `result`가 `OK` / `NG`
```json
→ {"cmd":"ALIGN","use_saved":true}
← {"cmd":"ALIGN","result":"OK","method":"saved", ...}
← {"cmd":"ALIGN","result":"NG","reason":"not_calibrated"}
```
- `NG`에는 항상 **`reason`**(이유 코드)이 붙습니다 (13절 표).
- 예외: `PING` → `PONG`, 잘못된 명령 → `ERROR`. `SET_ADDR`의 응답 이름은 `ADDR`입니다.

### 5-3. 요청-응답 짝짓기: `id`
아무 명령에나 `"id"`(숫자 또는 문자열)를 붙이면 **응답에 그대로 되돌아옵니다.**
```json
→ {"cmd":"INIT","type":"BALL","id":"a1"}
← {"cmd":"INIT","result":"OK","x":375.6,"y":956.1,"id":"a1"}
```
- 이벤트에는 `id`가 없습니다. 그래서 **`id`가 있으면 내 명령의 응답, 없으면 이벤트**로 구분할 수 있습니다.
- 같은 `cmd` 이름이 응답과 이벤트 둘 다 있는 경우: `INIT`(응답은 `result` 있음, 이벤트는 `event:"AUTO"`), `RESULT`(이벤트는 `result` 없음, `GET_RESULT` 응답은 `result:"OK"`), `ADDR`(응답은 `result`, 이벤트는 `event:"IN"/"OUT"`).

### 5-4. 순서
- 명령은 **응답을 받은 뒤 다음 명령**을 보내는 것이 안전합니다.
- 응답 사이에 이벤트(`STATUS` 등)가 끼어 올 수 있습니다. 응답은 `id`로 찾으세요.

---

## 6. 좌표·단위·방향

### 6-1. 단위
| 항목 | 단위 |
|---|---|
| 좌표 `x`, `y`, `x_mm`, `y_mm`, `start`, `stop` | **mm** (매트 위 실제 거리) |
| 거리 `dist`, `distance_mm` | mm |
| 속도 `speed`, `avg_speed`, `max_speed`, `launch_speed` | mm/초 (1000 = 초속 1m) |
| 방향 `angle`, `launch_angle` | 도 (-180 ~ 180) |
| 시간 `t`, `duration` | 초 (추적 시작 = 0) |
| 시각 `ts` | 1970-01-01부터의 **밀리초** (엔진 PC 시계) |

### 6-2. 좌표계 (지금 현장)
```
 (0,0) ────────────────────────────────────────────────► x  (0 ~ 4420mm)
   │   ① (2166,142)   ② (2873,148)   ③ (3582,158)   ④ (4273,192)
   │
   │ ● 시작 구역 (375, 956)                               ⑤ (4257, 996)
   │   반경 150mm
   │
   │   ⑥ (2136,1783)  ⑦ (2839,1804)  ⑧ (3550,1813)   ⑨ (4243,1813)
   ▼
   y  (0 ~ 1920mm)
```
- 위 숫자는 **2026-11-30 엔진 PC의 설정값 예시**입니다. 실제 값은 항상 `HELLO`에서 받으세요.
- 공이 안 보이거나 매트 밖이면 좌표는 `null` (0이 아님에 주의).

### 6-3. 홀 번호 규칙
엔진이 홀컵 위치로 번호를 붙입니다: **매트 위쪽 줄 → 아래쪽 줄**, 같은 줄(높이 차 50mm 이내)은 **왼쪽 → 오른쪽**.
그래서 지금 현장은 위 줄 ①~④, 오른쪽 가운데 ⑤, 아래 줄 ⑥~⑨입니다. 홀컵을 옮기면 번호가 바뀔 수 있으니 `HELLO.holes`를 쓰세요.

### 6-4. 방향(각도)
`TRACK LAUNCH`의 `angle`, `RESULT`의 `launch_angle`, `SIM_PUTT`의 `angle`이 모두 같은 기준입니다.
```
        -90도 (위쪽, y가 작아지는 쪽)
          ▲
          │   -10도 ↗
  공 ● ───┼──────────────► 0도 (+x, 홀컵 쪽)
          │   +10도 ↘
          ▼
        +90도 (아래쪽)
```
- `atan2(dy, dx)`를 도로 바꾼 값 (y가 아래로 +인 화면 좌표 기준).

---

## 7. 엔진 상태(state)

`HELLO`·`STATUS`의 `state` 값입니다.

| 상태 | 뜻 | 쉬운 말 |
|---|---|---|
| `IDLE` | 대기 | 엔진이 막 켜짐 / 캘리브레이션 전 |
| `CALIBRATING` | 캘리브레이션 직후 | `ALIGN` 성공 직후 잠깐 |
| `READY` | 준비 | 공을 기다리는 중 |
| `ARMED` | 추적 대기 | 공이 시작 구역에 놓였고, **치기를 기다림** |
| `TRACKING` | 추적 중 | 공이 굴러가는 중 (실시간 좌표) |
| `FINISHED` | 끝 | 멈춤/홀인/매트 밖. `RESULT`가 옴 |

```
IDLE ─ALIGN→ CALIBRATING ─INIT→ READY ─ADD→ ARMED ─공이 움직임→ TRACKING ─멈춤/홀인/이탈→ FINISHED
                                  ▲          │ ABORT             │ ABORT                    │
                                  └──────────┴───────────────────┘                          │
                                  ▲  다음 공을 놓으면 (자동 흐름)                             │
                                  └──────────────────────────────────────────────────────────┘
RESET: READY / ARMED / TRACKING / FINISHED → READY (시작점·궤적을 지움)
```
- 저장된 캘리브레이션이 맞으면 엔진은 켜지자마자 `READY`입니다 (자동 흐름).
- 자동 흐름에서 앱이 `ALIGN`을 보내 성공하면 `CALIBRATING`을 거쳐 바로 `READY`가 됩니다 (2.7). 자동 흐름을 끈 경우는 예전처럼 `CALIBRATING`에 머물고, 앱이 `INIT` → `ADD`를 보냅니다.

---

## 8. 흐름 A: 자동 흐름 (지금 현장 기본)

엔진이 버튼·명령 없이 "공 놓기 → 퍼팅 → 결과 → 다음 공"을 **스스로** 진행합니다 (`HELLO.auto = true`).
앱은 **이벤트를 받아서 화면에 보여 주기만** 하면 됩니다.

| 지금 상태 | 일어난 일 | 엔진이 하는 일 | 앱이 받는 메시지 |
|---|---|---|---|
| 켜짐 | 저장된 캘리브레이션이 맞음 | 바로 `READY` | `STATUS(READY)` |
| `READY` | 공을 **시작 구역 원 안**에 놓고 0.5초 가만히 | 시작점 등록 → `ARMED` | `INIT` `{"event":"AUTO","x":..,"y":..}` → `STATUS(ARMED)` |
| `READY` | 준비(0.5초) 전에 바로 침 | 그 자리부터 추적, 원 밖으로 나가면 퍼팅 확정 | `INIT` AUTO → `TRACK START` → … |
| `ARMED` | 공이 움직였지만 아직 **시작 구역 원 안** | 임시 추적 (안에서만 기록) | **아무것도 없음** (`STATUS`는 계속 `ARMED`) |
| `ARMED` | 공이 **원 밖으로 나가고** 시작점에서 100mm 이상 움직임 | 퍼팅 확정 → `TRACKING` | `TRACK START` → `STATUS(TRACKING)` … → `TRACK LAUNCH` … |
| `ARMED` | 확정 전에 멈춤 (공 자리 고치기, 퍼터로 건드림) | 멈춘 자리를 새 시작점으로 다시 `ARMED` | **아무것도 없음** (새 시작점도 알리지 않음. `RESULT.start`에는 정확한 값) |
| `TRACKING` | (`confirm_outside_zone`을 끈 경우만) 100mm 안 움직이고 1.5초 안에 멈춤 (퍼터로 공 자리 고치기) | 취소, 다시 `ARMED` | `TRACK` `{"event":"CANCEL","reason":"READDRESS"}` (**`RESULT` 없음**) |
| `TRACKING` | 추적 시작 뒤 1.5초 안에 **공이 시작점에 그대로 보임** (퍼터·발 등 다른 물체를 쫓았음, 엔진 41단계) | 취소, 같은 자리에서 다시 `ARMED` | `TRACK` `{"event":"CANCEL","reason":"FALSE_START"}` (**`RESULT` 없음**) |
| `TRACKING` | 점 4개 이하로 끝난 믿을 수 없는 추적 (11-6절) | 취소, `READY` | `TRACK` `{"event":"CANCEL","reason":"SHORT_TRACK"}` (**`RESULT` 없음**) |
| `TRACKING` | 멈춤 / 홀인 / 매트 밖 | `FINISHED` + 엔진 DB에 자동 저장 | `STATUS(FINISHED)` → `RESULT` |
| `FINISHED` | 다음 공을 시작 구역에 놓음 | 다음 퍼팅 준비 | `INIT` AUTO → `STATUS(ARMED)` |
| `ARMED` | 공이 3초 넘게 안 보임 (공을 집어 감) | 시작점 지우고 `READY` | `STATUS(READY)` |

**공을 찾는 범위 (39단계, 중요)**
- 공을 기다릴 때(`READY`, `FINISHED`)는 **시작 구역 원(반경 + 가장자리 여유 50mm) 안의 공만** 봅니다.
  원 밖에 놓아 둔 다른 공들은 검출하지 않으므로 `STATUS`의 `x`/`y`는 `null`입니다 (정상).
- **시작 구역이 없으면 아무 공도 찾지 않습니다.** 엔진 화면에서 "시작 위치 등록"을 하세요.
- 시작 구역 = `SET_ADDR`로 보낸 위치가 있으면 **그것**, 없으면 엔진에 저장된 `start_zone`. (1-2절 주의)
- 퍼팅 확정에 쓰는 원은 **여유 50mm를 뺀 실제 원**(반경 `auto.start_zone_radius_mm`)입니다. 한 번 확정된 퍼팅은 경사 때문에 원 안으로 돌아와도 `RESULT`가 옵니다.
- 추적이 시작된 뒤에는 굴러가는 공을 따라 매트 전체를 봅니다.

자동 흐름 중에도 앱이 `INIT`/`ADD`/`ABORT`/`RESET`을 보내면 예전과 똑같이 처리하고, 그 상태에서 자동 흐름이 이어집니다.
`ABORT`·`RESET` 뒤에는 공을 집었다가 다시 놓기 전까지 자동으로 준비하지 않습니다.

---

## 9. 흐름 B: 컨트롤이 직접 조종

앱이 모든 단계를 직접 정하고 싶으면 먼저 `{"cmd":"AUTO","enabled":false}` 를 보냅니다 (엔진에 저장되어 다시 켜도 유지).
```
앱                                   엔진
 ── AUTO enabled:false ───────▶   AUTO OK
 ── ALIGN use_saved:true ─────▶   ALIGN OK                (state CALIBRATING)
 ── INIT BALL ────────────────▶   INIT OK x,y             (state READY, 지금 보이는 공을 시작점으로)
 ── ADD BALL ─────────────────▶   ADD OK                  (state ARMED)
 ◀── TRACK START / STATUS … / TRACK LAUNCH / STATUS FINISHED / RESULT
 ── INIT BALL ────────────────▶   (다음 퍼팅. FINISHED에서도 가능)
```
- 자동 흐름을 다시 켜려면 `{"cmd":"AUTO","enabled":true}`.

---

## 10. 컨트롤 → 엔진 명령

| 명령 | 하는 일 | 응답 이름 |
|---|---|---|
| `ALIGN` | 매트 캘리브레이션 (저장값/모서리/자동) | `ALIGN` |
| `SET_ADDR` | 어드레스(시작 구역) 위치 지정 | `ADDR` |
| `INIT` | 지금 보이는 공을 시작점으로 | `INIT` |
| `ADD` | 추적 대기(ARMED) | `ADD` |
| `ABORT` | 대기·추적 멈춤 | `ABORT` |
| `RESET` | 시작점·궤적·결과 지움 | `RESET` |
| `SAVE` | 결과를 엔진 DB에 저장 | `SAVE` |
| `PROFILE` | 공 색 프로필 조회·변경 | `PROFILE` |
| `AUTO` | 자동 흐름 켜기/끄기 | `AUTO` |
| `STATUS` | 지금 상태 물어보기 | `STATUS` |
| `GET_RESULT` | 마지막 결과 다시 받기 | `RESULT` |
| `PING` | 연결 확인 | `PONG` |
| `LAYOUT` | 매트 크기·시작 구역·홀컵·캘리브레이션 좌표 받기 (2.7) | `LAYOUT` |
| `ALIGN` `type:"MARKERS"` | 흰 점(마커) 캘리브레이션 시작 (2.8, 10-14) | `ALIGN` |
| `MARKER` | 마커 캘리브레이션 진행: 켰다·저장·취소·다시·수동 (2.8, 10-14) | `MARKER` |
| `SIM_PUTT` / `SIM_PLACE` / `SIM_REMOVE` | 가상 퍼팅 (시뮬레이터 모드만) | 같은 이름 |
| `SIM_MARKERS` | 마커 캘리브레이션 고장 흉내 (시뮬레이터 모드만, 2.8) | `SIM_MARKERS` |

### 10-1. ALIGN: 매트 캘리브레이션
**지금 현장에서는 이것만 쓰세요:**
```json
{"cmd":"ALIGN","use_saved":true}
```
모서리를 얻는 방법은 세 가지입니다.

| 방법 | 보내는 것 | 설명 | 지금 현장 |
|---|---|---|---|
| 저장값 사용 | `"use_saved":true` | 엔진 화면에서 맞춘 캘리브레이션을 그대로 씀. 영상이 없어도 되고 가장 빠름 | **권장** |
| 모서리 직접 | `"corners":[[x,y]×4]` | 처리 화면의 **픽셀** 좌표 4점, 순서 **좌상 → 우상 → 우하 → 좌하** | 쓰지 마세요 (회전하면 틀림) |
| 자동 검출 | 아무것도 안 붙임 | 녹색 매트를 영상에서 찾음. 매트 모양에 따라 **틀린 4점으로 성공**할 수 있음 | 쓰지 마세요 |

- `width_mm`, `height_mm` (선택): 매트 크기를 바꿉니다. **지금 매트(4420×1920)와 다른 값을 보내면 안 됩니다.** 보통은 빼세요.
- `type`: `"REQ"` (생략 가능). `"MARKERS"`는 마커 캘리브레이션 시작입니다 (10-14).
- `corners`와 `use_saved`를 함께 보내면 `bad_option`.
- 응답 (성공하면 상태 `CALIBRATING`. **자동 흐름이 켜져 있으면 바로 `READY`** - 2.7, 아래 주의):
  ```json
  {"cmd":"ALIGN","result":"OK","method":"saved","width_mm":4420,"height_mm":1920,
   "corners":[[123.0,88.5],[1801.2,92.0],[1795.4,1000.3],[130.8,995.1]]}
  ```
  - `method`: 실제로 쓴 방법 `"saved"` / `"corners"` / `"auto"`
  - `corners`: 적용된 모서리(픽셀). 참고용입니다. **앱에 저장했다가 다시 보내지 마세요.**
- NG 이유: `bad_state`(추적 대기·추적 중), `bad_size`, `bad_type`, `bad_option`, `not_calibrated`(저장값 없음/처리 조건이 바뀌어 맞지 않음), `no_frame`, `mat_not_found`, `bad_corners`, `corners_out_of_frame`
- NG이면 엔진의 캘리브레이션과 매트 크기는 **그대로**입니다.
- **주의 (2.7에서 고침)**: 2.6까지는 자동 흐름에서도 `ALIGN` 뒤 `CALIBRATING`에 머물러서, 공을 시작 구역에 놓아도 준비(`ARMED`)가 되지 않았습니다 (앱이 `INIT`을 따로 보내야 했음). 앱이 접속할 때마다 `ALIGN`을 보내는 구조라면 "접속은 되는데 결과가 안 온다"로 보였습니다. 2.7부터는 자동 흐름이면 `ALIGN` 성공 뒤 바로 `READY`입니다.
- `ALIGN`이 성공해서 캘리브레이션·매트 크기가 바뀌면 응답 뒤에 `LAYOUT` 알림이 옵니다 (11-10).

### 10-2. SET_ADDR: 어드레스 위치 지정
```json
{"cmd":"SET_ADDR","x":375.2,"y":956.4,"radius_mm":100}
```
- 공을 놓을 위치(mm). `radius_mm`(선택, 기본 100)은 `ADDR IN/OUT` 이벤트 판정 반경입니다.
- 응답: `{"cmd":"ADDR","result":"OK"}`. NG: `bad_value`, `out_of_range`(매트 밖 좌표).
- **주의 (39단계)**: 자동 흐름에서는 이 위치가 **시작 구역**이 되어, 엔진은 **이 위치 주변(시작 구역 반경 + 50mm) 안의 공만** 찾습니다. 시작 구역 원의 반경은 엔진 설정값(지금 150mm)이며 `radius_mm`와는 별개입니다.
  위치를 잘못 보내면 공이 검출되지 않습니다. 한 번 보내면 **엔진을 다시 켤 때까지** 유지되고, 지우는 명령은 없습니다.
- 지금 현장은 엔진의 시작 구역을 쓰므로 **보내지 않는 것을 권장**합니다.

### 10-3. INIT: 공 시작점 등록
```json
{"cmd":"INIT","type":"BALL"}
```
- 지금 보이는 공을 시작점으로 등록하고, 이전 궤적을 지웁니다. 시작 구역이 없으면 이 자리가 시작 구역으로 저장됩니다.
- 응답: `{"cmd":"INIT","result":"OK","x":375.6,"y":956.1}`
- NG: `not_calibrated`, `no_ball`(공이 안 보이거나 매트 밖), `bad_state`(추적 대기·추적 중), `bad_type`

### 10-4. ADD: 추적 대기
```json
{"cmd":"ADD","type":"BALL"}
```
- `READY`(시작점 있음)에서 `ARMED`로. 공이 움직이는 순간 자동으로 `TRACKING` + `TRACK START`.
- `ARMED` 동안은 오래 가만히 있어도 "정지", 안 보여도 "이탈"로 판정하지 않습니다.
- 응답: `{"cmd":"ADD","result":"OK"}`. NG: `bad_state`(INIT 안 함/이미 대기·추적 중), `bad_type`

### 10-5. ABORT: 대기·추적 멈춤
```json
{"cmd":"ABORT"}
```
- `ARMED`/`TRACKING` → `READY`. 시작점은 남아서 바로 `ADD` 가능.
- 응답: `{"cmd":"ABORT","result":"OK"}`. NG: `bad_state`

### 10-6. RESET: 초기화
```json
{"cmd":"RESET"}
```
- 시작점·궤적·마지막 결과를 지우고 `READY`. 캘리브레이션·시작 구역·`SET_ADDR`은 남습니다.
- 응답: `{"cmd":"RESET","result":"OK"}`. NG: `bad_state`(`IDLE`/`CALIBRATING`)

### 10-7. SAVE: 결과를 엔진 DB에 저장
```json
{"cmd":"SAVE"}
```
- `FINISHED` 결과를 엔진 PC의 DB에 저장. (자동 흐름은 이미 자동 저장하므로 보통 필요 없음)
- 응답: `{"cmd":"SAVE","result":"OK","record_id":12}`. NG: `bad_state`, `not_calibrated`, `no_trajectory`

### 10-8. PROFILE: 공 색 프로필
```json
{"cmd":"PROFILE"}
{"cmd":"PROFILE","name":"real"}
```
- `name` 없음 = 목록 조회, `name`(프로필 `key`) = 그 프로필로 변경(엔진에 저장).
- 응답: `{"cmd":"PROFILE","result":"OK","active":"real","profiles":[{"key":"practice","name":"..."}, ...]}`
- 엔진은 35단계부터 **등록된 여러 색을 함께 인식**합니다(엔진 화면 설정). 이 명령은 "주로 쓰는 프로필"을 바꿉니다.
- NG: `unknown_profile`, `bad_value`, `bad_state`(대기·추적 중 변경 불가)

### 10-9. AUTO: 자동 흐름 켜기/끄기
```json
{"cmd":"AUTO","enabled":false}
{"cmd":"AUTO"}
```
- 응답: `{"cmd":"AUTO","result":"OK","enabled":false,"start_zone":{"x_mm":375.2,"y_mm":956.4,"radius_mm":150.0}}`
- `enabled`를 빼면 지금 값만 알려 줌. NG: `bad_value`

### 10-10. STATUS: 상태 묻기
```json
{"cmd":"STATUS"}
```
- 응답은 11-2의 `STATUS`와 같은 모양 (묻은 앱에게만).

### 10-11. GET_RESULT: 마지막 결과 다시 받기
```json
{"cmd":"GET_RESULT"}
```
- 응답: `RESULT` + `"result":"OK"`. 없으면 `{"cmd":"RESULT","result":"NG","reason":"no_result"}`

### 10-12. PING: 연결 확인
```json
{"cmd":"PING"}
```
- 응답: `{"cmd":"PONG","ts":1764563512345}`. 앱이 몇 초마다 보내서 연결이 살아 있는지 확인하는 데 씁니다.

### 10-13. LAYOUT: 배치·캘리브레이션 좌표 받기 (2.7)
```json
{"cmd":"LAYOUT"}
```
- 언제든(상태와 상관없이) 지금 값을 돌려줍니다. 물어본 앱에게만.
- 응답:
  ```json
  {"cmd":"LAYOUT","result":"OK",
   "mat_w_mm":4420,"mat_h_mm":1920,
   "start_zone":{"x_mm":375.2,"y_mm":956.4,"radius_mm":150.0},
   "holes":[{"id":1,"x_mm":2166.3,"y_mm":142.2},{"id":2,"x_mm":2873.0,"y_mm":147.6}, "... 9개"],
   "calibration":{"valid":true,
                  "corners":[[59,156],[1856,140],[1859,900],[90,943]],
                  "frame_w":1920,"frame_h":1080,
                  "matrix":[[2.362661727,-0.093065456,-124.878830791],
                            [0.021289576,2.391085522,-374.265426410],
                            [-0.000019642,-0.000018868,1.0]]}}
  ```
  | 필드 | 뜻 |
  |---|---|
  | `mat_w_mm`, `mat_h_mm` | 매트 크기 (mm) |
  | `start_zone` | 시작 구역 원 `{x_mm, y_mm, radius_mm}` 또는 `null` |
  | `holes` | 홀컵 목록 `{id, x_mm, y_mm}` (홀 번호 순서, 6-3 규칙). `RESULT.hole` 번호와 같음 |
  | `calibration.valid` | 지금 쓸 수 있는 캘리브레이션인지 (`HELLO.calibrated`와 같음) |
  | `calibration.corners` | 엔진 화면에서 찍은 **매트 네 모서리의 화면 픽셀 좌표**. 순서 좌상 → 우상 → 우하 → 좌하. 이 네 점이 매트 (0,0) / (가로,0) / (가로,세로) / (0,세로) mm입니다. 없으면 `[]` |
  | `calibration.frame_w`, `frame_h` | 이 모서리를 찍은 화면 크기(픽셀). 없으면 `null` |
  | `calibration.matrix` | 화면 픽셀 → 매트 mm **변환표**(3×3 원근 변환 행렬). 없으면 `null` |
- 변환표 쓰는 법 (픽셀 (px, py) → mm): `w = m[2][0]*px + m[2][1]*py + m[2][2]`, `x_mm = (m[0][0]*px + m[0][1]*py + m[0][2]) / w`, `y_mm = (m[1][0]*px + m[1][1]*py + m[1][2]) / w`.
  엔진이 좌표를 모두 mm로 바꿔서 보내므로 **보통 앱은 이 계산을 할 필요가 없습니다** (카메라 영상을 앱이 따로 받아 그 위에 그릴 때 등에만).
- **주의**: `corners`는 화면 회전·렌즈 보정·해상도가 바뀌면 맞지 않습니다. 저장해 두었다가 `ALIGN corners`로 되돌려 보내지 말고 `ALIGN use_saved`를 쓰세요.
- (2.8) 마커로 맞춘 모서리는 소수입니다. `calibration.corners`에는 가까운 **정수로 반올림**해서 보내고, 정확한 값은 `matrix`에 들어 있습니다.

### 10-14. 마커(흰 점) 캘리브레이션 (2.8)

게임이 매트에 흰 점 4개를 차례로 비추고, 엔진이 그 점을 찾아 캘리브레이션합니다. **사람이 저장을 누르기 전에는 기존 캘리브레이션이 바뀌지 않습니다.**

**게임이 꼭 지킬 것**
1. `HELLO.version`이 `2.8` 이상일 때만 이 기능을 보여 줍니다. (숫자로 비교: `2.10`은 `2.8`보다 새 버전)
2. `SHOWN`은 그림이 **실제로 화면에 그려진 뒤에** 보냅니다. 명령을 받자마자 보내면 엔진이 이전 그림을 찍습니다.
3. `on`에 적힌 점**만** 켭니다. `[]`이면 점과 숫자를 **모두** 끕니다. 배경은 검게 두고 다른 그림을 비추지 않습니다.
4. `SAVE`는 **사람이 확인 버튼을 눌렀을 때만** 보냅니다. 결과를 받고 자동으로 보내면 안 됩니다.
5. `END`를 받거나 연결이 끊기면 무조건 원래 화면으로 돌아갑니다.
6. 자동으로 찾는 중 엔진에서 **10초** 동안 아무 소식이 없으면 `CANCEL`을 보내고 원래 화면으로 돌아갑니다.

따라 할 본보기: `tools/fake_marker_game.py` (14절).

#### 순서
```
자동
게임 → ALIGN type=MARKERS mode=auto        엔진 → ALIGN OK (session 7)
엔진 → SHOW step1 on=[]                    게임 → SHOWN step1   (모두 끈 사진)
엔진 → SHOW step2 on=[1]                   게임 → SHOWN step2   (1번 켠 사진)
엔진 → SHOW step3 on=[]                    게임 → SHOWN step3
  ... 2, 3, 4번 점도 같은 방법. 마지막은 step9 on=[] ...
엔진 → RESULT
  OK:  사람이 확인 → 게임 → SAVE → 엔진 → SAVE OK → END saved=true → LAYOUT CHANGED (모든 앱)
  NG:  게임 → RETRY / MANUAL / CANCEL   (RETRY를 해도 step 번호는 이어서 커진다)

수동
게임 → ALIGN type=MARKERS mode=manual (또는 결과를 받은 뒤 MANUAL)
엔진 → SHOW step1 on=[]                    게임 → SHOWN step1
엔진 → SHOW step2 on=[1,2,3,4]             게임 → SHOWN step2
사람이 엔진 화면에서 1 → 2 → 3 → 4번 점을 클릭 → 엔진 → RESULT → SAVE 또는 CANCEL → END
```
수동에서 게임이 알아 둘 것:
- 수동은 **화면을 켠 엔진**에서만 됩니다. 화면 없는 엔진은 `no_ui`로 거절합니다.
- 사람이 **엔진 화면**에서 '다시 하기'나 '수동'을 누를 수도 있습니다. 그러면 게임이 보낸 명령 없이 `SHOW`가 옵니다. 결과 화면에서 버튼을 기다리는 중에도 `SHOW`에 답하세요.
- `on`에 점 네 개가 모두 적힌 `SHOW`가 오면 수동입니다. 사람이 클릭하는 동안 소식이 없는 것이 정상이므로 위 6번의 10초 규칙을 쓰지 마세요.
- `RESULT`를 받아도 점을 끄지 말고 다음 `SHOW`나 `END`가 올 때까지 그대로 켜 두세요. 사람이 점을 보면서 끌어 고칩니다.
- 사람이 점을 고치면 `RESULT`가 **다시** 옵니다. 마지막 것이 맞는 결과입니다. 점을 되돌려 다시 찍는 동안에는 `SAVE`가 `bad_state`로 거절됩니다.

자동은 보통 10초쯤 걸립니다. 진행 중 엔진 상태(`STATUS.state`)는 `CALIBRATING`이고, 공을 찾지 않습니다. 이때 다른 `ALIGN`, `INIT`, `ADD`, `ABORT`, `RESET`은 모두 `NG`입니다.

#### ① 시작 (게임 → 엔진)
```json
{"cmd":"ALIGN","type":"MARKERS","mode":"auto","diameter_mm":80,"id":31,
 "markers":[{"no":1,"x_mm":4020,"y_mm":1770},{"no":2,"x_mm":400,"y_mm":1770},
            {"no":3,"x_mm":400,"y_mm":150},{"no":4,"x_mm":4020,"y_mm":150}]}
```
| 필드 | 뜻 |
|---|---|
| `mode` | `"auto"`(자동) 또는 `"manual"`(수동). 꼭 필요 |
| `diameter_mm` | 점의 지름. 생략하면 80 |
| `markers` | 점 4개의 번호(`no` 1~4)와 **점 중심의 매트 mm 좌표**(6-2절 좌표계) |

- 점은 매트 끝에서 **가로 400mm, 세로 150mm 안쪽**에 두세요. 세로로 150mm를 옮기는 것은 점이 바닥으로 넘어가지 않게, 가로로 400mm를 옮기는 것은 매트 오른쪽 끝의 흰 홀컵을 피하려는 것입니다. 끝에 두면 점이 바닥으로 넘어가 위치가 최대 약 24mm 틀어집니다. mm에는 안쪽으로 옮긴 값을 이미 적용해서 보냅니다.
- 위 예시는 게임의 "매트 180도 돌리기"가 켜져 있을 때의 값입니다. **번호와 mm의 짝을 외워 쓰지 말고, 각 번호의 점이 실제로 비치는 자리의 mm를 보내세요.** 짝이 180도 반대면 `rotated_180`으로 실패합니다.
- 점을 **흰 홀컵과 겹치게 두지 마세요.** 이미 하얀 곳은 점을 비춰도 밝아지지 않아서 `marker_not_found`가 됩니다. 지름 80mm 점은 컵(지름 108mm) 중심에서 94mm보다 가까우면 겹칩니다. 여유를 두어 150mm 이상 떨어뜨리세요 (컵 위치는 `HELLO.holes`). 겹치거나 가까우면 엔진이 몇 번 점과 몇 번 컵인지 엔진 로그에 경고를 남기지만, 시작을 거절하지는 않습니다.
- 매트 크기는 바꿀 수 없습니다. `HELLO.mat_w_mm`/`mat_h_mm`에 맞춰 계산하세요.

응답. `OK`는 "시작했다"는 뜻이고, 캘리브레이션이 끝났다는 뜻이 아닙니다. `session`을 기억했다가 모든 `MARKER` 명령에 붙입니다.
```json
{"cmd":"ALIGN","result":"OK","method":"markers","mode":"auto","session":7,"id":31}
{"cmd":"ALIGN","result":"NG","reason":"bad_state","id":31}
```
| NG `reason` | 뜻 |
|---|---|
| `bad_state` | 추적 대기(`ARMED`)·추적 중. 공을 치우고 다시 시작 |
| `busy` | 다른 마커 캘리브레이션이 진행 중 |
| `bad_option` | `mode`나 `diameter_mm`가 틀렸거나 `corners`/`use_saved`와 함께 보냄 |
| `bad_markers` | 점이 4개가 아님, 번호 중복, 숫자 아님, 매트 밖, 점들이 너무 가깝거나 한 줄 |
| `no_frame` | 카메라 영상 없음 |
| `no_ui` | 엔진에 클릭할 화면이 없어 수동을 할 수 없음 |

2.7 이하 엔진은 이 명령을 `bad_type`으로 거절합니다 (기존 캘리브레이션은 그대로).

#### ② 켰다 (게임 → 엔진)
`SHOW`(11-11)를 받아 점을 켜거나 끈 뒤 보냅니다. `step`은 받은 `SHOW`의 번호입니다.
```json
{"cmd":"MARKER","type":"SHOWN","session":7,"step":2}
{"cmd":"MARKER","type":"SHOWN","result":"OK","session":7,"step":2}
```

#### ③ 선택 (게임 → 엔진)
```json
{"cmd":"MARKER","type":"SAVE","session":7}
{"cmd":"MARKER","type":"RETRY","session":7}
{"cmd":"MARKER","type":"MANUAL","session":7}
{"cmd":"MARKER","type":"CANCEL","session":7}
```
| `type` | 하는 일 | 할 수 있는 때 |
|---|---|---|
| `SAVE` | 새 캘리브레이션을 저장하고 끝냄 | 성공 결과를 받은 뒤 |
| `RETRY` | 처음부터 다시 | 결과를 받은 뒤 (성공이어도 됨) |
| `MANUAL` | 수동으로 바꿔 처음부터 다시 | 결과를 받은 뒤 (성공이어도 됨) |
| `CANCEL` | 저장하지 않고 끝냄 | 언제든 |

응답 (모든 `MARKER` 명령이 같은 모양. `id`를 붙였으면 `id`도 돌아옵니다):
```json
{"cmd":"MARKER","type":"SAVE","result":"OK","session":7}
{"cmd":"MARKER","type":"SAVE","result":"NG","session":7,"reason":"bad_state"}
```
| NG `reason` | 뜻 |
|---|---|
| `no_session` | 진행 중인 마커 캘리브레이션이 없음 (시간 초과로 막 끝난 때도) |
| `not_owner` | 시작한 앱이 아님 |
| `bad_session` | `session` 번호가 다름 |
| `bad_step` | 지난 `SHOW`의 늦은 답이거나 번호가 틀림 |
| `bad_type` | 없는 `type` |
| `bad_state` | 지금 할 수 없는 선택 (예: 실패 결과 뒤 `SAVE`) |
| `no_ui` | 수동을 할 수 없음 |

저장하다 디스크 오류가 나면 `{"cmd":"ERROR","reason":"internal_error","received":"MARKER"}`가 옵니다. 기존 값은 그대로이고 `SAVE`를 다시 보낼 수 있습니다.

#### 시간 초과
모두 엔진이 재고, 넘으면 저장하지 않고 `END`를 보냅니다 (값은 엔진 설정 `marker.timeouts_s`).

| 기다리는 것 | 제한 | `END.reason` |
|---|---|---|
| `SHOW` 뒤 게임의 `SHOWN` | 3초 | `show_timeout` |
| `SHOWN` 뒤 화면 안정 | 0.5초 (고정 대기) | - |
| 한 단계의 사진 10장 모으기 | 5초 | `camera_lost` |
| 자동 찾기 전체 | 60초 | `auto_timeout` |
| 실패한 뒤 사람의 선택 | 60초 | `choice_timeout` |
| 수동에서 마지막 클릭 뒤 | 180초 | `manual_timeout` |
| 성공한 뒤 저장/취소 | 120초 | `confirm_timeout` |

---

## 11. 엔진 → 컨트롤 메시지 (이벤트)

### 11-1. HELLO: 접속 인사 (접속 직후 1번)
```json
{"cmd":"HELLO","version":"2.8","state":"READY","calibrated":true,"camera":"OK","profile":"빨강",
 "frame_w":1920,"frame_h":1080,
 "holes":[{"id":1,"x_mm":2166.3,"y_mm":142.2},{"id":2,"x_mm":2873.0,"y_mm":147.6}, "... 9개"],
 "auto":true,"start_zone":{"x_mm":375.2,"y_mm":956.4,"radius_mm":150.0},
 "mat_w_mm":4420,"mat_h_mm":1920,"sim":false,
 "calibration":{"valid":true,"corners":[[59,156],[1856,140],[1859,900],[90,943]],
                "frame_w":1920,"frame_h":1080,"matrix":[[2.3627,-0.0931,-124.88],[0.0213,2.3911,-374.27],[-0.0000196,-0.0000189,1.0]]}}
```
| 필드 | 뜻 | 앱이 할 일 |
|---|---|---|
| `version` | 프로토콜 버전 `"2.8"`. 앞자리가 바뀌면 호환 안 됨 | 앞자리 확인 |
| `state` | 지금 상태 (7절) | |
| `calibrated` | 쓸 수 있는 캘리브레이션이 있는지 | `false`면 엔진 화면에서 캘리브레이션 필요 |
| `camera` | `"OK"` / `"LOST"` | `LOST`면 카메라 확인 안내 |
| `profile` | 주 공 색 프로필 key | |
| `frame_w`, `frame_h` | 엔진 처리 화면 크기(픽셀). 아직 영상이 없으면 `null` | 참고 |
| `holes` | 홀컵 목록 `{id, x_mm, y_mm}` (번호 순). 캘리브레이션이 무효면 mm가 `null` | **게임 홀컵 위치로 사용** |
| `auto` | 자동 흐름 켜짐 | |
| `start_zone` | 시작 구역 `{x_mm, y_mm, radius_mm}` 또는 `null` | 게임 화면에 시작 위치 표시. `null`이면 "시작 위치 등록 필요" |
| `mat_w_mm`, `mat_h_mm` | 매트 크기 | **게임 그린 크기로 사용** |
| `sim` | 시뮬레이터 모드인지 | `true`면 "시뮬레이터" 표시 |
| `calibration` (2.7) | 캘리브레이션 좌표값 `{valid, corners, frame_w, frame_h, matrix}` (10-13 표) | 참고용 |

- `holes` (2.7): 직접 지정한 홀컵은 **엔진이 켜진 직후에 접속해도** 들어 있습니다. (2.6까지는 카메라 사진을 한 장 처리하기 전에 접속하면 `[]`)
- `frame_w`, `frame_h`는 엔진이 카메라 사진을 아직 못 받았으면 `null`입니다. 저장된 캘리브레이션의 화면 크기는 `calibration.frame_w/h`에 있습니다.
- 접속한 뒤에 배치가 바뀌면 `LAYOUT` 알림이 옵니다 (11-10). 다시 접속할 필요가 없습니다.

### 11-2. STATUS: 상태·실시간 좌표
```json
{"cmd":"STATUS","state":"TRACKING","calibrated":true,"camera":"OK","x":1532.4,"y":980.1,
 "t":1.24,"speed":850.3,"ts":1764563512345,"frame":4821}
```
- 언제: 상태가 바뀔 때 + `TRACKING` 중 초당 최대 30번 (`protocol.status_hz`).
- `x`, `y`: 공 위치(mm). 안 보이거나 매트 밖, **또는 공을 기다릴 때 시작 구역 밖**이면 `null`.
- `t`: 추적 시작 후 초 (`TRACKING`일 때만, 아니면 `null`). `speed`: mm/초 (`TRACKING`일 때만 있음).
- `ts`: 만든 시각(밀리초), `frame`: 엔진이 처리한 프레임 수 (지연·누락 확인용).
- 화면은 최신 값만 반영하세요 (매 메시지마다 다시 그릴 필요 없음).

### 11-3. INIT (event AUTO): 자동 흐름이 공을 준비함
```json
{"cmd":"INIT","event":"AUTO","x":375.6,"y":956.1}
```
- 공이 시작 구역에 놓여 준비됨. 바로 뒤에 `STATUS(ARMED)`. 게임은 "퍼팅하세요"를 표시하면 됩니다.

### 11-4. TRACK START: 추적 시작
```json
{"cmd":"TRACK","event":"START","ts":1764563512345}
```
- 퍼팅 1번에 1번. `ts`는 공이 마지막으로 가만히 있던 프레임의 시각.
- 자동 흐름에서는 공이 **시작 구역 원 밖으로 나가고 시작점에서 100mm 이상 움직였을 때** 보냅니다. 그래서 실제 출발보다 조금 늦게 옵니다
  (원 반경 150mm 가운데에서 치면 초속 2m는 약 0.08초, 초속 0.5m는 0.3초 이상). `ts`는 늦게 와도 **실제로 움직이기 시작한 시각**입니다.
- 시작 구역이 없거나, 자동 흐름 또는 `auto.confirm_outside_zone`을 끄면 예전처럼 움직이자마자 보냅니다.

### 11-5. TRACK LAUNCH: 출발 속도·방향
```json
{"cmd":"TRACK","event":"LAUNCH","speed":1520.3,"angle":1.8}
```
- 출발 후 약 0.12초 동안의 점으로 계산해 **1번** 보냅니다 (보통 출발 0.13~0.15초 뒤. 그때 아직 원 안이면 `TRACK START` 바로 뒤).
- 게임이 실제 매트보다 긴 가상 그린을 쓸 때, 이 값으로 바로 물리 계산을 시작할 수 있습니다.
- 아주 짧게 굴러 0.12초 전에 끝나면 `RESULT` 바로 앞에 보냅니다. 점이 모자라면 보내지 않습니다.
- **`LAUNCH` 뒤에 `TRACK CANCEL`이 올 수 있습니다. 점수는 반드시 `RESULT`로 매기세요.**

### 11-6. TRACK CANCEL: 퍼팅이 아니었음
```json
{"cmd":"TRACK","event":"CANCEL","reason":"READDRESS"}
```
- 퍼터로 공 자리를 살짝 고친 것 (`auto.confirm_outside_zone`을 끈 경우에만 옵니다. 켜져 있으면 `TRACK START`부터 보내지 않습니다). 이 추적의 `RESULT`는 오지 않습니다. 게임은 진행 중 표시를 지우면 됩니다.

```json
{"cmd":"TRACK","event":"CANCEL","reason":"FALSE_START"}
```
- (엔진 41단계) **가짜 출발**: 공은 시작점에 그대로 있는데 퍼터·신발 같은 다른 물체를 공으로 보고 추적을 시작했던 것.
  이 추적의 `RESULT`도 오지 않고, 엔진은 같은 자리에서 다시 `ARMED`가 됩니다. 처리 방법은 `READDRESS`와 같습니다.

```json
{"cmd":"TRACK","event":"CANCEL","reason":"SHORT_TRACK"}
```
- **짧은 궤적**: 기록된 점이 4개 이하라 믿을 수 없는 추적이었던 것. `RESULT`가 오지 않고 저장도 안 됩니다. 처리 방법은 `READDRESS`와 같습니다.
  - 자동 흐름이면 `READY`로 가고, 공이 시작 구역에 있으면 다시 `ARMED`가 됩니다. 자동 흐름을 끈 경우에는 시작점이 남아 있어 `ADD`만 다시 보내면 됩니다.
  - `GET_RESULT`는 그 앞 퍼팅의 결과를 돌려줍니다.
- `reason`은 앞으로 늘어날 수 있습니다. 모르는 값이 와도 **`CANCEL`이면 진행 중 표시를 지우면** 됩니다.

### 11-7. RESULT: 결과
```json
{"cmd":"RESULT","reason":"HOLE_IN","hole":3,"ts":1764563514001,
 "start":[375.6,956.1],"stop":[3582.0,158.2],
 "distance_mm":3310.4,"duration":2.4,"avg_speed":1379.3,"max_speed":2850.1,"straightness":0.97,
 "launch_speed":2810.4,"launch_angle":-14.2,
 "fields":["x","y","t","dist","speed"],
 "points":[[375.6,956.1,0.0,0.0,0.0],[430.2,942.0,0.05,56.4,1128.0], "..."]}
```
| 필드 | 뜻 |
|---|---|
| `reason` | `STOP`(멈춤) / `LOST`(매트 밖으로 나감) / `HOLE_IN`(홀인) |
| `hole` | `HOLE_IN`이면 홀 번호 (`HELLO.holes`의 `id`), 아니면 `null` |
| `start`, `stop` | 출발·끝 위치 [x, y] mm. 홀인이면 `stop`은 컵 중심 |
| `distance_mm` | 굴러간 거리 (누적) |
| `duration` | 걸린 시간(초) |
| `avg_speed`, `max_speed` | 평균·최고 속도 (mm/초) |
| `straightness` | 0~1, 1이면 완전한 직선 |
| `launch_speed`, `launch_angle` | 출발 속도·방향 (`TRACK LAUNCH`와 같은 값, 없으면 `null`) |
| `points` | 궤적 점. 점 하나 = `fields` 순서 `[x, y, t, dist, speed]` (위치 mm, 경과 초, 누적 거리 mm, 순간 속도 mm/초) |

- 순서: `STATUS(FINISHED)` → `RESULT`.
- 홀인 판정: 컵 중심 60mm 안에서 공이 사라지고 0.5초 동안 다시 안 보이면 `HOLE_IN`. 컵 테두리에 붙어 멈추면 `STOP`.
- 통계를 못 구하면(점 2개 미만) 요약값이 `null`. 엔진 설정 `protocol.result_points`가 `false`면 `fields`/`points`가 없습니다.

### 11-8. CAMERA: 카메라 상태 변화
```json
{"cmd":"CAMERA","event":"LOST"}
{"cmd":"CAMERA","event":"OK"}
```
- 바뀐 순간에만 1번. 끊기면 엔진이 1초마다 다시 연결을 시도합니다 (앱이 할 일 없음).
- 추적 중 2초 넘게 끊기면 `RESULT`(`LOST`)로 끝납니다. 끊긴 동안 `ALIGN`(자동)·`INIT`은 실패합니다.

### 11-9. ADDR IN / OUT: 어드레스 진입·이탈
```json
{"cmd":"ADDR","event":"IN"}
{"cmd":"ADDR","event":"OUT"}
```
- `SET_ADDR`를 보냈을 때만. 공이 반경 안으로 들어오면 `IN`, 반경의 1.2배 밖으로 나가면 `OUT`.

### 11-10. LAYOUT CHANGED: 배치·캘리브레이션이 바뀜 (2.7)
```json
{"cmd":"LAYOUT","event":"CHANGED","mat_w_mm":4420,"mat_h_mm":1920,
 "start_zone":{"x_mm":375.2,"y_mm":956.4,"radius_mm":150.0},
 "holes":[{"id":1,"x_mm":2166.3,"y_mm":142.2}, "..."],
 "calibration":{"valid":true,"corners":[[59,156],[1856,140],[1859,900],[90,943]],"frame_w":1920,"frame_h":1080,"matrix":[["..."]]}}
```
- 필드는 `LAYOUT` 응답(10-13)과 같고, `result` 대신 `"event":"CHANGED"`가 붙습니다. 접속한 **모든** 앱에 갑니다.
- 보내는 때 (바뀐 것이 있을 때만, 같은 값이면 안 보냄):
  - 엔진 화면 "홀컵 지정" → "적용", "시작 위치 등록" → "적용", 시작 구역 지름 변경
  - "화면 180도 회전" (시작 구역·홀컵·모서리가 모두 옮겨짐)
  - 캘리브레이션 다시 하기, 앱의 `ALIGN` 성공 (모서리·매트 크기 변경), 캘리브레이션이 무효가 됨 (`valid:false`)
- 앱은 받은 값으로 게임 화면의 그린·홀컵·시작 위치를 다시 그리면 됩니다.

### 11-11. MARKER: 마커 캘리브레이션 진행 (2.8)
**시작한 앱에만** 갑니다. 명령의 응답에는 `result`와 `type`이, 이 이벤트에는 `event`가 있습니다. (`RESULT`에는 `event`와 `result`가 둘 다 있으니 `event`가 있는지부터 보세요.)

**SHOW: 이 점들만 켜라** (`on`이 `[]`이면 모두 끄기)
```json
{"cmd":"MARKER","event":"SHOW","session":7,"step":2,"on":[1],"timeout_ms":3000}
```

**RESULT: 찾은 결과.** 성공이어도 아직 저장하지 않았고, `timeout_ms` 동안 확인을 기다립니다.
```json
{"cmd":"MARKER","event":"RESULT","session":7,"result":"OK","mode":"auto",
 "markers":[{"no":1,"result":"OK","x_px":1694.3,"y_px":864.5},{"no":2,"result":"OK","x_px":307.5,"y_px":881.7},
            {"no":3,"result":"OK","x_px":329.3,"y_px":266.6},{"no":4,"result":"OK","x_px":1683.5,"y_px":249.4}],
 "corners":[[182.0,213.0],[1832.0,192.0],[1849.0,921.0],[152.0,942.0]],
 "warnings":[],"timeout_ms":120000}
```
실패하면 `reason`이 있고 `corners`가 없습니다.
```json
{"cmd":"MARKER","event":"RESULT","session":7,"result":"NG","mode":"auto","reason":"marker_not_found",
 "markers":[{"no":1,"result":"OK","x_px":1694.3,"y_px":864.5},{"no":2,"result":"OK","x_px":307.5,"y_px":881.7},
            {"no":3,"result":"NG","reason":"not_found"},{"no":4,"result":"OK","x_px":1683.5,"y_px":249.4}],
 "warnings":[],"timeout_ms":60000}
```
| 실패 `reason` | 뜻 |
|---|---|
| `marker_not_found` | 못 찾은 점이 있음. 점마다 이유: `not_found`(밝아진 곳 없음), `ambiguous`(여러 곳이 밝아짐), `bad_size`(크기가 다름) |
| `rotated_180` | 게임이 보낸 mm가 실제 점의 자리와 180도 반대 |
| `mirrored` | 좌우 또는 상하가 뒤집힘 |
| `bad_corners` | 계산한 매트가 올바른 사각형이 아님 |
| `corners_out_of_frame` | 계산한 매트 끝이 카메라 화면 밖 |

| 경고 `warnings` (저장은 가능) | 뜻 |
|---|---|
| `dot_not_round` | 점이 둥글지 않음 |
| `dot_size_mismatch` | 네 점의 크기가 mm로 서로 맞지 않음 |
| `aspect_mismatch` | 매트의 가로세로 비율이 다름 |
| `click_used` | 수동에서 흰 점을 못 찾아 클릭한 위치를 씀 |

**END: 끝.** 받으면 무조건 원래 화면으로 돌아갑니다.
```json
{"cmd":"MARKER","event":"END","session":7,"saved":true,"by":"game","reason":null}
{"cmd":"MARKER","event":"END","session":7,"saved":false,"by":"engine","reason":"show_timeout"}
```
- `by`: `game`(게임이 보낸 명령), `user`(엔진 화면 버튼), `engine`(시간 초과·오류)
- `reason`: `cancelled`, 시간 초과 이름(10-14), `camera_lost`, `processing_changed`(도중에 회전·렌즈·해상도·매트 설정을 바꿈)
- 시작한 앱의 연결이 끊기면 엔진이 바로 취소합니다. 다시 접속했을 때는 처음부터 시작하세요.

---

## 12. 시뮬레이터 모드

카메라·매트 없이 게임을 개발·시험하는 모드입니다. `run_sim.bat`(exe 폴더에도 있음) 또는 `python main.py --ui --sim`으로 켭니다.
- 받는 메시지는 **진짜 모드와 형식이 완전히 같습니다.** `HELLO.sim`이 `true`이고 아래 명령을 쓸 수 있다는 것만 다릅니다.
- 가상 매트: 엔진 매트 크기, 홀컵 3개(오른쪽 끝), 시작 구역 (340, 500)mm. 결과 2초 뒤 공이 자동으로 다시 놓입니다.

### SIM_PUTT: 가상 퍼팅
```json
→ {"cmd":"SIM_PUTT","speed":1500,"angle":2.0}
→ {"cmd":"SIM_PUTT","outcome":"HOLE_IN","hole":2}
← {"cmd":"SIM_PUTT","result":"OK","speed":1886.1,"angle":-0.23,"outcome":"HOLE_IN","hole":2,"pending":false}
```
| 필드 | 뜻 |
|---|---|
| `speed`, `angle` | 출발 속도(mm/초)·방향(도)을 직접 지정 (`outcome`이 없으면 둘 다 필요) |
| `outcome` | 결과를 지정하면 엔진이 속도·방향을 계산: `HOLE_IN` / `STOP` / `LOST` / `CANCEL`(30~60mm만 움직임. 원 안이라 아무 신호도 오지 않음) |
| `hole` | `HOLE_IN`일 때 컵 번호 (없으면 무작위) |
| `occlude` | `true`면 굴러가는 중 잠깐 공이 안 보임 (`x`/`y` `null` 시험) |
| `camera_drop` | `true`면 굴러가는 중 `CAMERA LOST` → `OK` 흉내 |

- 공이 준비 안 됐으면 먼저 놓고 준비되는 순간 칩니다 (`pending: true`).
- NG: `not_sim`(진짜 모드), `busy`(굴러가는 중), `bad_value`, `bad_outcome`, `bad_hole`, `bad_option`

### SIM_PLACE / SIM_REMOVE
```json
→ {"cmd":"SIM_PLACE"}     ← {"cmd":"SIM_PLACE","result":"OK","x":340.0,"y":500.0}
→ {"cmd":"SIM_REMOVE"}    ← {"cmd":"SIM_REMOVE","result":"OK"}
```
- 공 놓기(시작 구역 또는 `SET_ADDR` 위치) / 공 치우기. 굴러가는 중이면 `busy`.

### 마커 캘리브레이션 시험 (2.8)
시뮬레이터에서도 마커 캘리브레이션(10-14)을 처음부터 끝까지 할 수 있습니다. 게임이 `SHOWN`을 보내면, 켰다고 답한 점이 가상 매트의 그 자리에 비친 것으로 봅니다. **게임에 시뮬레이터용 코드를 따로 넣을 필요가 없습니다.**
- 공이 놓여 있으면(`ARMED`) 현장과 똑같이 `bad_state`로 거절됩니다. `SIM_REMOVE`로 공을 치우고 시작하세요.
- 고장을 흉내 내려면 시작하기 전에 `SIM_MARKERS`를 보냅니다. 마커 캘리브레이션이 한 번 끝나면 저절로 풀립니다.
```json
→ {"cmd":"SIM_MARKERS","skip":[3]}         3번 점이 안 켜짐
→ {"cmd":"SIM_MARKERS","rotated":true}     점이 게임이 보낸 mm의 180도 반대 자리에 비침 (게임이 틀린 mm를 보낸 것과 같음)
→ {"cmd":"SIM_MARKERS"}                    정상으로 되돌림
← {"cmd":"SIM_MARKERS","result":"OK","skip":[3],"rotated":false}
```
- NG: `not_sim`, `bad_value`

---

## 13. 오류 응답과 NG 이유 전체 표

### 13-1. ERROR (명령 자체가 잘못됨)
| 메시지 | 뜻 |
|---|---|
| `{"cmd":"ERROR","reason":"bad_json"}` | JSON이 아닌 줄을 보냄 (따옴표·중괄호·줄바꿈 확인) |
| `{"cmd":"ERROR","reason":"unknown_cmd","received":"FOO"}` | 없는 명령 이름 (대문자·철자 확인) |
| `{"cmd":"ERROR","reason":"internal_error","received":"ALIGN"}` | 엔진 내부 오류. 엔진은 계속 동작. `logs/engine.log`를 엔진 담당자에게 |

### 13-2. NG 이유 코드
| reason | 나오는 명령 | 뜻 | 할 일 |
|---|---|---|---|
| `bad_state` | 대부분 | 지금 상태에서 할 수 없음 (예: 추적 중 ALIGN, INIT 없이 ADD) | `STATUS`로 상태 확인 후 순서대로 |
| `bad_type` | ALIGN, INIT, ADD, MARKER | `type` 값이 틀림 | `REQ`/`BALL` 또는 생략 (MARKER는 10-14) |
| `bad_option` | ALIGN, SIM_PUTT | 옵션 조합·값이 틀림 | `use_saved`는 true/false, `corners`와 함께 쓰지 않기 |
| `bad_size` | ALIGN | 매트 크기 값이 이상함 | 크기를 빼고 보내기 |
| `not_calibrated` | ALIGN(use_saved), INIT, SAVE | 쓸 수 있는 캘리브레이션이 없음 (처리 조건이 바뀐 경우 포함) | 엔진 화면에서 캘리브레이션 |
| `no_frame` | ALIGN(자동) | 카메라 영상 없음 | 카메라 확인 |
| `mat_not_found` | ALIGN(자동) | 매트를 못 찾음 | `use_saved` 사용 |
| `bad_corners` | ALIGN(corners) | 4점이 아님/사각형 아님/순서 틀림 | `use_saved` 사용 |
| `corners_out_of_frame` | ALIGN(corners) | 점이 화면 밖 (회전·해상도 변경 후 예전 값) | `use_saved` 사용 |
| `bad_value` | SET_ADDR, PROFILE, AUTO, SIM_PUTT | 숫자·값 형식이 틀림 | 값 확인 |
| `out_of_range` | SET_ADDR | 좌표가 매트(0~4420, 0~1920) 밖 | `HELLO.mat_w_mm/h_mm` 기준으로 |
| `no_ball` | INIT | 공이 안 보이거나 매트 밖 | 공을 시작 구역에 놓고 다시 |
| `no_trajectory` | SAVE | 궤적 점이 2개 미만 | |
| `no_result` | GET_RESULT | 아직 결과 없음 | |
| `unknown_profile` | PROFILE | 없는 프로필 key | `PROFILE`로 목록 확인 |
| `not_sim`, `busy`, `bad_outcome`, `bad_hole` | SIM_* | 12절 | |
| `busy`, `bad_markers`, `no_ui`, `no_session`, `not_owner`, `bad_session`, `bad_step` | ALIGN(MARKERS), MARKER | 마커 캘리브레이션 (2.8) | 10-14절 표 |

---

## 14. 시험 도구 (test_client.py)

앱 없이 엔진과 통신해 보는 도구입니다. 엔진 PC(개발 폴더)에서 실행합니다.

```
:: 같은 PC의 엔진에 접속 (직접 입력 모드)
venv\Scripts\python.exe tools\test_client.py

:: 다른 PC의 엔진에 접속
venv\Scripts\python.exe tools\test_client.py 192.168.0.10 9000

:: 파일에 적힌 명령을 차례로 보내기
venv\Scripts\python.exe tools\test_client.py --script tools\scenario_putt.jsonl
```
- 직접 입력 모드: JSON 한 줄을 치고 Enter. 예) `{"cmd":"PING"}`, `{"cmd":"STATUS"}`, `{"cmd":"ALIGN","use_saved":true}`
- `<-` 는 엔진이 보낸 것, `->` 는 내가 보낸 것. 종료는 Ctrl+C.

### 마커 캘리브레이션용 가짜 게임 (fake_marker_game.py, 2.8)
게임 대신 10-14절의 대화를 처음부터 끝까지 합니다. **게임에 통신을 붙일 때 본보기로 쓰세요.** `run_sim.bat`을 켠 뒤 실행합니다.
```
venv\Scripts\python.exe tools\fake_marker_game.py                 정상 (결과를 보고 저장할지 물어봄)
venv\Scripts\python.exe tools\fake_marker_game.py --skip 3        3번 점이 안 켜짐
venv\Scripts\python.exe tools\fake_marker_game.py --no-answer 4   4번째 SHOW부터 답하지 않음
venv\Scripts\python.exe tools\fake_marker_game.py --disconnect 4  4번째 SHOW에서 연결을 끊음
venv\Scripts\python.exe tools\fake_marker_game.py --wrong-mm      180도 반대인 mm를 보냄
```
끝나면 캘리브레이션이 바뀌었는지, 시작 전과 똑같은지 알려 줍니다.

**연결 확인 순서 (5분)**
1. 엔진 켜기 (`run_ui.bat`) → 화면 위쪽에 포트 문제 표시가 없는지
2. `test_client.py` 실행 → `HELLO` 확인: `calibrated:true`, `start_zone`이 있음, `mat_w_mm:4420`
3. `{"cmd":"ALIGN","use_saved":true}` → `result:"OK"`
4. 공을 시작 구역 원에 놓기 → `INIT` AUTO, `STATUS(ARMED)`
5. 퍼팅 → `TRACK START` … `RESULT`
6. 여기까지 되면 **엔진은 정상**입니다. 앱에서 안 되면 앱이 보내는 명령(1-2절 표)을 확인하세요.

---

## 15. 연동 예제 (Dart)

> 참고용 예시입니다 (엔진 개발 환경에 Dart가 없어 직접 실행해 보지는 못했습니다. 프로토콜 자체는 엔진 쪽에서 실제 TCP로 시험했습니다).
> **지금 현장 권장 방식**(1-3절)으로 썼습니다: `ALIGN use_saved`만 보내고, 나머지는 이벤트를 받기만 합니다.

```dart
import 'dart:async';
import 'dart:convert';
import 'dart:io';

/// 비전 엔진과 통신하는 클라이언트.
/// - request(): 명령을 보내고, 같은 id의 응답이 올 때까지 기다린다.
/// - events: 엔진이 먼저 보내는 메시지(HELLO, STATUS, TRACK, RESULT ...)
class VisionClient {
  Socket? _socket;
  int _nextId = 1;
  final _pending = <int, Completer<Map<String, dynamic>>>{};
  final _events = StreamController<Map<String, dynamic>>.broadcast();

  Stream<Map<String, dynamic>> get events => _events.stream;

  Future<void> connect(String host, {int port = 9000}) async {
    final socket = await Socket.connect(host, port, timeout: const Duration(seconds: 5));
    socket.setOption(SocketOption.tcpNoDelay, true);
    _socket = socket;
    socket
        .cast<List<int>>()
        .transform(utf8.decoder)
        .transform(const LineSplitter()) // 줄 단위로 잘라 준다 (쪼개져 온 데이터도 처리)
        .listen(_onLine, onDone: _onClosed, onError: (_) => _onClosed());
  }

  void _onLine(String line) {
    final Map<String, dynamic> message;
    try {
      message = jsonDecode(line) as Map<String, dynamic>;
    } catch (_) {
      return; // 규격에 없는 줄은 무시
    }
    final id = message['id'];
    final waiting = id is int ? _pending.remove(id) : null;
    if (waiting != null) {
      waiting.complete(message); // 내가 보낸 명령의 응답
    } else {
      _events.add(message); // 엔진이 먼저 보낸 이벤트
    }
  }

  void _onClosed() {
    _socket = null;
    for (final c in _pending.values) {
      c.completeError(const SocketException('엔진과 연결이 끊어졌습니다'));
    }
    _pending.clear();
    _events.add({'cmd': 'DISCONNECTED'}); // 엔진 메시지가 아니라 이 클라이언트가 만든 알림
  }

  /// 명령을 보내고 응답을 기다린다. 5초 안에 응답이 없으면 TimeoutException.
  Future<Map<String, dynamic>> request(Map<String, dynamic> command,
      {Duration timeout = const Duration(seconds: 5)}) {
    final socket = _socket;
    if (socket == null) {
      return Future.error(const SocketException('엔진에 연결되어 있지 않습니다'));
    }
    final id = _nextId++;
    final completer = Completer<Map<String, dynamic>>();
    _pending[id] = completer;
    socket.write('${jsonEncode({...command, 'id': id})}\n');
    return completer.future.timeout(timeout, onTimeout: () {
      _pending.remove(id);
      throw TimeoutException('${command['cmd']} 응답 없음');
    });
  }

  Future<void> close() async => _socket?.destroy();
}

// ---- 사용 예 (지금 현장: 자동 흐름) ----
Future<void> main() async {
  final client = VisionClient();
  final hello = Completer<Map<String, dynamic>>();

  client.events.listen((m) {
    switch (m['cmd']) {
      case 'HELLO':
        if (!hello.isCompleted) hello.complete(m);
      case 'INIT': // event AUTO: 공 준비됨
        if (m['event'] == 'AUTO') print('공 준비 완료 - 퍼팅하세요');
      case 'TRACK':
        if (m['event'] == 'START') print('추적 시작');
        if (m['event'] == 'LAUNCH') print('출발 ${m['speed']}mm/s, ${m['angle']}도');
        if (m['event'] == 'CANCEL') print('퍼팅 취소 (${m['reason']})'); // READDRESS / FALSE_START
      case 'STATUS': // x, y는 null일 수 있음
        if (m['state'] == 'TRACKING') print('공 x=${m['x']} y=${m['y']}');
      case 'RESULT':
        if (m['reason'] == 'HOLE_IN') print('${m['hole']}번 홀인!');
        print('거리 ${m['distance_mm']}mm');
      case 'LAYOUT': // 2.7: 엔진에서 홀컵·시작 구역·캘리브레이션을 바꿈 -> 다시 그리기
        if (m['event'] == 'CHANGED') print('배치 바뀜: 홀컵 ${(m['holes'] as List).length}개, 시작 구역 ${m['start_zone']}');
      case 'DISCONNECTED':
        print('연결 끊김 - 다시 접속하세요');
    }
  });

  await client.connect('192.168.0.10'); // 엔진 PC의 IP

  // 1) HELLO 확인: 매트 크기·홀컵·시작 구역은 여기서 받는다 (앱에 고정해 두지 않음)
  final h = await hello.future.timeout(const Duration(seconds: 5));
  if (h['calibrated'] != true) {
    print('엔진 캘리브레이션 필요 (엔진 화면에서)');
    return;
  }
  if (h['start_zone'] == null) {
    print('엔진에서 "시작 위치 등록" 필요');
    return;
  }
  final matW = h['mat_w_mm'], matH = h['mat_h_mm'];
  final holes = h['holes'] as List; // [{id, x_mm, y_mm}, ...]
  print('매트 ${matW}x$matH mm, 홀컵 ${holes.length}개');

  // 2) 저장된 캘리브레이션 사용 (corners, width_mm, height_mm는 보내지 않음)
  final align = await client.request({'cmd': 'ALIGN', 'use_saved': true});
  if (align['result'] != 'OK') {
    print('ALIGN 실패: ${align['reason']}');
    return;
  }

  // 3) SET_ADDR는 보내지 않는다. 이제 이벤트를 받기만 하면 된다.
}
```

**앱 개발 체크리스트**
- [ ] 엔진 IP·포트를 앱 설정 화면에서 바꿀 수 있게 (하드코딩 금지)
- [ ] 매트 크기·홀컵·시작 구역은 `HELLO`에서 받기 (앱에 저장한 예전 값 지우기)
- [ ] `LAYOUT` `event:"CHANGED"`를 받으면 화면 다시 그리기 (2.7)
- [ ] 마커 캘리브레이션(2.8)을 만들면 10-14절의 "게임이 꼭 지킬 것" 6가지 확인
- [ ] `ALIGN`은 `use_saved:true`만 (예전 `corners`, `width_mm`/`height_mm` 보내지 않기)
- [ ] `SET_ADDR` 보내지 않기 (보내려면 `HELLO.start_zone` 값 그대로)
- [ ] `x`/`y`가 `null`인 경우 처리
- [ ] 점수는 `RESULT`로만 (`LAUNCH` 뒤 `CANCEL` 가능)
- [ ] `DISCONNECTED`면 몇 초 뒤 다시 접속, 다시 접속하면 `GET_RESULT`

---

## 16. 엔진 쪽 설정과 로그

### 16-1. `config/settings.json`의 `protocol` (엔진 담당자가 조정)
| 키 | 기본값 | 뜻 |
|---|---|---|
| `enabled` | `true` | 통신 서버를 열지 |
| `port` | `9000` | 접속 포트 |
| `status_hz` | `30` | 추적 중 `STATUS` 초당 최대 횟수 |
| `addr_radius_mm` | `100` | `SET_ADDR` 기본 반경 (ADDR IN/OUT 판정) |
| `result_points` | `true` | `RESULT`에 궤적 점 포함 |
| `launch_window_s` | `0.12` | `TRACK LAUNCH` 계산 시간(초) |

통신과 관련된 다른 설정: `camera.rotate`(화면 회전 0/180), `calibration.mat_width_mm`/`mat_height_mm`(매트 크기), `auto.start_zone`(시작 구역), `auto.start_zone_radius_mm`(시작 구역 반경), `hole.positions_mm`(홀컵). 자세한 설명은 `config/settings.md`.

> exe는 **exe 폴더의 `config\settings.json`** 을 씁니다 (`exe파일설명.md`).

### 16-2. 엔진 로그에서 통신 확인하기
엔진 로그 `logs\engine.log` (exe는 exe 폴더의 `logs\engine.log`)에서 찾을 줄:

| 로그 줄 | 뜻 |
|---|---|
| `엔진 시작 - 통신 대기 중 (TCP 포트 9000)` | 포트가 열림 (정상) |
| `엔진 시작 실패 - 통신 포트 9000을(를) 열 수 없습니다` | 포트를 다른 프로그램이 쓰는 중. 뒤에 `다른 비전엔진이 이미 실행 중` 또는 `다른 프로그램이 이 포트를 쓰고 있습니다`가 붙음 |
| `컨트롤 접속: 192.168.0.20:51234 (현재 1대)` | 앱이 접속함 |
| `컨트롤 접속 끊김: ...` | 앱 연결이 끊김 |
| `명령 수신: ALIGN (id=1)` | 앱이 보낸 명령을 받음 (`STATUS`·`PING`은 너무 잦아서 남기지 않음). **앱이 무엇을 보내는지 여기서 확인** |
| `명령 거절: ALIGN -> NG (bad_corners)` | 앱이 보낸 명령이 거절됨 (13절) |
| `자동 흐름: 앱의 ALIGN이 끝나 바로 준비 상태(READY)로 갑니다` | 2.7: 앱의 ALIGN 뒤 자동 흐름 계속 |
| `마커 캘리브레이션 시작 (자동, 세션 7)` / `마커 캘리브레이션 끝 (세션 7): ...` | 2.8: 시작과 끝난 이유. 그 사이에 켜 달라고 한 점, 찾은 점의 자세한 값이 남음. 앱이 끊겨서 끝났으면 `client_disconnected` |
| `마커: 1번 점이 9번 홀컵과 겹칩니다 (중심 거리 39mm) ...` | 2.8: 게임이 보낸 점이 등록된 홀컵과 겹치거나 가까움. 점 위치를 옮겨야 함 |
| `배치 바뀜 -> 앱에 LAYOUT 알림 (...)` | 2.7: 홀컵·시작 구역·캘리브레이션이 바뀌어 앱에 알림 |
| `알 수 없는 명령: 'FOO'` / `JSON이 아닌 입력을 받음` | 앱이 형식이 틀린 메시지를 보냄 |
| `상태 요약 - ... 접속 1대, 상태 READY ...` | 10초마다. 접속 수와 상태 |

---

## 17. 변경 이력 · 초기 손그림 규격 대응표

### 17-1. 변경 이력
| 버전/단계 | 바뀐 것 |
|---|---|
| 2.3 | `HELLO`에 `frame_w`/`frame_h`, `ALIGN corners`는 처리 화면 기준 |
| 2.4 | `HELLO.holes`, `RESULT.reason` `HOLE_IN` + `hole` |
| 2.5 | 자동 흐름(`AUTO`, `INIT` event AUTO, `TRACK CANCEL`), `HELLO.auto`/`start_zone` |
| 2.6 | `HELLO.mat_w_mm`/`mat_h_mm`/`sim`, `TRACK LAUNCH`, `RESULT.launch_speed`/`launch_angle`, 시뮬레이터 명령 |
| 엔진 29~31단계 (2.6 그대로) | 새 카메라 1920×1080, 매트 **4420×1920**, **화면 180도 회전**(좌표가 회전된 화면 기준), 홀컵 직접 지정 9개 |
| 엔진 35단계 (2.6 그대로) | 등록된 여러 색 공을 함께 인식 |
| 엔진 39단계 (2.6 그대로) | 공을 기다릴 때 **시작 구역 원 안의 공만** 검출, 시작 구역이 없으면 찾지 않음 |
| **2.7** (엔진 40단계) | `LAYOUT` 명령·`LAYOUT CHANGED` 알림, `HELLO.calibration`(캘리브레이션 좌표), `HELLO.holes`가 엔진 켠 직후에도 들어 있음, 자동 흐름에서 `ALIGN` 뒤 바로 `READY`(버그 수정) |
| 엔진 41단계 (2.7 그대로) | `TRACK CANCEL`의 `reason`에 `FALSE_START`(가짜 출발) 추가 - 공이 그대로 있는데 다른 물체를 쫓던 추적은 `RESULT` 없이 취소 |
| 2026-12-24 수정 (2.7 그대로) | `TRACK CANCEL`의 `reason`에 `SHORT_TRACK`(짧은 궤적) 추가, 포트를 못 열면 화면 모드도 종료 |
| 2026-12-24 수정 2 (2.7 그대로) | 자동 흐름의 `TRACK START`는 공이 시작 구역 원 밖으로 나가 퍼팅으로 확정될 때 보냄. 원 안에서 조금 움직인 것은 `TRACK START`·`CANCEL` 모두 없음 |
| **2.8** (2026-12-24) | 흰 점(마커) 캘리브레이션: `ALIGN` `type:"MARKERS"`, `MARKER` 명령·이벤트 (10-14, 11-11). `LAYOUT`·`HELLO`의 `calibration.corners`는 소수 모서리를 정수로 반올림해 보냄. 기존 `ALIGN`은 그대로. 시뮬레이터 명령 `SIM_MARKERS` |

### 17-2. 초기 손그림 규격과의 대응
| 손그림 (앱 → 엔진) | JSON | 손그림 (엔진 → 앱) | JSON |
|---|---|---|---|
| `ALIGN REQ` | `{"cmd":"ALIGN","type":"REQ"}` | `ALIGN OK` | `{"cmd":"ALIGN","result":"OK"}` |
| `SET ADDR 1000,2000` | `{"cmd":"SET_ADDR","x":1000,"y":2000}` | `ADDR OK` | `{"cmd":"ADDR","result":"OK"}` |
| (엔진이 먼저) | | `ADDR IN` / `ADDR OUT` | `{"cmd":"ADDR","event":"IN"}` / `"OUT"` |
| `INIT BALL` | `{"cmd":"INIT","type":"BALL"}` | `INIT OK` | `{"cmd":"INIT","result":"OK","x":..,"y":..}` |
| `ADD BALL` | `{"cmd":"ADD","type":"BALL"}` | `ADD OK` | `{"cmd":"ADD","result":"OK"}` |
| `STATUS` | `{"cmd":"STATUS"}` | `STATUS` + `(x, y)` | `{"cmd":"STATUS","state":..,"x":..,"y":..}` |

손그림에 없던 것: `ABORT`, `RESET`, `SAVE`, `PROFILE`, `AUTO`, `GET_RESULT`, `PING`, `HELLO`, `TRACK`, `RESULT`, `CAMERA`, 요청 `id`, 시뮬레이터 명령.
