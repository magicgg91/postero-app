# Postero

Outil auto-hébergé (Docker) pour gérer votre médiathèque Emby, Jellyfin ou Plex, avec Radarr, Sonarr, Prowlarr, Seerr et votre client de téléchargement (Transmission, qBittorrent, ruTorrent, SABnzbd, NZBGet) : vue d'ensemble, statistiques, tags, place récupérable, suppression, téléchargements, et des affiches soignées pour vos films, séries, saisons et collections.

**Médiathèque**

- Un accueil à votre main : tuiles de chiffres, courbes sur 12 mois, anneaux des statistiques, vos filtres enregistrés. Déplacez, élargissez, retirez, regroupez.
- Tous vos titres en grille ou en tableau, avec des filtres qui se combinent : type, médiathèque, résolution, HDR, codecs, langues, taille, plateforme de streaming, tags (avec ou sans), note, année… Enregistrez vos filtres pour y revenir en un clic.
- « Place récupérable » : les titres disponibles sur vos abonnements de streaming et sans tag protégé, avec leur taille.
- Score de qualité de 0 à 100 et recommandations pour chaque film et série (règles de MyMediaLibrary, réglables, et règles à vous sur plusieurs critères) : sur les affiches, dans la fiche, l'accueil, les statistiques et les filtres ; depuis une recommandation, chercher une meilleure version, lancer une recherche manuelle ou remplacer le fichier.
- Statistiques cliquables : chaque part d'un anneau ou ligne d'une barre filtre les autres graphiques, puis ouvre la liste correspondante.
- Chaque média a sa fiche : affiche, qualité, fichiers, saisons, tags, historique, liens vers le serveur, Radarr, Sonarr et Seerr.
- Radarr et Sonarr (plusieurs instances possibles) : tags en lot, tags de plateforme posés selon vos abonnements.
- Suppression d'un film, d'une série ou de saisons, autorisée service par service, avec confirmation et trace dans le journal.
- Plusieurs serveurs multimédia : une affiche posée l'est sur chaque serveur qui a le titre.

**Activité**

- La file de téléchargement, Radarr et Sonarr réunis avec Transmission, qBittorrent, ruTorrent, SABnzbd et NZBGet : avancement, pause, retrait (avec ou sans liste noire), nettoyage, import manuel guidé quand un import bloque.
- Le calendrier des sorties suivies (semaine, mois, liste), les titres suivis sans fichier, les demandes de Seerr à accepter ou refuser.
- Ajouter un titre, recherche manuelle (choisir une version), suivre ou non, diagnostic d'un titre absent.
- Santé : services, alertes, disques, indexeurs de Prowlarr, liste noire. Limites de partage de Transmission et de qBittorrent.
- Accès Claude (MCP) : Claude lit et pilote tout cela par un serveur MCP intégré (`/mcp`), avec un jeton créé dans les Réglages ; chaque action lui est d'abord décrite, puis confirmée, et va au journal.

**Affiches**

- Choisissez une affiche venant de TMDB, de Fanart.tv ou de ThePosterDB, ou utilisez vos propres images.
- Ajoutez si besoin des retouches : texte, logo, cadre, dégradé, numéro de saison ou badges de qualité.
- Remplissez toute une médiathèque d'un coup : Postero propose une affiche par titre, vous cochez celles à poser.
- L'affiche est écrite à côté du média ou envoyée au serveur. L'ancienne est sauvegardée et se restaure en un clic.

Interface en français ou en anglais (langue du navigateur par défaut), sur ordinateur comme sur téléphone. Tout est gardé dans une base SQLite (`data/app.db`), sauf les anciennes affiches et les polices.

ThePosterDB est désactivé par défaut : Postero ne le contacte qu'à l'ouverture d'un titre, ou sur clic de « Tester », jamais en tâche de fond. Les images TMDB sont réservées à un usage non commercial.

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

