#!/usr/bin/env bash
# Katalóg záberov: nareže tvoje videá z footage/vlastne, stiahne kandidátov a otvorí hlasovanie ÁNO/NIE.
cd "$(dirname "$0")" || exit 1
[ -f .venv/bin/activate ] && source .venv/bin/activate
python zabery.py "$@"
