@echo off
REM LaVide: rucna aktualizacia panela z GitHubu (inak sa aktualizuje sam pri starte a kazdych 10 minut).
REM Pocka, kym panel nic nerobi, stiahne novu verziu (len dopredu, tvoje subory necha) a panel restartuje.
cd /d %~dp0
if exist .venv\Scripts\python.exe (.venv\Scripts\python.exe aktualizacia.py teraz) else (python aktualizacia.py teraz)
pause
