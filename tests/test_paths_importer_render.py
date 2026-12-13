import io

from PIL import Image

from app import importer, paths, render


# --- chemins ---------------------------------------------------------------
def test_map_path_longest_prefix_and_windows():
    pm = [{"emby": "/mnt/nas", "local": "/a"}, {"emby": "/mnt/nas/films", "local": "/media/films"}]
    assert paths.map_path("/mnt/nas/films/X/x.mkv", pm) == "/media/films/X/x.mkv"
    assert paths.map_path("/mnt/nas/series/S", pm) == "/a/series/S"
    assert paths.map_path("/other/x", pm) == "/other/x"
    assert paths.map_path("D:\\Films\\X\\x.mkv", [{"emby": "D:/Films", "local": "/m"}]) == "/m/X/x.mkv"
    assert paths.map_path("/mnt/nasty/x", [{"emby": "/mnt/nas", "local": "/a"}]) == "/mnt/nasty/x"


def _movie(tmp_path, folder, files):
    d = tmp_path / folder
    d.mkdir(parents=True)
    for f in files:
        (d / f).write_bytes(b"x")
    return {"type": "Movie", "path": str(d / files[0]), "idx": None, "parent_id": ""}


def test_movie_dedicated_folder(tmp_path):
    it = _movie(tmp_path, "Dune (2021)", ["Dune (2021).mkv", "folder.jpg"])
    t = paths.target_for(it, {}, [])
    assert t["base"] == "poster"
    assert [p.name for p in paths.existing_conflicts(t)] == ["folder.jpg"]


def test_movie_dedicated_folder_multi_versions(tmp_path):
    it = _movie(tmp_path, "Dune (2021)", ["Dune (2021) - 1080p.mkv", "Dune (2021) - 4K.mkv"])
    assert paths.target_for(it, {}, [])["base"] == "poster"


def test_movie_shared_folder(tmp_path):
    it = _movie(tmp_path, "Films", ["Alien (1979).mkv", "Aliens (1986).mkv"])
    t = paths.target_for(it, {}, [])
    assert t["base"] == "Alien (1979)-poster"
    assert "poster" not in t["names"]


def test_movie_naming_override(tmp_path):
    it = _movie(tmp_path, "Films", ["Alien (1979).mkv", "Aliens (1986).mkv"])
    assert paths.target_for(it, {}, [], "poster")["base"] == "poster"


def test_series_and_seasons(tmp_path):
    s = tmp_path / "Severance"
    (s / "Season 1").mkdir(parents=True)
    series = {"id": "1", "type": "Series", "path": str(s), "idx": None, "parent_id": ""}
    s1 = {"id": "2", "type": "Season", "path": str(s / "Season 1"), "idx": 1, "parent_id": "1"}
    sp = {"id": "3", "type": "Season", "path": str(s / "Specials"), "idx": 0, "parent_id": "1"}
    by_id = {"1": series, "2": s1, "3": sp}
    assert paths.target_for(series, by_id, [])["base"] == "poster"
    t = paths.target_for(s1, by_id, [])
    assert (t["dir"], t["base"]) == (s, "season01-poster")
    assert paths.target_for(sp, by_id, [])["base"] == "season-specials-poster"


def test_write_backup_and_undo(tmp_path):
    it = _movie(tmp_path, "Dune (2021)", ["Dune (2021).mkv", "folder.jpg", "poster.jpg"])
    (tmp_path / "Dune (2021)" / "folder.jpg").write_bytes(b"OLD-FOLDER")
    (tmp_path / "Dune (2021)" / "poster.jpg").write_bytes(b"OLD-POSTER")
    t = paths.target_for(it, {}, [])
    info = paths.write_poster(t, b"NEW", ".jpg", tmp_path / "bk")
    d = tmp_path / "Dune (2021)"
    assert (d / "poster.jpg").read_bytes() == b"NEW"
    assert not (d / "folder.jpg").exists()
    paths.undo_write(info)
    assert (d / "poster.jpg").read_bytes() == b"OLD-POSTER"
    assert (d / "folder.jpg").read_bytes() == b"OLD-FOLDER"


