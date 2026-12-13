@echo off
REM Tyzdenny beh: git pull -> metriky + vahy + render -> git push logov. Bez gitu bezi ako doteraz.
cd /d %~dp0
call .venv\Scripts\activate.bat
set GIT=0
where git >nul 2>nul && git rev-parse --is-inside-work-tree >nul 2>nul && set GIT=1
if "%GIT%"=="1" (
  git pull --rebase --autostash >> tyzden.log 2>&1
  if errorlevel 1 (
    echo ! git pull zlyhal, pokracujem s lokalnymi subormi - pozri tyzden.log
    git rebase --abort >nul 2>nul
  )
) else (
  echo ! git nie je nastaveny, preskakujem pull a push
)
python lavide.py tyzden >> tyzden.log 2>&1
set RC=%errorlevel%
if "%GIT%"=="1" (
  git add strategy/videa-log.csv strategy/metriky.csv strategy/hooky.csv >> tyzden.log 2>&1
  git diff --cached --quiet
  if errorlevel 1 (
    git commit -m "Tyzdenny beh: logy, metriky, vahy" >> tyzden.log 2>&1
    git push >> tyzden.log 2>&1
    if errorlevel 1 echo ! git push zlyhal, data su ulozene lokalne a poslu sa nabudúce
  )
)
exit /b %RC%
