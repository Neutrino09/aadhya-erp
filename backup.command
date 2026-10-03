#!/bin/sh
# Aadhya ERP on a Mac: double-click this file in Finder to save a backup in data/backups.
cd "$(dirname "$0")" || exit 1
./backup.sh
echo
echo "You can close this window."
