#!/bin/sh
# CloudVision container entrypoint: one image, several commands.
#
#   api        the HTTP API and the web page (the default)
#   scheduler  the only process that asks ServiceNow (and Grafana and the WhatsApp folder)
#   migrate    build or upgrade the database schema, then exit
#   doctor     read-only status of this installation
#   job NAME   any command of app/jobs, for example:
#                job activity_children_sync --discover --accept
#                job servicenow_general_sync --dry-run
#                job servicenow_general_sync --confirm
#                job build_search_index --confirm
#   anything else is run as it is (for example: sh)
set -eu

role="${1:-api}"
if [ "$#" -gt 0 ]; then
  shift
fi

case "$role" in
  api)
    exec uvicorn app.main:app \
      --host "${APP_HOST:-0.0.0.0}" \
      --port "${APP_PORT:-8000}" \
      --workers "${API_WORKERS:-2}" \
      --proxy-headers \
      "$@"
    ;;
  scheduler)
    exec python -m app.jobs.cloudvision_scheduler "$@"
    ;;
  migrate)
    exec alembic upgrade head "$@"
    ;;
  doctor)
    exec python -m app.jobs.cloudvision_doctor "$@"
    ;;
  job)
    module="${1:?usage: job NAME [arguments]  (NAME is a module of app/jobs)}"
    shift
    exec python -m "app.jobs.${module}" "$@"
    ;;
  *)
    exec "$role" "$@"
    ;;
esac
