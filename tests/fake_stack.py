"""Fausse pile de services pour les tests et les captures : Radarr, Sonarr (API v3), Seerr, Prowlarr (API v1) et
Transmission (RPC), qBittorrent (API v2), ruTorrent (XML-RPC de rTorrent), choisis par le nom d'hôte (http://radarr:7878, http://transmission:9091…). État modifiable :
Stack().state ; chaque appel est noté dans state["calls"]."""
import base64
import copy
import datetime as dt
import json
import re
import urllib.parse
import xmlrpc.client

import httpx

KEY = "k"


def _day(n: int, hour: int = 20) -> str:
    d = dt.datetime.now(dt.timezone.utc).replace(hour=hour, minute=0, second=0, microsecond=0) + dt.timedelta(days=n)
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def _q(name):
    return {"quality": {"quality": {"name": name}}}


def initial() -> dict:
    dune = {"id": 1, "title": "Dune : Deuxième partie", "year": 2024, "tmdbId": 693134, "monitored": True, "hasFile": False,
            "isAvailable": True, "tags": [], "sizeOnDisk": 0, "titleSlug": "dune-part-two", "path": "/films/Dune 2"}
    alien = {"id": 2, "title": "Alien: Romulus", "year": 2024, "tmdbId": 945961, "monitored": True, "hasFile": True,
             "isAvailable": True, "tags": [], "sizeOnDisk": 30 << 30, "titleSlug": "alien-romulus", "path": "/films/Alien"}
    brutal = {"id": 3, "title": "The Brutalist", "year": 2024, "tmdbId": 549509, "monitored": True, "hasFile": False,
              "isAvailable": True, "tags": [], "sizeOnDisk": 0, "titleSlug": "the-brutalist", "path": "/films/The Brutalist",
              "digitalRelease": _day(-30)}
    nosf = {"id": 4, "title": "Nosferatu", "year": 2024, "tmdbId": 426063, "monitored": True, "hasFile": False,
            "isAvailable": False, "tags": [], "sizeOnDisk": 0, "titleSlug": "nosferatu", "path": "/films/Nosferatu",
            "physicalRelease": _day(2)}
    sev = {"id": 10, "title": "Severance", "year": 2022, "tvdbId": 371980, "tmdbId": 95396, "monitored": True, "tags": [],
           "statistics": {"sizeOnDisk": 20 << 30, "episodeCount": 19, "episodeFileCount": 17}, "titleSlug": "severance",
           "path": "/series/Severance", "seasons": [{"seasonNumber": 1, "monitored": True}, {"seasonNumber": 2, "monitored": True}]}
    andor = {"id": 11, "title": "Andor", "year": 2022, "tvdbId": 393189, "tmdbId": 83867, "monitored": True, "tags": [],
             "statistics": {"sizeOnDisk": 40 << 30, "episodeCount": 15, "episodeFileCount": 14}, "titleSlug": "andor",
             "path": "/series/Andor", "seasons": [{"seasonNumber": 1, "monitored": True}, {"seasonNumber": 2, "monitored": True}]}
    eps = [
        {"id": 101, "seriesId": 10, "seasonNumber": 2, "episodeNumber": 5, "title": "Trojan's Horse", "airDateUtc": _day(-3), "hasFile": False, "monitored": True},
        {"id": 102, "seriesId": 10, "seasonNumber": 2, "episodeNumber": 6, "title": "Attila", "airDateUtc": _day(0, 2), "hasFile": True, "monitored": True},
        {"id": 103, "seriesId": 10, "seasonNumber": 1, "episodeNumber": 4, "title": "The You You Are", "airDateUtc": _day(-900), "hasFile": False, "monitored": True},
        {"id": 111, "seriesId": 11, "seasonNumber": 2, "episodeNumber": 3, "title": "Harvest", "airDateUtc": _day(-2), "hasFile": False, "monitored": True},
        {"id": 112, "seriesId": 11, "seasonNumber": 2, "episodeNumber": 4, "title": "Ever Been to Ghorman?", "airDateUtc": _day(4), "hasFile": False, "monitored": True},
        {"id": 113, "seriesId": 11, "seasonNumber": 2, "episodeNumber": 5, "title": "", "hasFile": False, "monitored": False},
    ]
    return {
        "radarr": {
            "items": [dune, alien, brutal, nosf],
            "queue": [{"id": 501, "movieId": 1, "title": "Dune.Part.Two.2024.2160p.WEB-DL.DV.HDR.H265-FLUX", "size": 20 << 30,
                       "sizeleft": int((20 << 30) * 0.28), "timeleft": "00:08:00", "status": "downloading",
                       "trackedDownloadStatus": "ok", "trackedDownloadState": "downloading", "statusMessages": [],
                       "downloadClient": "Transmission", "downloadId": "AAAA1111", "protocol": "torrent", **_q("WEBDL-2160p")}],
            "history": [
                {"id": 1, "movieId": 9, "sourceTitle": "Heat.1995.2160p.UHD.BluRay.DV", "eventType": "downloadFolderImported",
                 "date": _day(-2, 9), "movie": {"id": 9, "title": "Heat", "tmdbId": 949}, **_q("Bluray-2160p"), "data": {}},
                {"id": 2, "movieId": 8, "sourceTitle": "Drive.2011.720p.BluRay", "eventType": "downloadFailed",
                 "date": _day(-3, 9), "movie": {"id": 8, "title": "Drive", "tmdbId": 64690}, **_q("Bluray-720p"),
                 "data": {"message": "fichier corrompu"}}],
            "blocklist": [{"id": 71, "movieId": 8, "sourceTitle": "Drive.2011.720p.BluRay", "date": _day(-3, 9),
                           "message": "fichier corrompu", "movie": {"id": 8, "title": "Drive", "tmdbId": 64690}}],
            "health": [],
            "lookup": [{"title": "Conclave", "year": 2024, "tmdbId": 974576, "overview": "Un conclave.", "images": []}],
            "releases": [{"guid": "g-1", "indexerId": 1, "indexer": "Tracker A", "title": "Dune.Part.Two.2024.1080p.WEB",
                          "size": 8 << 30, "seeders": 120, "age": 30, "protocol": "torrent", "rejected": False,
                          "rejections": [], **_q("WEBDL-1080p")},
                         {"guid": "g-2", "indexerId": 2, "indexer": "Tracker B", "title": "Dune.Part.Two.2024.CAM",
                          "size": 2 << 30, "seeders": 4, "age": 300, "protocol": "torrent", "rejected": True,
                          "rejections": ["Qualité non voulue"], **_q("CAM")}],
            "manual": [],
        },
        "sonarr": {
            "items": [sev, andor],
            "episodes": eps,
            "queue": [
                {"id": 601, "seriesId": 10, "episodeId": 101, "title": "Severance.S02E05.1080p.ATVP.WEB-DL", "size": 3 << 30,
                 "sizeleft": int((3 << 30) * 0.69), "timeleft": "00:21:00", "status": "downloading",
                 "trackedDownloadStatus": "ok", "trackedDownloadState": "downloading", "statusMessages": [],
                 "downloadClient": "Transmission", "downloadId": "BBBB2222", "protocol": "torrent", **_q("WEBDL-1080p")},
                {"id": 602, "seriesId": 11, "episodeId": 111, "title": "Andor.2x03.1080p.WEB", "size": 3 << 30, "sizeleft": 0,
                 "timeleft": "", "status": "completed", "trackedDownloadStatus": "warning",
                 "trackedDownloadState": "importBlocked", "downloadClient": "Transmission", "downloadId": "CCCC3333",
                 "statusMessages": [{"title": "Andor.2x03.1080p.WEB.mkv", "messages": ["épisode non reconnu"]}],
                 "protocol": "torrent", **_q("WEBDL-1080p")}],
            "history": [{"id": 3, "seriesId": 12, "episodeId": 120, "sourceTitle": "The.Bear.S03E10.1080p",
                         "eventType": "downloadFolderImported", "date": _day(-2, 8),  # plus de 24 h, quelle que soit l'heure
                         "series": {"id": 12, "title": "The Bear", "tvdbId": 400000},
                         "episode": {"seasonNumber": 3, "episodeNumber": 10}, **_q("WEBDL-1080p"), "data": {}}],
            "blocklist": [],
            "health": [{"type": "warning", "source": "IndexerStatusCheck", "message": "Indexeurs indisponibles : Tracker C",
                        "wikiUrl": "https://wiki.servarr.com/sonarr/system#indexers-are-unavailable-due-to-failures"}],
            "lookup": [{"title": "Silo", "year": 2023, "tvdbId": 403245, "overview": "Un silo.", "images": [], "seasons": []}],
            "releases": [{"guid": "s-1", "indexerId": 1, "indexer": "Tracker A", "title": "Severance.S02.MULTi.1080p.WEB.H265",
                          "size": 14 << 30, "seeders": 40, "age": 3, "protocol": "torrent", "rejected": False, "rejections": [],
                          "languages": [{"id": 2, "name": "French"}, {"id": 1, "name": "English"}], "customFormatScore": 60,
                          "releaseWeight": 2, **_q("WEBDL-1080p")},
                         {"guid": "s-2", "indexerId": 1, "indexer": "Tracker A", "title": "Severance.S02.FRENCH.1080p.WEB", "fullSeason": True,
                          "size": 18 << 30, "seeders": 300, "age": 5, "protocol": "torrent", "rejected": False, "rejections": [],
                          "languages": [{"id": 2, "name": "French"}], "customFormatScore": 120, "releaseWeight": 1,
                          **_q("WEBDL-1080p")}],
            "manual": [{"path": "/downloads/Andor.2x03.1080p.WEB/Andor.2x03.1080p.WEB.mkv", "relativePath": "Andor.2x03.1080p.WEB.mkv",
                        "size": 3 << 30, "series": {"id": 11, "title": "Andor"}, "seasonNumber": 2, "episodes": [],
                        "quality": {"quality": {"id": 3, "name": "WEBDL-1080p"}},
                        "languages": [{"id": 1, "name": "English"}],
                        "rejections": [{"reason": "Épisode non reconnu"}]}],
        },
        "roots": [{"path": "/films", "freeSpace": 243 << 30}],
        "profiles": [{"id": 1, "name": "HD-1080p"}, {"id": 4, "name": "Ultra-HD"}],
        "disks": [{"path": "/downloads", "label": "", "freeSpace": 243 << 30, "totalSpace": 2 << 40},
                  {"path": "/media", "label": "", "freeSpace": 1 << 40, "totalSpace": 8 << 40}],
        "seerr": {"requests": [
            {"id": 7, "type": "movie", "status": 1, "createdAt": _day(-1, 10), "media": {"tmdbId": 974576},
             "requestedBy": {"displayName": "Camille"}, "seasons": [], "is4k": False},
            {"id": 8, "type": "tv", "status": 1, "createdAt": _day(-2, 10), "media": {"tmdbId": 125988},
             "requestedBy": {"displayName": "Léo"}, "seasons": [{"seasonNumber": 2}], "is4k": False},
            {"id": 6, "type": "movie", "status": 5, "createdAt": _day(-9, 10), "media": {"tmdbId": 949},
             "requestedBy": {"displayName": "Camille"}, "seasons": [], "is4k": False}],
            "titles": {"movie/974576": {"title": "Conclave", "releaseDate": "2024-10-25"},
                       "tv/125988": {"name": "Silo", "firstAirDate": "2023-05-04"},
                       "movie/949": {"title": "Heat", "releaseDate": "1995-12-15"},
                       "tv/93405": {"name": "Squid Game", "firstAirDate": "2021-09-17", "overview": "Des joueurs endettés…",
                                    "voteAverage": 7.8, "genres": [{"name": "Drame"}], "networks": [{"name": "Netflix"}],
                                    "seasons": [{"seasonNumber": 0, "episodeCount": 2}, {"seasonNumber": 1, "episodeCount": 9},
                                                {"seasonNumber": 2, "episodeCount": 7}, {"seasonNumber": 3, "episodeCount": 6}],
                                    "mediaInfo": {"status": 4, "seasons": [{"seasonNumber": 1, "status": 5}],
                                                  "requests": [{"status": 2, "seasons": [{"seasonNumber": 2}]}]}}},
            "search": [{"mediaType": "tv", "id": 93405, "name": "Squid Game", "firstAirDate": "2021-09-17",
                        "mediaInfo": {"status": 4}},
                       {"mediaType": "movie", "id": 974576, "title": "Conclave", "releaseDate": "2024-10-25", "mediaInfo": {"status": 2}},
                       {"mediaType": "person", "id": 5, "name": "Lee Jung-jae"}],
            "servers": {"sonarr": [{"id": 0, "name": "Sonarr", "isDefault": True, "is4k": False, "activeProfileName": "HD-1080p",
                                    "activeDirectory": "/media/series"}], "radarr": []},
            "roots": {"sonarr/0": [{"id": 1, "path": "/media/series"}, {"id": 2, "path": "/media/Séries enfants"}]},
            "asked": []},
        "prowlarr": {"indexers": [
            {"id": 1, "name": "Tracker A", "enable": True, "protocol": "torrent", "privacy": "private"},
            {"id": 2, "name": "Tracker B", "enable": True, "protocol": "torrent", "privacy": "private"},
            {"id": 3, "name": "Tracker C", "enable": True, "protocol": "torrent", "privacy": "private"},
            {"id": 4, "name": "Public", "enable": False, "protocol": "torrent", "privacy": "public"}],
            "results": [{"guid": "p-1", "indexerId": 1, "indexer": "Tracker A", "title": "Squid.Game.S02.MULTi.1080p.WEB.H265",
                         "size": 9 << 30, "seeders": 50, "leechers": 3, "age": 12, "protocol": "torrent",
                         "categories": [{"id": 5000, "name": "TV"}, {"id": 5040, "name": "TV/HD"}]},
                        {"guid": "p-2", "indexerId": 2, "indexer": "Tracker B", "title": "Squid.Game.S02.2160p.WEB",
                         "size": 30 << 30, "seeders": 400, "leechers": 9, "publishDate": "2025-01-01T00:00:00Z", "protocol": "torrent",
                         "categories": [{"id": 5045, "name": "TV/UHD"}]},
                        {"indexerId": 2, "title": "sans guid"}],
            "clients": [{"name": "qBittorrent", "enable": False, "priority": 1, "protocol": "torrent"},
                        {"name": "Transmission", "enable": True, "priority": 1, "protocol": "torrent"}],
            "searched": [], "grabbed": [],
            "status": [{"indexerId": 3, "disabledTill": _day(1), "mostRecentFailure": _day(0, 1)}]},
        "transmission": {"session": {"version": "4.0.6 (38c164933e)", "rpc-version": 18, "seedRatioLimit": 2.0,
                                     "seedRatioLimited": False, "idle-seeding-limit": 30, "idle-seeding-limit-enabled": False,
                                     "download-dir": "/downloads"},
                         "free": 243 << 30,
                         "torrents": [
                             {"id": 1, "hashString": "aaaa1111", "name": "Dune.Part.Two.2024.2160p.WEB-DL.DV.HDR.H265-FLUX",
                              "status": 4, "percentDone": 0.72, "rateDownload": 42 << 20, "rateUpload": 0, "eta": 480,
                              "uploadRatio": 0.0, "error": 0, "errorString": "", "totalSize": 20 << 30,
                              "leftUntilDone": int((20 << 30) * 0.28), "downloadDir": "/downloads", "isFinished": False},
                             {"id": 2, "hashString": "bbbb2222", "name": "Severance.S02E05.1080p.ATVP.WEB-DL", "status": 4,
                              "percentDone": 0.31, "rateDownload": 12 << 20, "rateUpload": 0, "eta": 1260, "uploadRatio": 0.0,
                              "error": 0, "errorString": "", "totalSize": 3 << 30, "leftUntilDone": int((3 << 30) * 0.69),
                              "downloadDir": "/downloads", "isFinished": False},
                             {"id": 3, "hashString": "cccc3333", "name": "Andor.2x03.1080p.WEB", "status": 6, "percentDone": 1.0,
                              "rateDownload": 0, "rateUpload": 1 << 20, "eta": -1, "uploadRatio": 0.1, "error": 0,
                              "errorString": "", "totalSize": 3 << 30, "leftUntilDone": 0, "downloadDir": "/downloads",
                              "isFinished": False},
                             {"id": 4, "hashString": "dddd4444", "name": "Alien.Romulus.2024.2160p.UHD.BluRay", "status": 6,
                              "percentDone": 1.0, "rateDownload": 0, "rateUpload": 2 << 20, "eta": -1, "uploadRatio": 0.4,
                              "error": 0, "errorString": "", "totalSize": 30 << 30, "leftUntilDone": 0,
                              "downloadDir": "/downloads", "isFinished": False},
                             {"id": 5, "hashString": "eeee5555", "name": "Heat.1995.2160p.UHD.BluRay.DV", "status": 0,
                              "percentDone": 1.0, "rateDownload": 0, "rateUpload": 0, "eta": -1, "uploadRatio": 2.0,
                              "error": 0, "errorString": "", "totalSize": 60 << 30, "leftUntilDone": 0,
                              "downloadDir": "/downloads", "isFinished": True}]},
        # qBittorrent (API v2, identifiant u / p) et ruTorrent (XML-RPC de rTorrent) : mêmes téléchargements, autres clients
        "qbittorrent": {"version": "v5.0.3", "v4": False, "free": 500 << 30, "logins": 0,
                        "prefs": {"max_ratio_enabled": False, "max_ratio": -1, "max_inactive_seeding_time_enabled": False,
                                  "max_inactive_seeding_time": -1, "save_path": "/data/qbit"},
                        "torrents": [
                            {"hash": "aaaa1111", "name": "Dune.Part.Two.2024.2160p.WEB-DL.DV.HDR.H265-FLUX", "state": "downloading",
                             "progress": 0.72, "dlspeed": 42 << 20, "upspeed": 0, "eta": 480, "ratio": 0.0, "size": 20 << 30,
                             "amount_left": int((20 << 30) * 0.28), "save_path": "/data/qbit", "added_on": 1766400000},
                            {"hash": "bbbb2222", "name": "Severance.S02E05.1080p.ATVP.WEB-DL", "state": "missingFiles",
                             "progress": 0.31, "dlspeed": 0, "upspeed": 0, "eta": 8640000, "ratio": 0.0, "size": 3 << 30,
                             "amount_left": int((3 << 30) * 0.69), "save_path": "/data/qbit", "added_on": 1766400000}],
                        "posts": []},
        "rutorrent": {"version": "0.9.8", "free": 100 << 30, "dir": "/data/rt", "diskspace": True,
                      # hash, nom, state, is_active, complete, taille, reste, réception, envoi, ratio ‰, message, dossier, addtime, vérif
                      "torrents": [["CCCC3333", "Andor.2x03.1080p.WEB", 1, 1, 1, 3 << 30, 0, 0, 1 << 20, 100, "", "/data/rt", "1766400000", 0],
                                   ["DDDD4444", "Alien.Romulus.2024.2160p.UHD.BluRay", 1, 1, 1, 30 << 30, 0, 0, 2 << 20, 400,
                                    "Tracker: [Timeout was reached]", "/data/rt", "1766400000", 0],
                                   ["EEEE5555", "Heat.1995.2160p.UHD.BluRay.DV", 0, 0, 1, 60 << 30, 0, 0, 0, 2000, "", "/data/rt", "", 0]],
                      "calls": []},
        # Clients newsgroup (demande du 25 décembre 2026) : SABnzbd (clé « sabkey »), NZBGet (identifiant u / p).
        # Sans eux dans les autres essais : seuls ceux de test_nzbclients.py les connectent.
        "sabnzbd": {"version": "4.4.1", "paused": False, "kbpersec": "43008", "diskspace2": "750.5",
                    "complete_dir": "/data/sab/complete",
                    "slots": [{"nzo_id": "SABnzbd_nzo_Ab12cd", "filename": "Dune.Part.Two.2024.2160p.WEB-DL.DV.HDR.H265-FLUX",
                               "status": "Downloading", "mb": "20480.0", "mbleft": "5734.4", "timeleft": "0:08:00", "cat": "movies"},
                              {"nzo_id": "SABnzbd_nzo_Zz99", "filename": "Old.Movie.2001.1080p.BluRay", "status": "Paused",
                               "mb": "4096", "mbleft": "4096", "timeleft": "0:00:00"}],
                    "calls": []},
        "nzbget": {"version": "24.5", "paused": False, "rate": 12 << 20, "free": 2 << 40, "dest": "/data/nzb/dst",
                   "groups": [{"NZBID": 7, "NZBName": "Severance.S02E05.1080p.ATVP.WEB-DL", "Status": "DOWNLOADING",
                               "FileSizeLo": 3 << 30, "FileSizeHi": 0, "RemainingSizeLo": 3 << 29, "RemainingSizeHi": 0,
                               "Parameters": [{"Name": "drone", "Value": "0123456789abcdef0123456789abcdef"}],
                               "DestDir": "/data/nzb/inter", "Category": "tv"},
                              {"NZBID": 8, "NZBName": "Andor.2x03.1080p.WEB", "Status": "UNPACKING", "FileSizeLo": 3 << 30,
                               "FileSizeHi": 0, "RemainingSizeLo": 0, "RemainingSizeHi": 0, "Parameters": [], "DestDir": "/data/nzb/inter"},
                              {"NZBID": 9, "NZBName": "Big.Show.S01E01.2160p.WEB", "Status": "QUEUED", "FileSizeLo": 1 << 30,
                               "FileSizeHi": 1, "RemainingSizeLo": 1 << 30, "RemainingSizeHi": 1, "Parameters": [],
                               "DestDir": "/data/nzb/inter"}],
                   "calls": []},
        "calls": [],
    }


