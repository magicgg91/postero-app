"""Noms des genres : anglais ↔ français, et rapprochement automatique pour l'affichage et les filtres (voir canon)."""
import unicodedata

# Genres de TMDB (source des métadonnées d'Emby et de Jellyfin) : nom anglais → nom français
EN_FR = {
    "Adventure": "Aventure", "Comedy": "Comédie", "Documentary": "Documentaire", "Drama": "Drame", "Family": "Familial",
    "Fantasy": "Fantastique", "History": "Histoire", "Horror": "Horreur", "Music": "Musique", "Mystery": "Mystère",
    "Science Fiction": "Science-Fiction", "War": "Guerre", "TV Movie": "Téléfilm", "Action & Adventure": "Action & Aventure",
    "Kids": "Enfants", "News": "Actualités", "Reality": "Réalité", "Sci-Fi & Fantasy": "Science-Fiction & Fantastique",
    "Soap": "Feuilleton", "War & Politics": "Guerre & Politique", "Biography": "Biographie", "Sport": "Sport",
    "Musical": "Comédie musicale", "Suspense": "Suspense", "Children": "Enfants", "Mini-Series": "Mini-série",
}
FR = set(EN_FR.values())
# Rapprochement automatique (retour du 26 décembre 2026 : « 100 Comédie et 100 Comedy, je dois voir 200 Comédie, sans
# remplacement ») : chaque genre connu a une clé, son nom français ; l'interface l'affiche dans sa langue. Pour
# l'affichage et les filtres seulement : rien n'est écrit dans le serveur (la fusion reste pour corriger les fiches).
ALIASES = {"Sci-Fi": "Science-Fiction", "SciFi": "Science-Fiction", "Famille": "Familial", "Animé": "Animation",
           "Anime": "Animation", "Policier": "Crime", "Romantique": "Romance", "Biopic": "Biographie",
           "Documentaires": "Documentaire", "Science Fiction & Fantasy": "Science-Fiction & Fantastique"}


def _norm(g: str) -> str:
    s = unicodedata.normalize("NFKD", g).encode("ascii", "ignore").decode().casefold()
    return "".join(ch for ch in s if ch.isalnum())


_CANON = {_norm(k): v for k, v in (*EN_FR.items(), *((f, f) for f in FR), *ALIASES.items())}


def canon(g: str) -> str:
    """Nom commun d'un genre, anglais ou français, quelle que soit l'écriture (« Comedy », « comédie » → « Comédie ») ;
    un genre inconnu reste tel quel."""
    return _CANON.get(_norm(g), g)
