@echo off
REM Použitie: vydanie.bat spaky   (vyrobí videá a pošle ich do Postizu ako koncepty)
cd /d %~dp0
call .venv\Scripts\activate.bat
python lavide.py stock %1
python lavide.py release %1 --confirm
pause