class Stack:
    def __init__(self):
        self.state = initial()
        self.sid = "sid-1"

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(lambda req: self.handle(req))

    # -------------------------------------------------------------------------------------------------------------
    def handle(self, req: httpx.Request) -> httpx.Response:
        host = req.url.host
        self.state["calls"].append((host, req.method, req.url.path))
        if host == "transmission":
            return self._transmission(req)
        if host == "qbittorrent":
            return self._qbit(req)
        if host == "rutorrent":
            return self._rtorrent(req)
        if host == "sabnzbd":
            return self._sab(req)
        if host == "nzbget":
            return self._nzbget(req)
        if req.headers.get("X-Api-Key") != KEY:
            return httpx.Response(401)
        if host in ("radarr", "sonarr"):
            return self._arr(host, req)
        if host == "seerr":
            return self._seerr(req)
        if host == "prowlarr":
            return self._prowlarr(req)
        return httpx.Response(404)

    def _arr(self, kind: str, req: httpx.Request) -> httpx.Response:
        s, st = self.state[kind], self.state
        path, p = req.url.path.removeprefix("/api/v3"), req.url.params
        body = json.loads(req.content) if req.content else None
        media = "movie" if kind == "radarr" else "series"

        def item(i):
            return next((x for x in s["items"] if x["id"] == int(i)), None)

        def enrich(r):
            r = dict(r)
            if kind == "radarr" and r.get("movieId") and "movie" not in r:
                r["movie"] = item(r["movieId"]) or {}
            if kind == "sonarr" and r.get("seriesId") and "series" not in r:
                r["series"] = item(r["seriesId"]) or {}
            if kind == "sonarr" and r.get("episodeId") and "episode" not in r:
                r["episode"] = next((e for e in s["episodes"] if e["id"] == r["episodeId"]), {})
            return r

        if path == "/system/status":
            return httpx.Response(200, json={"appName": kind.capitalize(), "version": "7.0.1" if kind == "radarr" else "4.0.11"})
        if path == "/tag":
            return httpx.Response(200, json=[])
        if path == f"/{media}" and req.method == "GET":
            return httpx.Response(200, json=s["items"])
        if path == f"/{media}" and req.method == "POST":
            new = {**body, "id": max(x["id"] for x in s["items"]) + 1}
            s["items"].append(new)
            st.setdefault("added", []).append(new)
            return httpx.Response(201, json=new)
        if path == f"/{media}/lookup":
            term = p["term"]
            rows = copy.deepcopy(s["lookup"])
            m = re.fullmatch(r"(tmdb|tvdb):(\d+)", term)
            if m:
                rows = [x for x in s["items"] if x.get(m[1] + "Id") == int(m[2])] or [r for r in rows if r.get(m[1] + "Id") == int(m[2])]
            return httpx.Response(200, json=rows)
        if path == f"/{media}/editor":
            for i in body.get("movieIds") or body.get("seriesIds") or []:
                if item(i) is not None and "monitored" in body:
                    item(i)["monitored"] = body["monitored"]
            return httpx.Response(202, json=[])
        m = re.fullmatch(rf"/{media}/(\d+)", path)
        if m:
            it = item(m[1])
            return httpx.Response(200, json=it) if it else httpx.Response(404)
        if path == "/queue":
            return httpx.Response(200, json={"totalRecords": len(s["queue"]), "records": [enrich(q) for q in s["queue"]]})
        m = re.fullmatch(r"/queue/grab/(\d+)", path)
        if m and req.method == "POST":
            st.setdefault("queue_grabbed", []).append((kind, int(m[1])))
            return httpx.Response(200, json={})
        m = re.fullmatch(r"/queue/(\d+)", path)
        if m and req.method == "DELETE":
            s["queue"] = [q for q in s["queue"] if q["id"] != int(m[1])]
            st.setdefault("queue_removed", []).append((kind, int(m[1]), dict(p)))
            return httpx.Response(200)
        if path == "/history":
            return httpx.Response(200, json={"records": [enrich(h) for h in s["history"]]})
        if path in ("/history/movie", "/history/series"):
            key = "movieId" if kind == "radarr" else "seriesId"
            return httpx.Response(200, json=[enrich(h) for h in s["history"] if h.get(key) == int(p[key])])
        if path == "/calendar":
            a, b = p["start"], p["end"]
            if kind == "sonarr":
                rows = [enrich({**e, "episodeId": e["id"]}) for e in s["episodes"] if a <= (e.get("airDateUtc") or "9")[:10] <= b]
                for r in rows:
                    r.pop("episode", None)
                return httpx.Response(200, json=rows)
            rows = [x for x in s["items"] if any(a <= str(x.get(k) or "")[:10] <= b for k in ("inCinemas", "digitalRelease", "physicalRelease"))]
            return httpx.Response(200, json=rows)
        if path == "/wanted/missing":
            if kind == "sonarr":
                now = _day(0, 23)
                rows = [enrich(e) for e in s["episodes"] if not e["hasFile"] and (e.get("airDateUtc") or "9") < now]
                for r in rows:
                    r.pop("episode", None)
            else:
                rows = [x for x in s["items"] if not x["hasFile"]]  # Radarr compte aussi les films pas encore sortis
            return httpx.Response(200, json={"totalRecords": len(rows), "records": rows})
        m = re.fullmatch(r"/mediacover/(\d+)/poster-250\.jpg", path)
        if m:
            return httpx.Response(200, content=b"\xff\xd8\xffposter" + m[1].encode(), headers={"content-type": "image/jpeg"}) \
                if item(m[1]) else httpx.Response(404)
        if path == "/command" and req.method == "POST":
            st.setdefault("commands", []).append((kind, body))
            return httpx.Response(201, json={"id": 1, "name": body["name"]})
        if path == "/blocklist":
            return httpx.Response(200, json={"records": [enrich(b) for b in s["blocklist"]]})
        m = re.fullmatch(r"/blocklist/(\d+)", path)
        if m and req.method == "DELETE":
            s["blocklist"] = [b for b in s["blocklist"] if b["id"] != int(m[1])]
            return httpx.Response(200)
        if path == "/health":
            return httpx.Response(200, json=s["health"])
        if path == "/diskspace":
            return httpx.Response(200, json=st["disks"])
        if path == "/rootfolder":
            return httpx.Response(200, json=st["roots"] if kind == "radarr" else [{"path": "/series", "freeSpace": 243 << 30}])
        if path == "/qualityprofile":
            return httpx.Response(200, json=st["profiles"])
        if path == "/episode":
            return httpx.Response(200, json=[e for e in s["episodes"] if e["seriesId"] == int(p["seriesId"])])
        if path == "/release" and req.method == "GET":
            st.setdefault("release_q", []).append((kind, dict(p)))
            return httpx.Response(200, json=s["releases"])
        if path == "/release" and req.method == "POST":
            st.setdefault("grabbed", []).append((kind, body))
            return httpx.Response(200, json={})
        if path == "/manualimport":
            return httpx.Response(200, json=s["manual"] if p.get("downloadId") else [])
        return httpx.Response(404)

    def _seerr(self, req: httpx.Request) -> httpx.Response:
        s = self.state["seerr"]
        path = req.url.path.removeprefix("/api/v1")
        if path == "/status":
            return httpx.Response(200, json={"version": "2.1.0", "commitTag": "v2.1.0"})
        if path == "/auth/me":
            return httpx.Response(200, json={"id": 1})
        if path == "/request" and req.method == "POST":
            if json.loads(req.content).get("mediaId") == 409:  # déjà demandé : refus de Seerr, avec son message
                return httpx.Response(409, json={"message": "Request for this media already exists."})
            s["asked"].append(json.loads(req.content))
            return httpx.Response(201, json={"id": 99, "status": 1})
        if path == "/request":
            return httpx.Response(200, json={"pageInfo": {"results": len(s["requests"])}, "results": s["requests"]})
        if path == "/search":
            s["query"] = req.url.query.decode()
            return httpx.Response(200, json={"results": s["search"]})
        m = re.fullmatch(r"/settings/(radarr|sonarr)", path)
        if m:
            return httpx.Response(200, json=s["servers"][m[1]])
        m = re.fullmatch(r"/service/(radarr|sonarr)/(\d+)", path)
        if m:
            return httpx.Response(200, json={"server": {}, "profiles": s.get("profiles", {}).get(f"{m[1]}/{m[2]}", []),
                                             "rootFolders": s["roots"].get(f"{m[1]}/{m[2]}", [])})
        m = re.fullmatch(r"/request/(\d+)(?:/(approve|decline))?", path)
        if m:
            r = next((x for x in s["requests"] if x["id"] == int(m[1])), None)
            if not r:
                return httpx.Response(404)
            if req.method == "DELETE":
                s["requests"].remove(r)
            elif m[2]:
                r["status"] = 2 if m[2] == "approve" else 3
            return httpx.Response(200, json=r)
        m = re.fullmatch(r"/(movie|tv)/(\d+)", path)
        if m:
            t = s["titles"].get(f"{m[1]}/{m[2]}")
            return httpx.Response(200, json={**t, "watchProviders": []}) if t else httpx.Response(404)
        return httpx.Response(404)

    def _prowlarr(self, req: httpx.Request) -> httpx.Response:
        s = self.state["prowlarr"]
        path = req.url.path.removeprefix("/api/v1")
        if path == "/system/status":
            return httpx.Response(200, json={"appName": "Prowlarr", "version": "1.30.2"})
        if path == "/indexer":
            return httpx.Response(200, json=s["indexers"])
        if path == "/indexerstatus":
            return httpx.Response(200, json=s["status"])
        m = re.fullmatch(r"/indexer/(\d+)", path)
        if m:
            return httpx.Response(200, json=next(i for i in s["indexers"] if i["id"] == int(m[1])))
        if path == "/indexer/test":
            body = json.loads(req.content)
            if any(st["indexerId"] == body["id"] for st in s["status"]):
                return httpx.Response(400, json=[{"errorMessage": "Délai dépassé"}])
            return httpx.Response(200, json={})
        if path == "/search" and req.method == "POST":
            s["grabbed"].append(json.loads(req.content))
            return httpx.Response(200, json={})
        if path == "/search":
            s["searched"].append(dict(req.url.params.multi_items()))
            s["searched_multi"] = req.url.params.multi_items()
            return httpx.Response(200, json=s["results"])
        if path == "/downloadclient":
            return httpx.Response(200, json=s["clients"])
        if path == "/health":  # Prowlarr n'a pas /diskspace : 404, comme le vrai
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    def _transmission(self, req: httpx.Request) -> httpx.Response:
        s = self.state["transmission"]
        if req.headers.get("X-Transmission-Session-Id") != self.sid:
            return httpx.Response(409, headers={"X-Transmission-Session-Id": self.sid})
        body = json.loads(req.content)
        a, m = body.get("arguments") or {}, body["method"]
        self.state.setdefault("rpc", []).append((m, a))
        ids = a.get("ids")
        sel = [t for t in s["torrents"] if ids is None or t["hashString"] in ids or t["id"] in ids]
        out: dict = {}
        if m == "session-get":
            out = s["session"]
        elif m == "session-set":
            s["session"].update(a)
        elif m == "torrent-get":
            out = {"torrents": s["torrents"]}
        elif m == "torrent-stop":
            for t in sel:
                t["status"] = 0
        elif m == "torrent-start":
            for t in sel:
                t["status"] = 4 if t["percentDone"] < 1 else 6
        elif m == "torrent-remove":
            s["torrents"] = [t for t in s["torrents"] if t not in sel]
        elif m == "torrent-set":
            for t in sel:
                t["labels"] = a.get("labels", t.get("labels", []))
        elif m == "torrent-set-location":
            if s.get("move_refused"):
                return httpx.Response(200, json={"result": "Permission denied"})
            if s.get("slow_move"):  # Transmission répond une fois les fichiers déplacés
                for t in sel:
                    t["downloadDir"] = a["location"]
                raise httpx.ReadTimeout("lent", request=req)
            for t in sel:
                t["downloadDir"] = a["location"]
        elif m == "free-space":
            out = {"path": a["path"], "size-bytes": s["free"]}
        else:
            return httpx.Response(200, json={"result": "method name not recognized"})
        return httpx.Response(200, json={"result": "success", "arguments": out})

    def _qbit(self, req: httpx.Request) -> httpx.Response:
        s, path = self.state["qbittorrent"], req.url.path.removeprefix("/api/v2/")
        if not req.headers.get("Referer", "").endswith(":8080/"):  # protection CSRF de la WebUI
            return httpx.Response(401)
        form = dict(urllib.parse.parse_qsl(req.content.decode())) if req.method == "POST" else {}
        if path == "auth/login":
            s["logins"] += 1
            if (form.get("username"), form.get("password")) != ("u", "p"):
                return httpx.Response(200, text="Fails.")
            return httpx.Response(200, text="Ok.", headers={"Set-Cookie": "SID=abc; HttpOnly; path=/"})
        if "SID=abc" not in req.headers.get("Cookie", ""):
            return httpx.Response(403, text="Forbidden")
        if req.method == "POST":
            s["posts"].append((path, form))
        hs = form.get("hashes", "")
        sel = [t for t in s["torrents"] if hs == "all" or t["hash"] in hs.split("|")]
        if path == "app/version":
            return httpx.Response(200, text=s["version"])
        if path == "torrents/info":
            h = dict(req.url.params).get("hashes")
            return httpx.Response(200, json=[t for t in s["torrents"] if not h or t["hash"] in h.split("|")])
        if path == "app/preferences":
            return httpx.Response(200, json=s["prefs"])
        if path == "app/setPreferences":
            s["prefs"].update(json.loads(form["json"]))
            return httpx.Response(200)
        if path == "sync/maindata":
            return httpx.Response(200, json={"rid": 1, "server_state": {"free_space_on_disk": s["free"]}})
        if path in ("torrents/stop", "torrents/pause") and (path == "torrents/pause") == s["v4"]:
            for t in sel:
                t["state"] = "stoppedUP" if t["progress"] >= 1 else "stoppedDL"
            return httpx.Response(200)
        if path in ("torrents/start", "torrents/resume") and (path == "torrents/resume") == s["v4"]:
            for t in sel:
                t["state"] = "uploading" if t["progress"] >= 1 else "downloading"
            return httpx.Response(200)
        if path == "torrents/delete":
            s["torrents"] = [t for t in s["torrents"] if t not in sel]
            return httpx.Response(200)
        if path == "torrents/tags":
            return httpx.Response(200, json=sorted({x.strip() for t in s["torrents"] for x in t.get("tags", "").split(",") if x.strip()} | set(s.get("tags", []))))
        if path in ("torrents/addTags", "torrents/removeTags"):
            want = [x for x in form["tags"].split(",") if x]
            for t in sel:
                cur = [x.strip() for x in t.get("tags", "").split(",") if x.strip()]
                cur = cur + [x for x in want if x not in cur] if path.endswith("addTags") else [x for x in cur if x not in want]
                t["tags"] = ", ".join(cur)
            return httpx.Response(200)
        if path == "torrents/setLocation":
            for t in sel:
                t["save_path"] = form["location"]
            return httpx.Response(200)
        return httpx.Response(404)

    def _rtorrent(self, req: httpx.Request) -> httpx.Response:
        s = self.state["rutorrent"]
        if req.headers.get("Authorization") != "Basic " + base64.b64encode(b"u:p").decode():
            return httpx.Response(401)
        if req.url.path == "/plugins/diskspace/action.php":
            return httpx.Response(200, json={"total": 1 << 40, "free": s["free"]}) if s["diskspace"] else httpx.Response(404)
        if req.url.path != "/plugins/rpc/rpc.php":
            return httpx.Response(404)
        params, method = xmlrpc.client.loads(req.content, use_builtin_types=True)

        def one(m, p):
            s["calls"].append((m, list(p)))
            if m == "system.client_version":
                return s["version"]
            if m == "directory.default":
                return s["dir"]
            if m == "d.multicall2":
                return [[f"__i8__{v}" if isinstance(v, int) and abs(v) >= 1 << 31 else v for v in t[:14]] + [s.setdefault("labels", {}).get(t[0], "")]
                        for t in s["torrents"]]
            t = next((x for x in s["torrents"] if x[0] == (p[0] if p else "")), None)
            if t is None:
                raise xmlrpc.client.Fault(-501, "Could not find info-hash.")
            if m == "d.stop":
                t[2] = 0
            elif m == "d.start":
                t[2], t[3] = 1, 1
            elif m == "d.resume":
                t[3] = 1
            elif m == "d.custom1.set":
                s.setdefault("labels", {})[t[0]] = p[1]
            elif m == "d.custom5.set":
                t.append("erase")
            elif m == "d.erase":
                s["torrents"].remove(t)
            elif m != "d.delete_tied":
                raise xmlrpc.client.Fault(-506, "Method not defined")
            return 0

        try:
            if method == "system.multicall":
                out = []
                for c in params[0]:
                    try:
                        out.append([one(c["methodName"], c["params"])])
                    except xmlrpc.client.Fault as f:
                        out.append({"faultCode": f.faultCode, "faultString": f.faultString})
                body = xmlrpc.client.dumps((out,), methodresponse=True)
            else:
                body = xmlrpc.client.dumps((one(method, params),), methodresponse=True)
        except xmlrpc.client.Fault as f:
            body = xmlrpc.client.dumps(f, methodresponse=True)
        # rTorrent écrit les grands nombres en <i8>, que xmlrpc.client lit mais n'écrit pas
        body = re.sub(r"<string>__i8__(-?\d+)</string>", r"<i8>\1</i8>", body)
        return httpx.Response(200, content=body.encode(), headers={"Content-Type": "text/xml"})

    def _sab(self, req: httpx.Request) -> httpx.Response:
        s, p = self.state["sabnzbd"], dict(req.url.params)
        if req.url.path != "/api":
            return httpx.Response(404)
        mode = p.get("mode")
        if mode == "version":  # sans clé, comme SABnzbd
            return httpx.Response(200, json={"version": s["version"]})
        if p.get("apikey") != "sabkey":
            return httpx.Response(200, json={"status": False, "error": "API Key Incorrect"})
        s["calls"].append({k: v for k, v in p.items() if k not in ("apikey", "output")})
        if mode == "queue" and p.get("name") in ("pause", "resume"):
            for sl in s["slots"]:
                if sl["nzo_id"] == p["value"]:
                    sl["status"] = "Paused" if p["name"] == "pause" else "Queued"
            return httpx.Response(200, json={"status": True})
        if mode == "queue" and p.get("name") == "delete":
            ids = p["value"].split(",")
            s["slots"] = [sl for sl in s["slots"] if sl["nzo_id"] not in ids]
            return httpx.Response(200, json={"status": True})
        if mode == "queue":
            return httpx.Response(200, json={"queue": {"paused": s["paused"], "kbpersec": s["kbpersec"],
                                                       "diskspace2": s["diskspace2"], "slots": s["slots"]}})
        if mode in ("pause", "resume"):
            s["paused"] = mode == "pause"
            return httpx.Response(200, json={"status": True})
        if mode == "get_config":
            return httpx.Response(200, json={"config": {"misc": {"complete_dir": s["complete_dir"]},
                                                        "categories": [{"name": "*", "dir": ""}, {"name": "movies", "dir": "films"},
                                                                       {"name": "tv", "dir": "/data/tv-done"}]}})
        if mode == "change_cat":
            for sl in s["slots"]:
                if sl["nzo_id"] == p["value"]:
                    sl["cat"] = p["value2"]
            return httpx.Response(200, json={"status": True})
        return httpx.Response(200, json={"status": False, "error": "not implemented"})

    def _nzbget(self, req: httpx.Request) -> httpx.Response:
        s = self.state["nzbget"]
        if req.headers.get("Authorization") != "Basic " + base64.b64encode(b"u:p").decode():
            return httpx.Response(401)
        if req.url.path != "/jsonrpc":
            return httpx.Response(404)
        body = json.loads(req.content)
        m, params = body["method"], body.get("params") or []
        s["calls"].append((m, params))
        if m == "version":
            out = s["version"]
        elif m == "status":
            out = {"DownloadRate": s["rate"], "DownloadPaused": s["paused"], "FreeDiskSpaceLo": s["free"] & 0xFFFFFFFF,
                   "FreeDiskSpaceHi": s["free"] >> 32}
        elif m == "listgroups":
            out = s["groups"]
        elif m == "config":
            out = [{"Name": "MainDir", "Value": "/data/nzb"}, {"Name": "DestDir", "Value": s["dest"]},
                   {"Name": "Category1.Name", "Value": "tv"}, {"Name": "Category1.DestDir", "Value": ""},
                   {"Name": "Category2.Name", "Value": "movies"}, {"Name": "Category2.DestDir", "Value": "/data/films"}]
        elif m in ("pausedownload", "resumedownload"):
            s["paused"], out = m == "pausedownload", True
        elif m == "editqueue":
            cmd, param, ids = params
            for g in s["groups"]:
                if g["NZBID"] in ids and cmd == "GroupApplyCategory":
                    g["Category"] = param
                if g["NZBID"] in ids:
                    g["Status"] = {"GroupPause": "PAUSED", "GroupResume": "QUEUED"}.get(cmd, g["Status"])
            if cmd in ("GroupFinalDelete", "GroupDelete"):
                s["groups"] = [g for g in s["groups"] if g["NZBID"] not in ids]
            out = True
        else:
            return httpx.Response(200, json={"version": "1.1", "error": {"name": "JSONRPCError", "code": 1, "message": "Invalid procedure"}})
        return httpx.Response(200, json={"version": "1.1", "result": out})
