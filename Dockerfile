# Commit installé (page Réglages › À propos) : lu dans .git au build, sans copier .git dans l'image.
# Sans dossier .git (archive téléchargée), le fichier reste vide : version « non précisée ».
# Image de base : toujours la dernière Python 3.13 slim, sans empreinte, pour recevoir ses correctifs à chaque
# construction (choix de Guillaume du 27 décembre 2026, audit SEC-30 ; l'image est reconstruite chaque semaine).
FROM python:3.13-slim AS commit
WORKDIR /src
COPY app/gitversion.py ./
COPY . ./ctx
RUN python gitversion.py ctx/.git > /COMMIT

# Interface minifiée au build (audit PERF-05 du 27 décembre 2026) : mêmes fichiers, sans commentaires ni espaces ;
# le code source du dépôt ne change pas. esbuild est figé par tools/minify/package-lock.json (empreintes vérifiées).
FROM node:lts-slim AS assets
WORKDIR /min
COPY tools/minify/package.json tools/minify/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY app/static/app.js app/static/login.js app/static/boot.js app/static/sw.js app/static/style.css ./src/
RUN ./node_modules/.bin/esbuild src/app.js src/login.js src/boot.js src/sw.js src/style.css \
      --minify --charset=utf8 --target=es2022,safari16 --outdir=out --log-level=warning

FROM python:3.13-slim

# MALLOC_ARENA_MAX=1 : une seule réserve de mémoire pour tous les fils (le GIL les fait déjà passer un par un) ;
# mémoire après charge 363 -> 243 Mo, temps de réponse inchangés pour une personne (audit de performance du
# 27 décembre 2026). Modifiable dans le compose.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MALLOC_ARENA_MAX=1 \
    DATA_DIR=/data \
    IMPORT_DIR=/import

# Polices libres : Liberation (métriques d'Arial) et DejaVu. Les polices perso se déposent dans /data/fonts.
# ffmpeg : seulement pour ffprobe (analyse des fichiers, option des Réglages ; lecture seule de la médiathèque).
# Versions non figées : les dernières de la Debian de l'image de base, avec les correctifs de sécurité sortis
# depuis sa publication (upgrade).
# hadolint ignore=DL3008
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && apt-get install -y --no-install-recommends fonts-liberation fonts-dejavu-core ffmpeg \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir --require-hashes -r requirements.txt

COPY app ./app
COPY --from=assets /min/out/ ./app/static/
# Mot de passe oublié : docker exec -it postero postero-reset
RUN printf '#!/bin/sh\ncd /srv && exec python -m app.reset_password "$@"\n' > /usr/local/bin/postero-reset \
 && chmod 755 /usr/local/bin/postero-reset
COPY --from=commit /COMMIT ./COMMIT

EXPOSE 8000
# Vérification de l'état, toujours active même si le compose n'en dit rien (le compose peut la changer ou la couper).
HEALTHCHECK --interval=30s --timeout=5s --retries=3 --start-period=20s \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
