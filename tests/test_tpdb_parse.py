from app.tpdb_parse import parse_posters, parse_search

# Extraits du HTML réel de ThePosterDB (décembre 2026), allégés : seules les balises lues par l'analyse sont gardées.
SEARCH = """
<form><input type="text" name="term" value="Dune"></form>
<ul class="nav nav-pills"><li><a href="https://theposterdb.com/search?term=Dune&amp;section=movies" class="nav-link">Movies</a></li></ul>
<div class="row d-flex flex-wrap m-n1">
<div class="col-12 col-md-4 p-1"><div class="btn-group d-flex flex-row">
<a class="btn btn-dark-lighter flex-grow-1 text-truncate py-2 text-left position-relative" href="https://theposterdb.com/posters/42710">
    <strong>Dune</strong> (2021)
</a></div></div>
<div class="col-12 col-md-4 p-1"><div class="btn-group d-flex flex-row">
<a class="btn btn-dark-lighter flex-grow-1 text-truncate py-2 text-left position-relative" href="https://theposterdb.com/posters/42709">
    <strong>Dune</strong> (1984)
</a></div></div>
<div class="col-12 col-md-4 p-1"><div class="btn-group d-flex flex-row">
<a class="btn btn-dark-lighter flex-grow-1 text-truncate py-2 text-left position-relative" href="https://theposterdb.com/posters/3968390">
    <strong>Playing The Field</strong> (N/A)
</a></div></div>
</div>
<ul class="pagination"><li class="page-item"><a class="page-link" href="https://theposterdb.com/search?term=Dune&amp;page=2">2</a></li></ul>
"""

TITLE_PAGE = """
<div class="col-6 col-lg-2 p-1"><div class="hovereffect rounded-poster">
<picture>
<source class="w-100 rounded-poster" type="image/webp" srcset="https://images.theposterdb.com/prod/public/images/posters/optimized/movies/42710/aaa.webp">
<source class="w-100 rounded-poster" type="image/jpeg" srcset="https://images.theposterdb.com/prod/public/images/posters/optimized/movies/42710/aaa.jpg">
<img class="w-100 rounded-poster tpdb-poster" loading="lazy" src="/images/defaults/missing_poster.jpg">
</picture>
<div class="overlay rounded-poster" data-poster-id='356989' data-poster-type='movie' data-mobile-click="false">
<div class="row m-0 h-100 p-3"><div class="col-11 p-0 pr-1 poster-title-correction">
<p class="p-0 mb-1 text-break">Dune (2021)</p>
<p class="uploaded-by text-white d-inline-block text-truncate w-100">by <a href="https://theposterdb.com/user/OhItsStefan">OhItsStefan</a></p>
</div>
<div class="col-1 p-0"><a href="https://theposterdb.com/set/1" class="badge set_poster_count" title="Posters in Set">3</a></div>
<div class="col-12 p-0"><a class="text-white" href="https://theposterdb.com/posters/42710" title="Movie"><i class="fas fa-film"></i></a>
<a class="btn text-white" href="https://theposterdb.com/login" title="Download Poster"></a></div>
</div></div></div></div>
<div class="col-6 col-lg-2 p-1"><div class="hovereffect rounded-poster">
<picture>
<source class="w-100 rounded-poster" type="image/jpeg" srcset="https://images.theposterdb.com/prod/public/images/posters/optimized/movies/42710/bbb.jpg">
</picture>
<div class="overlay rounded-poster" data-poster-id='478770' data-poster-type='movie' data-mobile-click="false">
<p class="p-0 mb-1 text-break">Dune (2021)</p>
<p class="uploaded-by">by <a href="https://theposterdb.com/user/RedHeadJedi">RedHeadJedi</a></p>
<a class="text-white" href="https://theposterdb.com/posters/42710" title="Movie"></a>
</div></div></div>
<div class="col-6 col-lg-2 p-1"><div class="hovereffect rounded-poster">
<picture><source type="image/jpeg" srcset="https://ailleurs.example/x.jpg"></picture>
<div class="overlay rounded-poster" data-poster-id='999' data-poster-type='movie'>
<p class="p-0 mb-1 text-break">Dune (2021)</p>
</div></div></div>
<ul class="pagination"><li><a class="page-link" href="https://theposterdb.com/posters/42710?page=2" rel="next">Next</a></li></ul>
"""


def test_parse_search():
    assert parse_search(SEARCH) == [
        {"id": 42710, "title": "Dune", "year": 2021},
        {"id": 42709, "title": "Dune", "year": 1984},
        {"id": 3968390, "title": "Playing The Field", "year": None},
    ]


def test_parse_posters_reads_poster_ids_not_title_ids():
    rows = parse_posters(TITLE_PAGE)
    assert [r["id"] for r in rows] == [356989, 478770, 999]  # data-poster-id, jamais l'identifiant du titre (42710)
    assert rows[1] == {"id": 478770, "kind": "movie", "raw": "Dune (2021)", "user": "RedHeadJedi",
                       "thumb": "https://images.theposterdb.com/prod/public/images/posters/optimized/movies/42710/bbb.jpg"}
    assert rows[0]["thumb"].endswith("/aaa.jpg") and rows[0]["user"] == "OhItsStefan"
    assert rows[2]["thumb"] == "" and rows[2]["user"] == ""  # vignette hors du serveur d'images : ignorée


def test_parse_empty():
    assert parse_search("<html><body>rien</body></html>") == []
    assert parse_posters("<html><body>rien</body></html>") == []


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


def test_has_next_reads_pagination_link():
    from app.tpdb_parse import has_next
    assert has_next('<a class="page-link" href="https://theposterdb.com/posters/42710?page=3" rel="next">›</a>')
    assert not has_next('<a class="page-link" href="https://theposterdb.com/posters/42710?page=1" rel="prev">‹</a>')
