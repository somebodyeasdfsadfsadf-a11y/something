@echo off
REM Doplni frontu Buffera zo zlozky na zverejnenie. Na automatiku: Planovac uloh, raz denne.
cd /d %~dp0
if exist .venv\Scripts\activate.bat call .venv\Scripts\activate.bat
python tools\buffer_fronta.py >> buffer.log 2>&1
