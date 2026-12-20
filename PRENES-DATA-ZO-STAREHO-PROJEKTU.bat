@echo off
setlocal
cd /d "%~dp0"
title LaVide - prenos lokalnych dat
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\migrate_local_data.ps1"
if errorlevel 1 (
  echo.
  echo Prenos sa nedokoncil. Ponechali sme povodny priecinok bez zmeny.
)
pause
