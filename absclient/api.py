"""The REST API of an Audiobookshelf server (the standard library only, so it runs on the phone as it is)."""
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

CLIENT_NAME = "abs-client-n900"
MIME = ["audio/flac", "audio/mpeg", "audio/mp4", "audio/ogg", "audio/x-m4b", "audio/aac", "audio/x-ms-wma", "audio/webm", "audio/opus"]


def split_key(key):
    """An item key is the id of a library item, or for a podcast episode "<podcast id>/<episode id>": (item id, episode id or "")."""
    item_id, _, episode_id = (key or "").partition("/")
    return item_id, episode_id


def episode_item(podcast, ep):
    """A podcast episode as an item that looks like a book of one file, so that listening, downloading, the card and the progress work as they do for books.
    Its id is the key "<podcast id>/<episode id>"."""
    import html
    import re
    pmd = (podcast.get("media") or {}).get("metadata") or {}
    af = dict(ep.get("audioFile") or {})
    af["index"] = 1
    desc = html.unescape(re.sub(r"<[^>]+>", " ", ep.get("description") or ""))
    desc = " ".join(desc.split())
    return {"id": podcast["id"] + "/" + ep["id"], "mediaType": "episode", "libraryItemId": podcast["id"], "episodeId": ep["id"],
            "media": {"metadata": {"title": ep.get("title") or "?", "authorName": pmd.get("title") or "?", "description": desc,
                                   "publishedAt": ep.get("publishedAt"), "pubDate": ep.get("pubDate")},
                      "duration": ep.get("duration") or af.get("duration") or 0, "audioFiles": [af] if af.get("ino") else [],
                      "chapters": ep.get("chapters") or []}}


def episode_order(ep):
    """Newest first: by the date when there is one, else by the number of the episode in the podcast."""
    return (ep.get("publishedAt") or 0, ep.get("index") or 0)


class ApiError(Exception):
    def __init__(self, status, message=""):
        super().__init__(f"HTTP {status}: {message}" if status else message)
        self.status = status


def parse_server_url(url):
    """The address of the web interface (what you copy from the browser) -> (base, library id or None, item id or None).
    The base is the address of the server with its path prefix (a reverse proxy may serve it below /audiobookshelf)."""
    u = urllib.parse.urlsplit(url if "//" in url else "http://" + url)
    path = u.path.rstrip("/")
    lib = item = None
    m = re.search(r"/library/([^/]+)", path)
    if m:
        lib = m.group(1)
    m = re.search(r"/item/([^/]+)", path)
    if m:
        item = m.group(1)
    cut = re.search(r"/(library|item|login|config|account|audiobook|podcast|collection|playlist|authors|series)(/|$)", path)
    if cut:
        path = path[:cut.start()]
    return urllib.parse.urlunsplit((u.scheme, u.netloc, path, "", "")), lib, item


