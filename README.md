# Postero

Outil auto-hébergé (conteneur Docker) pour remplacer les affiches de vos films et séries Emby :

- affiche importée d'un artiste (par exemple RedHeadJedi sur ThePosterDB) si elle existe pour le titre,
- sinon affiche TMDB, personnalisable (texte avec contour, taille automatique et sous-titre à la ligne, police, couleur, cadre et son épaisseur, dégradé, logo du titre à la place du texte, numéro de saison en grand) ; les affiches sans texte passent d'abord, puis celles des langues choisies, dans l'ordre réglé dans **Réglages > Sources d'affiches** (flèches pour monter ou descendre une langue, croix pour la retirer). Dans chaque langue, elles sont rangées par note, par nombre de votes ou par taille, et celles de moins de 1000 px de large (réglable) sont masquées jusqu'à un clic,
- ou une image de votre choix, ajoutée dans la fiche du titre par son adresse, par un copier-coller ou depuis un fichier,
- enregistrement au bon endroit du disque (nom de fichier attendu par Emby) et/ou envoi direct à Emby par l'API,
- sauvegarde de l'ancienne affiche et restauration en un clic (ou pour toute une bibliothèque), mode simulation, journal avec miniatures avant / après,
- couverture par bibliothèque (titres remplacés, à traiter, ignorés, sans affiche) et historique des scans d'Emby, en tête du Journal,
- affiches de Fanart.tv (clé personnelle facultative), collections Emby, badges de qualité (4K, HDR, Dolby Vision, Atmos), notifications par Apprise.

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

Sur téléphone et tablette, les onglets (Titres, Import, Journal, Réglages) sont en bas de l'écran. En haut de la liste, une seule ligne reste en place en faisant défiler : la recherche, le bouton **Filtres** (avec le nombre de filtres actifs) et le bouton clair / sombre. Le bouton Filtres ouvre une feuille qui monte du bas avec le statut, la bibliothèque, le type, « affiner », le tri, le nombre par page, la taille des vignettes et le scan d'Emby ; on la ferme en la tirant vers le bas. Sous la recherche, les filtres en cours servent de raccourcis, et la page en cours reste au-dessus des onglets avec ses flèches.

