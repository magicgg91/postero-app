"""Faux serveur Emby pour le test de bout en bout (tests/e2e) : quelques films, séries, saisons et une collection,
des affiches générées. Et un faux Radarr (API v3, mêmes films) pour la page Tags. Aucune donnée réelle, aucun accès
réseau."""
import io
import random

from fastapi import FastAPI, Request, Response
from PIL import Image, ImageDraw

app = FastAPI()
NAMES = ["Alien", "Amélie", "Arrival", "Avatar", "Coco", "Drive", "Dune", "Fargo", "Gravity", "Heat", "Her",
         "Inception", "Interstellar", "Jaws", "Joker", "Logan", "Memento", "Nope", "Parasite", "Soul", "Tenet", "Up"]
MOVIES = [{"Id": str(100 + i), "Type": "Movie", "Name": n, "ProductionYear": 1990 + i, "Path": f"/media/films/{n}/{n}.mkv",
           "DateCreated": f"2026-{1 + i % 12:02d}-{1 + i % 27:02d}T10:00:00Z", "ImageTags": {"Primary": "t"} if i % 7 else {},
           "ProviderIds": {"Tmdb": str(1000 + i)}}
          for i, n in enumerate(NAMES)]
for i, m in enumerate(MOVIES):  # genres en double, anglais et français (Réglages › Genres)
    m["Genres"] = [["Drama", "Thriller"], ["Drame"], ["Science Fiction", "Action"], ["Science-Fiction"], ["Comédie"]][i % 5]
MOVIES[1]["Overview"] = "Une jeune serveuse de Montmartre décide de faire le bonheur des gens qui l'entourent."
MOVIES[0]["MediaStreams"] = [{"Type": "Video", "Width": 3840, "Height": 2160, "VideoRange": "HDR", "DisplayTitle": "4K HDR"}]
SHOWS = []
for i, n in enumerate(["Andor", "Dark", "Severance"]):
    sid = str(500 + i)
    SHOWS.append({"Id": sid, "Type": "Series", "Name": n, "ProductionYear": 2015 + i, "Path": f"/media/series/{n}",
                  "ImageTags": {"Primary": "t"}})
    for k in (1, 2):
        SHOWS.append({"Id": f"{sid}{k}", "Type": "Season", "Name": f"Season {k}", "IndexNumber": k, "SeriesId": sid,
                      "ParentId": sid, "SeriesName": n, "Path": f"/media/series/{n}/Season {k}", "ImageTags": {"Primary": "t"}})
BOXSETS = [{"Id": "900", "Type": "BoxSet", "Name": "Alien Collection", "Path": "/config/collections/Alien [boxset]",
            "ImageTags": {}}]
LIBS = [("L1", "Films", "movies"), ("L2", "Séries", "tvshows"), ("L9", "Collections", "boxsets")]
ROWS = {"L1": MOVIES, "L2": SHOWS, "L9": BOXSETS}
COLL = {"900": [MOVIES[1]["Id"], MOVIES[2]["Id"]]}  # titres de la collection (page Collections)


@app.get("/emby/System/Info")
def system_info():
    return {"ServerName": "Essai", "Version": "4.10.2.0"}


@app.get("/emby/Library/VirtualFolders")
def libraries():
    return [{"Name": n, "CollectionType": t, "ItemId": i} for i, n, t in LIBS]


@app.get("/emby/Items")
def items(ParentId: str = "", IncludeItemTypes: str = "", StartIndex: int = 0, Limit: int = 1000):
    every = {r["Id"]: r for r in MOVIES + SHOWS}
    rows = [every[i] for i in COLL[ParentId]] if ParentId in COLL else ROWS.get(ParentId) or (BOXSETS if IncludeItemTypes == "BoxSet" else [])
    return {"Items": rows[StartIndex:StartIndex + Limit], "TotalRecordCount": len(rows)}


@app.get("/emby/Users")
def users():
    return [{"Id": "u1", "Name": "admin", "Policy": {"IsAdministrator": True}}]


@app.get("/emby/Users/{uid}/Items/{iid}")
def item_full(uid: str, iid: str):
    return next(r for r in MOVIES + SHOWS if r["Id"] == iid)


@app.post("/emby/Items/{iid}", status_code=204)
async def item_update(iid: str, request: Request):  # fiche enregistrée (Réglages › Genres)
    dto = await request.json()
    row = next(r for r in MOVIES + SHOWS if r["Id"] == iid)
    row["Genres"], row["LockedFields"] = dto.get("Genres") or [], dto.get("LockedFields") or []
    return Response(status_code=204)


@app.api_route("/emby/Collections/{cid}/Items", methods=["POST", "DELETE"])
def collection_items(cid: str, Ids: str, request: Request):
    ids, cur = Ids.split(","), COLL.setdefault(cid, [])
    if request.method == "POST":
        cur.extend(i for i in ids if i not in cur)
    else:
        cur[:] = [i for i in cur if i not in ids]
    return Response(status_code=204)


@app.get("/emby/Items/{iid}/Images/Primary")
def image(iid: str):
    r = random.Random(iid)
    c = tuple(r.randint(20, 160) for _ in range(3))
    im = Image.new("RGB", (400, 600), c)
    d = ImageDraw.Draw(im)
    for _ in range(5):
        x, y = r.randint(0, 250), r.randint(0, 450)
        d.rectangle([x, y, x + r.randint(40, 150), y + r.randint(40, 150)], outline=tuple(min(255, v + 80) for v in c), width=6)
    b = io.BytesIO()
    im.save(b, "JPEG")
    return Response(b.getvalue(), media_type="image/jpeg")


