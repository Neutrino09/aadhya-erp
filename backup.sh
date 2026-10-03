#!/usr/bin/env sh
# Saves a backup of the database in data/backups. Options are passed on, e.g.  ./backup.sh --dir /mnt/usb --keep 90
cd "$(dirname "$0")"
exec .venv/bin/python -m app.backup "$@"
