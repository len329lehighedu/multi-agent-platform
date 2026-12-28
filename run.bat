@echo off
rem Start the platform: double-click this file, or type run.bat (options go through: run.bat --check)
cd /d "%~dp0"
set "MF_PYTHON=python"
py -3 -c "" >nul 2>nul && set "MF_PYTHON=py -3"
%MF_PYTHON% -c "" >nul 2>nul || goto missing
%MF_PYTHON% run.py %*
set "MF_CODE=%errorlevel%"
if "%~1"=="" pause
exit /b %MF_CODE%

:missing
echo Module Foundry needs Python 3.12 or newer. Install it from https://www.python.org/downloads/
echo and tick "Add python.exe to PATH". Then open this file again.
if "%~1"=="" pause
exit /b 1
