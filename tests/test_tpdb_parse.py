from app.tpdb_parse import parse_page

# HTML reconstitué d'après la structure observée sur la page publique du profil (titre en texte brut, puis lien du
# set, puis lien de l'affiche avec title="Movie" / "Show" / "Collection"). Ce n'est pas le HTML brut du site.
SAMPLE = """
<html><body><script>var x = "Fake (1999)";</script>
<div class="p"><a href="https://theposterdb.com/posters/1523445" title="Movie"><img src="/images/defaults/missing_poster.jpg" alt=""></a>
  Godzilla Minus One (2023)
  <a href="https://theposterdb.com/set/430695" title="Posters in Set">3</a>
  <a href="https://theposterdb.com/posters/1523445" title="Movie">https://theposterdb.com/posters/1523445</a>
  <a href="https://theposterdb.com/login" title="Download Poster">dl</a></div>
<div class="p"><img src="x.jpg" alt="">
  Ted Lasso (2020) - Specials
  <a href="https://theposterdb.com/set/193860" title="Posters in Set">6</a>
  <a href="https://theposterdb.com/posters/243647" title="Show">x</a></div>
<div class="p">Star Wars: Episode IV - A New Hope (1977)
  by <a href="https://theposterdb.com/user/RedHeadJedi">RedHeadJedi</a>
  <a href="https://theposterdb.com/set/97" title="Posters in Set">33</a>
  <a href="https://theposterdb.com/posters/1694" title="Movie">x</a></div>
<div class="p">Marvel Collection
  <a href="https://theposterdb.com/set/5" title="Posters in Set">9</a>
  <a href="https://theposterdb.com/posters/77" title="Collection">x</a></div>
<a href="https://theposterdb.com/posters/99">sans titre HTML</a>
</body></html>
"""


def test_parse_page():
    rows = {r["id"]: r for r in parse_page(SAMPLE, "RedHeadJedi")}
    assert set(rows) == {1523445, 243647, 1694, 77}
    g = rows[1523445]
    assert (g["kind"], g["title"], g["year"], g["season"]) == ("Movie", "Godzilla Minus One", 2023, None)
    t = rows[243647]
    assert (t["kind"], t["title"], t["year"], t["season"]) == ("Show", "Ted Lasso", 2020, 0)
    s = rows[1694]  # « by RedHeadJedi » et le compteur « 33 » ne sont pas pris pour le titre
    assert (s["title"], s["year"]) == ("Star Wars: Episode IV - A New Hope", 1977)
    assert rows[77]["kind"] == "Collection"


def test_parse_page_empty():
    assert parse_page("<html><body>rien</body></html>", "RedHeadJedi") == []


def test_tpdb_client_headers_are_ascii():
    """Les en-têtes HTTP doivent être en ASCII : un « à » dans le User-Agent faisait échouer toute recherche."""
    import httpx

    from app import tpdb

    seen = {}

    def handler(req):
        seen.update(req.headers)
        return httpx.Response(200, text="")

    with tpdb._client({}, transport=httpx.MockTransport(handler)) as c:
        c.get(tpdb.BASE + "/user/RedHeadJedi?term=" + "À bout de souffle")
    assert seen["user-agent"] == tpdb.UA
