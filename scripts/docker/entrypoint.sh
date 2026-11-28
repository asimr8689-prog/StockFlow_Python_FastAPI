#!/bin/sh
# Container entrypoint: optionally apply migrations, then start the API.
set -e

if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
  echo "Applying database migrations..."
  alembic upgrade head
fi

exec "$@"