Sur ordinateur, la navigation tient dans un rail d'icônes à gauche (Titres, Import, Journal ; en bas le thème, Réglages et le compte connecté). À côté du rail, sur la page des titres, le panneau **Filtres** regroupe le type (Tous, Films, Séries, Saisons, Collections), le statut, les bibliothèques et les autres filtres : il s'élargit ou se rétrécit en tirant son bord droit (double-clic : largeur d'origine) et se masque avec le bouton en haut du panneau ; le bouton **Filtres** au-dessus de la grille le rouvre et indique le nombre de filtres actifs. Le panneau s'efface aussi sur la fiche d'un titre et dans les autres pages. Sur téléphone, la barre d'onglets reste en bas ; le type se choisit dans les onglets sous la recherche, des raccourcis donnent le statut, la bibliothèque, **Sans affiche** et **Nouveaux**, et la feuille **Filtres** liste les bibliothèques une par ligne. La taille des vignettes (petites, moyennes, grandes) se choisit au-dessus de la grille. **Par page** se compte en lignes de vignettes (5, 10, 20 ou 40 lignes ; le nombre de titres correspondant est indiqué) : la dernière ligne d'une page est toujours complète, et le nombre de titres suit la largeur de l'écran et la taille des vignettes, en gardant les mêmes titres à l'écran. Ces choix restent sur l'appareil.

L'interface suit le mode clair ou sombre de l'appareil ; le bouton lune / soleil (dans le rail au-dessus de Réglages sur ordinateur, en haut des pages Import, Journal et Réglages sur téléphone) bascule entre les deux, et **Réglages > Apparence** permet aussi de revenir au choix du système, appareil par appareil. Les Réglages sont rangés par sujet (Emby, sources d'affiches, fichiers et chemins, écriture, notifications, apparence, compte, sauvegardes), avec un sommaire pour aller directement à chacun. Sur iPhone, **Partager > Sur l'écran d'accueil** installe Postero comme une app (plein écran, avec son icône).

Pour garder la liste à jour sans y penser, choisissez une fréquence dans **Réglages > Scan automatique d'Emby** (toutes les heures, 6 h, 12 h, une fois par jour ou par semaine ; « Jamais » par défaut). Le scan automatique ne lit qu'Emby, jamais ThePosterDB, et n'écrit rien. Les titres apparus depuis moins de 7 jours portent un badge « Nouveau » et se retrouvent avec le filtre **Nouveaux (7 jours)**. Si un scan automatique échoue, l'erreur s'affiche dans les réglages et un nouvel essai a lieu à l'échéance suivante.

Aucun dossier n'est écarté d'office. Pour laisser de côté des dossiers (bonus, « Specials », une bibliothèque d'enfants…), indiquez-les dans **Réglages > Dossiers exclus**, une règle par ligne, ou dans la variable `EXCLUDE_DIRS` du compose, séparés par `;`. Ceux du compose s'appliquent toujours, en plus de ceux des réglages. Une règle est soit un nom de dossier, cherché à n'importe quel niveau du chemin (`Specials`), soit un chemin Emby complet, qui exclut le dossier et tout ce qu'il contient (`/mnt/nas/films/Enfants`). Les majuscules sont ignorées. Le changement prend effet tout de suite, sans nouveau scan.

**Notifications** (**Réglages > Notifications**, facultatif) : une adresse [Apprise](https://github.com/caronc/apprise/wiki) par ligne couvre Telegram, ntfy, Discord, Gotify, le courriel… (par exemple `ntfys://ntfy.sh/mon-sujet`). Après un scan automatique, Postero envoie la liste des titres apparus, seulement s'il y en a (rien au tout premier scan). Sur erreur, si la case est cochée : scan automatique raté (une seule fois jusqu'au prochain scan réussi) et ThePosterDB en pause après un refus. Le bouton **Tester** envoie un message d'essai, avec l'adresse tapée ou, si le champ est vide, celle enregistrée. Comme les clés, les adresses ne sont jamais renvoyées au navigateur (elles contiennent souvent un jeton) ; elles peuvent aussi venir de la variable `NOTIFY_URL`. Avec `PUBLIC_URL`, le message se termine par le lien vers Postero.

Le mode simulation est actif au premier lancement : il montre le fichier qui serait écrit sans rien modifier. Décochez-le quand le chemin affiché est le bon.

## Affiches de RedHeadJedi (ThePosterDB)

Deux façons d'alimenter l'outil, qui se combinent :

**1. Recherche à la demande sur ThePosterDB (désactivée par défaut).** Dans Réglages, cochez la recherche ThePosterDB et vérifiez le profil préféré (`RedHeadJedi`). Aucune synchronisation en continu : quand vous ouvrez un titre d'Emby, l'affiche actuelle s'affiche d'abord, puis l'outil cherche le titre sur ThePosterDB (titre original d'abord, titre affiché ensuite seulement si le premier ne donne rien) et lit la page de ce titre (ou de la saison). Cela fait deux requêtes à la première ouverture ; les deux réponses sont gardées 30 jours, donc aucune requête aux ouvertures suivantes. « Relancer la recherche » force de nouvelles requêtes. La fiche montre les 24 affiches les plus téléchargées, tous artistes confondus, celles du profil préféré en tête, avec un lien vers la page du titre sur ThePosterDB. « Voir plus » charge les 24 suivantes : une requête par clic, jamais automatiquement, chaque page gardée 30 jours elle aussi. Les vignettes viennent du serveur d'images du site et sont chargées par le navigateur ; l'image en pleine résolution n'est téléchargée que pour l'affiche choisie, puis gardée dans `data/tpdb-cache`. Le cookie de session (copié depuis votre navigateur connecté) est facultatif ; il ne sert que si le site refuse le téléchargement sans connexion.

**2. Import de fichiers.** Déposez dans l'onglet Import (ou dans `./import`) des affiches téléchargées à la main, sans activer la recherche.

**Appliquer en lot les affiches importées.** Dans l'onglet Import, **Appliquer en lot** pose telles quelles les affiches importées de tous les titres d'une bibliothèque (ou de toutes) qui en ont exactement une. **Simuler** liste d'abord chaque titre, le fichier importé et l'endroit où il serait écrit, sans rien écrire ; la pose avance ensuite en tâche de fond avec sa progression et passe au journal comme une pose à la main. Un titre qui a plusieurs affiches importées possibles est laissé de côté et listé, pour le choisir dans sa fiche.

**3. Ajout depuis la fiche.** Dans l'onglet **Importées** de la fiche d'un titre : collez l'adresse d'une image et cliquez sur **Ajouter**, choisissez un fichier, ou collez directement une image copiée (Ctrl + V) n'importe où dans la fiche. JPEG, PNG ou WebP, 25 Mo au plus. L'image est gardée pour ce titre dans `data/manual` et se retouche comme les autres ; la croix sur sa vignette la retire. Par sécurité, seules les adresses publiques en http ou https sont acceptées (jamais le réseau local ni le serveur lui-même).

Les conditions d'utilisation de ThePosterDB interdisent le scraping et l'accès automatisé hors de leurs interfaces publiées, et réservent les affiches à un usage personnel et non commercial. Activer la recherche est donc un choix personnel qui peut conduire le site à bloquer votre compte ou votre adresse. L'outil réduit la charge : une requête à la fois (délai réglable, 3 s par défaut), recherche à l'ouverture d'un titre seulement, cache. Sur une réponse 403 ou 429, la recherche se met en pause une heure sans insister. Ne publiez ni ne redistribuez les fichiers.

Limites actuelles :

- À l'ouverture, seule la première page d'affiches d'un titre est lue (24 affiches, triées par nombre de téléchargements) : une affiche peu téléchargée du profil préféré peut n'apparaître qu'après « Voir plus ».
- L'analyse repose sur la structure des pages relevée en décembre 2026. Si le site change, la dernière page lue est enregistrée dans `data/tpdb-last-page.html` pour adapter `app/tpdb_parse.py`.

Noms de fichiers reconnus pour l'import manuel :

| Cas | Exemple |
| --- | --- |
| Film | `Dune (2021).jpg` |
| Série | `Severance (2022).jpg` |
| Saison | `Severance (2022) - Season 1.jpg`, `... - S01.jpg`, `... - Specials.jpg` |
| Avec identifiant TMDB (le plus fiable) | `Dune (2021) {tmdb-438631}.jpg` |
| Sous-dossier du titre | `Dune (2021)/poster.jpg` |

La correspondance se fait par identifiant TMDB s'il figure dans le nom, sinon par titre et année, y compris le titre original d'Emby. Elle est toujours à confirmer par vous.

## Fanart.tv

Facultatif : avec une clé API personnelle Fanart.tv (gratuite, à demander sur le site de Fanart.tv) dans **Réglages > Sources d'affiches**, la fiche d'un titre gagne un onglet **Fanart** : affiches du film, de la série ou de la saison, dans l'ordre des langues des Réglages (« sans texte » pour les affiches marquées sans langue), puis par nombre de « j'aime ». Une requête à l'ouverture de la fiche, réponse gardée 7 jours. Les films sont cherchés par leur numéro TMDB, les séries et les saisons par le numéro TVDB de la série, lus dans Emby au scan (relancez un scan après la mise à jour). Seules les images d'`assets.fanart.tv` sont lues. La clé n'est jamais renvoyée au navigateur ; elle peut aussi venir de la variable `FANART_API_KEY`.

## Collections

Les collections d'Emby (sagas) apparaissent dans la bibliothèque **Collections** et sous le type **Collections** de la grille. Leurs sources : les affiches de la saga sur TMDB (cherchée d'après le nom, sans « Collection » ni « Saga ») et vos imports. Une collection n'a pas de dossier dans la médiathèque : son affiche part toujours par l'API d'Emby, quel que soit le mode d'écriture, après une sauvegarde de l'affiche actuelle (restauration depuis le journal comme pour les autres titres). ThePosterDB et Fanart.tv ne sont pas interrogés pour les collections.

## Retouches, logos et saisons

Les retouches (cadre, dégradé, textes) sont retenues d'une affiche à l'autre sur l'appareil, et peuvent être enregistrées comme modèles de style. Le texte 1 prend le nom du titre suivant. Dans la fiche, les retouches sont rangées par blocs (cadre, dégradé, logo, textes, badges, numéro de saison), un point vert marquant ceux qui sont actifs : au choix dans **Réglages > Apparence**, des blocs repliables (un seul ouvert à la fois) ou des onglets. Le bloc ouvert reste le même d'un titre à l'autre ; la liste des modèles de style est en haut de la colonne.

- **Logo** : la couche « Logo » remplace le texte 1 par le logo détouré du titre fourni par TMDB (dans l'ordre des langues des Réglages ; les logos d'une saison sont ceux de la série). Largeur et hauteur maximales, position, ombre, et option « une seule couleur » (le logo garde sa forme et prend la couleur choisie). Retenue d'un titre à l'autre, la couche prend le premier logo du titre suivant ; sans logo TMDB, le texte 1 reste.
- **Saisons** : une saison a son propre style retenu. Le texte 1 y prend le nom de la série, et la couche « Numéro de saison » écrit « SAISON 2 » en grand (`{n}` devient le numéro, `{nn}` le numéro sur deux chiffres ; la saison 0 prend le texte des spéciaux). « Prendre l'affiche de la série comme fond » choisit en un clic l'affiche actuelle de la série dans Emby : toutes les saisons gardent la même image, avec leur numéro.
- **Série et toutes ses saisons** : dans la fiche d'une série, choisissez l'image et ses retouches, puis **Série et saisons…**. Les aperçus de la série et de chaque saison s'affichent côte à côte (même image, même style, chaque saison avec son numéro selon le style retenu pour les saisons ; le titre passe au-dessus du numéro). Décochez ceux à laisser, **Simuler** pour voir ce qui serait écrit, puis **Enregistrer tout**.
- **Badges de qualité** (films) : la couche « Badges de qualité » pose 4K, HDR, Dolby Vision et Atmos dans le coin choisi, d'après les flux du film lus dans Emby au scan (Dolby Vision remplace HDR ; chaque badge peut être décoché). La qualité s'affiche aussi sous le titre dans la fiche. Le badge est écrit dans l'image : un film qui passe en 4K plus tard garde son ancienne affiche, à refaire à la main.

## Où l'affiche est écrite

| Cas | Fichier |
| --- | --- |
| Film dans son propre dossier | `poster.jpg` |
| Film dans un dossier partagé | `<nom du fichier vidéo>-poster.jpg` |
| Série | `poster.jpg` dans le dossier de la série |
| Saison | `season01-poster.jpg` (ou `season-specials-poster.jpg`) dans le dossier de la série |

Avant d'écrire, l'outil copie dans `data/backups/` les images existantes qu'Emby pourrait lire à la place (`folder.jpg`, `cover.jpg`…), puis les retire du dossier. Le bouton **Restaurer** du journal remet tout en place. Les sauvegardes s'accumulent au fil des changements : **Réglages > Sauvegardes des anciennes affiches** affiche leur taille et supprime celles de plus de 3 mois, 6 mois, 1 an ou 2 ans, après confirmation. Pour chaque titre, celles qui permettent de revenir à l'affiche d'avant Postero sont toujours gardées ; les entrées nettoyées ne se restaurent plus une par une depuis le journal. Le journal montre pour chaque affiche posée une miniature de l'affiche d'avant et de celle d'après (gardées dans `data/thumbs/`, quelques ko chacune). Dans le même encadré, **Titres disparus d'Emby** liste ce que Postero garde encore pour des titres absents du dernier scan (journal, sauvegardes, images ajoutées), avec leur taille, et le supprime après confirmation. Un titre dont le nom existe encore dans Emby n'est pas coché d'office : il a peut-être seulement changé d'identifiant, et ses sauvegardes permettent alors encore de revenir à l'affiche d'origine. **Revenir aux affiches d'origine**, toujours dans cet encadré, fait « Revenir à l'origine » pour tous les titres d'une bibliothèque (ou de toutes) : le nombre de titres concernés est annoncé avant, une confirmation est demandée, la restauration avance en tâche de fond avec sa progression, et en mode simulation rien n'est écrit (la liste des titres concernés s'affiche seulement).

Trois modes dans les réglages : **fichier** (écriture sur disque puis demande de rafraîchissement à Emby), **API** (envoi direct à Emby, à utiliser pour les collections ou si l'outil n'a pas accès aux dossiers), **les deux**.

## À valider sur votre serveur

Déjà essayé sur une vraie installation (décembre 2026) : le conteneur Docker avec connexion OIDC, la lecture de la bibliothèque, l'envoi d'image à Emby par l'API (modes « API » et « les deux ») avec le rafraîchissement, le nommage des fichiers dans une vraie médiathèque, et la recherche ThePosterDB sur le vrai site. Les tests de bout en bout (`pytest`, contre un faux serveur Emby) passent.

Pas encore essayé hors des tests : à faire d'abord sur un seul titre, avec la sauvegarde active.

- **Safari sur iPhone** : l'interface n'a été essayée que dans Chromium, à la taille d'un iPhone 16.
- **OIDC** : un seul fournisseur a été essayé ; un autre peut demander un réglage différent des groupes ou des scopes.
- **Nommage particulier** : films à versions multiples (Emby n'utilise `poster.jpg` que si le nom du fichier avant le premier tiret correspond au nom du dossier), film dans un dossier partagé, saison des spéciaux, collections.
- **Restauration et nettoyage des sauvegardes** sur une vraie médiathèque : « Restaurer », « Revenir à l'origine », « Revenir aux affiches d'origine » pour une bibliothèque, suppression des anciennes sauvegardes et des titres disparus.
- **Mode « fichier » seul** : si Emby n'affiche pas la nouvelle affiche après le rafraîchissement demandé, lancez « Actualiser les métadonnées » sur le titre dans Emby, ou utilisez le mode API.
- **Ajout d'une image par adresse** : essayé seulement avec des téléchargements simulés.
- **Logos TMDB** : essayés avec de faux logos ; un logo très large ou très haut peut demander d'ajuster la largeur ou la hauteur maximale.
- **Fanart.tv** : essayé seulement avec un faux serveur ; à valider avec une vraie clé (numéros TVDB lus dans Emby, vignettes `preview`).
- **Collections Emby** : lecture des collections et envoi par l'API essayés avec un faux Emby seulement ; à valider sur une vraie collection, de préférence en simulation d'abord.
- **Badges de qualité** : la détection (4K, HDR, Dolby Vision, Atmos) se fonde sur les champs des flux d'Emby ; à vérifier sur de vrais fichiers, en particulier Dolby Vision et Atmos.
- **Notifications** : envoi par Apprise simulé dans les tests ; à essayer avec le bouton **Tester** sur votre service.
- **Appliquer en lot** et **Série et saisons** : à essayer d'abord en simulation sur une petite bibliothèque.

## Connexion

Sans réglage, l'interface est ouverte à quiconque l'atteint. Dès qu'une méthode est configurée dans le compose, une page de connexion protège tout, et la session dure 30 jours (`SESSION_DAYS`). La déconnexion est dans **Réglages > Compte**.

- **Mot de passe** : `APP_PASSWORD`. Après 5 essais manqués en 5 minutes, il faut attendre. Changer le mot de passe ferme les sessions ouvertes avec l'ancien. Un en-tête `Authorization: Basic` avec ce mot de passe reste accepté, pour les scripts.
- **OIDC** (Authelia, Authentik, Pocket ID, Keycloak…) : déclarez Postero comme client dans votre fournisseur, avec l'adresse de retour `https://postero.example.com/auth/callback`, puis renseignez :
  - `OIDC_ISSUER` : l'adresse du fournisseur (celle qui sert `/.well-known/openid-configuration`) ;
  - `OIDC_CLIENT_ID` et `OIDC_CLIENT_SECRET` (le secret peut manquer pour un client public : PKCE est toujours utilisé) ;
  - `PUBLIC_URL` : l'adresse publique de Postero, pour l'adresse de retour et le cookie « Secure » en HTTPS ;
  - facultatif : `OIDC_NAME` (libellé du bouton), `OIDC_ALLOWED_USERS` (identifiants ou e-mails, séparés par des virgules), `OIDC_ALLOWED_GROUPS` (groupes ; le scope `groups` est alors demandé), `OIDC_GROUPS_CLAIM` (`groups` par défaut), `OIDC_SCOPES`.

  Sans `OIDC_ALLOWED_USERS` ni `OIDC_ALLOWED_GROUPS`, tout compte du fournisseur peut entrer : limitez l'accès d'un côté ou de l'autre.

Les deux méthodes peuvent cohabiter. Les sessions sont signées avec `SESSION_SECRET`, ou à défaut avec une clé générée dans `data/session_secret` (à ne pas partager).

## Données et sécurité

- `data/settings.json` contient vos clés (droits 600) ; elles ne sont jamais renvoyées au navigateur.
- La clé API d'Emby est une clé d'administrateur : n'exposez pas l'outil sur Internet sans connexion (mot de passe ou OIDC) et sans reverse proxy HTTPS.
- Polices personnalisées : déposez des fichiers `.ttf` ou `.otf` dans `data/fonts`, elles apparaissent dans l'éditeur.

## Développement

```bash
pip install -r requirements.txt
DATA_DIR=./data IMPORT_DIR=./import uvicorn app.main:app --reload
pytest
```

Licence du code : à votre convenance. Les images TMDB sont limitées à un usage non commercial.
