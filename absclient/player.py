"""Players: a process that plays the address of a track and is told what to do. mplayer in its slave mode is the one for the phone."""
import os
import re
import shutil
import subprocess
import threading
import time


class PlayerError(Exception):
    pass


class Mplayer:
    """mplayer -slave: commands go in on stdin, answers (ANS_...) come out on stdout. Seeking in a stream needs the server to honour Range."""

    def __init__(self, exe=None, extra=()):
        self.exe = exe or shutil.which("mplayer") or "mplayer"
        self.extra = list(extra)
        self.proc = None
        self.paused = False
        self._pos = 0.0
        self._lock = threading.Lock()

    def start(self, url, start=0.0):
        self.stop()
        self.paused = False
        self._pos = float(start)
        cmd = [self.exe, "-slave", "-quiet", "-vo", "null", "-cache", "1024", "-cache-min", "20"] + self.extra
        if start:
            cmd += ["-ss", "%.2f" % start]
        try:
            self.proc = subprocess.Popen(cmd + [url], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError as e:
            raise PlayerError("cannot start %s (%s); install mplayer, give --player-exe, or try --player none (no sound)" % (self.exe, e.strerror)) from None
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()

    def _read(self, proc):
        buf = b""
        while True:
            try:
                chunk = proc.stdout.read1(512) if hasattr(proc.stdout, "read1") else proc.stdout.read(1)
            except (ValueError, OSError):            # the pipe was closed by stop()
                return
            if not chunk:
                return
            buf += chunk
            parts = re.split(rb"[\r\n]", buf)
            buf = parts.pop()
            for p in parts:
                m = re.match(rb"ANS_time_pos=([0-9.]+)", p)
                if m:
                    with self._lock:
                        self._pos = float(m.group(1))

    def _send(self, line):
        try:
            self.proc.stdin.write((line + "\n").encode())
            self.proc.stdin.flush()
        except (OSError, ValueError, AttributeError):
            pass

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def position(self):
        """The time in the current track (seconds) as last reported; asks for a fresh value for the next call."""
        if self.alive():
            self._send("pausing_keep_force get_property time_pos")
        with self._lock:
            return self._pos

    def toggle(self):
        self._send("pause")
        self.paused = not self.paused

    def seek_to(self, sec):
        self._send("seek %.2f 2" % sec)
        with self._lock:
            self._pos = sec

    def stop(self):
        p, self.proc = self.proc, None
        if p and p.poll() is None:
            self._send_to(p, "quit")
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                p.kill()
        if p:
            for f in (p.stdin, p.stdout):
                try:
                    f.close()
                except OSError:
                    pass

    @staticmethod
    def _send_to(p, line):
        try:
            p.stdin.write((line + "\n").encode())
            p.stdin.flush()
        except (OSError, ValueError):
            pass


class Cmus:
    """cmus run in a detached screen and driven by cmus-remote. It plays LOCAL files only (its ffmpeg has no network protocols), so the files of a
    book are brought to the card first (see cache.py). Needs `screen` because cmus insists on a terminal."""

    local_only = True
    BUSY = 124                                          # the return code of a cmus-remote that did not answer in time

    def __init__(self, remote=None, launch=None, env=None, timeout=15, query_timeout=8):
        self.timeout, self.query_timeout = timeout, query_timeout
        self._busy = 0                                  # how many answers in a row did not come (a loaded phone is slow, cmus is not gone)
        self._pos_at = 0.0
        self.remote = remote or shutil.which("cmus-remote") or "cmus-remote"
        import shlex
        self.launch = launch or (shlex.split(os.environ["ABS_CMUS_LAUNCH"]) if os.environ.get("ABS_CMUS_LAUNCH") else ["screen", "-dmS", "abs-cmus", "cmus"])
        # cmus gives its stream the role "music" (a volume of its own, 100 %); this restore id makes it use the entry of the role x-maemo, which is the
        # volume of the phone (the volume item of the status menu), as in nplay
        self.env = dict(os.environ, TERM="xterm",
                        PULSE_PROP=os.environ.get("ABS_PULSE_PROP", "module-stream-restore.id=sink-input-by-media-role:x-maemo"))
        self.env.update(env or {})
        self.paused = False
        self._started_here = False
        self._asked = 0.0
        self._st = {}
        self._t_start = 0.0

    def _run(self, *args, timeout=None):
        """cmus-remote; a slow answer is not an error (the phone is often short of memory): the result has the return code BUSY."""
        try:
            return subprocess.run([self.remote] + list(args), capture_output=True, text=True, timeout=timeout or self.timeout, env=self.env)
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess([self.remote] + list(args), self.BUSY, "", "no answer")
        except (OSError, subprocess.SubprocessError) as e:
            raise PlayerError("cannot run %s (%s)" % (self.remote, getattr(e, "strerror", None) or e)) from None

    def _running(self):
        return self._run("-Q", timeout=self.query_timeout).returncode in (0, self.BUSY)

    def _ensure(self):
        if self._running():
            return
        try:
            subprocess.run(self.launch, env=self.env, check=True, capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError) as e:
            raise PlayerError("cannot start cmus (%s); it needs `cmus` and `screen`" % (getattr(e, "strerror", None) or e)) from None
        self._started_here = True
        for _ in range(50):
            if self._running():
                self._run("-C", "set repeat=false")
                self._run("-C", "set continue=false")
                return
            time.sleep(0.1)
        raise PlayerError("cmus did not start")

    def start(self, path, start=0.0):
        self._ensure()
        r = self._run("-f", path)
        if r.returncode == self.BUSY:                   # it may not have heard: the same command twice does no harm
            r = self._run("-f", path)
            if r.returncode == self.BUSY:
                raise PlayerError("cmus does not answer")
        if r.returncode != 0:
            raise PlayerError("cmus cannot play %s: %s" % (os.path.basename(path), (r.stdout + r.stderr).strip()[:100]))
        self._t_start = time.monotonic()
        self.paused = False
        self._asked = 0.0
        if start:
            self._run("-k", "%d" % start)               # cmus takes whole seconds

    def _status(self, fresh_after=0.4):
        now = time.monotonic()
        if now - self._asked > fresh_after:
            r = self._run("-Q", timeout=self.query_timeout)
            if r.returncode == self.BUSY:               # no answer: keep what we knew and let the position run on (it plays on)
                self._busy += 1
                if self._st.get("status") == "playing":
                    try:
                        self._st["position"] = "%.1f" % (float(self._st.get("position", 0)) + now - (self._pos_at or now))
                    except ValueError:
                        pass
            else:
                self._busy = 0
                self._st = {}
                for ln in r.stdout.splitlines():
                    k, _, v = ln.partition(" ")
                    if k in ("status", "position", "duration"):
                        self._st[k] = v
                self.paused = self._st.get("status") == "paused"
            self._pos_at = now
            self._asked = time.monotonic()
        return self._st

    def alive(self):
        st = self._status()
        if self._busy:                                  # silent for a while is not gone: the book goes on; after 8 silent answers in a row it is given up
            return self._busy < 8
        if st.get("status") in ("playing", "paused"):
            return True
        return time.monotonic() - self._t_start < 3.0            # cmus takes a moment to start the file

    def position(self):
        try:
            return float(self._status().get("position", 0))
        except ValueError:
            return 0.0

    def toggle(self):
        self._run("-u")
        self._asked = 0.0

    def seek_to(self, sec):
        self._run("-k", "%d" % max(0, int(sec)))
        self._asked = 0.0

    def stop(self):
        try:
            self._run("-s")
            if self._started_here:
                self._run("-C", "quit")
        except PlayerError:
            pass


class NullPlayer:
    """Plays nothing, only moves the clock: for trying the sync against a server without sound (--player none)."""

    def __init__(self, clock):
        self.clock = clock
        self.paused = False
        self.length = None             # the length of the track: the "playing" ends there
        self._base = 0.0
        self._t0 = None

    def start(self, url, start=0.0):
        self._base, self._t0, self.paused = float(start), self.clock(), False

    def alive(self):
        return self._t0 is not None and (self.length is None or self.position() < self.length)

    def position(self):
        if self._t0 is None:
            return 0.0
        return self._base + (0.0 if self.paused else self.clock() - self._t0)

    def toggle(self):
        if self.paused:
            self._t0 = self.clock()
        else:
            self._base = self.position()
        self.paused = not self.paused

    def seek_to(self, sec):
        self._base, self._t0 = float(sec), self.clock()

    def stop(self):
        self._t0 = None
