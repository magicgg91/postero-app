"""Score de qualité et recommandations (règles de MyMediaLibrary, cadrage du 23 décembre 2026)."""
from app import analysis, config, score

PTS, RULES, TG = score.clean_points({}), score.clean_rules({}), config.SIZE_TARGETS
MOVIE, SERIES = {"type": "Movie"}, {"type": "Series"}


def _f(path, size, **tech):
    return {"path": path, "size": size, "tech": tech}


def ids(r):
    return [x["id"] for x in r["recs"]]


def test_bareme_de_mymedialibrary():
    """Film 1080p H.264 DTS 5.1 MULTI de 12 Go : vidéo 30/50, audio 23/30, langues 15/15, taille 15/15 → 75 (niveau 4).
    Le meilleur fichier possible fait 100 ; un vieux SD en VO trop petit, 23 (niveau 2)."""
    r = score.for_title(MOVIE, [_f("/m/a.mkv", 12e9, res="1080p", vcodec="H.264", acodec="DTS", ch="5.1",
                                    langs=["fre", "eng"], subs=["fre"], bitrate=30e6)], None, None, PTS, RULES, TG)
    assert (r["score"], r["level"]) == (75, 4)
    assert r["parts"] == {"video": [30, 50], "audio": [23, 30], "languages": [15, 15], "size": [15, 15]}
    assert ids(r) == ["high_bitrate_1080p"]
    best = score.for_title(MOVIE, [], {"res": "4K", "vcodec": "H.265", "acodec": "TrueHD", "ch": "7.1",
                                       "hdr": "Dolby Vision", "langs": ["fre", "eng"]}, 20e9, PTS, RULES, TG)
    assert best["score"] == 100 and best["recs"] == []
    old = score.for_title(MOVIE, [_f("/m/x.avi", 1e6, res="SD", vcodec="MPEG-4", acodec="MP3", ch="2.0", langs=["eng"])],
                          None, None, PTS, RULES, TG)
    assert (old["score"], old["level"], old["size_status"]) == (23, 2, "under")
    assert ids(old) == ["very_low_score", "no_french_audio"]  # « faible » écarté : même groupe, moins grave


def test_taille_trop_petite_et_codec_sans_taille():
    """Trop petite : sous le quart de la taille réglée ; un codec sans taille réglée prend celle de H.264."""
    assert score.size_status(1.9e9, "1080p", "H.265", "movie", TG) == ("under", 8)
    assert score.size_status(2.1e9, "1080p", "H.265", "movie", TG) == ("ok", 8)
    assert score.size_status(9e9, "1080p", "H.265", "movie", TG) == ("over", 8)
    assert score.size_status(16e9, "1080p", "MPEG-4", "movie", TG) == ("over", 15)
    assert score.size_status(None, "1080p", "H.265", "movie", TG) == ("unknown", 8)


def test_serie_saisons_et_recommandations():
    """Série : moyenne des épisodes ; la saison 3 en 720p et quatre fois plus lourde est signalée."""
    eps = [_f(f"/s/Show/Season {s}/Show S0{s}E0{e}.mkv", 1.5e9 if s < 3 else 6e9, res="1080p" if s < 3 else "720p",
              vcodec="H.265", acodec="E-AC3", ch="5.1", langs=["fre"]) for s in (1, 2, 3) for e in (1, 2, 3)]
    r = score.for_title(SERIES, eps, None, None, PTS, RULES, TG)
    assert [(s["season"], s["score"]) for s in r["seasons"]] == [(1, 73), (2, 73), (3, 56)]
    assert r["score"] == round((73 * 6 + 56 * 3) / 9)
    assert sorted(ids(r)) == ["season_large", "season_res"]
    from app import db

    db.init()
    texts = [score.text(x) for x in r["recs"]]
    assert "Saison 3 en 720p alors que la plupart de la série est en 1080p." in texts


