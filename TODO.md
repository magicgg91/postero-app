# À faire

1. [ ] Installer les dépendances, lancer `pytest -q tests`, corriger les échecs de `tests/test_api.py`.
2. [ ] Construire l'image Docker et vérifier le démarrage, `/api/health` et le healthcheck.
3. [ ] Valider le connecteur ThePosterDB sur le vrai site (filtre `?term=`, analyse des pages, téléchargement d'image) ; adapter `app/tpdb.py` et `app/tpdb_parse.py`.
4. [ ] Valider l'écriture d'image dans Emby (modes api et both) et le rafraîchissement.
5. [ ] Valider le nommage des fichiers d'affiche sur un vrai dossier de médiathèque (films, séries, saisons).
6. [ ] Mettre à jour le cahier des charges (Docker, recherche ThePosterDB à la demande).
