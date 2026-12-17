#!/bin/bash
set -euo pipefail
python "$(dirname "$0")/test_external_duties.py"
KS_TEAM_TEMP=$(mktemp -d /tmp/ks-team.XXXXXX)
export KS_TEAM_TEMP PGHOST="$KS_TEAM_TEMP" PGPORT=5432
initdb -A trust --no-locale -E UTF8 -D "$KS_TEAM_TEMP/pg" >/dev/null
pg_ctl -D "$KS_TEAM_TEMP/pg" -l "$KS_TEAM_TEMP/log" -o "-c listen_addresses='' -c unix_socket_directories='$PGHOST' -c unix_socket_permissions=0700" -w start >/dev/null
trap 'pg_ctl -D "$KS_TEAM_TEMP/pg" -m fast -w stop >/dev/null' EXIT
for database in deployment checkpoint older restored destination destination_checkpoint; do
  createdb "$database"
done
python "$(dirname "$0")/run.py"
