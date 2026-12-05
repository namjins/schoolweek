#!/bin/sh
# Read the token from the terminal without echoing or putting it in shell history.
set -eu
cd "$(dirname "$0")"
secret_file=${SCHOOLWEEK_SECRET_PATH:-}
configured=false
if [ -f .env ] || [ -n "${COMPOSE_ENV_FILES:-}" ]; then
  configured=true
  if [ -n "$secret_file" ]; then
    printf '%s\n' 'Clear the exported SCHOOLWEEK_SECRET_PATH so Docker Compose uses this installation’s configuration.' >&2
    exit 1
  fi
  compose_env=$(docker compose config --environment)
  compose_secret=$(printf '%s\n' "$compose_env" | sed -n 's/^SCHOOLWEEK_SECRET_PATH=//p')
  unset compose_env
  if [ -n "$compose_secret" ]; then
    secret_file=$compose_secret
  fi
fi
if [ -z "$secret_file" ]; then
  printf '%s\n' 'Set up this installation first, or set SCHOOLWEEK_SECRET_PATH to its private token file.' >&2
  exit 1
fi
if [ "$secret_file" = "$HOME/.config/schoolweek/canvas_token" ]; then
  printf '%s\n' 'This is the old shared token path. Move this installation to its own token file before replacing it. See README.md.' >&2
  exit 1
fi
secret_dir=$(dirname "$secret_file")
if [ -d "$secret_dir" ] && [ -d "$HOME/.config/schoolweek" ] &&
   [ "$(basename "$secret_file")" = canvas_token ] &&
   [ "$(cd -P -- "$secret_dir" && pwd -P)" = "$(cd -P -- "$HOME/.config/schoolweek" && pwd -P)" ]; then
  printf '%s\n' 'This is the old shared token path. Move this installation to its own token file before replacing it. See README.md.' >&2
  exit 1
fi
if [ -L "$secret_file" ] || { [ -e "$secret_file" ] && [ ! -f "$secret_file" ]; }; then
  printf '%s\n' 'Choose a private, regular token file.' >&2
  exit 1
fi
if [ -e "$secret_file" ]; then
  if [ "$configured" = false ]; then
    printf '%s\n' 'Use the installation’s Docker Compose configuration to replace an existing token.' >&2
    exit 1
  fi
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
if [ "$configured" = true ]; then
  docker compose run --rm --no-deps -T dashboard python /app/server.py --check-docker-token < "$tmp_file"
fi
mv -f "$tmp_file" "$secret_file"
printf 'Saved token to %s with owner-only permissions.\n' "$secret_file" > /dev/tty
