#!/usr/bin/env bash
# Týždenný beh: git pull -> metriky + váhy + render + publish -> git push logov. Bez gitu beží ako doteraz.
cd "$(dirname "$0")" || exit 1
source .venv/bin/activate
GIT=0
if command -v git >/dev/null 2>&1 && git rev-parse --is-inside-work-tree >/dev/null 2>&1; then GIT=1; fi
if [ "$GIT" = 1 ]; then
  git pull --rebase --autostash >> tyzden.log 2>&1 || { echo "! git pull zlyhal, pokračujem s lokálnymi súbormi (pozri tyzden.log)"; git rebase --abort >/dev/null 2>&1; }
else
  echo "! git nie je nastavený, preskakujem pull/push"
fi
python lavide.py tyzden --bez-zverejnenia >> tyzden.log 2>&1
RC=$?
python tools/analyza.py >> tyzden.log 2>&1 || echo "! analýza zlyhala, pozri tyzden.log"
python tools/odkazy.py >> tyzden.log 2>&1 || true
if [ "$GIT" = 1 ]; then
  git add strategy/ >> tyzden.log 2>&1
  if ! git diff --cached --quiet; then
    git commit -m "Týždenný beh $(date +%F): logy, metriky, váhy" >> tyzden.log 2>&1
    git push >> tyzden.log 2>&1 || echo "! git push zlyhal, dáta sú uložené lokálne a pošlú sa nabudúce"
  fi
fi
exit $RC
