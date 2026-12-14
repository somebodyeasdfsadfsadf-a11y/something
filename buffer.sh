#!/usr/bin/env bash
# Doplní frontu Buffera zo zložky na zverejnenie. Na automatiku: cron raz denne (napr. 0 9 * * *).
cd "$(dirname "$0")" || exit 1
[ -f .venv/bin/activate ] && source .venv/bin/activate
python tools/buffer_fronta.py >> buffer.log 2>&1
