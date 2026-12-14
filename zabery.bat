@echo off
REM Katalóg záberov: nareže tvoje videá z footage\vlastne, stiahne kandidátov a otvorí hlasovanie ÁNO/NIE.
cd /d %~dp0
call .venv\Scripts\activate.bat
python zabery.py %*
pause
