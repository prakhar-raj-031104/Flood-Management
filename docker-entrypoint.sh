#!/bin/sh
set -e
python manage.py migrate --noinput
if [ "${SEED_DEMO:-0}" = "1" ]; then
  python manage.py seed   # loads sample registers and drill history only when the database is empty
fi
exec "$@"
