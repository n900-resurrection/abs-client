"""The REST API of an Audiobookshelf server (the standard library only, so it runs on the phone as it is)."""
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

CLIENT_NAME = "abs-client-n900"
MIME = ["audio/flac", "audio/mpeg", "audio/mp4", "audio/ogg", "audio/x-m4b", "audio/aac", "audio/x-ms-wma", "audio/webm", "audio/opus"]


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
        return self.request("GET", "/api/me/items-in-progress").get("libraryItems", [])

    def item(self, item_id):
        return self.request("GET", f"/api/items/{item_id}?expanded=1")

    def progress_map(self):
        """{item id: 0..1} for everything the user has started (one call, for the marks in a list)."""
        return {m["libraryItemId"]: m.get("progress") or 0.0 for m in self.me().get("mediaProgress", []) if m.get("libraryItemId")}

    def progress(self, item_id):
        try:
            return self.request("GET", f"/api/me/progress/{item_id}")
        except ApiError as e:
            if e.status == 404:
                return {}
            raise

    # --- playing: a session keeps the position on the server ---
    def play(self, item_id, device_id="n900"):
        return self.request("POST", f"/api/items/{item_id}/play", {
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

    def file_path(self, item_id, ino):
        return "/api/items/%s/file/%s" % (item_id, ino)

    def cover_path(self, item_id, width=400):
        return "/api/items/%s/cover?width=%d&format=jpeg" % (item_id, width)

    def track_url(self, track):
        """The address of an audio track of a session; the token goes in the query because a player cannot send a header."""
        url = track["contentUrl"]
        if not url.startswith("http"):
            url = self.base + url
        return url + ("&" if "?" in url else "?") + urllib.parse.urlencode({"token": self.token or ""})
