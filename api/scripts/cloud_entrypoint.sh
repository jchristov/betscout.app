#!/usr/bin/env bash
set -euo pipefail

# Hybrid Local-NVMe + Cloud Storage FUSE persistence for Cloud Run:
# SQLite WAL mode requires POSIX shared-memory/locking that GCS FUSE does not support directly.
# We keep the active working database on fast local container storage (/app/data) for <1ms query latency,
# and automatically hydrate from / sync back to the mounted GCS bucket (/mnt/gcs) on boot, every 60s, and on SIGTERM.
LOCAL_DATA_DIR="/app/data"
GCS_SYNC_DIR="${GCS_MOUNT_DIR:-/mnt/gcs}"
mkdir -p "${LOCAL_DATA_DIR}"
export BETSCOUT_DATA_DIR="${LOCAL_DATA_DIR}"
# Orders writers: a later-booted instance always wins over a draining one (see betscout/gcs_sync.py).
export BETSCOUT_WRITER_EPOCH="$(date +%s)"
PY=/app/.venv/bin/python

sync_from_gcs() {
  if [ -n "${GCS_DATA_BUCKET:-}" ] && "${PY}" -m betscout.gcs_sync hydrate; then
    return
  fi
  if [ -d "${GCS_SYNC_DIR}" ]; then
    echo "📥 Hydrating local ${LOCAL_DATA_DIR} from persistent volume ${GCS_SYNC_DIR}..."
    for f in betscout.db recommendations.json webapp_settings.json best_bets.json best_bets.csv dashboard.html; do
      if [ -f "${GCS_SYNC_DIR}/${f}" ]; then
        cp -f "${GCS_SYNC_DIR}/${f}" "${LOCAL_DATA_DIR}/${f}" || true
      fi
    done
  fi
}

sync_to_gcs() {
  if [ -n "${GCS_DATA_BUCKET:-}" ]; then
    "${PY}" -m betscout.gcs_sync flush || true
    return
  fi
  # Fallback for non-GCP volumes without generation preconditions.
  if [ -d "${GCS_SYNC_DIR}" ]; then
    if [ -f "${LOCAL_DATA_DIR}/betscout.db" ]; then
      if [ ! -f "${GCS_SYNC_DIR}/betscout.db" ] || [ "${LOCAL_DATA_DIR}/betscout.db" -nt "${GCS_SYNC_DIR}/betscout.db" ]; then
        "${PY}" -c '
import os, shutil, sqlite3
src = "/app/data/betscout.db"
local_bak = "/app/data/.betscout.db.snapshot.tmp"
gcs_tmp = os.path.join(os.environ.get("GCS_MOUNT_DIR", "/mnt/gcs"), "betscout.db.tmp")
gcs_dst = os.path.join(os.environ.get("GCS_MOUNT_DIR", "/mnt/gcs"), "betscout.db")
s_conn = sqlite3.connect(src, timeout=30.0)
d_conn = sqlite3.connect(local_bak)
try:
    s_conn.backup(d_conn)
finally:
    d_conn.close()
    s_conn.close()
shutil.copy2(local_bak, gcs_tmp)
os.replace(gcs_tmp, gcs_dst)
os.remove(local_bak)
' || true
      fi
    fi
    for f in recommendations.json webapp_settings.json best_bets.json best_bets.csv dashboard.html; do
      if [ -f "${LOCAL_DATA_DIR}/${f}" ]; then
        if [ ! -f "${GCS_SYNC_DIR}/${f}" ] || [ "${LOCAL_DATA_DIR}/${f}" -nt "${GCS_SYNC_DIR}/${f}" ]; then
          cp -f "${LOCAL_DATA_DIR}/${f}" "${GCS_SYNC_DIR}/${f}.tmp" && mv -f "${GCS_SYNC_DIR}/${f}.tmp" "${GCS_SYNC_DIR}/${f}" || true
        fi
      fi
    done
  fi
}

sync_from_gcs

/app/.venv/bin/betscout webapp --host "${HOST:-0.0.0.0}" --port "${PORT:-8080}" &
APP_PID=$!

# Periodic sync + final flush on shutdown. The web server runs as a child so this shell receives SIGTERM.
if [ -d "${GCS_SYNC_DIR}" ] || [ -n "${GCS_DATA_BUCKET:-}" ]; then
  (
    while true; do
      sleep 60
      sync_to_gcs
    done
  ) &
  SYNC_PID=$!
  shutdown() {
    echo "📤 Flushing local state before shutdown..."
    kill "${SYNC_PID}" 2>/dev/null || true
    kill -TERM "${APP_PID}" 2>/dev/null || true
    wait "${APP_PID}" 2>/dev/null || true
    sync_to_gcs
    exit 0
  }
  trap shutdown SIGTERM SIGINT
fi

wait "${APP_PID}"