def test_reglages_bornes_et_regles_coupees():
    """Barème et règles nettoyés : valeurs hors bornes refusées, règle coupée sans effet, poids changés."""
    p = score.clean_points({"weights": {"video": 100, "audio": 0, "languages": 0, "size": 0}, "res": {"4K": "x", "SD": 500}})
    assert p["res"]["4K"] == 25 and p["res"]["SD"] == 5 and p["weights"]["video"] == 100
    rules = score.clean_rules({"no_french_audio": {"on": False}, "very_low_score": {"score": 1000, "sev": 9},
                               "low_score": {"score": "70", "sev": 1}})
    assert rules["no_french_audio"]["on"] is False and rules["very_low_score"]["score"] == 40 and rules["low_score"]["score"] == 70
    assert rules["very_low_score"]["sev"] == 3 and rules["low_score"]["sev"] == 1
    f = [_f("/m/x.mkv", 1e9, res="720p", vcodec="H.264", acodec="AAC", ch="2.0", langs=["eng"])]
    r = score.for_title(MOVIE, f, None, None, p, rules, TG)
    assert r["score"] == round((10 + 10) / 50 * 100) and "no_french_audio" not in ids(r)
    assert [x["sev"] for x in r["recs"] if x["id"] == "low_score"] == [1]  # gravité réglée
    assert score.clean_points({"weights": {k: 0 for k in score.PARTS}})["weights"] == score.DEFAULT["weights"]


def test_analyse_canaux_atmos_hdr10plus():
    t = analysis.from_ffprobe({"streams": [
        {"codec_type": "video", "codec_name": "hevc", "width": 3840, "height": 2160,
         "side_data_list": [{"side_data_type": "HDR Dynamic Metadata SMPTE2094-40 (HDR10+)"}]},
        {"codec_type": "audio", "codec_name": "eac3", "profile": "Dolby Digital Plus + Dolby Atmos", "channels": 6,
         "disposition": {"default": 1}, "tags": {"language": "fre"}}]})
    assert (t["hdr"], t["ch"], t["atmos"], t["acodec"]) == ("HDR10+", "5.1", True, "E-AC3")
    assert [analysis.channels(n) for n in (1, 2, 5, 6, 7, 8, None)] == ["1.0", "2.0", "2.0", "5.1", "5.1", "7.1", None]
    s = analysis.from_streams([{"Type": "Video", "Codec": "hevc", "Width": 1920, "Height": 1080, "VideoRangeType": "HDR10Plus"},
                               {"Type": "Audio", "Codec": "truehd", "Channels": 8, "IsDefault": True, "DisplayTitle": "TrueHD Atmos 7.1"}])
    assert (s["hdr"], s["ch"], s["atmos"]) == ("HDR10+", "7.1", True)


def test_detail_valeurs_brutes_pistes_et_nom():
    """Détail de l'analyse (25 décembre 2026) : valeurs brutes, toutes les pistes ; ce que dit le nom du fichier."""
    t = analysis.from_ffprobe({"streams": [
        {"codec_type": "video", "codec_name": "hevc", "profile": "Main 10", "width": 1800, "height": 1080,
         "color_transfer": "smpte2084", "color_primaries": "bt2020"},
        {"codec_type": "audio", "codec_name": "eac3", "channels": 6, "disposition": {"default": 1}, "tags": {"language": "fre"}},
        {"codec_type": "audio", "codec_name": "truehd", "channels": 8, "tags": {"language": "eng", "title": "TrueHD Atmos 7.1"}},
        {"codec_type": "subtitle", "codec_name": "subrip", "disposition": {"forced": 1}, "tags": {"language": "fre"}},
        {"codec_type": "subtitle", "codec_name": "subrip", "tags": {"language": "und"}}], "format": {"bit_rate": "6200000"}})
    assert (t["res"], t["w"], t["h"], t["vraw"], t["vprofile"], t["transfer"], t["hdr"]) == \
        ("1080p", 1800, 1080, "hevc", "Main 10", "smpte2084", "HDR10")
    assert t["audio"] == [{"lang": "fre", "codec": "E-AC3", "ch": "5.1", "default": True, "atmos": False},
                          {"lang": "eng", "codec": "TrueHD", "ch": "7.1", "default": False, "atmos": True}]
    assert t["subtitles"] == [{"lang": "fre", "forced": True}, {"lang": None, "forced": False}]
    hints = {h["key"]: (h["text"], h["value"]) for h in analysis.name_hints("Show.S01E01.FRENCH.720p.WEB-DL.DDP5.1.x265-GRP.mkv")}
    assert hints == {"res": ("720p", "720p"), "vcodec": ("x265", "H.265"), "version": ("FRENCH", "VF"),
                     "acodec": ("DDP", "E-AC3"), "ch": ("5.1", "5.1"), "source": ("WEB-DL", "WEB-DL")}
    assert analysis.name_hints("Les.Dents.de.la.mer.mkv") == []  # « de », « la » : pas de faux codec ni de langue


