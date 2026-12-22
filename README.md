# Postero

Outil auto-hébergé (Docker) pour gérer votre médiathèque Emby, Jellyfin ou Plex, à commencer par les affiches de vos films, séries, saisons et collections.

- Un accueil fait le point : nombre de films et de séries, affiches à remplacer ou à reposer, évolution sur 12 mois.
- Chaque média a sa fiche : affiche, qualité, fichier, saisons et historique.
- Tags de Radarr et de Sonarr : vue d'ensemble, filtre, ajout et retrait en lot, tags de plateforme posés selon vos abonnements de streaming.
- Choisissez une affiche venant de TMDB, de Fanart.tv ou de ThePosterDB, ou utilisez vos propres images.
- Ajoutez si besoin des retouches : texte, logo, cadre, dégradé, numéro de saison ou badges de qualité.
- Remplissez toute une médiathèque d'un coup : Postero propose une affiche par titre, vous cochez celles à poser.
- L'affiche est écrite à côté du média ou envoyée au serveur (Emby, Jellyfin ou Plex). L'ancienne est sauvegardée et se restaure en un clic.
- Interface en français ou en anglais (langue du navigateur par défaut).

ThePosterDB est désactivé par défaut. Les images TMDB sont réservées à un usage non commercial.

## Installation

L'image est publiée sur GitHub (`ghcr.io/magicgg91/postero-app`, amd64 ; pour arm64, le tag `latest-arm64`) : pas besoin de cloner le dépôt.

```bash
mkdir -p postero/data postero/import && cd postero
curl -fsSLO https://raw.githubusercontent.com/magicgg91/postero-app/main/docker-compose.yml
sudo chown -R 1000:1000 data import
```

Adaptez `docker-compose.yml` (voir les options ci-dessous), puis lancez :

```bash
docker compose up -d
```

Ouvrez `http://<serveur>:8099`, puis dans **Réglages** :

1. Dans **Serveur**, choisissez Emby, Jellyfin ou Plex, puis renseignez son URL, une clé API d'administrateur (pour Plex, le jeton X-Plex-Token) et une clé TMDB.
2. Cliquez sur **Tester la connexion**.
3. Dans **Titres**, cliquez sur **Scanner**.

Le mode simulation est actif au départ : il n'écrit rien.

Mise à jour :

```bash
docker compose pull && docker compose up -d
```

Pour construire l'image vous-même : clonez le dépôt, remplacez la ligne `image:` du compose par `build: .`, puis lancez `docker compose up -d --build` (et `git pull` avant pour mettre à jour).

## Options du compose

| Option | Rôle |
| --- | --- |
| `user` | Utilisateur qui possède vos dossiers de médias (`id` sur l'hôte, `1000:1000` par défaut). Il doit aussi posséder `data/` et `import/`. |
| `image` | Image publiée (`ghcr.io/magicgg91/postero-app:latest`). `build: .` à la place, dans un clone du dépôt, pour la construire soi-même. |
| `ports` | Port de l'interface (`8099`). |
| `healthcheck` | Déjà dans l'image (`/api/health`, toutes les 30 s) : rien à écrire. À ajouter seulement pour changer une valeur (exemple en commentaire dans le compose ; le port du test reste `8000`) ou pour la couper (`healthcheck: { disable: true }`). |
| `volumes` | `./data` : réglages, base, sauvegardes, polices (`data/fonts`). `./import` : vos affiches à importer. Médias en lecture et écriture, **aux mêmes chemins que dans Emby, Jellyfin ou Plex** (sinon, correspondances de chemins dans les Réglages). |
| `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_NAME`, `OIDC_ALLOWED_USERS`, `OIDC_ALLOWED_GROUPS` | Connexion OIDC (Authelia, Authentik, Pocket ID…), en plus du compte local. Adresse de retour : `<PUBLIC_URL>/auth/callback`. |
| `LOCAL_AUTH` | `off` : pas de compte local, connexion par OIDC seulement. Sans OIDC, Postero refuse de démarrer. |
| `PUBLIC_URL` | Adresse publique (OIDC, liens des notifications). En `https://`, le cookie de session n'est envoyé qu'en HTTPS. |
| `FORWARDED_ALLOW_IPS` | Derrière un reverse proxy : son adresse IP. Postero voit alors l'adresse réelle des visiteurs (blocage après 5 mots de passe faux) et le HTTPS. |
| `SESSION_DAYS`, `SESSION_SECRET` | Durée et clé des sessions. |
| `MEDIA_SERVER` | Serveur au premier lancement : `emby` (par défaut), `jellyfin` ou `plex`. |
| `EMBY_URL`, `EMBY_API_KEY`, `TMDB_API_KEY`, `FANART_API_KEY` | Valeurs initiales des réglages. Pour Jellyfin et Plex aussi, `EMBY_URL` et `EMBY_API_KEY` donnent son URL et sa clé (pour Plex, le jeton). |
| `RADARR_URL`, `RADARR_API_KEY`, `SONARR_URL`, `SONARR_API_KEY` | Valeurs initiales de Radarr et Sonarr dans Réglages › Connexions (tags). |
| `SEERR_URL`, `SEERR_API_KEY` | Valeurs initiales de Seerr dans Réglages › Connexions (dispo en streaming, après TMDB). |
| `NOTIFY_URL` | Adresse [Apprise](https://github.com/caronc/apprise/wiki) pour les notifications. |
| `EXCLUDE_DIRS` | Dossiers à ignorer, séparés par `;` (nom ou chemin complet sur le serveur). |
| `POSTERO_UPDATE_CHECK` | `off` : ne plus chercher de nouvelle version sur GitHub (une demande par heure au plus, activée par défaut ; rien ne se met à jour tout seul). |
| `TZ` | Fuseau horaire. |

Sauvegarde : copiez tout le dossier `data/`, Postero arrêté (base `app.db` et ses fichiers `-wal` et `-shm`, réglages, clé des sessions, anciennes affiches). Gardez-le sur un disque local, pas sur un partage réseau.

## Connexion

Au premier lancement, Postero demande de créer le compte administrateur (nom et mot de passe). OIDC peut s'y ajouter, et le compte local peut être lié à un compte OIDC (Réglages › Compte). Les scripts passent un en-tête Basic avec le nom et le mot de passe.

Mot de passe oublié :

```bash
docker exec -it postero postero-reset
```

La clé du serveur est une clé d'administrateur : n'exposez pas Postero sur Internet sans HTTPS.

## Licence

Postero est publié sous licence [Apache 2.0](LICENSE).
