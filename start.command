#!/bin/sh
# Aadhya ERP on a Mac: double-click this file in Finder to start the app.
# It opens a Terminal window (keep it open while people use the app) and opens the app in your browser.
# To start it every time you log in: System Settings > General > Login Items, add Postgres.app and this file.
cd "$(dirname "$0")" || exit 1

if curl -fs --max-time 2 http://127.0.0.1:8000/api/health >/dev/null 2>&1; then
  echo "Aadhya ERP is already running. Opening it in the browser."
  open http://localhost:8000
  exit 0
fi

# Open the browser as soon as the app answers (up to 5 minutes: the very first start installs things).
( i=0; while [ $i -lt 150 ]; do
    if curl -fs --max-time 2 http://127.0.0.1:8000/api/health >/dev/null 2>&1; then open http://localhost:8000; exit 0; fi
    i=$((i + 1)); sleep 2
  done ) &

# Right after login PostgreSQL may still be starting: wait up to 2 minutes for it.
AADHYA_WAIT_FOR_DB=120 exec ./start.sh
