"""Mot de passe oublié : « docker exec -it postero postero-reset » (ou python -m app.reset_password).

Demande un nouveau mot de passe pour le compte administrateur local, puis ferme toutes les sessions ouvertes.
Sans terminal (docker exec sans -it), un mot de passe aléatoire est choisi et affiché une fois.
Sans compte, rien à faire : il se crée à la prochaine ouverture de Postero."""
import getpass
import secrets
import sys

from . import auth, db
from .i18n import tr


def main(argv: list[str] | None = None) -> int:
    db.init()
    acc = auth.account()
    if not acc:
        print(tr("Aucun compte administrateur : il se crée à la prochaine ouverture de Postero."))
        return 0
    print(tr("Compte administrateur : {user}", user=acc["user"]))
    shown = None
    if sys.stdin.isatty():
        while True:
            pw = getpass.getpass(tr("Nouveau mot de passe : "))
            confirm = getpass.getpass(tr("Confirmez : "))
            try:
                auth.check_new_password(pw, confirm)
                break
            except auth.AccountError as e:
                print(e)
    else:
        pw = confirm = shown = secrets.token_urlsafe(15)
    auth.set_password(pw, confirm)
    auth.revoke_all()
    if shown:
        print(tr("Nouveau mot de passe : {password}", password=shown))
        print(tr("Changez-le dans Réglages › Compte après vous être connecté."))
    print(tr("Mot de passe changé. Toutes les sessions sont fermées."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