1. Dans **Connexions**, ouvrez la ligne du serveur : choisissez Emby, Jellyfin ou Plex, renseignez son URL et une clé API d'administrateur (pour Plex, le jeton X-Plex-Token), puis cliquez sur **Tester**.
2. Avec **Ajouter un service**, ajoutez TMDB (clé API) et, si vous les utilisez, Radarr, Sonarr, Seerr, Fanart.tv ou ThePosterDB.
3. Dans la **Médiathèque**, cliquez sur **Scanner**.

Le mode simulation est actif au départ (Réglages › Écriture) : il n'écrit rien.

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
| `volumes` | `./data` : base SQLite (réglages compris), sauvegardes des anciennes affiches, polices (`data/fonts`). `./import` : vos affiches à importer. Médias en lecture et écriture, **aux mêmes chemins que dans Emby, Jellyfin ou Plex** (sinon, correspondances de chemins dans les Réglages). |
| `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_NAME`, `OIDC_ALLOWED_USERS`, `OIDC_ALLOWED_GROUPS` | Connexion OIDC (Authelia, Authentik, Pocket ID…), en plus du compte local. Adresse de retour : `<PUBLIC_URL>/auth/callback`. |
| `LOCAL_AUTH` | `off` : pas de compte local, connexion par OIDC seulement. Sans OIDC, Postero refuse de démarrer. |
| `PUBLIC_URL` | Adresse publique (OIDC, liens des notifications). En `https://`, le cookie de session n'est envoyé qu'en HTTPS. |
| `FORWARDED_ALLOW_IPS` | Derrière un reverse proxy : son adresse IP. Postero voit alors l'adresse réelle des visiteurs (blocage après 5 mots de passe faux) et le HTTPS. |
| `ALLOWED_HOSTS` | Noms par lesquels on ouvre Postero, séparés par `,`, s'ils ne sont ni dans `PUBLIC_URL`, ni une adresse IP, ni un nom du réseau local : seuls ces noms peuvent créer le compte au premier lancement. |
| `SESSION_DAYS`, `SESSION_SECRET`, `SESSION_SECRET_FILE` | Durée et clé des sessions. Sans clé, une clé est créée et gardée dans la base, avec les clés des services : une copie de `app.db` suffit alors pour ouvrir une session. `SESSION_SECRET_FILE` lit la clé dans un fichier (secret Docker, `/run/secrets/…`) pour la garder hors de la base. |
| `MEDIA_SERVER` | Serveur au premier lancement : `emby` (par défaut), `jellyfin` ou `plex`. |
| `EMBY_URL`, `EMBY_API_KEY`, `TMDB_API_KEY`, `FANART_API_KEY` | Valeurs initiales des réglages. Pour Jellyfin et Plex aussi, `EMBY_URL` et `EMBY_API_KEY` donnent son URL et sa clé (pour Plex, le jeton). |
| `RADARR_URL`, `RADARR_API_KEY`, `SONARR_URL`, `SONARR_API_KEY` | Valeurs initiales de la première instance de Radarr et de Sonarr (Réglages › Connexions). Les autres instances s'ajoutent dans l'interface. |
| `SEERR_URL`, `SEERR_API_KEY` | Valeurs initiales de Seerr dans Réglages › Connexions (demandes, dispo en streaming après TMDB). |
| `PROWLARR_URL`, `PROWLARR_API_KEY` | Valeurs initiales de Prowlarr (indexeurs, santé). |
| `TRANSMISSION_URL`, `TRANSMISSION_USER`, `TRANSMISSION_PASSWORD` | Valeurs initiales de Transmission (file de téléchargement, partage). |
| `QBITTORRENT_URL`, `QBITTORRENT_USER`, `QBITTORRENT_PASSWORD` | Valeurs initiales de qBittorrent (file de téléchargement, partage). |
| `RUTORRENT_URL`, `RUTORRENT_USER`, `RUTORRENT_PASSWORD` | Valeurs initiales de ruTorrent (file de téléchargement ; plugins rpc et diskspace, erasedata pour effacer les fichiers au retrait). |
| `SABNZBD_URL`, `SABNZBD_API_KEY` | Valeurs initiales de SABnzbd (file de téléchargement newsgroup). |
| `NZBGET_URL`, `NZBGET_USER`, `NZBGET_PASSWORD` | Valeurs initiales de NZBGet (file de téléchargement newsgroup). |
| `NOTIFY_URL` | Adresse [Apprise](https://github.com/caronc/apprise/wiki) pour les notifications. |
| `EXCLUDE_DIRS` | Dossiers à ignorer, séparés par `;` (nom ou chemin complet sur le serveur). |
| `POSTERO_UPDATE_CHECK` | `off` : ne plus chercher de nouvelle version sur GitHub (une demande par heure au plus, activée par défaut ; rien ne se met à jour tout seul). |
| `TZ` | Fuseau horaire. |

Sauvegarde : copiez tout le dossier `data/`, Postero arrêté (base `app.db` et ses fichiers `-wal` et `-shm`, avec les réglages, les clés et la clé des sessions ; anciennes affiches ; polices). Gardez-le sur un disque local, pas sur un partage réseau.

## Derrière un reverse proxy

- **HTTPS** : terminé par le proxy. Ajoutez-y HSTS (`Strict-Transport-Security`), que Postero ne pose pas.
- **`FORWARDED_ALLOW_IPS`** : l'adresse IP du proxy, qui doit transmettre `X-Forwarded-For` et `X-Forwarded-Proto`. Sans cela, Postero ne voit ni l'adresse des visiteurs ni le HTTPS (cookie sans `Secure`).
- **`PUBLIC_URL`** (ou `ALLOWED_HOSTS`) : le nom public, en `https://`.
- **Taille des envois** : 1 Gio pour le dépôt d'affiches dans l'import (`/api/import/upload`), 32 Mo ailleurs. Réglez le proxy au moins à cette valeur (`client_max_body_size 1g;` avec nginx).
- **Jeton Claude** : l'adresse `/mcp/<jeton>` apparaît dans les journaux du proxy. Préférez l'en-tête `Authorization: Bearer`, ou masquez ce chemin dans les journaux.
- **OIDC** : renseignez `OIDC_ALLOWED_USERS` ou `OIDC_ALLOWED_GROUPS`, sinon tout compte du fournisseur peut se connecter.
- **Port** : publié sur toutes les interfaces par défaut. Derrière un proxy sur la même machine, limitez-le (`127.0.0.1:8099:8000`).

Exemple Caddy :

```
postero.example.org {
    reverse_proxy 127.0.0.1:8099
    header Strict-Transport-Security "max-age=31536000"
}
```

Exemple nginx :

```nginx
server {
    listen 443 ssl;
    server_name postero.example.org;
    client_max_body_size 1g;
    add_header Strict-Transport-Security "max-age=31536000" always;
    location / {
        proxy_pass http://127.0.0.1:8099;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

## Données personnelles

Le Journal garde un an qui a fait quoi ; l'adresse IP des connexions en est effacée au bout de 30 jours. Les images de TMDB et de Fanart.tv passent par Postero : ces sites ne voient pas l'adresse de votre navigateur, seulement celle du serveur. Les vignettes de ThePosterDB, elles, sont chargées par votre navigateur depuis images.theposterdb.com, sans indiquer de quelle page elles sont demandées. Le serveur, lui, n'interroge que les services que vous avez réglés, et GitHub pour la recherche de nouvelle version (`POSTERO_UPDATE_CHECK`).

## Connexion

Au premier lancement, Postero demande de créer le compte administrateur (nom et mot de passe). OIDC peut s'y ajouter, et le compte local peut être lié à un compte OIDC (Réglages › Compte). Les scripts passent un en-tête Basic avec le nom et le mot de passe. Claude passe par `/mcp` avec le jeton de Réglages › Accès Claude (en-tête `Authorization: Bearer`, ou adresse `/mcp/<jeton>` pour les connecteurs de claude.ai) ; un jeton « Lecture seule » refuse toute action.

Mot de passe oublié :

```bash
docker exec -it postero postero-reset
```

La clé du serveur est une clé d'administrateur, et celles de Radarr et Sonarr permettent de supprimer des médias : n'exposez pas Postero sur Internet sans HTTPS. Les clés ne sont jamais renvoyées au navigateur.

## Licence

Postero est publié sous licence [Apache 2.0](LICENSE).
