@echo off
REM LaVide ovladaci panel: dvojklik a otvori sa v prehliadaci. Pri prvom spusteni sa sam nainstaluje (par minut).
cd /d %~dp0
title LaVide - ovladaci panel (nechaj otvorene)
if not exist .venv\Scripts\python.exe (
  where python >nul 2>nul
  if errorlevel 1 (
    echo Chyba Python. Otvaram stranku na stiahnutie - pri instalacii zaskrtni "Add python.exe to PATH" a potom znova dvojklik na gui.bat.
    start "" https://www.python.org/downloads/
    pause
    exit /b 1
  )
  echo Prve spustenie: pripravujem prostredie, chvilu to potrva ...
  python -m venv .venv
  .venv\Scripts\python.exe -m pip install --upgrade pip >nul
  .venv\Scripts\python.exe -m pip install -r requirements.txt
)
if not exist .env if exist .env.example copy .env.example .env >nul
.venv\Scripts\python.exe gui.py
if errorlevel 1 pause
