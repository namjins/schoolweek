#!/bin/sh
# Guided first-time setup for macOS and Linux.
set -eu
cd "$(dirname "$0")"
if [ -e .env ]; then
  printf '%s\n' 'An .env file already exists. Setup will not replace it.' 'See README.md for starting or updating an existing installation.' >&2
  exit 1
fi
for option in SCHOOLWEEK_CANVAS_URL SCHOOLWEEK_LAN_IP SCHOOLWEEK_TIMEZONE SCHOOLWEEK_PORT COMPOSE_FILE COMPOSE_PROJECT_NAME COMPOSE_ENV_FILES COMPOSE_DISABLE_ENV_FILE; do
  eval 'existing=${'"$option"'-}'
  if [ -n "$existing" ]; then
    printf 'Unset %s in this terminal before guided setup; it would override the answers.\n' "$option" >&2
    exit 1
  fi
done
if ! docker compose version >/dev/null 2>&1 || ! docker info >/dev/null 2>&1; then
  printf '%s\n' 'Docker is not ready. Install and start Docker Desktop (or Docker Engine with Compose) and try again.' >&2
  exit 1
fi
printf '%s\n' 'Schoolweek setup: have your Canvas address, local IP address, time zone, and Canvas access token ready.'
printf 'Canvas address (example: https://school.instructure.com): '
IFS= read -r canvas_url
case "$canvas_url" in https://*) canvas_host=${canvas_url#https://};; *) printf '%s\n' 'Enter an address beginning with https://.' >&2; exit 1;; esac
canvas_host=${canvas_host%/}
case "$canvas_host" in ''|*[!A-Za-z0-9.:-]*|*/*) printf '%s\n' 'Enter the Canvas address only, without a path or special characters.' >&2; exit 1;; esac
if ! printf '%s\n' "$canvas_host" | awk '
  /^[A-Za-z0-9.-]+(:[0-9]+)?$/ {
    count=split($0,parts,":"); n=split(parts[1],labels,"."); ok=length(parts[1])<=253
    for(i=1;i<=n;i++) if(length(labels[i])<1 || length(labels[i])>63 || labels[i] !~ /^[A-Za-z0-9]/ || labels[i] !~ /[A-Za-z0-9]$/) ok=0
    if(count==2 && (parts[2]<1 || parts[2]>65535)) ok=0
  }
  END{exit !ok}'; then
  printf '%s\n' 'Enter a valid Canvas host, optionally followed by a numeric port.' >&2; exit 1
fi
canvas_url=https://$canvas_host
printf 'This computer local IPv4 address (example: 192.168.1.10): '
IFS= read -r local_ip
if ! printf '%s\n' "$local_ip" | awk -F. 'NF == 4 && $1 ~ /^[0-9]+$/ && $2 ~ /^[0-9]+$/ && $3 ~ /^[0-9]+$/ && $4 ~ /^[0-9]+$/ && $1 <= 255 && $2 <= 255 && $3 <= 255 && $4 <= 255 && ($1 == 10 || ($1 == 172 && $2 >= 16 && $2 <= 31) || ($1 == 192 && $2 == 168)) {ok=1} END {exit !ok}'; then
  printf '%s\n' 'Enter a private local IPv4 address (10.x.x.x, 172.16–31.x.x, or 192.168.x.x).' >&2; exit 1
fi
suggested_zone=$(readlink /etc/localtime 2>/dev/null || true)
case "$suggested_zone" in *zoneinfo/*) suggested_zone=${suggested_zone#*zoneinfo/};; *) suggested_zone='';; esac
if [ -n "$suggested_zone" ]; then printf 'IANA time zone [%s]: ' "$suggested_zone"; else printf 'IANA time zone (example: America/Denver): '; fi
IFS= read -r chosen_zone
chosen_zone=${chosen_zone:-$suggested_zone}
case "$chosen_zone" in ''|/*|*..*|*[!A-Za-z0-9_+/-]*) printf '%s\n' 'Enter a time zone such as America/Denver.' >&2; exit 1;; esac
if [ -d /usr/share/zoneinfo ] && [ ! -f "/usr/share/zoneinfo/$chosen_zone" ]; then
  printf '%s\n' 'That time zone was not found. Enter a valid IANA time zone.' >&2; exit 1
fi
umask 077
if [ -n "${SCHOOLWEEK_SECRET_PATH:-}" ]; then
  secret_file=$SCHOOLWEEK_SECRET_PATH
else
  mkdir -p "$HOME/.config/schoolweek"
  secret_dir=$(mktemp -d "$HOME/.config/schoolweek/install.XXXXXXXX")
  secret_file=$secret_dir/canvas_token
fi
case "$secret_file" in /*) ;; *) printf '%s\n' 'SCHOOLWEEK_SECRET_PATH must be an absolute path.' >&2; exit 1;; esac
case "$secret_file" in *"'"*|*'
'*) printf '%s\n' 'The token file path contains an unsupported character.' >&2; exit 1;; esac
if [ -e "$secret_file" ]; then
  printf 'A token file already exists. Does it belong to %s? Type YES to reuse it: ' "$canvas_url"
  IFS= read -r reuse_token
  if [ "$reuse_token" != YES ]; then printf '%s\n' 'Setup cancelled; the token was not changed.' >&2; exit 1; fi
  secret_dir=$(mktemp -d "$(dirname "$secret_file")/install.XXXXXXXX")
  cp "$secret_file" "$secret_dir/canvas_token"
  chmod 600 "$secret_dir/canvas_token"
  secret_file=$secret_dir/canvas_token
else
  SCHOOLWEEK_SECRET_PATH="$secret_file" sh ./setup-docker-token.sh
fi
installation_id=$(od -An -N12 -tx1 /dev/urandom | tr -d ' \n')
project_name=schoolweek-$installation_id
printf "COMPOSE_PROJECT_NAME=%s\nSCHOOLWEEK_CANVAS_URL=%s\nSCHOOLWEEK_LAN_IP=%s\nSCHOOLWEEK_TIMEZONE=%s\nSCHOOLWEEK_SECRET_PATH='%s'\n" "$project_name" "$canvas_url" "$local_ip" "$chosen_zone" "$secret_file" > .env
if [ -n "${SCHOOLWEEK_SECRET_PATH:-}" ]; then
  printf '%s\n' 'Clear SCHOOLWEEK_SECRET_PATH in your terminal before running Docker Compose again so it uses the path saved in .env.'
  unset SCHOOLWEEK_SECRET_PATH
fi
printf '%s\n' 'Building and starting the dashboard. This may take a few minutes.'
docker compose build dashboard
docker compose run --rm --no-deps dashboard python /app/server.py --bind-canvas-origin "$canvas_url"
docker compose up -d
printf '%s\n' 'Choose a four-character dashboard PIN for hiding assignments.'
sh ./setup-parent-password.sh
printf '\nDashboard: http://127.0.0.1:8765\nOther devices on your trusted network: http://%s:8765\n' "$local_ip"
