"""Commit installé, lu dans un dossier .git sans le programme git.

Sans dépendance : le Dockerfile l'exécute au build (`python app/gitversion.py .git`) pour écrire le fichier COMMIT
de l'image, puisque le dossier .git n'y est pas copié.
"""
import re
import sys
from pathlib import Path

SHA = re.compile(r"[0-9a-f]{40}")


def git_commit(git_dir: Path) -> str | None:
    """Commit de HEAD (fichiers HEAD, refs, packed-refs), ou None."""
    try:
        head = (git_dir / "HEAD").read_text().strip()
        if SHA.fullmatch(head):
            return head
        if not head.startswith("ref: "):
            return None
        ref = head[5:].strip()
        if ".." in ref or not ref.startswith("refs/"):
            return None
        f = git_dir / ref
        if f.is_file():
            sha = f.read_text().strip()
            return sha if SHA.fullmatch(sha) else None
        packed = git_dir / "packed-refs"
        if packed.is_file():
            for line in packed.read_text().splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[1] == ref and SHA.fullmatch(parts[0]):
                    return parts[0]
    except OSError:
        return None
    return None


if __name__ == "__main__":
    print(git_commit(Path(sys.argv[1] if len(sys.argv) > 1 else ".git")) or "")
