@echo off
rem Put this file NEXT TO the exe. Starts the exe WITH the window (camera mode).
rem Double-clicking the exe itself starts the engine WITHOUT a window (for the control program).
rem It runs the first .exe in this folder with --ui (so the Korean exe name does not have to be typed here).
cd /d "%~dp0"
for %%f in (*.exe) do (
    start "" "%%f" --ui
    goto :eof
)
echo No .exe file found next to this file.
pause
