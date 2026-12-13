#!/bin/bash
# Lance un faux Emby et Postero sur des dossiers temporaires, fait un scan, puis le parcours a11y.mjs.
# Usage : tests/e2e/run.sh (depuis la racine du dépôt ; Python et les paquets npm de tests/e2e installés).
set -euo pipefail
PY=${PYTHON:-python}
TMP=$(mktemp -d)
mkdir -p "$TMP/data" "$TMP/import"
cleanup() { kill "${EMBY_PID:-}" "${APP_PID:-}" 2>/dev/null || true; rm -rf "$TMP"; }
trap cleanup EXIT
(cd tests/e2e && exec "$PY" -m uvicorn fake_emby:app --port 8196 --log-level warning) & EMBY_PID=$!
DATA_DIR="$TMP/data" IMPORT_DIR="$TMP/import" "$PY" -m uvicorn app.main:app --port 8100 --log-level warning & APP_PID=$!
for _ in $(seq 1 60); do curl -sf -o /dev/null http://127.0.0.1:8100/api/health && curl -sf -o /dev/null http://127.0.0.1:8196/emby/System/Info && break; sleep 0.5; done
H=(-H "Content-Type: application/json" -H "Origin: http://127.0.0.1:8100")
curl -sf -X PUT http://127.0.0.1:8100/api/settings "${H[@]}" -d '{"emby_url":"http://127.0.0.1:8196","emby_key":"essai"}' -o /dev/null
curl -sf -X POST http://127.0.0.1:8100/api/scan "${H[@]}" -o /dev/null
node tests/e2e/a11y.mjs
