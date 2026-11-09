@echo off
rem Put this file NEXT TO the exe. Starts the exe in SIMULATOR mode (no camera, virtual putts) WITH the window.
rem It runs the first .exe in this folder with --ui --sim (so the Korean exe name does not have to be typed here).
cd /d "%~dp0"
for %%f in (*.exe) do (
    start "" "%%f" --ui --sim
    goto :eof
)
echo No .exe file found next to this file.
pause