def test_write_missing_dir_raises(tmp_path):
    t = {"dir": tmp_path / "nope", "base": "poster", "names": ["poster"], "reason": ""}
    try:
        paths.write_poster(t, b"x", ".jpg", tmp_path / "bk")
    except ValueError as e:
        assert "introuvable" in str(e)
    else:
        raise AssertionError("ValueError attendue")


# --- import ----------------------------------------------------------------
def test_parse_name():
    p = importer.parse_name("Dune (2021)")
    assert (p["title"], p["year"], p["season"], p["tmdb"]) == ("Dune", 2021, None, None)
    p = importer.parse_name("Severance (2022) - Season 1")
    assert (p["title"], p["year"], p["season"]) == ("Severance", 2022, 1)
    assert importer.parse_name("Severance (2022) - S02")["season"] == 2
    assert importer.parse_name("Severance (2022) - Specials")["season"] == 0
    p = importer.parse_name("Dune (2021) {tmdb-438631}")
    assert (p["title"], p["tmdb"]) == ("Dune", 438631)
    p = importer.parse_name("poster", "Dune (2021)")
    assert (p["title"], p["year"]) == ("Dune", 2021)
    assert importer.parse_name("Saison 3 de rien")["season"] == 3


def test_parse_name_titles_with_dash_and_apostrophe():
    p = importer.parse_name("Star Wars: Episode IV - A New Hope (1977)")
    assert (p["title"], p["year"], p["season"]) == ("Star Wars: Episode IV - A New Hope", 1977, None)
    p = importer.parse_name("Ocean's 11 (2001)")
    assert (p["title"], p["year"], p["season"]) == ("Ocean's 11", 2001, None)
    assert importer.parse_name("Dune - Poster")["title"] == "Dune"
    assert importer.parse_name("Ted Lasso (2020) - Season 4")["season"] == 4
    assert importer.parse_name("S1m0ne (2002)")["season"] is None


def test_index_match(tmp_path):
    root = tmp_path / "imp"
    (root / "Dune (2021)").mkdir(parents=True)
    for rel in ["Dune (2021)/poster.jpg", "Severance (2022).jpg", "Severance (2022) - Season 1.jpg",
                "Amélie (2001).png", "Autre {tmdb-77}.jpg", "Dune (1984).jpg"]:
        Image.new("RGB", (20, 30)).save(root / rel)
    idx = importer.Index()
    assert idx.build(str(root)) == 6
    movie = {"type": "Movie", "name": "Dune", "original": "", "year": 2021, "tmdb": None}
    m = idx.match(movie)
    assert [x["rel"] for x in m] == ["Dune (2021)/poster.jpg"]
    fr = {"type": "Movie", "name": "Le fabuleux destin d'Amélie Poulain", "original": "Amélie", "year": 2001, "tmdb": None}
    assert idx.match(fr)[0]["rel"] == "Amélie (2001).png"
    assert idx.match({"type": "Movie", "name": "X", "original": "", "year": 1, "tmdb": 77})[0]["score"] == 100
    series = {"type": "Series", "name": "Severance", "original": "", "year": 2022, "tmdb": None}
    assert [x["rel"] for x in idx.match(series)] == ["Severance (2022).jpg"]
    season = {"type": "Season", "idx": 1}
    assert [x["rel"] for x in idx.match(season, series)] == ["Severance (2022) - Season 1.jpg"]
    assert idx.match({"type": "Season", "idx": 2}, series) == []


# --- rendu -----------------------------------------------------------------
def _src(color=(200, 50, 50), size=(400, 600)):
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "PNG")
    return b.getvalue()


def _open(jpeg):
    return Image.open(io.BytesIO(jpeg)).convert("RGB")


def test_render_size_and_format():
    out = render.render(_src(size=(300, 300)), {})
    im = Image.open(io.BytesIO(out))
    assert im.format == "JPEG" and im.size == (1000, 1500)


