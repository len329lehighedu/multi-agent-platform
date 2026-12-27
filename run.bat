@echo off
rem Start the platform: double-click this file, or type run.bat (options go through: run.bat --check)
cd /d "%~dp0"
where py >nul 2>nul && (py -3 run.py %*) || (python run.py %*)
if "%~1"=="" pause
