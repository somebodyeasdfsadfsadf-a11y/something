#!/usr/bin/env bash
# Použitie: ./vydanie.sh spaky   (vyrobí videá a pošle ich do Postizu ako koncepty)
set -e; cd "$(dirname "$0")"; source .venv/bin/activate
python lavide.py stock "$1"
python lavide.py release "$1" --confirm
