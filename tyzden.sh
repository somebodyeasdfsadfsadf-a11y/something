#!/usr/bin/env bash
set -e; cd "$(dirname "$0")"; source .venv/bin/activate
python lavide.py tyzden >> tyzden.log 2>&1
