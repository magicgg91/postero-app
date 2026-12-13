"""Erreur à montrer telle quelle : un message écrit pour la personne (en français, sans détail interne).

Les autres erreurs (ValueError d'une bibliothèque, d'un int() raté…) ne sont jamais recopiées vers le navigateur :
il reçoit « Requête invalide » et le détail va au journal du conteneur."""


class UserError(ValueError):
    pass
