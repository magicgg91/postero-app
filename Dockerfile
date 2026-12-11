# Commit installé (page Réglages › À propos) : lu dans .git au build, sans copier .git dans l'image.
# Sans dossier .git (archive téléchargée), le fichier reste vide : version « non précisée ».
FROM python:3.12-slim AS commit
WORKDIR /src
COPY app/gitversion.py ./
COPY . ./ctx
RUN python gitversion.py ctx/.git > /COMMIT

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DATA_DIR=/data \
    IMPORT_DIR=/import

# Polices libres : Liberation (métriques d'Arial) et DejaVu. Les polices perso se déposent dans /data/fonts.
RUN apt-get update \
 && apt-get install -y --no-install-recommends fonts-liberation fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY --from=commit /COMMIT ./COMMIT

EXPOSE 8000
# Vérification de l'état, toujours active même si le compose n'en dit rien (le compose peut la changer ou la couper).
HEALTHCHECK --interval=30s --timeout=5s --retries=3 --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
