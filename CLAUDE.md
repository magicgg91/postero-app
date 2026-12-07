# Postero

Outil FastAPI + JS vanilla, hébergé en Docker, pour remplacer les affiches (pochettes) des films et séries d'Emby.
Sources : fichiers importés, ThePosterDB (profil RedHeadJedi, à la demande), TMDB avec personnalisation (cadre, texte, police, couleur) rendue par Pillow.
Écriture : fichier sur disque (nommage Emby), API Emby, ou les deux. Simulation (dry run) par défaut, sauvegardes et annulation via le journal.

## Commandes
- Tests : `pip install -r requirements.txt && pytest -q tests`
- Lancer : `docker compose up -d --build` puis http://localhost:8099
- Langue : l'utilisateur (Guillaume) écrit en français ; interface, README et messages en français.

## Règles
- ThePosterDB : aucun crawl ni synchronisation continue. Une requête par titre ouvert, cache 30 jours, délai entre requêtes, pause d'une heure sur 403/429. Ne pas changer ce comportement. Les conditions du site interdisent l'accès automatisé : l'utilisateur en a accepté le risque pour un usage personnel.
- Ne jamais committer `data/` ni de clés (Emby, TMDB, cookie ThePosterDB). Les secrets ne sont jamais renvoyés au navigateur (champs `*_set`).
- Ne jamais écrire dans la médiathèque sans passer par la sauvegarde des fichiers existants.

## Non vérifié (à valider en priorité, voir TODO.md)
- `tests/test_api.py` n'a jamais été exécuté (FastAPI n'était pas installable dans l'environnement de création).
- Build Docker jamais lancé.
- Pages ThePosterDB : paramètre `?term=` du profil, analyse dans `app/tpdb_parse.py`, URL d'image `/api/assets/{ID}` : déduits d'observations partielles, jamais testés contre le vrai site. `data/tpdb-last-page.html` garde la dernière page lue pour déboguer.
- API Emby : écriture d'image (base64, Content-Type), paramètres de `/Items/{id}/Refresh`, `/Items` avec clé API.
