# Postero

Outil auto-hébergé (conteneur Docker) pour remplacer les affiches de vos films et séries Emby :

- affiche importée d'un artiste (par exemple RedHeadJedi sur ThePosterDB) si elle existe pour le titre,
- sinon affiche TMDB, personnalisable (texte, police, couleur, cadre et son épaisseur, dégradé),
- enregistrement au bon endroit du disque (nom de fichier attendu par Emby) et/ou envoi direct à Emby par l'API,
- sauvegarde de l'ancienne affiche et restauration en un clic, mode simulation, journal.

## Démarrage

Créez d'abord les dossiers de données et donnez-les à l'utilisateur indiqué par `user:` dans `docker-compose.yml` (`1000:1000` par défaut). Sinon Docker les crée au nom de root, le conteneur ne peut pas y écrire et redémarre en boucle (« Impossible d'écrire dans /data » dans `docker compose logs`).

```bash
mkdir -p data import
sudo chown -R 1000:1000 data import
docker compose up -d --build
```

Ouvrez `http://<serveur>:8099`, puis l'onglet **Réglages** :

1. URL d'Emby et clé API (tableau de bord Emby > Avancé > Clés API). L'envoi d'image par l'API exige une clé d'administrateur.
2. Clé API TMDB (gratuite, à demander sur le site de TMDB).
3. Si Emby et l'outil ne voient pas les médias au même chemin, une règle par ligne : `chemin vu par Emby=chemin vu par l'outil`, par exemple `/mnt/nas/films=/media/films`.
4. Testez les connexions, puis cliquez sur **Scanner Emby** dans l'onglet Titres.

Le mode simulation est actif au premier lancement : il montre le fichier qui serait écrit sans rien modifier. Décochez-le quand le chemin affiché est le bon.

## Affiches de RedHeadJedi (ThePosterDB)

Deux façons d'alimenter l'outil, qui se combinent :

**1. Recherche à la demande sur ThePosterDB (désactivée par défaut).** Dans Réglages, cochez la recherche ThePosterDB et vérifiez le profil (`RedHeadJedi`). Aucune synchronisation en continu : quand vous ouvrez un titre d'Emby, l'affiche actuelle s'affiche d'abord, puis l'outil fait une seule recherche dans le profil (page filtrée sur le titre, titre original d'abord, puis titre affiché). Le résultat est gardé 30 jours ; « Relancer la recherche » force une nouvelle requête. Les images ne sont téléchargées que lorsqu'elles s'affichent, puis gardées dans `data/tpdb-cache`. Le cookie de session (copié depuis votre navigateur connecté) est facultatif ; il ne sert que si le site refuse le téléchargement sans connexion.

**2. Import de fichiers.** Déposez dans l'onglet Import (ou dans `./import`) des affiches téléchargées à la main, sans activer la recherche.

Les conditions d'utilisation de ThePosterDB interdisent le scraping et l'accès automatisé hors de leurs interfaces publiées, et réservent les affiches à un usage personnel et non commercial. Activer la recherche est donc un choix personnel qui peut conduire le site à bloquer votre compte ou votre adresse. L'outil réduit la charge : une requête à la fois (délai réglable, 3 s par défaut), recherche à l'ouverture d'un titre seulement, cache. Sur une réponse 403 ou 429, la recherche se met en pause une heure sans insister. Ne publiez ni ne redistribuez les fichiers.

Limites actuelles :

- Elle n'a pas pu être testée contre le vrai site au moment de l'écriture. Le filtre `?term=` du profil est déduit du lien de pagination observé (`?term=Dune&page=2`) ; l'analyse des pages repose sur la structure observée (liens `/posters/{ID}`, titre en texte « Nom (année) », saisons « - Season N »). Si aucune affiche n'est trouvée alors qu'elle existe, la dernière page lue est enregistrée dans `data/tpdb-last-page.html` pour adapter `app/tpdb.py` ou `app/tpdb_parse.py`.
- Le téléchargement de l'image passe par `https://theposterdb.com/api/assets/{ID}` : l'identifiant d'affiche sert d'identifiant d'image, ce qui est à confirmer.
- Seule l'affiche représentant chaque set est trouvée, pas les autres affiches du même set.

Noms de fichiers reconnus pour l'import manuel :

| Cas | Exemple |
| --- | --- |
| Film | `Dune (2021).jpg` |
| Série | `Severance (2022).jpg` |
| Saison | `Severance (2022) - Season 1.jpg`, `... - S01.jpg`, `... - Specials.jpg` |
| Avec identifiant TMDB (le plus fiable) | `Dune (2021) {tmdb-438631}.jpg` |
| Sous-dossier du titre | `Dune (2021)/poster.jpg` |

La correspondance se fait par identifiant TMDB s'il figure dans le nom, sinon par titre et année, y compris le titre original d'Emby. Elle est toujours à confirmer par vous.

## Où l'affiche est écrite

| Cas | Fichier |
| --- | --- |
| Film dans son propre dossier | `poster.jpg` |
| Film dans un dossier partagé | `<nom du fichier vidéo>-poster.jpg` |
| Série | `poster.jpg` dans le dossier de la série |
| Saison | `season01-poster.jpg` (ou `season-specials-poster.jpg`) dans le dossier de la série |

Avant d'écrire, l'outil copie dans `data/backups/` les images existantes qu'Emby pourrait lire à la place (`folder.jpg`, `cover.jpg`…), puis les retire du dossier. Le bouton **Restaurer** du journal remet tout en place.

Trois modes dans les réglages : **fichier** (écriture sur disque puis demande de rafraîchissement à Emby), **API** (envoi direct à Emby, à utiliser pour les collections ou si l'outil n'a pas accès aux dossiers), **les deux**.

## À valider sur votre serveur

Ces points reposent sur la documentation d'Emby et sur des échanges de forum, pas sur un test contre votre serveur. Essayez-les d'abord sur un seul titre, avec la sauvegarde active :

- Tout le code de l'API (FastAPI) : il n'a été vérifié que par relecture et compilation, faute de pouvoir installer les dépendances là où il a été écrit. `pytest` lance les tests de bout en bout contre un faux serveur Emby ; lancez-le avant la première utilisation.
- La lecture de la bibliothèque par `GET /Items` avec une clé API (l'outil bascule sur `/Users/<id>/Items` si Emby la refuse).
- L'envoi d'image par `POST /Items/{id}/Images/Primary` : corps encodé en base64 avec le type MIME de l'image.
- Le rafraîchissement demandé après écriture d'un fichier : si Emby n'affiche pas la nouvelle affiche, lancez « Actualiser les métadonnées » sur le titre dans Emby, ou utilisez le mode API.
- Pour les films à versions multiples, Emby n'utilise `poster.jpg` que si le nom du fichier avant le premier tiret correspond au nom du dossier.

## Données et sécurité

- `data/settings.json` contient vos clés (droits 600) ; elles ne sont jamais renvoyées au navigateur.
- La clé API d'Emby est une clé d'administrateur : n'exposez pas l'outil sur Internet sans `APP_PASSWORD` et sans reverse proxy HTTPS.
- Polices personnalisées : déposez des fichiers `.ttf` ou `.otf` dans `data/fonts`, elles apparaissent dans l'éditeur.

## Développement

```bash
pip install -r requirements.txt
DATA_DIR=./data IMPORT_DIR=./import uvicorn app.main:app --reload
pytest
```

Licence du code : à votre convenance. Les images TMDB sont limitées à un usage non commercial.
