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

- Activez une connexion (`APP_PASSWORD` ou OIDC) : sans elle, l'interface est ouverte à quiconque l'atteint.
- Hors de votre réseau local, passez par HTTPS (reverse proxy) et renseignez `PUBLIC_URL` et `FORWARDED_ALLOW_IPS`.
- La clé du serveur multimédia est une clé d'administrateur : ne la partagez pas, ne publiez pas le dossier `data/`.