def test_regles_creees():
    """Règle créée : critères tous ou au moins un, films ou séries, valeurs inconnues sans effet ; les critères refusés
    tombent, une règle sans critère aussi."""
    c = score.clean_custom([
        {"text": "1080p lourd", "crit": [{"f": "res", "op": "is", "v": "1080p"}, {"f": "size", "op": "gt", "v": 20},
                                          {"f": "lang", "op": "lacks", "v": "fr"}, {"f": "res", "op": "gt", "v": "x"}],
         "type": "space", "sev": 3, "kind": "Movie"},
        {"text": "vide", "crit": [{"f": "nope", "op": "is", "v": 1}]},
        {"text": "VO ou SD", "mode": "any", "crit": [{"f": "version", "op": "is", "v": "VO"}, {"f": "res", "op": "is", "v": "SD"}]}])
    assert len(c) == 2 and len(c[0]["crit"]) == 3 and c[0]["id"].startswith("c") and c[1]["kind"] == "all"
    big = [_f("/m/a.mkv", 31e9, res="1080p", vcodec="H.264", acodec="DTS", ch="5.1", langs=["eng"])]
    off = score.clean_rules({k: {"on": False} for k in score.RULES})  # règles prédéfinies coupées : trois au plus par titre
    r = score.for_title(MOVIE, big, None, None, PTS, off, TG, c)
    assert c[0]["id"] in ids(r) and c[1]["id"] in ids(r)
    assert score.text(next(x for x in r["recs"] if x["id"] == c[0]["id"])) == "1080p lourd"
    assert r["facts"]["langs"] == ["en"] and r["facts"]["analysed"] is True
    fr = [_f("/m/b.mkv", 31e9, res="1080p", vcodec="H.264", acodec="DTS", ch="5.1", langs=["fre"])]
    assert c[0]["id"] not in ids(score.for_title(MOVIE, fr, None, None, PTS, off, TG, c))
    assert c[0]["id"] not in ids(score.for_title(SERIES, big, None, None, PTS, off, TG, c))
    assert not score.custom_match(c[0], {"res": "1080p"}, "Movie")  # taille et langues inconnues


def test_piste_mal_etiquetee_nom_en_francais():
    """Retour du 29 décembre 2026 : le nom du fichier annonce du français (FRENCH, MULTi…) mais la piste est étiquetée
    « eng » ; l'un ou l'autre peut se tromper : « Langue à vérifier » (gravité faible) au lieu de « Aucune piste audio
    française » et de « VO sans sous-titres français »."""
    from app import db

    db.init()
    keep = ("no_french_audio", "vo_without_french_subs", "lang_check")
    rules = {**RULES, **{k: {**RULES[k], "on": False} for k in RULES if k not in keep}}
    for name, want in (("Show.S01E01.FRENCH.720p.HDTV.x264-SHOW.mkv", ["lang_check"]), ("Show.S01E01.MULTi.1080p.mkv", ["lang_check"]),
                       ("Show.S01E01.VOSTFR.1080p.mkv", ["no_french_audio", "vo_without_french_subs"]),
                       ("Show.S01E01.1080p.WEB.mkv", ["no_french_audio", "vo_without_french_subs"])):
        r = score.for_title(SERIES, [_f(f"/s/Show/Season 1/{name}", 7e8, res="720p", langs=["eng"], subs=["eng"])],
                            None, None, PTS, rules, TG)
        assert sorted(ids(r)) == want, name
        if want == ["lang_check"]:
            assert r["recs"][0]["sev"] == 1
    r = score.for_title(SERIES, [_f("/s/Show/Season 1/Show.S01E01.FRENCH.720p.mkv", 7e8, res="720p", langs=["eng"])], None, None, PTS, rules, TG)
    assert score.text(r["recs"][0]) == "Langue à vérifier : piste audio étiquetée anglais, le nom du fichier annonce FRENCH."
    r = score.for_title(SERIES, [_f("/s/Show/Season 1/Show.S01E01.FRENCH.720p.mkv", 7e8, res="720p", langs=["fre"])], None, None, PTS, rules, TG)
    assert ids(r) == []  # le nom et la piste disent la même chose
