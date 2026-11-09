@echo off
rem Start the vision engine in SIMULATOR mode (no camera, virtual putts) WITH the window.
rem For game development PCs. The site settings file config\settings.json is NOT changed
rem (the simulator uses config\settings.sim.json and data\results_sim.db).
cd /d "%~dp0"
call venv\Scripts\activate.bat
python main.py --ui --sim
if errorlevel 1 (
    echo.
    echo The program stopped with an error. See logs\engine.log
    pause
)
