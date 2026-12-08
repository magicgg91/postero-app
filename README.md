# Postero

Outil auto-hébergé (Docker) pour remplacer les affiches de vos films, séries, saisons et collections Emby :

- affiches de ThePosterDB (recherche à la demande, artiste préféré au choix), de TMDB, de Fanart.tv, ou vos propres images ;
- retouches : texte, logo du titre, cadre, dégradé, numéro de saison, badges de qualité (4K, HDR, Dolby Vision, Atmos), modèles de style ; chaque couche s'active ou se coupe d'un interrupteur sur sa ligne, sans perdre ses réglages ;
- écriture au bon nom de fichier sur le disque et/ou envoi par l'API d'Emby ;
- sauvegarde de l'ancienne affiche, restauration en un clic, mode simulation, journal avant / après ;
- scan automatique d'Emby, notifications par Apprise, connexion par mot de passe ou OIDC.

## Installation rapide

1. Récupérez le projet :

   ```bash
   git clone https://github.com/magicgg91/postero-app.git postero
   cd postero
   ```

2. Ouvrez `docker-compose.yml` :
   - `user:` : l'utilisateur qui possède vos dossiers de médias (`id` sur l'hôte ; `1000:1000` par défaut) ;
   - `volumes:` : montez vos médias **aux mêmes chemins que dans Emby** (par exemple `/mnt/nas/films:/mnt/nas/films`), en lecture et écriture ;
   - facultatif : `APP_PASSWORD` pour protéger l'interface (voir [Connexion](#connexion)).

