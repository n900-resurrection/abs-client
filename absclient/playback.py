"""One listening: the session on the server, the tracks (files) of the book, the position across them, and the sync of the progress."""
import time

SYNC_EVERY = 60.0          # seconds between the reports of the position to the server


class Playback:
    def __init__(self, server, session, player, clock=time.monotonic, fetch=None, prefetch=None):
        """fetch(track) -> the local path of a track (downloads it when needed); prefetch(track) starts the download of the next one in the background.
        Without fetch the player gets the address of the track on the server."""
        self.server, self.session, self.player, self.clock = server, session, player, clock
        self.fetch, self.prefetch = fetch, prefetch
        self.tracks = sorted(session.get("audioTracks") or [], key=lambda t: t.get("startOffset", 0))
        if not self.tracks:
            raise ValueError("the session has no audio tracks")
        self.duration = session.get("duration") or sum(t.get("duration", 0) for t in self.tracks)
        self.cur = 0
        self.finished = False
        self.started = False
        self._listened = 0.0          # seconds heard since the last report
        self._last = None             # the clock at the last tick while playing
        self._last_sync = clock()

    def track_at(self, t):
        """(index, offset in the track) for the time t of the whole book."""
        i = 0
        for n, tr in enumerate(self.tracks):
            if tr.get("startOffset", 0) <= t:
                i = n
        return i, max(0.0, t - self.tracks[i].get("startOffset", 0))

    def _open(self, i, off):
        self.cur = i
        tr = self.tracks[i]
        if hasattr(self.player, "length"):
            self.player.length = tr.get("duration")
        self.player.start(self.fetch(tr) if self.fetch else self.server.track_url(tr), off)
        if self.prefetch and i + 1 < len(self.tracks):
            self.prefetch(self.tracks[i + 1])

    def start(self):
        i, off = self.track_at(self.session.get("currentTime") or 0)
        self._open(i, off)
        self.started = True
        self._last = self.clock()

    def position(self):
        return min(self.duration, self.tracks[self.cur].get("startOffset", 0) + self.player.position())

    def toggle(self):
        self._count()
        self.player.toggle()

    @property
    def paused(self):
        return self.player.paused

    def seek(self, delta):
        self.seek_to(self.position() + delta)

    def seek_to(self, t):
        self._count()
        t = max(0.0, min(t, max(0.0, self.duration - 1)))
        i, off = self.track_at(t)
        if i == self.cur:
            self.player.seek_to(off)
        else:
            self._open(i, off)

    def _count(self):
        now = self.clock()
        if self._last is not None and not self.player.paused:
            self._listened += max(0.0, now - self._last)
        self._last = now

    def tick(self):
        """Called often: counts the time heard, moves to the next file when one ends, reports the position now and then."""
        self._count()
        if not self.player.alive() and not self.finished:
            if self.cur + 1 < len(self.tracks):
                self._open(self.cur + 1, 0.0)
            else:
                self.finished = True
        if self.clock() - self._last_sync >= SYNC_EVERY:
            self.sync()

    def sync(self):
        listened, self._listened = self._listened, 0.0
        self._last_sync = self.clock()
        self.server.sync(self.session["id"], self.position(), listened, self.duration)

    def close(self, stop_player=True):
        """Report the position and end the session. stop_player=False keeps the player running (the next episode of a podcast goes on in it)."""
        self._count()
        pos = self.duration if self.finished else self.position()
        listened, self._listened = self._listened, 0.0
        if stop_player:
            self.player.stop()
        if not self.started:               # nothing was played: the saved position must stay as it is
            self.server.close(self.session["id"])
            return
        self.server.close(self.session["id"], pos, listened)
