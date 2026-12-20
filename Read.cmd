@echo off
rem SPDX-License-Identifier: AGPL-3.0-only
setlocal
if exist "%~dp0runtime\appenv\Scripts\python.exe" (
  "%~dp0runtime\appenv\Scripts\python.exe" -I -X utf8 "%~dp0read.py" %*
) else (
  py -3 -I -X utf8 "%~dp0read.py" %*
)
if errorlevel 1 (
  echo Python 3.10+ is required. PDF files also need the core install.
  if not defined LBE_NO_PAUSE pause
  exit /b 1
)
if not defined LBE_NO_PAUSE pause