@app.post("/emby/Items/{iid}/Images/Primary")
async def upload_image(iid: str, request: Request):
    await request.body()
    return Response(status_code=204)


@app.post("/emby/Items/{iid}/Refresh")
def refresh(iid: str):
    return Response(status_code=204)


# --- faux Radarr : les films d'Emby, trois tags ---------------------------------------------------------------------
TAGS = [{"id": 1, "label": "keep"}, {"id": 2, "label": "delete"}, {"id": 3, "label": "a-voir"}]
RADARR = [{"id": i + 1, "title": m["Name"], "year": m["ProductionYear"], "tmdbId": 1000 + i, "tags": [[1], [2], [], [1, 3]][i % 4],
           "sizeOnDisk": (4 + i % 9) * 10**9, "titleSlug": m["Name"].lower(), "path": m["Path"]} for i, m in enumerate(MOVIES)]


@app.get("/api/v3/system/status")
def radarr_status():
    return {"appName": "Radarr", "version": "5.14.0"}


@app.get("/api/v3/tag")
def radarr_tags():
    return TAGS


@app.post("/api/v3/tag", status_code=201)
async def radarr_tag_new(request: Request):
    t = {"id": max(x["id"] for x in TAGS) + 1, "label": (await request.json())["label"]}
    TAGS.append(t)
    return t


@app.put("/api/v3/tag/{tid}", status_code=202)
async def radarr_tag_rename(tid: int, request: Request):
    t = next(x for x in TAGS if x["id"] == tid)
    t["label"] = (await request.json())["label"]
    return t


@app.delete("/api/v3/tag/{tid}")
def radarr_tag_delete(tid: int):
    TAGS[:] = [x for x in TAGS if x["id"] != tid]
    return {}


@app.get("/api/v3/movie")
def radarr_movies():
    return RADARR


@app.get("/api/v3/wanted/missing")
def radarr_missing():  # Activité › Manquants : un film suivi sans fichier, sorti
    return {"totalRecords": 1, "records": [{"id": 999, "title": "Oppenheimer", "year": 2023, "tmdbId": 872585, "hasFile": False,
                                            "monitored": True, "isAvailable": True, "digitalRelease": "2023-11-21T00:00:00Z"}]}


OPPENHEIMER = {"id": 999, "title": "Oppenheimer", "year": 2023, "tmdbId": 872585, "hasFile": False, "monitored": True, "isAvailable": True,
               "titleSlug": "oppenheimer-872585", "runtime": 180, "genres": ["Drame", "Histoire"], "studio": "Universal",
               "overview": "L'histoire du physicien J. Robert Oppenheimer.", "ratings": {"tmdb": {"value": 8.1}}}


@app.get("/api/v3/movie/{mid}")
def radarr_movie(mid: int):  # fiche minimale (26 décembre 2026)
    m = OPPENHEIMER if mid == 999 else next((x for x in RADARR if x["id"] == mid), None)
    return m or Response(status_code=404)


@app.get("/api/v3/moviefile")
def radarr_moviefiles(movieId: int = 0):  # fichiers d'un film (suivi et suppression des fichiers seuls)
    m = next((x for x in RADARR if x["id"] == movieId), None)
    return [{"id": movieId, "relativePath": m["title"] + ".mkv", "size": 4 * 10**9}] if m else []


@app.get("/api/v3/history/movie")
def radarr_history(movieId: int = 0):
    return [{"id": 1, "eventType": "grabbed", "date": "2026-12-20T10:00:00Z", "sourceTitle": "Oppenheimer.2023.MULTi.2160p.WEB.H265",
             "data": {}}] if movieId == 999 else []


@app.get("/api/v3/mediacover/{mid}/poster-250.jpg")
def radarr_poster(mid: str):
    return image("r" + mid)


@app.get("/api/v3/release")
def radarr_releases(movieId: int = 0):  # recherche manuelle : sorties trouvées par les indexeurs
    return [{"guid": "r-1", "indexerId": 1, "indexer": "Tracker A", "title": "Oppenheimer.2023.MULTi.2160p.WEB.H265", "size": 21 * 10**9,
             "seeders": 120, "leechers": 4, "quality": {"quality": {"name": "WEBDL-2160p"}}, "age": 30, "languages": [{"name": "French"}],
             "customFormatScore": 100, "protocol": "torrent", "rejected": False, "releaseWeight": 1},
            {"guid": "r-2", "indexerId": 1, "indexer": "Tracker A", "title": "Oppenheimer.2023.VOSTFR.720p.HDTV", "size": 3 * 10**9,
             "seeders": 8, "quality": {"quality": {"name": "HDTV-720p"}}, "age": 400, "languages": [{"name": "English"}],
             "protocol": "torrent", "rejected": True, "rejections": ["Qualité non voulue par le profil"], "releaseWeight": 2}]


@app.put("/api/v3/movie/editor", status_code=202)
async def radarr_editor(request: Request):
    b = await request.json()
    for m in RADARR:
        if m["id"] in b["movieIds"] and "monitored" in b:  # suivi oui / non (fiche, 26 décembre 2026)
            m["monitored"] = bool(b["monitored"])
        elif m["id"] in b["movieIds"]:
            t = set(m["tags"])
            m["tags"] = sorted(t | set(b["tags"]) if b["applyTags"] == "add" else t - set(b["tags"]))
    return []
