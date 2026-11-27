@echo off
chcp 65001 >nul
rem 36단계: 개발 폴더(VS Code, run_ui.bat)에서 맞춘 설정을 exe(dist 폴더)에도 똑같이 적용한다.
rem exe는 자기 옆의 dist\config\settings.json을 따로 쓰기 때문에, 이 파일을 더블클릭해서 복사한다.
rem 캘리브레이션, 렌즈 보정, 화면 회전, 홀컵, 시작 구역, 공 색(검출 프로필), 고정 물체가 모두 이 파일에 들어 있다.
rem exe 쪽 예전 설정은 dist\config\settings.backup_날짜_시간.json으로 백업해 둔다.
cd /d "%~dp0"

if not exist "config\settings.json" (
    echo [오류] config\settings.json 이 없습니다. 먼저 run_ui.bat 으로 한 번 실행해 설정을 만드세요.
    pause
    exit /b 1
)

echo 개발 폴더의 설정을 exe(dist) 쪽으로 복사합니다.
echo 볼트래커(exe와 VS Code/run_ui.bat 실행 창)를 모두 끈 뒤 진행하세요.
echo   - 켜져 있으면, 끌 때 프로그램이 자기 설정을 다시 저장해서 복사한 값이 덮어써질 수 있습니다.
echo.
pause

if not exist "dist\config" mkdir "dist\config"

rem 백업 파일 이름에 쓸 날짜_시간 (예: 20261127_1819)
for /f %%t in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd_HHmm"') do set STAMP=%%t

if exist "dist\config\settings.json" (
    copy /y "dist\config\settings.json" "dist\config\settings.backup_%STAMP%.json" >nul
    echo exe 쪽 예전 설정 백업: dist\config\settings.backup_%STAMP%.json
)

copy /y "config\settings.json" "dist\config\settings.json" >nul
if errorlevel 1 (
    echo [오류] 복사하지 못했습니다.
    pause
    exit /b 1
)

echo.
echo 완료: dist\config\settings.json 이 개발 폴더의 설정과 같아졌습니다.
echo dist\run_ui.bat 으로 exe를 켜서 확인하세요.
pause
