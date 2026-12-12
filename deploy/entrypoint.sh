#!/bin/sh
# Start-up for the production backend container.
set -e

# Apply database changes once per deploy (safe to re-run).
python manage.py migrate --noinput

# Nobody is connected right after a deploy: clear stale "online" counters.
python manage.py reset_presence || true

# Several worker processes share the load; Redis (Channels layer) connects
# them, so a message sent through one worker reaches sockets on the others.
# Workers: WEB_CONCURRENCY if set, otherwise 2 x CPU + 1, capped by
# WEB_MAX_WORKERS (default 9) because this server also runs other sites and
# every worker holds its own database pool (DB_POOL_MAX_SIZE connections).
if [ -z "${WEB_CONCURRENCY:-}" ]; then
    CPUS="$(nproc 2>/dev/null || echo 1)"
    WEB_CONCURRENCY=$((2 * CPUS + 1))
    MAX="${WEB_MAX_WORKERS:-9}"
    [ "$WEB_CONCURRENCY" -gt "$MAX" ] && WEB_CONCURRENCY="$MAX"
fi
echo "Starting uvicorn with $WEB_CONCURRENCY workers"

# --timeout-keep-alive is longer than Caddy's upstream keep-alive (60 s), so
# the proxy always closes an idle connection first (no "connection reset"
# races). Workers are not recycled after N requests: that would cut every
# live WebSocket on the worker.
exec uvicorn config.asgi:application \
    --host 0.0.0.0 \
    --port "${PORT:-8000}" \
    --workers "$WEB_CONCURRENCY" \
    --proxy-headers \
    --forwarded-allow-ips "*" \
    --timeout-keep-alive "${WEB_KEEPALIVE:-75}" \
    --ws-ping-interval 20 \
    --ws-ping-timeout 20 \
    --timeout-graceful-shutdown 15 \
    --backlog 2048 \
    --no-access-log \
    --no-server-header
