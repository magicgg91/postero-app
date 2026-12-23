# Sécurité

## Signaler une faille

Merci de ne pas ouvrir d'issue publique pour une faille de sécurité.

Utilisez le signalement privé de GitHub : onglet **Security** du dépôt, puis **Report a vulnerability**
(<https://github.com/magicgg91/postero-app/security/advisories/new>).

Si ce formulaire n'est pas proposé, ouvrez une issue sans aucun détail technique, en demandant un moyen de contact
privé.

Indiquez la version de Postero (Réglages › À propos), les étapes pour reproduire et l'impact. Vous recevrez une
réponse sous quelques jours ; le correctif est publié dans une nouvelle image, puis l'avis est rendu public.

## Versions suivies

Seule la dernière image publiée (`ghcr.io/magicgg91/postero-app:latest`) reçoit des correctifs.

## Bon usage

- Créez le compte administrateur dès le premier lancement (ou configurez OIDC) : tant qu'il n'existe pas, la première personne qui ouvre Postero peut le créer.
- Hors de votre réseau local, passez par HTTPS (reverse proxy) et renseignez `PUBLIC_URL` et `FORWARDED_ALLOW_IPS`.
- La clé du serveur multimédia est une clé d'administrateur, et celles de Radarr et Sonarr permettent de supprimer des médias : ne les partagez pas, ne publiez pas le dossier `data/` (toutes les clés sont dans sa base).
- La suppression de médias est coupée par défaut : autorisez-la service par service (Réglages › Suppression).
