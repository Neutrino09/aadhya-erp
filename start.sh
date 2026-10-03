#!/usr/bin/env sh
# Aadhya ERP for macOS / Linux: ./start.sh  (the first start installs what it needs and sets up the PostgreSQL database)
set -e
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
  if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
    echo "Aadhya ERP needs Python 3.10 or newer (python3 --version shows which one you have)."
    echo "Install Python 3.12 from https://www.python.org/downloads/ , open a new Terminal window and run ./start.sh again."
    exit 1
  fi
  echo "Setting up Aadhya ERP for the first time..."
  python3 -m venv .venv
  .venv/bin/python -m pip install --upgrade pip >/dev/null
  .venv/bin/python -m pip install -r requirements.txt
fi

# Checks the PostgreSQL database. On the very first start it creates it.
if ! .venv/bin/python -m app.setup_db --wait "${AADHYA_WAIT_FOR_DB:-0}"; then
  echo
  echo "Aadhya ERP was not started. Fix the problem described above, then run ./start.sh again."
  exit 1
fi

ADDR=""
if [ "$(uname)" = "Darwin" ]; then
  ADDR="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || true)"
fi
# uvicorn reads FORWARDED_ALLOW_IPS (the HTTPS proxy's address, online only) from the environment
# when it starts, before the app reads .env, so take it from .env here.
if [ -z "${FORWARDED_ALLOW_IPS:-}" ] && [ -f .env ]; then
  # same reading as the app's (app/config.py): first line wins, Windows line endings and surrounding quotes removed
  FORWARDED_ALLOW_IPS="$(tr -d '\r' < .env | sed -n 's/^[[:space:]]*FORWARDED_ALLOW_IPS[[:space:]]*=[[:space:]]*//p' \
    | head -n 1 | sed -e 's/[[:space:]]*$//' -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'$/\1/")"
  if [ -n "$FORWARDED_ALLOW_IPS" ]; then export FORWARDED_ALLOW_IPS; fi
fi

echo "Aadhya ERP is running: http://localhost:8000"
if [ -n "$ADDR" ]; then
  echo "Other computers and phones on this network: http://$ADDR:8000"
else
  echo "Other computers and phones on this network: http://<this-computer-ip>:8000"
fi
echo "Keep this window open. Ctrl+C stops the app."

if [ "$(uname)" = "Darwin" ] && command -v caffeinate >/dev/null 2>&1; then
  # keeps the Mac awake while the app runs (the screen may still turn off; closing the lid still sleeps)
  exec caffeinate -i .venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
fi
exec .venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
