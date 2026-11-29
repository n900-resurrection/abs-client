"""A fake Audiobookshelf server for the tests (fictional books, the paths of the real API below a prefix, as behind a reverse proxy)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

PREFIX = "/audiobookshelf"
TOKEN = "tok-fictional-123"

BOOKS = [
    {"id": "b1", "mediaType": "book", "media": {"duration": 3600.0, "metadata": {"title": "The Lighthouse Keeper", "authorName": "Ada Example"}}},
    {"id": "b2", "mediaType": "book", "media": {"duration": 7200.0, "metadata": {"title": "Maps of Nowhere", "authorName": "Bo Sample"}}},
]
FILES = {"b1": [("f1", 1800.0), ("f2", 1800.0)], "b2": [("g1", 7200.0)]}
DATA = {"f1": b"first-file-" * 5000, "f2": b"second-file-" * 3000, "g1": b"only-file-" * 4000}      # the bytes of the audio files
CHAPTERS = {"b2": [{"id": 0, "start": 0.0, "end": 2000.0, "title": "Prologue"}, {"id": 1, "start": 2000.0, "end": 5000.0, "title": "The Map Room"},
                   {"id": 2, "start": 5000.0, "end": 7200.0, "title": "Epilogue"}]}
DATA["pe1"] = b"talk-one-" * 4000
DATA["pe2"] = b"talk-two-" * 5000
PODCASTS = [{"id": "p1", "mediaType": "podcast", "media": {"metadata": {"title": "Evening Talks", "author": "Cy Demo"}, "numEpisodes": 2}}]
EPISODES = {"p1": [
    {"id": "e1", "index": 1, "title": "First talk", "publishedAt": 1000, "duration": 600.0, "description": "<p>About <b>maps</b> &amp; roads</p>", "chapters": [],
     "audioFile": {"index": 1, "ino": "pe1", "duration": 600.0, "metadata": {"filename": "first.mp3", "size": len(DATA["pe1"])}}},
    {"id": "e2", "index": 2, "title": "Second talk", "publishedAt": 2000, "duration": 900.0, "description": "", "chapters": [],
     "audioFile": {"index": 1, "ino": "pe2", "duration": 900.0, "metadata": {"filename": "second.mp3", "size": len(DATA["pe2"])}}}]}
COVER = b"\xff\xd8fake-jpeg"
COVERS = {}                  # item id -> bytes of its cover (the demo of the emulator has real pictures)


def audio_files(i):
    return [{"index": n, "ino": fid, "duration": d, "metadata": {"filename": "%02d. part.mp3" % n, "size": len(DATA[fid])}}
            for n, (fid, d) in enumerate(FILES[i], 1)]


class State:
    def __init__(self):
        self.progress = {}
        self.syncs = []
        self.closed = []
        self.sessions = {}
        self.plays = []
        self.downloads = []        # the Range header of every download request
        self.cut_at = 0            # >0: the next download from byte 0 breaks off after that many bytes
        self.ignore_range = False


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        raw = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n)) if n else {}

    def _authed(self):
        return self.headers.get("Authorization") == "Bearer " + TOKEN or ("token=" + TOKEN) in self.path

    def route(self, method):
        st = self.server.state
        path = self.path.split("?")[0]
        if not path.startswith(PREFIX):
            return self._send(404, {})
        p = path[len(PREFIX):]
        if p == "/ping":
            return self._send(200, {"success": True})
        if p == "/status":
            return self._send(200, {"app": "audiobookshelf", "serverVersion": "2.38.0", "isInit": True})
        if p == "/login" and method == "POST":
            b = self._body()
            if b.get("username") == "ada" and b.get("password") == "secret":
                return self._send(200, {"user": {"id": "u1", "username": "ada", "token": TOKEN}})
            return self._send(401, {"error": "bad"})
        if not self._authed():
            return self._send(401, {"error": "no token"})
        if p == "/api/me":
            prog = []
            for k, v in st.progress.items():
                item_id, _, ep = k.partition("/")
                prog.append(dict(v, libraryItemId=item_id, **({"episodeId": ep} if ep else {})))
            return self._send(200, {"id": "u1", "mediaProgress": prog})
        if p == "/api/libraries":
            return self._send(200, {"libraries": [{"id": "lib1", "name": "Books", "mediaType": "book"}, {"id": "lib2", "name": "Talks", "mediaType": "book"},
                                                  {"id": "lib3", "name": "Podcasts", "mediaType": "podcast"}]})
        if p == "/api/libraries/lib3/items":
            return self._send(200, {"results": PODCASTS, "total": len(PODCASTS), "page": 0})
        if p == "/api/libraries/lib3/search":
            q = self.path.split("q=")[1].split("&")[0].lower().replace("+", " ")
            return self._send(200, {"podcast": [{"libraryItem": b} for b in PODCASTS if q in b["media"]["metadata"]["title"].lower()]})
        if p == "/api/libraries/lib1/items":
            return self._send(200, {"results": BOOKS, "total": len(BOOKS), "page": 0})
        if p == "/api/libraries/lib1/search":
            q = self.path.split("q=")[1].split("&")[0].lower().replace("+", " ")
            return self._send(200, {"book": [{"libraryItem": b} for b in BOOKS if q in b["media"]["metadata"]["title"].lower()]})
        if p == "/api/me/items-in-progress":
            out = [b for b in BOOKS if b["id"] in st.progress]
            for k in st.progress:
                if "/" in k:
                    item_id, _, ep = k.partition("/")
                    out.append(dict(PODCASTS[0], recentEpisode=[e for e in EPISODES[item_id] if e["id"] == ep][0]))
            return self._send(200, {"libraryItems": out})
        if p.startswith("/api/me/progress/"):
            i = p[len("/api/me/progress/"):]
            return self._send(200, st.progress[i]) if i in st.progress else self._send(404, {})
        if p.startswith("/api/items/") and "/file/" in p:
            body = DATA.get(p.rsplit("/", 1)[1])
            if body is None:
                return self._send(404, {})
            st.downloads.append(self.headers.get("Range"))
            start, code = 0, 200
            rng = self.headers.get("Range")
            if rng and not st.ignore_range:
                start = int(rng.split("=")[1].split("-")[0])
                if start >= len(body):
                    return self._send(416, {})
                code = 206
            if st.cut_at and start == 0:                    # the connection dies in the middle of the first try
                chunk = body[start:]
                self.send_response(200)
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                self.wfile.write(chunk[:st.cut_at])
                self.wfile.flush()
                st.cut_at = 0
                self.close_connection = True
                return
            chunk = body[start:]
            self.send_response(code)
            self.send_header("Content-Length", str(len(chunk)))
            self.end_headers()
            self.wfile.write(chunk)
            return
        if p.startswith("/api/items/") and p.endswith("/cover"):
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            body = COVERS.get(p.split("/")[3], COVER)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if p.startswith("/api/items/") and "/play/" in p and method == "POST":
            parts = p.split("/")
            i, e = parts[3], parts[5]
            st.plays.append(dict(self._body(), episode=e))
            ep = [x for x in EPISODES[i] if x["id"] == e][0]
            key = i + "/" + e
            sess = {"id": "s-%s_%s" % (i, e), "libraryItemId": i, "episodeId": e, "displayTitle": ep["title"], "displayAuthor": "Cy Demo", "duration": ep["duration"],
                    "currentTime": st.progress.get(key, {}).get("currentTime", 0),
                    "audioTracks": [{"index": 1, "ino": ep["audioFile"]["ino"], "startOffset": 0.0, "duration": ep["duration"],
                                     "contentUrl": "/public/session/s-%s_%s/track/1" % (i, e), "mimeType": "audio/mpeg"}]}
            st.sessions[sess["id"]] = sess
            return self._send(200, sess)
        if p.startswith("/api/items/") and p.endswith("/play") and method == "POST":
            i = p.split("/")[3]
            st.plays.append(self._body())
            at = st.progress.get(i, {}).get("currentTime", 0)
            offs, tracks = 0.0, []
            for n, (fid, d) in enumerate(FILES[i], 1):
                tracks.append({"index": n, "ino": fid, "startOffset": offs, "duration": d, "contentUrl": "/public/session/s-%s/track/%d" % (i, n), "mimeType": "audio/mpeg"})
                offs += d
            sess = {"id": "s-" + i, "libraryItemId": i, "displayTitle": [b for b in BOOKS if b["id"] == i][0]["media"]["metadata"]["title"],
                    "displayAuthor": "x", "duration": offs, "currentTime": at, "audioTracks": tracks}
            st.sessions[sess["id"]] = sess
            return self._send(200, sess)
        if p.startswith("/api/items/") and p.split("/")[3] in EPISODES:
            i = p.split("/")[3]
            return self._send(200, dict(PODCASTS[0], media=dict(PODCASTS[0]["media"], episodes=EPISODES[i])))
        if p.startswith("/api/items/"):
            i = p.split("/")[3]
            b = [b for b in BOOKS if b["id"] == i]
            if not b:
                return self._send(404, {})
            return self._send(200, dict(b[0], media=dict(b[0]["media"], audioFiles=audio_files(i), chapters=CHAPTERS.get(i, []))))
        if p.startswith("/api/session/") and method == "POST":
            sid, act = p.split("/")[3], p.split("/")[4]
            body = self._body()
            if act == "sync":
                st.syncs.append((sid, body))
                st.progress[sid[2:].replace("_", "/")] = {"currentTime": body["currentTime"], "progress": body["currentTime"] / body.get("duration", 1)}
            elif act == "close":
                st.closed.append((sid, body))
                if body.get("currentTime") is not None:
                    st.progress[sid[2:].replace("_", "/")] = {"currentTime": body["currentTime"], "progress": body["currentTime"] / st.sessions[sid]["duration"]}
            return self._send(200, {})
        return self._send(404, {})

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")


class Fake:
    def __init__(self, host="127.0.0.1", public=None):
        """host: the address to listen on ("0.0.0.0" so that a phone can reach it); public: the address the clients are told."""
        self.httpd = HTTPServer((host, 0), Handler)
        self.httpd.state = self.state = State()
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = "http://%s:%d%s" % (public or host, self.httpd.server_port, PREFIX)

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
