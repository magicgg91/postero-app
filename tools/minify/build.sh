#!/bin/sh
# Interface telle que l'image la sert : app.js découpé par page (split.mjs), puis tout réduit par esbuild.
# Usage : tools/minify/build.sh <dossier des sources> <dossier de sortie>  (paquets npm de tools/minify installés)
# Sert au Dockerfile et à la CI (parcours e2e sur l'interface de l'image).
set -eu
SRC=$1; OUT=$2; HERE=$(cd "$(dirname "$0")" && pwd)
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
cp "$SRC/app.js" "$SRC/login.js" "$SRC/boot.js" "$SRC/sw.js" "$SRC/style.css" "$TMP/"
node "$HERE/split.mjs" "$TMP/app.js" "$TMP/boot.js" "$TMP"
mkdir -p "$OUT"
"$HERE/node_modules/.bin/esbuild" "$TMP"/*.js "$TMP/style.css" \
  --minify --charset=utf8 --target=es2022,safari16 --outdir="$OUT" --allow-overwrite --log-level=warning
