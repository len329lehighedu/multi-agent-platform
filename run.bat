@echo off
rem Start the platform: double-click this file, or type run.bat (options go through: run.bat --check)
cd /d "%~dp0"
set "MF_PYTHON="
for %%V in (3.12 3.13 3.14) do py -%%V -c "" >nul 2>nul && set "MF_PYTHON=py -%%V"
if not defined MF_PYTHON python -c "" >nul 2>nul && set "MF_PYTHON=python"
if not defined MF_PYTHON goto missing
%MF_PYTHON% run.py %*
set "MF_CODE=%errorlevel%"
if "%~1"=="" pause
exit /b %MF_CODE%

:missing
echo Module Foundry needs Python 3.12, 3.13 or 3.14. Install Python 3.14 from https://www.python.org/downloads/
echo and tick "Add python.exe to PATH". Then open this file again.
if "%~1"=="" pause
exit /b 1
