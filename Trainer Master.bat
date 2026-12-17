@echo off
cd /d "%~dp0"
where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")
%PY% launch_trainer_master.py
if errorlevel 1 (
  echo.
  echo The launcher stopped with an error. See the message above.
  pause
)
