"""What the Hildon window needs besides widgets: work in threads (the window must never wait for the network or for a download) and plain data."""
import os
import queue
import threading
import time

from . import config
from .api import ApiError
from .cache import BookCache
from .playback import Playback


def hms(sec):
    sec = int(sec or 0)
    return "%d:%02d:%02d" % (sec // 3600, sec // 60 % 60, sec % 60)


def short_duration(sec):
    """12 h 5 min / 45 min, for a list."""
    m = int((sec or 0) // 60)
    return "%d h %02d min" % (m // 60, m % 60) if m >= 60 else "%d min" % m


def chapters_of(item, session=None):
    """[{start, end, title}] of a book: its chapters, or (when it has none) its audio files, one chapter each."""
    chs = (item.get("media") or {}).get("chapters") or []
    out = [{"start": float(c.get("start", 0)), "end": float(c.get("end", 0)), "title": c.get("title") or ""} for c in chs]
    if not out and session:
        for n, t in enumerate(session.get("audioTracks") or []):
            md = t.get("metadata") or {}
            title = t.get("title") or md.get("filename") or ""
            out.append({"start": float(t.get("startOffset", 0)), "end": float(t.get("startOffset", 0)) + float(t.get("duration", 0)),
                        "title": title.rsplit(".", 1)[0] if "." in title else title})
    for n, c in enumerate(out, 1):
        c["title"] = c["title"] or "Chapter %d" % n
    return out


def chapter_index(chapters, pos):
    i = 0
    for n, c in enumerate(chapters):
        if c["start"] <= pos + 0.5:
            i = n
    return i


class Task:
    """One call in a thread: poll() -> (done, result, error text)."""

    def __init__(self, fn, *args):
        self._r = (False, None, None)
        threading.Thread(target=self._run, args=(fn, args), daemon=True).start()

    def _run(self, fn, args):
        try:
            self._r = (True, fn(*args), None)
        except Exception as e:                      # shown to the user, not a crash of the window
            self._r = (True, None, str(e) or e.__class__.__name__)

    def poll(self):
        return self._r


class Cancelled(Exception):
    pass


class Downloads:
    """A queue of books that are downloaded to the card one at a time (the phone has one slow card and little memory)."""

    def __init__(self, server, cache):
        self.server, self.cache = server, cache
        self._q = queue.Queue()
        self._lock = threading.Lock()
        self._waiting = []                          # [(id, title)]
        self.current = None                         # (id, title)
        self.frac = 0.0
        self.text = ""
        self._cancel = False
        self._done = []                             # [(id, title, error or None)]
        self._thread = None

    def add(self, item_id, title):
        with self._lock:
            if (self.current and self.current[0] == item_id) or any(w[0] == item_id for w in self._waiting):
                return False
            self._waiting.append((item_id, title))
            self._q.put((item_id, title))
            if not self._thread or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._work, daemon=True)
                self._thread.start()
        return True

    def waiting(self):
        with self._lock:
            return len(self._waiting)

    def busy(self):
        with self._lock:
            return bool(self.current or self._waiting)

    def cancel(self):
        """Stops the current download (the part that is there is kept and continued next time) and empties the queue."""
        with self._lock:
            self._waiting = []
            self._cancel = True
        while True:
            try:
                self._q.get_nowait()
            except queue.Empty:
                break

    def finished(self):
        """The downloads that ended since the last call: [(id, title, error or None)]."""
        with self._lock:
            d, self._done = self._done, []
        return d

    def _work(self):
        while True:
            try:
                item_id, title = self._q.get(timeout=0.5)
            except queue.Empty:
                with self._lock:
                    if not self._waiting:
                        return
                continue
            with self._lock:
                self._waiting = [w for w in self._waiting if w[0] != item_id]
                self.current, self.frac, self._cancel = (item_id, title), 0.0, False
            err = None
            try:
                self._book(item_id)
            except Cancelled:
                err = "cancelled"
            except (ApiError, OSError) as e:
                err = str(e)
            with self._lock:
                self._done.append((item_id, title, err))
                self.current = None

    def _book(self, item_id):
        self.text = "..."
        item = self.server.item(item_id)
        files = self.cache.files(item)
        self.cache.fetch_cover(item)
        for n, f in enumerate(files):
            self.text = "%d/%d" % (n + 1, len(files))

            def progress(done, total, n=n):
                if self._cancel:
                    raise Cancelled()
                self.frac = (n + (done / total if total else 0.0)) / len(files)
            progress(0, 0)
            self.cache.fetch(item, f, progress)
        self.cache.save_meta(item)
        self.frac = 1.0


class Covers:
    """Pictures of the books for a list, fetched in the background to a folder; poll() gives the ids that arrived."""

    def __init__(self, server, folder=None, size=96):
        self.server, self.size = server, size
        self.folder = folder or config.cache_path("covers")
        os.makedirs(self.folder, exist_ok=True)
        self._q = queue.Queue()
        self._got = []
        self._lock = threading.Lock()
        self._gen = 0
        self._thread = None

    def path(self, item_id):
        return os.path.join(self.folder, "%s-%d.jpg" % (item_id.replace("/", "_"), self.size))

    def want(self, ids):
        """Replace what is waiting by these ids (a new list): those already on disk are not fetched again."""
        with self._lock:
            self._gen += 1
            gen = self._gen
            while True:
                try:
                    self._q.get_nowait()
                except queue.Empty:
                    break
            for i in ids:
                if not os.path.exists(self.path(i)):
                    self._q.put((gen, i))
            if not self._thread or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._work, daemon=True)
                self._thread.start()

    def _work(self):
        while True:
            try:
                gen, i = self._q.get(timeout=1.0)
            except queue.Empty:
                return
            if gen != self._gen:
                continue
            try:
                self.server.download(self.server.cover_path(i, self.size), self.path(i))
            except (ApiError, OSError):
                continue
            with self._lock:
                self._got.append(i)

    def poll(self):
        with self._lock:
            g, self._got = self._got, []
        return g


class Listener:
    """The listening, in a thread: it brings the files to the card, plays them and reports the position. The window reads `state` and sends
    commands (toggle, seek, stop); nothing in it blocks the window."""

    def __init__(self, server, cache, item_id, player, clock=time.monotonic, newest_first=False):
        self.server, self.cache, self.item_id, self.player, self.clock = server, cache, item_id, player, clock
        self.newest_first = newest_first            # the order of the episodes of a podcast, which is the order they are played in
        self.queue, self.qi, self.offsets = None, 0, []
        self.state = {"title": "", "pos": 0.0, "duration": 0.0, "paused": False, "status": "starting", "error": None, "done": False,
                      "chapters": [], "chapter": 0, "sleep": None, "slept": False, "podcast": False}
        self._sleep = None                          # ("time", deadline) | ("chapter", end position) | None
        self._cmd = queue.Queue()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    # commands
    def toggle(self):
        self._cmd.put(("toggle", 0))

    def seek(self, delta):
        self._cmd.put(("seek", delta))

    def seek_to(self, t):
        self._cmd.put(("seek_to", t))

    def chapter(self, step):
        """+1: the next chapter; -1: the start of this one (when more than 3 s into it) or of the previous one."""
        self._cmd.put(("chapter", step))

    def sleep_after(self, minutes):
        """Pause the book after this many minutes (also when it is paused meanwhile); 0 turns the timer off."""
        self._cmd.put(("sleep", ("time", minutes * 60.0) if minutes else None))

    def sleep_at_chapter_end(self):
        self._cmd.put(("sleep", ("chapter", 0)))

    def stop(self):
        self._cmd.put(("stop", 0))

    def join(self, timeout=10):
        self._thread.join(timeout)

    # ---- the listening ----
    def _playback(self, key, item, start=None):
        """The session on the server and the Playback of one item (a book, or one episode). start: where to begin; without it the saved position,
        except that an episode that was heard to its end begins at the start."""
        sess = self.server.play(key)
        if start is not None:
            sess["currentTime"] = start
        elif "/" in key and (sess.get("currentTime") or 0) >= (sess.get("duration") or 0) - 10:
            sess["currentTime"] = 0
        by_ino = {str(f["ino"]): f for f in self.cache.files(item)}
        local = getattr(self.player, "local_only", False) or self.cache.is_complete(item)
        fetch = prefetch = None
        if local:
            def fetch(tr):
                f = by_ino[str(tr["ino"])]
                if self.cache.has_file(item, f):
                    return self.cache.local_path(item, f)

                def progress(done, total):
                    self.state["status"] = "downloading %d%%" % (done * 100 // total) if total else "downloading"
                return self.cache.fetch(item, f, progress)

            def prefetch(tr):
                self.cache.prefetch(item, by_ino[str(tr["ino"])])
        pb = Playback(self.server, sess, self.player, clock=self.clock, fetch=fetch, prefetch=prefetch)
        pb.start()
        if local and self.queue and self.qi + 1 < len(self.queue):         # the first file of the next episode comes while this one plays
            nxt = self.queue[self.qi + 1]
            for f in self.cache.files(nxt)[:1]:
                self.cache.prefetch(nxt, f)
        return pb, sess

    def _load_queue(self, st):
        """A podcast episode is listened to as a chapter of the whole podcast: the episodes in the order of the list are the chapters, and when one ends
        the next one begins. Returns the item of the episode that was asked for."""
        eps = self.server.episodes(self.item_id.split("/")[0], self.newest_first)
        keys = [e["id"] for e in eps]
        if self.item_id not in keys:
            return self.server.item(self.item_id)
        self.queue, self.qi = eps, keys.index(self.item_id)
        st["podcast"] = True
        t = 0.0
        self.offsets = []
        for e in eps:
            self.offsets.append(t)
            t += float((e.get("media") or {}).get("duration") or 0)
        st["duration"] = t
        st["chapters"] = [{"start": self.offsets[n], "end": self.offsets[n] + float((e.get("media") or {}).get("duration") or 0),
                           "title": e["media"]["metadata"].get("title") or "Episode %d" % (n + 1)} for n, e in enumerate(eps)]
        return eps[self.qi]

    def _switch(self, pb, idx, start=None):
        """Close the listening to the current episode (its position goes to the server) and begin the episode idx of the queue."""
        pb.close(stop_player=False)
        self.qi = idx
        item = self.queue[idx]
        pb, sess = self._playback(item["id"], item, start)
        return pb

    def _run(self):
        st = self.state
        pb = None
        try:
            item = self.server.item(self.item_id) if "/" not in self.item_id else None
            if item is None:
                item = self._load_queue(st)
            if self.queue:
                st["title"] = item["media"]["metadata"].get("authorName") or "?"
            else:
                st["title"] = item["media"]["metadata"].get("title") or "?"
            pb, sess = self._playback(self.item_id, item)
            if not self.queue:
                st["duration"] = sess.get("duration") or item["media"].get("duration") or 0
                st["chapters"] = chapters_of(item, sess)
            st["status"] = "playing"

            def where():
                return (self.offsets[self.qi] if self.queue else 0.0) + pb.position()

            def goto(t):
                """Go to the time t of the whole book (or podcast: the episode that holds it)."""
                nonlocal pb
                if not self.queue:
                    pb.seek_to(t)
                    return
                idx = max(n for n, o in enumerate(self.offsets) if o <= max(0.0, t) + 0.001)
                local = max(0.0, t - self.offsets[idx])
                if idx == self.qi:
                    pb.seek_to(local)
                else:
                    pb = self._switch(pb, idx, local)

            while True:
                if pb.finished:
                    if self.queue and self.qi + 1 < len(self.queue):             # the episode ended: the next one goes on
                        pb = self._switch(pb, self.qi + 1)
                        continue
                    break
                try:
                    cmd, arg = self._cmd.get(timeout=0.5)
                except queue.Empty:
                    cmd = None
                if cmd == "stop":
                    break
                if cmd == "toggle":
                    pb.toggle()
                elif cmd == "seek":
                    goto(where() + arg)
                elif cmd == "seek_to":
                    goto(arg)
                elif cmd == "chapter":
                    chs = st["chapters"]
                    if chs:
                        gp = where()
                        i = chapter_index(chs, gp)
                        if arg > 0:
                            if i + 1 < len(chs):
                                goto(chs[i + 1]["start"])
                        else:
                            goto(chs[i]["start"] if gp - chs[i]["start"] > 3 or i == 0 else chs[i - 1]["start"])
                elif cmd == "sleep":
                    if arg is None:
                        self._sleep = None
                    elif arg[0] == "time":
                        self._sleep = ("time", self.clock() + arg[1])
                    else:
                        chs = st["chapters"]
                        self._sleep = ("chapter", chs[chapter_index(chs, where())]["end"] if chs else st["duration"])
                pb.tick()
                gp = where()
                st["pos"], st["paused"] = gp, pb.paused
                st["status"] = "paused" if pb.paused else "playing"
                st["chapter"] = chapter_index(st["chapters"], st["pos"]) if st["chapters"] else 0
                sl = self._sleep
                if sl:
                    left = sl[1] - self.clock() if sl[0] == "time" else sl[1] - st["pos"]
                    st["sleep"] = left if sl[0] == "time" else "chapter"
                    if left <= 0:                              # good night: pause, and tell the server where you are
                        if not pb.paused:
                            pb.toggle()
                        pb.sync()
                        st["paused"], st["status"], st["sleep"], st["slept"] = True, "paused", None, True
                        self._sleep = None
                else:
                    st["sleep"] = None
            if pb.finished:
                st["status"] = "finished"
        except Exception as e:                       # the window shows it; the session is closed below
            st["error"] = str(e) or e.__class__.__name__
            st["status"] = "error"
        finally:
            if pb is not None:
                try:
                    pb.close()
                except Exception as e:
                    st["error"] = st["error"] or str(e)
            st["done"] = True
