@echo off
REM Týždenný beh: stiahne metriky a pripraví ďalšiu dávku videí pre weekly_song z config.yaml
cd /d %~dp0
call .venv\Scripts\activate.bat
python lavide.py tyzden >> tyzden.log 2>&1