def test_render_frame_color_and_thickness():
    out = _open(render.render(_src(), {"frame": {"enabled": True, "thickness": 30, "color": "#00ff00"}}))
    assert out.getpixel((0, 0))[1] > 200 and out.getpixel((29, 700))[1] > 200
    assert out.getpixel((60, 700))[1] < 100  # au-delà du cadre : couleur de la source


def test_render_gradient_darkens_bottom_only():
    base = _open(render.render(_src(), {}))
    g = _open(render.render(_src(), {"gradient": {"enabled": True, "opacity": 100, "height": 40}}))
    assert sum(g.getpixel((500, 1490))) < sum(base.getpixel((500, 1490))) * 0.2
    assert g.getpixel((500, 100)) == base.getpixel((500, 100))


def test_render_text_changes_pixels_and_color():
    base = render.render(_src(), {})
    txt = render.render(_src(), {"texts": [{"text": "Hello", "size": 120, "color": "#ffffff", "position": "middle", "shadow": False}]})
    assert txt != base
    im = _open(txt)
    assert any(im.getpixel((x, 750))[1] > 240 for x in range(300, 700))  # pixels blancs sur fond rouge


def test_render_tolerates_bad_values():
    render.render(_src(), {"frame": {"enabled": True, "thickness": "abc", "color": "zz"},
                           "texts": [{"text": "x", "size": "huge", "font": "inconnue"}]})



def test_render_subtitle_split_and_auto_size():
    from PIL import ImageDraw
    assert render._parts("Dune - Deuxième partie", 90, True) == [("Dune", 90), ("Deuxième partie", 54)]
    assert render._parts("Le Seigneur des anneaux : Les Deux Tours", 100, True)[1] == ("Les Deux Tours", 60)
    assert render._parts("Spider-Man", 90, True) == [("Spider-Man", 90)]  # tiret collé : pas de coupure
    assert render._parts("Dune - Deuxième partie", 90, False) == [("Dune - Deuxième partie", 90)]
    draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    long = "Anticonstitutionnellement extraordinaire et interminable titre de film"
    fixed = render._layout(draw, [(long, 160)], "", 900, False)
    fitted = render._layout(draw, [(long, 160)], "", 900, True)
    assert len(fixed) > 2 and len(fitted) <= 2
    assert all(draw.textlength(t, font=f) <= 900 for t, f, _ in fitted)
    assert fitted[0][2] < 160


def test_render_text_stroke_changes_pixels():
    b = io.BytesIO()
    Image.new("RGB", (1000, 1500), (255, 255, 255)).save(b, "JPEG")
    t = {"text": "TEST", "size": 200, "color": "#ffffff", "position": "middle", "shadow": False}
    plain = Image.open(io.BytesIO(render.render(b.getvalue(), {"texts": [t]})))
    stroked = Image.open(io.BytesIO(render.render(b.getvalue(), {"texts": [{**t, "stroke": 8, "stroke_color": "#ff0000"}]})))
    reds = lambda im: sum(1 for p in im.resize((250, 375)).get_flattened_data() if p[0] > 180 and p[1] < 90)  # noqa: E731
    assert reds(plain) == 0 and reds(stroked) > 50


def _blank(color=(255, 255, 255)):
    b = io.BytesIO()
    Image.new("RGB", (1000, 1500), color).save(b, "JPEG")
    return b.getvalue()


def test_season_text():
    assert render.season_text({"text": "SAISON {n}", "number": 2}) == "SAISON 2"
    assert render.season_text({"text": "S{nn}", "number": 3}) == "S03"
    assert render.season_text({"text": "SAISON {n}", "number": 0}) == "Spéciaux"
    assert render.season_text({"text": "SAISON {n}", "special": "BONUS", "number": 0}) == "BONUS"
    assert render.season_text({"text": "SAISON {n}", "number": None}) == ""
    assert render.season_text({"text": "SAISON {n}", "number": "x"}) == ""


