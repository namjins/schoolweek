#!/bin/sh
# Read the token from the terminal without echoing or putting it in shell history.
set -eu
secret_file="${SCHOOLWEEK_SECRET_PATH:-$HOME/.config/schoolweek/canvas_token}"
secret_dir=$(dirname "$secret_file")
if [ -e "$secret_file" ]; then
  printf '%s\n' 'Changing the token makes the encrypted cache and hidden settings unreadable until the original token is restored.' > /dev/tty
  printf 'Type REPLACE to continue: ' > /dev/tty
  IFS= read -r confirmation < /dev/tty || exit 1
  if [ "$confirmation" != REPLACE ]; then printf '%s\n' 'Token replacement cancelled.' > /dev/tty; exit 1; fi
fi
umask 077
if [ ! -d "$secret_dir" ]; then
  mkdir -p "$secret_dir"
  chmod 700 "$secret_dir"
fi
tmp_file=$(mktemp "$secret_dir/.canvas_token.XXXXXXXX")
cleanup() { stty echo < /dev/tty 2>/dev/null || true; rm -f "$tmp_file"; }
trap cleanup EXIT HUP INT TERM
printf 'Paste your Canvas access token (input is hidden), then press Return: ' > /dev/tty
stty -echo < /dev/tty
IFS= read -r token < /dev/tty || { printf '\nNo token read.\n' > /dev/tty; exit 1; }
stty echo < /dev/tty
printf '\n' > /dev/tty
if [ -z "$token" ]; then printf 'Token cannot be empty.\n' > /dev/tty; exit 1; fi
printf '%s' "$token" > "$tmp_file"
unset token
chmod 600 "$tmp_file"
mv -f "$tmp_file" "$secret_file"
printf 'Saved token to %s with owner-only permissions.\n' "$secret_file" > /dev/tty
