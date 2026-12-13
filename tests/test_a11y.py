"""Accessibilité (audit de décembre 2026) : ce qui se vérifie dans le HTML et la CSS livrés. Le reste (contrastes,
focus, clavier) est vérifié dans un navigateur avec axe-core et Playwright."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"
HTML = (STATIC / "index.html").read_text()
CSS = (STATIC / "style.css").read_text()


def test_skip_link_first_and_main_target():
    """A11Y-05 : un lien d'évitement est le premier élément de la page et vise le contenu principal."""
    body = HTML.split("<body>", 1)[1].lstrip()
    assert body.startswith('<a class="skip" href="#contenu">')
    assert '<main id="contenu" tabindex="-1">' in HTML


def test_fiche_is_a_page_not_a_fake_dialog():
    """A11Y-02 : la fiche n'annonce plus un dialogue modal ; son titre reçoit le focus."""
    assert 'id="drawer" role="main"' in HTML and "aria-modal" not in HTML.split('id="drawer"')[1][:200]
    assert '<h2 id="d-title" tabindex="-1">' in HTML


def test_no_control_inside_summary():
    """A11Y-03 : aucun champ dans un <summary> (les interrupteurs sont posés à côté)."""
    for summary in re.findall(r"<summary>(.*?)</summary>", HTML, re.S):
        assert "<input" not in summary and "<button" not in summary


def test_unique_landmark_names():
    """A11Y-06 : les deux barres de pages ont des noms différents."""
    assert 'aria-label="Pages (haut)"' in HTML and 'aria-label="Pages (bas)"' in HTML


def test_light_accent_contrast_and_reduced_motion():
    """A11Y-01 et A11Y-08 : accent du thème clair assez foncé ; mouvement réduit pour toute la page."""
    assert CSS.count("--accent:#0f766e") == 2 and "#0d9488" not in CSS
    assert re.search(r"prefers-reduced-motion: reduce\) \{\s*\*, ::before, ::after", CSS)
