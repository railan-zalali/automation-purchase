#!/usr/bin/env bash
# Jalankan harian: baca PO baru di folder inbox/, lalu kirim pengingat yang jatuh tempo.
# Rahasia (SMTP/webhook) opsional di file .env, format: PO_SMTP_PASSWORD=xxxx
set -u
cd "$(dirname "$0")" || exit 1
mkdir -p inbox logs arsip
if [ -f .env ]; then set -a; . ./.env; set +a; fi

# Pakai virtualenv kalau ada, kalau tidak python3 di PATH.
if [ -x .venv/bin/python ]; then
  PY=.venv/bin/python
elif [ -x .venv/Scripts/python.exe ]; then
  PY=.venv/Scripts/python.exe
else
  PY="${PYTHON:-python3}"
fi

echo "=== $(date '+%F %T') run_daily ===" >> logs/run_daily.log
{
  # Tanpa argumen: folder dibaca dari [inbox] dirs di config.toml
  "$PY" -m po_reminder ingest --archive arsip ; ing=$?
  "$PY" -m po_reminder remind --send ; rem=$?
  echo "ingest exit=$ing remind exit=$rem"
} >> logs/run_daily.log 2>&1

if [ "$ing" -ne 0 ] || [ "$rem" -ne 0 ]; then exit 1; fi
exit 0