class Server:
    def __init__(self, base, token=None, timeout=20):
        self.base = base.rstrip("/")
        self.token = token
        self.timeout = timeout

    def request(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", "Bearer " + self.token)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            msg = e.read()[:200].decode("utf-8", "replace")
            e.close()
            raise ApiError(e.code, msg) from None
        except (urllib.error.URLError, OSError) as e:
            raise ApiError(0, str(getattr(e, "reason", e))) from None
        try:
            return json.loads(raw) if raw else {}
        except ValueError:
            return {}

    # --- account ---
    def ping(self):
        return bool(self.request("GET", "/ping").get("success"))

    def status(self):
        return self.request("GET", "/status")

    def login(self, user, password):
        """-> the token (the password is not kept anywhere)."""
        r = self.request("POST", "/login", {"username": user, "password": password})
        u = r.get("user") or {}
        tok = u.get("token") or u.get("accessToken")
        if not tok:
            raise ApiError(0, "the server sent no token")
        self.token = tok
        return tok

    def me(self):
        return self.request("GET", "/api/me")

    # --- library ---
    def libraries(self):
        return self.request("GET", "/api/libraries").get("libraries", [])

    def items(self, library, page=0, limit=50, sort="media.metadata.title"):
        q = urllib.parse.urlencode({"limit": limit, "page": page, "sort": sort, "minified": 1})
        r = self.request("GET", f"/api/libraries/{library}/items?{q}")
        return r.get("results", []), r.get("total", 0)

    def search(self, library, text):
        r = self.request("GET", f"/api/libraries/{library}/search?" + urllib.parse.urlencode({"q": text, "limit": 20}))
        out = []
        for kind in ("book", "podcast"):
            out += [x["libraryItem"] for x in r.get(kind, []) if "libraryItem" in x]
        return out

    def in_progress(self):
        """What the user is in the middle of: books, and the episodes (a podcast with a recent episode is that episode)."""
        out = []
        for it in self.request("GET", "/api/me/items-in-progress").get("libraryItems", []):
            ep = it.get("recentEpisode")
            out.append(episode_item(it, ep) if ep else it)
        return out

    def item(self, key):
        """A library item, expanded. For an episode key ("<podcast id>/<episode id>") the episode as an item (see episode_item)."""
        item_id, episode_id = split_key(key)
        it = self.request("GET", f"/api/items/{item_id}?expanded=1")
        if not episode_id:
            return it
        for ep in (it.get("media") or {}).get("episodes", []):
            if ep.get("id") == episode_id:
                return episode_item(it, ep)
        raise ApiError(404, "that episode is not on the server any more")

    def episodes(self, item_id, newest_first=True):
        """The episodes of a podcast as items, newest first (or oldest first: the order of the chapters of a book)."""
        it = self.request("GET", f"/api/items/{item_id}?expanded=1")
        eps = sorted((it.get("media") or {}).get("episodes", []), key=episode_order, reverse=newest_first)
        return [episode_item(it, ep) for ep in eps]

    def progress_map(self):
        """{item key: 0..1} for everything the user has started (one call, for the marks in a list); an episode is "<podcast id>/<episode id>"."""
        out = {}
        for m in self.me().get("mediaProgress", []):
            if m.get("libraryItemId"):
                out[m["libraryItemId"] + ("/" + m["episodeId"] if m.get("episodeId") else "")] = m.get("progress") or 0.0
        return out

    def progress(self, key):
        item_id, episode_id = split_key(key)
        try:
            return self.request("GET", f"/api/me/progress/{item_id}" + (f"/{episode_id}" if episode_id else ""))
        except ApiError as e:
            if e.status == 404:
                return {}
            raise

    # --- playing: a session keeps the position on the server ---
    def play(self, key, device_id="n900"):
        item_id, episode_id = split_key(key)
        return self.request("POST", f"/api/items/{item_id}/play" + (f"/{episode_id}" if episode_id else ""), {
            "deviceInfo": {"clientName": CLIENT_NAME, "deviceId": device_id},
            "forceDirectPlay": True, "forceTranscode": False, "supportedMimeTypes": MIME})

    def sync(self, session_id, position, listened, duration=None):
        body = {"currentTime": position, "timeListened": listened}
        if duration:
            body["duration"] = duration
        self.request("POST", f"/api/session/{session_id}/sync", body)

    def close(self, session_id, position=None, listened=0):
        body = {"currentTime": position, "timeListened": listened} if position is not None else {}
        self.request("POST", f"/api/session/{session_id}/close", body)

    def download(self, path, dest, progress=None, chunk=65536):
        """Save the file at `path` to `dest`. It is written to dest + ".part" and renamed at the end; a .part that is already there is continued
        (Range), so an interrupted download of a long book file costs nothing. progress(done, total) is called after every chunk."""
        part = dest + ".part"
        have = os.path.getsize(part) if os.path.exists(part) else 0
        req = urllib.request.Request(self.base + path)
        if self.token:
            req.add_header("Authorization", "Bearer " + self.token)
        if have:
            req.add_header("Range", "bytes=%d-" % have)
        try:
            r = urllib.request.urlopen(req, timeout=self.timeout)
        except urllib.error.HTTPError as e:
            e.close()
            if e.code == 416 and have:             # the .part is already the whole file
                os.replace(part, dest)
                return dest
            raise ApiError(e.code, "download failed") from None
        except (urllib.error.URLError, OSError) as e:
            raise ApiError(0, str(getattr(e, "reason", e))) from None
        with r:
            if r.status == 206:
                total = have + int(r.headers.get("Content-Length") or 0)
            else:                                  # the server sent everything again: start over
                have, total = 0, int(r.headers.get("Content-Length") or 0)
            try:
                with open(part, "ab" if have else "wb") as f:
                    done = have
                    while True:
                        b = r.read(chunk)
                        if not b:
                            break
                        f.write(b)
                        done += len(b)
                        if progress:
                            progress(done, total)
            except (OSError, urllib.error.URLError) as e:
                raise ApiError(0, str(e)) from None
        if total and os.path.getsize(part) != total:
            raise ApiError(0, "the download is incomplete (%d of %d bytes)" % (os.path.getsize(part), total))
        os.replace(part, dest)
        return dest

    def file_path(self, key, ino):
        return "/api/items/%s/file/%s" % (split_key(key)[0], ino)

    def cover_path(self, key, width=400):
        return "/api/items/%s/cover?width=%d&format=jpeg" % (split_key(key)[0], width)

    def track_url(self, track):
        """The address of an audio track of a session; the token goes in the query because a player cannot send a header."""
        url = track["contentUrl"]
        if not url.startswith("http"):
            url = self.base + url
        return url + ("&" if "?" in url else "?") + urllib.parse.urlencode({"token": self.token or ""})
