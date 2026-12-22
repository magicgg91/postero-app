# Commit installé (page Réglages › À propos) : lu dans .git au build, sans copier .git dans l'image.
# Sans dossier .git (archive téléchargée), le fichier reste vide : version « non précisée ».
# Image de base figée par son empreinte (mise à jour par Dependabot).
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS commit
WORKDIR /src
COPY app/gitversion.py ./
COPY . ./ctx
RUN python gitversion.py ctx/.git > /COMMIT

FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DATA_DIR=/data \
    IMPORT_DIR=/import

# Polices libres : Liberation (métriques d'Arial) et DejaVu. Les polices perso se déposent dans /data/fonts.
# ffmpeg : seulement pour ffprobe (analyse des fichiers, option des Réglages ; lecture seule de la médiathèque).
# Versions non figées : prises dans la Debian de l'image de base (elle-même figée).
# hadolint ignore=DL3008
RUN apt-get update \
 && apt-get install -y --no-install-recommends fonts-liberation fonts-dejavu-core ffmpeg \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir --require-hashes -r requirements.txt

COPY app ./app
# Mot de passe oublié : docker exec -it postero postero-reset
RUN printf '#!/bin/sh\ncd /srv && exec python -m app.reset_password "$@"\n' > /usr/local/bin/postero-reset \
 && chmod 755 /usr/local/bin/postero-reset
COPY --from=commit /COMMIT ./COMMIT

EXPOSE 8000
# Vérification de l'état, toujours active même si le compose n'en dit rien (le compose peut la changer ou la couper).
HEALTHCHECK --interval=30s --timeout=5s --retries=3 --start-period=20s \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
