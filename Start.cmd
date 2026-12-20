@echo off
rem SPDX-License-Identifier: AGPL-3.0-only
setlocal
cd /d "%~dp0" || exit /b 1
if not exist "runtime\appenv\Scripts\python.exe" (
  echo Please run Install.cmd first.
  if "%~1"=="" pause
  exit /b 1
)
if /i "%~1"=="--check" (
  "runtime\appenv\Scripts\python.exe" -I -X utf8 "app\portable_runtime.py" appenv --check
  exit /b
)
if /i "%~1"=="--demo" (
  "runtime\appenv\Scripts\python.exe" -I -X utf8 "examples\demo.py"
  exit /b
)
"runtime\appenv\Scripts\python.exe" -I -X utf8 "app\portable_runtime.py" appenv --launch
if errorlevel 1 (
  echo Startup failed. Check the error above or run Install.cmd.
  pause
  exit /b 1
)
