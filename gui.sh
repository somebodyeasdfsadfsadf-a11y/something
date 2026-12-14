#!/usr/bin/env bash
# LaVide ovládací panel (Mac/Linux): ./gui.sh  Pri prvom spustení sa sám nainštaluje.
cd "$(dirname "$0")" || exit 1
if [ ! -x .venv/bin/python ]; then
  echo "Prvé spustenie: pripravujem prostredie, chvíľu to potrvá ..."
  python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt || { echo "Nainštaluj Python 3 z python.org"; read -r; exit 1; }
fi
[ -f .env ] || { [ -f .env.example ] && cp .env.example .env; }
exec .venv/bin/python gui.py
