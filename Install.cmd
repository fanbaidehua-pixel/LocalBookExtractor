@echo off
rem SPDX-License-Identifier: AGPL-3.0-only
setlocal
cd /d "%~dp0" || exit /b 1
py -3.12 -I -X utf8 install.py %*
if errorlevel 1 (
  echo Setup failed. Check Python 3.12 x64, the network and the installation path.
  if not defined LBE_NO_PAUSE pause
  exit /b 1
)
echo Setup complete.
if not defined LBE_NO_PAUSE pause
