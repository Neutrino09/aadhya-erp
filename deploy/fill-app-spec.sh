#!/bin/sh
# Put the DigitalOcean app spec, with the two database passwords filled in, on the clipboard.
# The passwords are typed here (nothing shows) and go only to the clipboard: never into a file,
# the screen or GitHub. Then: app → Settings → App Spec → Edit → Cmd+A, Cmd+V → Save.
#
#   sh deploy/fill-app-spec.sh
set -eu
cd "$(dirname "$0")"

ask() {
  printf '%s password (nothing shows while you type): ' "$1" >&2
  stty -echo 2>/dev/null || true; IFS= read -r pw || true; stty echo 2>/dev/null || true; printf '\n' >&2
  case "$pw" in
    "") echo "Empty password. Nothing was copied." >&2; exit 1 ;;
    *[!A-Za-z0-9_-]*) echo "This password has a character other than letters, numbers, _ and -." >&2
                      echo "DigitalOcean's own passwords never do: check it was pasted whole. Nothing was copied." >&2
                      exit 1 ;;
  esac
  printf '%s' "$pw"
}

owner=$(ask aadhya_owner)
app=$(ask aadhya_app)
sed -e "s/OWNERPASSWORD/$owner/" -e "s/APPPASSWORD/$app/g" digitalocean-app-spec.yaml | pbcopy
echo "Copied. Paste it into the app's Settings → App Spec → Edit (Cmd+A, Cmd+V), then Save."
