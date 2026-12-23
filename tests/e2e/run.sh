#!/bin/bash
# Lance un faux Emby et Postero sur des dossiers temporaires, crée le compte administrateur par la page du premier
# démarrage (a11y.mjs setup), fait un scan, puis le parcours a11y.mjs (connexion comprise).
# Usage : tests/e2e/run.sh (depuis la racine du dépôt ; Python et les paquets npm de tests/e2e installés).
set -euo pipefail
PY=${PYTHON:-python}
TMP=$(mktemp -d)
mkdir -p "$TMP/data" "$TMP/import"
cleanup() { kill "${EMBY_PID:-}" "${APP_PID:-}" "${STACK_PID:-}" 2>/dev/null || true; rm -rf "$TMP"; }
trap cleanup EXIT
(cd tests/e2e && exec "$PY" -m uvicorn fake_emby:app --port 8196 --log-level warning) & EMBY_PID=$!
"$PY" tests/e2e/fake_stack_srv.py & STACK_PID=$!
DATA_DIR="$TMP/data" IMPORT_DIR="$TMP/import" "$PY" -m uvicorn app.main:app --port 8100 --log-level warning & APP_PID=$!
for _ in $(seq 1 60); do curl -sf -o /dev/null http://127.0.0.1:8100/api/health && curl -sf -o /dev/null http://127.0.0.1:8196/emby/System/Info && break; sleep 0.5; done
export E2E_USER=admin E2E_PW="mot de passe des essais"
node tests/e2e/a11y.mjs setup
H=(-H "Content-Type: application/json" -H "Origin: http://127.0.0.1:8100" -u "$E2E_USER:$E2E_PW")
curl -sf -X PUT http://127.0.0.1:8100/api/settings "${H[@]}" -d '{"emby_url":"http://127.0.0.1:8196","emby_key":"essai"}' -o /dev/null
curl -sf -X POST http://127.0.0.1:8100/api/scan "${H[@]}" -o /dev/null
# Faux Radarr (même serveur) : la page Tags et la carte « Tags » des Statistiques
curl -sf -X PUT http://127.0.0.1:8100/api/settings "${H[@]}" -d '{"radarr_url":"http://127.0.0.1:8196","radarr_key":"essai"}' -o /dev/null
curl -sf -X POST http://127.0.0.1:8100/api/tags/sync "${H[@]}" -o /dev/null
for _ in $(seq 1 30); do curl -sf http://127.0.0.1:8100/api/tags "${H[@]}" | grep -q '"running":false' && break; sleep 0.5; done
# Activité et Santé : Seerr, Prowlarr et Transmission de la fausse pile (fake_stack_srv.py)
curl -sf -X PUT http://127.0.0.1:8100/api/settings "${H[@]}" -d '{"seerr_url":"http://127.0.0.1:5055","seerr_key":"k","prowlarr_url":"http://127.0.0.1:9696","prowlarr_key":"k","transmission_url":"http://127.0.0.1:9091"}' -o /dev/null
# Journal : une pose de tag en lot, dépliable
curl -sf -X POST http://127.0.0.1:8100/api/tags/apply "${H[@]}" -d '{"items":["100","101","102","103"],"label":"a-voir","add":true}' -o /dev/null
# Fiche d'une série : fichiers analysés (deux saisons, un épisode trop gros) pour « Saisons et épisodes »
DATA_DIR="$TMP/data" "$PY" - <<'PY'
from app import config, db
t = config.load()["size_targets"]
t["episode"]["1080p|H.265"] = 2
config.save({"size_targets": t})
for s in (1, 2):
    for e in range(1, 4):
        db.file_put(f"/media/series/Severance/Season {s}/Severance.S0{s}E0{e}.MULTi.1080p.WEB.H265-FLUX.mkv", "502",
                    int(2.6e9 if (s, e) == (2, 3) else 1.8e9), 0,
                    {"res": "1080p", "vcodec": "H.265", "acodec": "E-AC3", "langs": ["fre", "eng"], "subs": ["fre"],
                     "bitrate": 4100000, "duration": 3240})
PY
node tests/e2e/a11y.mjs