3. Créez les dossiers de données au nom de cet utilisateur, puis lancez :

   ```bash
   mkdir -p data import
   sudo chown -R 1000:1000 data import
   docker compose up -d --build
   ```

   Si les dossiers appartiennent à root, le conteneur redémarre en boucle (« Impossible d'écrire dans /data » dans `docker compose logs`).

4. Ouvrez `http://<serveur>:8099`, onglet **Réglages** :
   - URL d'Emby et clé API d'administrateur (Emby > Avancé > Clés API) ;
   - clé API TMDB (gratuite) ;
   - si Emby et Postero voient les médias à des chemins différents : une règle par ligne, `chemin Emby=chemin Postero` ;
   - **Tester la connexion** (Emby) et **Tester les clés** (sources) : une pastille verte ou rouge donne le résultat ; puis **Scanner Emby** dans l'onglet Titres.

5. Le mode simulation est actif au départ : il montre le fichier qui serait écrit sans rien modifier. Essayez un titre, puis décochez-le quand le chemin affiché est le bon.

Mise à jour : `git pull && docker compose up -d --build`.

## Utilisation

- **Titres** : la grille des titres d'Emby, filtrée par type, statut (à traiter, importée, remplacés, ignorés), bibliothèque, « sans affiche » ou « nouveaux (7 jours) ». Sur ordinateur, au-dessus de la grille, une seule ligne : **Scanner Emby** (relit Emby), le tri, **Affichage** (nombre par page, taille des vignettes) et les pages. Un clic ouvre la fiche : sources à gauche, avant / après au centre, retouches à droite. **Enregistrer et suivant** enchaîne les titres. Un modèle de style garde les réglages des retouches, jamais le texte.
- **Import** : déposez des affiches téléchargées à la main ; **Appliquer en lot** pose celles qui correspondent à un seul titre (simulation d'abord).
- **Journal** : trois onglets. **Affiches posées** (avant / après, source et retouches, restauration, recherche et filtres), **Couverture** (un tableau par bibliothèque, chaque chiffre ouvre la liste) et **Scans d'Emby**.
- **Réglages** : Emby, sources d'affiches (TMDB, ThePosterDB et Fanart.tv, chacune dans un bloc repliable avec son interrupteur ; langues, ordre, taille minimale), chemins et dossiers exclus, mode d'écriture, scan automatique, notifications, apparence, nettoyage des sauvegardes et des titres disparus. Les choix courts (thème, mode d'écriture, nom des films, largeur minimale, tri, âge des sauvegardes) se font d'un geste sur une barre de boutons, les options oui/non par des interrupteurs. Une source coupée garde sa clé mais n'est plus interrogée du tout, et son onglet disparaît de la fiche.

Sur ordinateur, un rail d'icônes à gauche (Import et Journal en bas, près des Réglages) et le panneau des filtres toujours affiché à côté de la grille ; les Réglages s'ouvrent partie par partie depuis leur sommaire, **Enregistrer** en haut. Sur téléphone, deux onglets en bas (Titres, Réglages) ; en haut, une barre fixe avec le statut en titre, la loupe (recherche), le thème et Filtres, les types dessous ; filtres dans une feuille courte, ceux qui sont actifs rappelés en une ligne sous les types ; une seule navigation sous les affiches (‹, page en cours, ›), la page en cours ouvre le champ « Page _ / N » ; dans la fiche, le choix de l'affiche se replie en une ligne pour arriver vite aux retouches ; Import et Journal sont en tête des Réglages. Dans les Réglages, **Enregistrer** seulement en haut de chaque sous-page. Le logo (« postero. » ou « p. ») ramène à l'accueil. Sur iPhone, **Partager > Sur l'écran d'accueil** installe Postero comme une app.

## Sources d'affiches

- **TMDB** : affiches sans texte d'abord, puis dans les langues choisies, triées par note, votes ou taille. Logos des titres pour la couche « Logo ».
- **Fanart.tv** (facultatif) : clé personnelle dans **Réglages > Sources d'affiches** ou `FANART_API_KEY`. Une requête à l'ouverture de la fiche, gardée 7 jours.
- **Vos images** : dans la fiche, onglet **Importées** : adresse d'une image, fichier, ou copier-coller (JPEG, PNG, WebP, 25 Mo au plus).
- **ThePosterDB** (désactivé par défaut) : voir ci-dessous.

### ThePosterDB

Cochez la recherche dans **Réglages > Sources d'affiches** et, si vous voulez, indiquez un artiste préféré : ses affiches passent en tête.

- Pas de synchronisation : à l'ouverture d'un titre, une recherche puis la page du titre (deux requêtes), réponses gardées 30 jours.
- La fiche montre les 24 affiches les plus téléchargées ; **Voir plus** charge les 24 suivantes, une requête par clic.
- Une requête à la fois (3 s d'écart par défaut) ; pause d'une heure sur un refus (403 ou 429).
- Le cookie de session est facultatif ; il ne sert que si le site refuse le téléchargement sans connexion.

Les conditions d'utilisation de ThePosterDB interdisent l'accès automatisé et réservent les affiches à un usage personnel. Activer la recherche est un choix personnel qui peut conduire le site à bloquer votre compte ou votre adresse. Ne redistribuez pas les fichiers. Sans la recherche, déposez simplement vos téléchargements dans l'onglet Import.

Noms de fichiers reconnus à l'import :

| Cas | Exemple |
| --- | --- |
| Film | `Dune (2021).jpg` |
| Série | `Severance (2022).jpg` |
| Saison | `Severance (2022) - Season 1.jpg`, `... - S01.jpg`, `... - Specials.jpg` |
| Avec identifiant TMDB (le plus fiable) | `Dune (2021) {tmdb-438631}.jpg` |
| Sous-dossier du titre | `Dune (2021)/poster.jpg` |

## Où l'affiche est écrite

| Cas | Fichier |
| --- | --- |
| Film dans son propre dossier | `poster.jpg` |
| Film dans un dossier partagé | `<nom du fichier vidéo>-poster.jpg` |
| Série | `poster.jpg` dans le dossier de la série |
| Saison | `season01-poster.jpg` (ou `season-specials-poster.jpg`) dans le dossier de la série |
| Collection | toujours par l'API d'Emby |

Avant d'écrire, Postero copie dans `data/backups/` les images qu'Emby pourrait lire à la place (`folder.jpg`, `cover.jpg`…) puis les retire ; **Restaurer** dans le journal remet tout en place. Modes d'écriture : **fichier**, **API** ou **les deux**.

## Connexion

Sans réglage, l'interface est ouverte à quiconque l'atteint. Dans le compose :

- **Mot de passe** : `APP_PASSWORD` (5 essais par 5 minutes, session de 30 jours).
- **OIDC** (Authelia, Authentik, Pocket ID, Keycloak…) : adresse de retour `<PUBLIC_URL>/auth/callback`, puis `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `PUBLIC_URL`, et pour limiter l'accès `OIDC_ALLOWED_USERS` ou `OIDC_ALLOWED_GROUPS`.

Les deux méthodes peuvent cohabiter.

## Variables utiles

| Variable | Rôle |
| --- | --- |
| `EMBY_URL`, `EMBY_API_KEY`, `TMDB_API_KEY`, `FANART_API_KEY` | Valeurs initiales des réglages |
| `EXCLUDE_DIRS` | Dossiers à ignorer, séparés par `;` (nom ou chemin Emby complet) |
| `NOTIFY_URL` | Adresse [Apprise](https://github.com/caronc/apprise/wiki) (ntfy, Telegram, Discord…) |
| `PUBLIC_URL` | Adresse publique (OIDC, lien dans les notifications) |
| `SESSION_DAYS`, `SESSION_SECRET` | Durée et clé des sessions |

## Données et sécurité

- `data/` contient les réglages et les clés (`settings.json`, droits 600), la base, les sauvegardes et les caches. Les clés ne sont jamais renvoyées au navigateur.
- La clé Emby est une clé d'administrateur : n'exposez pas Postero sur Internet sans connexion et sans HTTPS.
- Polices personnalisées : fichiers `.ttf` ou `.otf` dans `data/fonts`.

## Développement

```bash
pip install -r requirements.txt
DATA_DIR=./data IMPORT_DIR=./import uvicorn app.main:app --reload
pytest
```

Les images TMDB sont limitées à un usage non commercial.