def test_render_season_layer_draws_only_when_enabled():
    t = {"text": "SAISON {n}", "number": 2, "size": 200, "color": "#ff0000", "position": "middle", "shadow": False}
    reds = lambda data: sum(1 for p in Image.open(io.BytesIO(data)).resize((250, 375)).get_flattened_data()  # noqa: E731
                            if p[0] > 180 and p[1] < 90)
    assert reds(render.render(_blank(), {"season": {**t, "enabled": False}})) == 0
    assert reds(render.render(_blank(), {"season": {**t, "enabled": True}})) > 50
    assert reds(render.render(_blank(), {"season": {**t, "enabled": True, "number": None}})) == 0


def _logo_png(color=(0, 200, 0)):
    """Logo 400×100 vert sur fond transparent, avec une marge transparente autour."""
    im = Image.new("RGBA", (600, 300), (0, 0, 0, 0))
    im.paste(Image.new("RGBA", (400, 100), color + (255,)), (100, 100))
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def test_render_logo_replaces_text_1():
    style = {"texts": [{"text": "TITRE", "size": 200, "color": "#ff0000", "position": "bottom", "shadow": False}],
             "logo": {"enabled": True, "width": 50, "height": 20, "position": "middle", "shadow": False}}
    im = Image.open(io.BytesIO(render.render(_blank(), style, _logo_png())))
    px = list(im.resize((250, 375)).get_flattened_data())
    greens = sum(1 for p in px if p[1] > 150 and p[0] < 80 and p[2] < 80)
    reds = sum(1 for p in px if p[0] > 180 and p[1] < 90)
    assert greens > 500 and reds == 0  # logo posé, texte 1 retiré
    # Marge transparente retirée : le logo prend 50 % de la largeur utile (900 px), soit 450 px, centré.
    row = [im.getpixel((x, 750)) for x in range(1000)]
    xs = [x for x, p in enumerate(row) if p[1] > 150 and p[0] < 80]
    assert abs((xs[-1] - xs[0]) - 450) <= 4 and abs((xs[0] + xs[-1]) / 2 - 500) <= 3
    # Sans logo (aucun trouvé) ou désactivé : le texte 1 reste.
    for data, s in ((None, style), (_logo_png(), {**style, "logo": {**style["logo"], "enabled": False}}),
                    (b"pas une image", style)):
        im = Image.open(io.BytesIO(render.render(_blank(), s, data)))
        assert sum(1 for p in im.resize((250, 375)).get_flattened_data() if p[0] > 180 and p[1] < 90) > 50


def test_render_logo_single_color_and_shadow():
    base = {"enabled": True, "width": 50, "height": 20, "position": "middle", "shadow": False}
    mono = Image.open(io.BytesIO(render.render(_blank(), {"logo": {**base, "mono": "#0000ff"}}, _logo_png())))
    assert mono.getpixel((500, 750))[2] > 200 and mono.getpixel((500, 750))[1] < 60
    shadow = Image.open(io.BytesIO(render.render(_blank(), {"logo": {**base, "shadow": True}}, _logo_png())))
    plain = Image.open(io.BytesIO(render.render(_blank(), {"logo": base}, _logo_png())))
    # L'ombre assombrit le blanc juste à droite et sous le logo.
    assert sum(shadow.getpixel((735, 790))) < sum(plain.getpixel((735, 790))) - 30


def test_render_badges_in_a_corner():
    base = {"enabled": True, "items": ["4K", "DV"], "size": 40, "bg": "#ff0000", "opacity": 100, "corner": "top-right"}
    red = lambda im, box: sum(1 for p in im.crop(box).get_flattened_data() if p[0] > 180 and p[1] < 90)  # noqa: E731
    im = Image.open(io.BytesIO(render.render(_blank(), {"badges": base})))
    assert red(im, (500, 0, 1000, 200)) > 2000 and red(im, (0, 0, 500, 1500)) == 0
    im = Image.open(io.BytesIO(render.render(_blank(), {"badges": {**base, "corner": "bottom-left"}})))
    assert red(im, (0, 1300, 500, 1500)) > 2000 and red(im, (0, 0, 1000, 1200)) == 0
    for off in ({**base, "enabled": False}, {**base, "items": []}, {**base, "items": ["<script>", "8K"]}):
        im = Image.open(io.BytesIO(render.render(_blank(), {"badges": off})))
        assert red(im, (0, 0, 1000, 1500)) == 0
