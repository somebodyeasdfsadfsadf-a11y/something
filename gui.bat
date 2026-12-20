@echo off
setlocal
cd /d "%~dp0"
title LaVide - pripravujem ...

if not exist "config.yaml" (
  echo CHYBA: V priecinku LaVide chyba config.yaml.
  echo Priecinok: %CD%
  echo Tento balik uz ma obsahovat config.yaml. Ak ho nevidis, nerozbalil si cely balik.
  echo Stiahni a rozbal kompletne LaVide znova, alebo obnov config.yaml zo zalohy.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  where python >nul 2>nul
  if errorlevel 1 (
    echo Chyba Python. Otvaram stranku na stiahnutie.
    echo Pri instalacii Pythonu zaskrtni Add python.exe to PATH.
    start "" https://www.python.org/downloads/
    pause
    exit /b 1
  )
  echo Prve spustenie: pripravujem Python prostredie ...
  python -m venv .venv
  if errorlevel 1 goto :fail
  .venv\Scripts\python.exe -m pip install --upgrade pip
  if errorlevel 1 goto :fail
  .venv\Scripts\python.exe -m pip install -r requirements.txt
  if errorlevel 1 goto :fail
)

if not exist ".env" if exist ".env.example" copy ".env.example" ".env" >nul
if not exist "%USERPROFILE%\Desktop\LaVide.lnk" powershell -NoProfile -ExecutionPolicy Bypass -File "tools\zastupca.ps1" >nul 2>nul
start "" /D "%CD%" ".venv\Scripts\pythonw.exe" "app.pyw"
exit /b 0

:fail
echo.
echo LaVide sa nepodarilo pripravit. Pozri chybovu spravu vyssie.
pause
exit /b 1
