import io
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
from absclient import cli, config
from absclient.cache import BookCache, safe
from absclient.api import ApiError, Server, parse_server_url
from absclient.player import Cmus, Mplayer, NullPlayer, PlayerError
from absclient.playback import Playback
from fakeserver import TOKEN, Fake


def tempdir(test):
    """A folder that is deleted after the test (the /tmp of the phone is a 1 MB tmpfs)."""
    d = tempfile.mkdtemp()
    test.addCleanup(shutil.rmtree, d, True)
    return d


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class UrlTest(unittest.TestCase):
    def test_browser_address(self):
        self.assertEqual(parse_server_url("http://h:13378/audiobookshelf/library/abc-1"), ("http://h:13378/audiobookshelf", "abc-1", None))
        self.assertEqual(parse_server_url("http://h/library/x/bookshelf"), ("http://h", "x", None))
        self.assertEqual(parse_server_url("https://h/abs/item/i9"), ("https://h/abs", None, "i9"))
        self.assertEqual(parse_server_url("h:80"), ("http://h:80", None, None))
        self.assertEqual(parse_server_url("http://h/audiobookshelf/"), ("http://h/audiobookshelf", None, None))


class ServerCase(unittest.TestCase):
    def setUp(self):
        self.fake = Fake()
        self.addCleanup(self.fake.stop)
        self.tmp = tempdir(self)
        os.environ["ABS_CONFIG"] = os.path.join(self.tmp, "cfg", "config.json")
        os.environ["ABS_CACHE"] = os.path.join(self.tmp, "cache")
        self.srv = Server(self.fake.base)


class ApiTest(ServerCase):
    def test_ping_status(self):
        self.assertTrue(self.srv.ping())
        self.assertEqual(self.srv.status()["serverVersion"], "2.38.0")

    def test_login(self):
        self.assertEqual(self.srv.login("ada", "secret"), TOKEN)
        with self.assertRaises(ApiError) as e:
            Server(self.fake.base).login("ada", "wrong")
        self.assertEqual(e.exception.status, 401)

    def test_unreachable(self):
        with self.assertRaises(ApiError) as e:
            Server("http://127.0.0.1:1", timeout=2).ping()
        self.assertEqual(e.exception.status, 0)

    def test_needs_token(self):
        with self.assertRaises(ApiError) as e:
            self.srv.libraries()
        self.assertEqual(e.exception.status, 401)

    def test_library(self):
        self.srv.token = TOKEN
        lib = self.srv.libraries()[0]["id"]
        items, total = self.srv.items(lib)
        self.assertEqual((total, items[0]["id"]), (2, "b1"))
        self.assertEqual([i["id"] for i in self.srv.search(lib, "maps")], ["b2"])
        self.assertEqual(self.srv.progress("b1"), {})

    def test_track_url_has_token(self):
        self.srv.token = TOKEN
        u = self.srv.track_url({"contentUrl": "/public/session/s/track/1"})
        self.assertTrue(u.startswith(self.fake.base + "/public/session/s/track/1?token="))


class PlaybackTest(ServerCase):
    def start(self, at=0):
        self.srv.token = TOKEN
        self.fake.state.progress["b1"] = {"currentTime": at, "progress": 0}
        self.clock = Clock()
        self.player = NullPlayer(self.clock)
        self.pb = Playback(self.srv, self.srv.play("b1"), self.player, clock=self.clock)
        self.pb.start()

    def test_resume_in_second_file(self):
        self.start(at=2000)
        self.assertEqual(self.pb.cur, 1)
        self.assertAlmostEqual(self.player.position(), 200)
        self.assertAlmostEqual(self.pb.position(), 2000)

    def test_position_moves_and_pause_holds(self):
        self.start(at=100)
        self.clock.t += 30
        self.assertAlmostEqual(self.pb.position(), 130)
        self.pb.toggle()
        self.clock.t += 50
        self.assertAlmostEqual(self.pb.position(), 130)
        self.pb.toggle()
        self.clock.t += 10
        self.assertAlmostEqual(self.pb.position(), 140)

    def test_seek_across_files(self):
        self.start()
        self.pb.seek(2500)
        self.assertEqual(self.pb.cur, 1)
        self.assertAlmostEqual(self.pb.position(), 2500)
        self.pb.seek(-1000)
        self.assertEqual(self.pb.cur, 0)
        self.assertAlmostEqual(self.pb.position(), 1500)
        self.pb.seek(-99999)
        self.assertAlmostEqual(self.pb.position(), 0)

    def test_next_file_when_one_ends(self):
        self.start(at=1790)
        self.clock.t += 11
        self.pb.tick()
        self.assertEqual(self.pb.cur, 1)
        self.assertFalse(self.pb.finished)
        self.assertAlmostEqual(self.pb.position(), 1800, delta=1)

    def test_end_of_book(self):
        self.start(at=3590)
        self.clock.t += 11
        self.pb.tick()
        self.assertTrue(self.pb.finished)
        self.pb.close()
        sid, body = self.fake.state.closed[0]
        self.assertEqual(body["currentTime"], 3600.0)

    def test_sync_every_minute_with_time_listened(self):
        self.start(at=100)
        self.clock.t += 30
        self.pb.tick()
        self.assertEqual(self.fake.state.syncs, [])
        self.pb.toggle()
        self.clock.t += 100            # paused: not counted
        self.pb.toggle()
        self.clock.t += 40
        self.pb.tick()
        (sid, body), = self.fake.state.syncs
        self.assertAlmostEqual(body["timeListened"], 70, delta=0.1)
        self.assertAlmostEqual(body["currentTime"], 170, delta=0.1)
        self.assertEqual(self.fake.state.progress["b1"]["currentTime"], body["currentTime"])

    def test_close_reports_and_resume_works(self):
        self.start(at=100)
        self.clock.t += 25
        self.pb.close()
        sid, body = self.fake.state.closed[0]
        self.assertAlmostEqual(body["currentTime"], 125)
        self.assertAlmostEqual(body["timeListened"], 25)
        self.assertEqual(self.srv.play("b1")["currentTime"], body["currentTime"])


class CliTest(ServerCase):
    def run_cli(self, *args, env=None):
        buf = io.StringIO()
        old = dict(os.environ)
        os.environ.update(env or {})
        try:
            with redirect_stdout(buf):
                cli.main(list(args))
        finally:
            os.environ.clear()
            os.environ.update(old)
        return buf.getvalue()

    def login(self):
        return self.run_cli("login", self.fake.base + "/library/lib1", "ada", env={"ABS_PASSWORD": "secret"})

    def test_login_saves_token_with_mode_600_and_not_the_password(self):
        out = self.login()
        self.assertIn("logged in", out)
        path = config.config_path()
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        with open(path) as f:
            raw = f.read()
        self.assertIn(TOKEN, raw)
        self.assertNotIn("secret", raw)
        self.assertEqual(config.load()["library"], "lib1")

    def test_not_logged_in(self):
        with self.assertRaises(SystemExit):
            self.run_cli("ls")

    def test_login_wrong_password(self):
        with self.assertRaises(SystemExit):
            self.run_cli("login", self.fake.base, "ada", env={"ABS_PASSWORD": "nope"})
        self.assertEqual(config.load(), {})

    def test_list_search_info_by_number(self):
        self.login()
        out = self.run_cli("ls")
        self.assertIn("The Lighthouse Keeper - Ada Example  [1:00:00]", out)
        self.assertIn("Maps of Nowhere", self.run_cli("search", "maps"))
        self.run_cli("ls")
        info = self.run_cli("info", "2")
        self.assertIn("Maps of Nowhere", info)
        self.assertIn("duration: 2:00:00, files: 1", info)

    def test_switch_library(self):
        self.login()
        self.assertIn("1  Books", self.run_cli("libs"))
        self.assertIn("2  Talks", self.run_cli("libs"))
        self.assertIn("library in use: Talks", self.run_cli("use", "talk"))
        self.assertEqual(config.load()["library"], "lib2")
        self.assertIn("<- in use", self.run_cli("libs"))
        self.run_cli("use", "1")
        self.assertEqual(config.load()["library"], "lib1")
        with self.assertRaises(SystemExit):
            self.run_cli("use", "zzz")

    def test_missing_player_keeps_the_saved_position(self):
        self.login()
        self.fake.state.progress["b1"] = {"currentTime": 900, "progress": 0.25}
        with self.assertRaises(SystemExit) as e:
            self.run_cli("play", "b1", "--player", "mplayer", "--player-exe", "/nonexistent/mplayer")
        self.assertIn("cannot start", str(e.exception))
        sid, body = self.fake.state.closed[0]
        self.assertEqual(body, {})                              # closed without a position
        self.assertEqual(self.fake.state.progress["b1"]["currentTime"], 900)

    def test_play_without_sound_syncs_progress(self):
        self.login()
        self.run_cli("ls")
        out = self.run_cli("play", "1", "--player", "none", "--start", "600", "--seconds", "1")
        self.assertIn("The Lighthouse Keeper", out)
        sid, body = self.fake.state.closed[0]
        self.assertGreaterEqual(body["currentTime"], 600)
        self.assertIn("The Lighthouse Keeper", self.run_cli("continue"))


FAKE_MPLAYER = """#!/bin/sh
# answers like mplayer -slave: a position that grows, "pause" freezes it
pos=0; paused=0
while read cmd; do
  case "$cmd" in
    *get_property*time_pos) echo "ANS_time_pos=$pos.5";;
    pause) paused=$((1-paused));;
    seek*) set -- $cmd; pos=${2%.*};;
    quit) exit 0;;
  esac
  [ $paused = 0 ] && pos=$((pos+1))
done
"""


class MplayerTest(unittest.TestCase):
    def test_slave_protocol(self):
        import time
        d = tempdir(self)
        exe = os.path.join(d, "mplayer")
        with open(exe, "w") as f:
            f.write(FAKE_MPLAYER)
        os.chmod(exe, 0o755)
        p = Mplayer(exe)
        p.start("http://x/y")
        try:
            self.assertTrue(p.alive())
            p.position()
            time.sleep(0.3)
            self.assertGreaterEqual(p.position(), 0)
            p.seek_to(500)
            p.position()
            time.sleep(0.3)
            self.assertGreaterEqual(p.position(), 500)
            p.toggle()
            self.assertTrue(p.paused)
        finally:
            p.stop()
        self.assertFalse(p.alive())


FAKE_CMUS = """#!/bin/sh
# like cmus-remote: the state is in $FAKE_CMUS (a folder); every -Q while playing moves the position on by one second
d="$FAKE_CMUS"
[ -f "$d/slow" ] && sleep 3
[ -f "$d/running" ] || { echo "cmus is not running" >&2; exit 1; }
case "$1" in
  -Q) st=$(cat "$d/status" 2>/dev/null || echo stopped); pos=$(cat "$d/pos" 2>/dev/null || echo 0)
      echo "status $st"; echo "file $(cat "$d/file" 2>/dev/null)"; echo "duration 1800"; echo "position $pos"
      [ "$st" = playing ] && echo $((pos+1)) > "$d/pos";;
  -f) [ -f "$2" ] || { echo "no such file" >&2; exit 1; }; echo "$2" > "$d/file"; echo playing > "$d/status"; echo 0 > "$d/pos";;
  -k) echo "${2%.*}" > "$d/pos";;
  -u) if [ "$(cat "$d/status")" = playing ]; then echo paused > "$d/status"; else echo playing > "$d/status"; fi;;
  -s) echo stopped > "$d/status";;
  -C) [ "$2" = quit ] && rm -f "$d/running";;
esac
exit 0
"""


class FakeCmus:
    def __init__(self, test):
        self.dir = tempdir(test)
        self.exe = os.path.join(self.dir, "cmus-remote")
        with open(self.exe, "w") as f:
            f.write(FAKE_CMUS)
        os.chmod(self.exe, 0o755)
        self.state = os.path.join(self.dir, "state")
        os.mkdir(self.state)
        os.environ["FAKE_CMUS"] = self.state
        os.environ["ABS_CMUS_LAUNCH"] = "touch " + os.path.join(self.state, "running")
        test.addCleanup(lambda: [os.environ.pop(k, None) for k in ("FAKE_CMUS", "ABS_CMUS_LAUNCH")])

    def running(self):
        return os.path.exists(os.path.join(self.state, "running"))

    def read(self, name):
        with open(os.path.join(self.state, name)) as f:
            return f.read().strip()


class CmusTest(unittest.TestCase):
    def setUp(self):
        self.fc = FakeCmus(self)
        self.f = os.path.join(self.fc.dir, "a.mp3")
        with open(self.f, "wb") as fh:
            fh.write(b"x")

    def test_starts_cmus_plays_seeks_pauses_and_quits(self):
        p = Cmus(remote=self.fc.exe)
        self.assertFalse(self.fc.running())
        p.start(self.f, 120)
        self.assertTrue(self.fc.running())
        self.assertEqual(self.fc.read("file"), self.f)
        self.assertGreaterEqual(p.position(), 120)
        self.assertTrue(p.alive())
        p.toggle()
        self.assertEqual(self.fc.read("status"), "paused")
        p._asked = 0
        p.position()
        self.assertTrue(p.paused)
        p.seek_to(900)
        self.assertEqual(self.fc.read("pos"), "900")
        p.stop()
        self.assertFalse(self.fc.running())              # it was started here, so it is closed here

    def test_a_slow_cmus_is_not_a_failure(self):
        p = Cmus(remote=self.fc.exe, timeout=1, query_timeout=1)
        p.start(self.f, 100)
        self.assertTrue(p.alive())
        open(os.path.join(self.fc.state, "slow"), "w").close()      # the phone is loaded: cmus-remote answers after the timeout
        p._asked = 0
        p._pos_at -= 4
        pos = p.position()                                          # no exception, no zero: the position runs on from what was known
        self.assertGreaterEqual(pos, 100 + 3)
        self.assertTrue(p.alive())
        p.toggle()                                                  # a command that does not get an answer is not an error either
        os.remove(os.path.join(self.fc.state, "slow"))
        p._asked = 0
        p.position()
        self.assertEqual(p._busy, 0)
        p.stop()

    def test_cmus_that_never_answers_is_gone_in_the_end(self):
        p = Cmus(remote=self.fc.exe, timeout=1, query_timeout=1)
        p.start(self.f)
        p.position()                                                # an answer is known: "playing"
        open(os.path.join(self.fc.state, "slow"), "w").close()
        for _ in range(9):
            p._asked = 0
            p.position()
        self.assertFalse(p.alive())

    def test_leaves_a_cmus_that_was_already_running(self):
        open(os.path.join(self.fc.state, "running"), "w").close()
        p = Cmus(remote=self.fc.exe)
        p.start(self.f)
        p.stop()
        self.assertTrue(self.fc.running())

    def test_end_of_file_is_noticed(self):
        p = Cmus(remote=self.fc.exe)
        p.start(self.f)
        p._t_start -= 10
        p._run("-s")
        p._asked = 0
        self.assertFalse(p.alive())

    def test_errors_are_explained(self):
        with self.assertRaises(PlayerError) as e:
            Cmus(remote="/nonexistent/cmus-remote").start(self.f)
        self.assertIn("cannot run", str(e.exception))
        with self.assertRaises(PlayerError) as e:
            Cmus(remote=self.fc.exe).start("/nonexistent/file.mp3")
        self.assertIn("cmus cannot play", str(e.exception))


class PodcastTest(ServerCase):
    def setUp(self):
        super().setUp()
        self.srv.token = TOKEN

    def test_the_server_has_a_podcast_library(self):
        libs = self.srv.libraries()
        self.assertEqual([lb["mediaType"] for lb in libs], ["book", "book", "podcast"])
        items, total = self.srv.items("lib3")
        self.assertEqual((total, items[0]["id"], items[0]["mediaType"]), (1, "p1", "podcast"))
        self.assertEqual([i["id"] for i in self.srv.search("lib3", "evening")], ["p1"])

    def test_episodes_newest_first_as_items(self):
        eps = self.srv.episodes("p1")
        self.assertEqual([e["id"] for e in eps], ["p1/e2", "p1/e1"])
        e = self.srv.item("p1/e1")
        self.assertEqual(e["media"]["metadata"]["title"], "First talk")
        self.assertEqual(e["media"]["metadata"]["authorName"], "Evening Talks")
        self.assertEqual(e["media"]["metadata"]["description"], "About maps & roads")          # the HTML is gone
        self.assertEqual([f["ino"] for f in e["media"]["audioFiles"]], ["pe1"])
        self.assertEqual(e["media"]["duration"], 600.0)
        with self.assertRaises(ApiError):
            self.srv.item("p1/nonexistent")

    def test_progress_of_an_episode_has_its_own_key(self):
        self.fake.state.progress["p1/e2"] = {"currentTime": 300.0, "progress": 0.33}
        self.assertEqual(self.srv.progress_map(), {"p1/e2": 0.33})
        self.assertEqual(self.srv.progress("p1/e2")["currentTime"], 300.0)
        self.assertEqual(self.srv.progress("p1/e1"), {})
        cont = self.srv.in_progress()
        self.assertEqual([i["id"] for i in cont], ["p1/e2"])                        # a podcast with a recent episode is that episode
        self.assertEqual(cont[0]["media"]["metadata"]["title"], "Second talk")

    def test_play_goes_to_the_episode(self):
        sess = self.srv.play("p1/e1")
        self.assertEqual(self.fake.state.plays[-1]["episode"], "e1")
        self.assertEqual(sess["audioTracks"][0]["ino"], "pe1")

    def test_download_to_the_card_with_the_podcast_as_folder(self):
        from absclient.cache import BookCache
        cache = BookCache(self.srv, os.path.join(self.tmp, "Audiobooks"))
        item = self.srv.item("p1/e2")
        for f in cache.files(item):
            cache.fetch(item, f)
        cache.save_meta(item)
        folder = os.path.join(self.tmp, "Audiobooks", "Evening Talks", "Second talk")
        self.assertTrue(os.path.exists(os.path.join(folder, "01 - second.mp3")))
        self.assertTrue(cache.is_complete(item))
        books = cache.books()
        self.assertEqual([m["id"] for _d, m, _c in books], ["p1/e2"])
        self.assertEqual(cache.remove("p1/e2"), 1)
        self.assertFalse(os.path.exists(folder))


class CacheTest(ServerCase):
    def setUp(self):
        super().setUp()
        self.srv.token = TOKEN
        self.cache = BookCache(self.srv, os.path.join(self.tmp, "Audiobooks"))
        self.item = self.srv.item("b1")

    def test_safe_names(self):
        self.assertEqual(safe('a/b:c*?"<>|'), "a_b_c______")
        self.assertEqual(safe(""), "_")
        self.assertEqual(safe("..."), "_")

    def test_fetch_puts_files_in_a_visible_folder(self):
        f = self.cache.files(self.item)[0]
        p = self.cache.fetch(self.item, f)
        self.assertEqual(p, os.path.join(self.tmp, "Audiobooks", "Ada Example", "The Lighthouse Keeper", "01 - 01. part.mp3"))
        with open(p, "rb") as fh:
            self.assertEqual(fh.read(), b"first-file-" * 5000)
        self.assertFalse(os.path.exists(p + ".part"))
        self.assertFalse(self.cache.is_complete(self.item))
        self.cache.fetch(self.item, self.cache.files(self.item)[1])
        self.assertTrue(self.cache.is_complete(self.item))
        n = len(self.fake.state.downloads)
        self.cache.fetch(self.item, f)                                      # already there: no request
        self.assertEqual(len(self.fake.state.downloads), n)

    def test_interrupted_download_is_continued(self):
        f = self.cache.files(self.item)[0]
        self.fake.state.cut_at = 10000
        with self.assertRaises(Exception):
            self.cache.fetch(self.item, f)
        part = self.cache.local_path(self.item, f) + ".part"
        self.assertEqual(os.path.getsize(part), 10000)
        self.cache.fetch(self.item, f)
        self.assertEqual(self.fake.state.downloads[-1], "bytes=10000-")
        with open(self.cache.local_path(self.item, f), "rb") as fh:
            self.assertEqual(fh.read(), b"first-file-" * 5000)

    def test_server_that_ignores_range_starts_over(self):
        f = self.cache.files(self.item)[0]
        part = self.cache.local_path(self.item, f) + ".part"
        os.makedirs(os.path.dirname(part))
        with open(part, "wb") as fh:
            fh.write(b"garbage")
        self.fake.state.ignore_range = True
        self.cache.fetch(self.item, f)
        with open(self.cache.local_path(self.item, f), "rb") as fh:
            self.assertEqual(fh.read(), b"first-file-" * 5000)

    def test_cover_meta_list_and_remove(self):
        for f in self.cache.files(self.item):
            self.cache.fetch(self.item, f)
        self.assertTrue(self.cache.fetch_cover(self.item).endswith("cover.jpg"))
        (d, meta, done), = self.cache.books()
        self.assertEqual((meta["id"], meta["title"], done), ("b1", "The Lighthouse Keeper", True))
        os.remove(os.path.join(d, meta["files"][1]["file"]))
        self.assertFalse(self.cache.books()[0][2])                           # a missing file: incomplete
        self.assertEqual(self.cache.remove("b1"), 1)
        self.assertEqual(self.cache.books(), [])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "Audiobooks", "Ada Example")))

    def test_prefetch_in_the_background(self):
        f = self.cache.files(self.item)[1]
        t = self.cache.prefetch(self.item, f)
        t.join(5)
        self.assertTrue(self.cache.has_file(self.item, f))
        self.assertIsNone(self.cache.prefetch(self.item, f))


class CliBooksTest(CliTest):
    def setUp(self):
        super().setUp()
        os.environ["ABS_BOOKS"] = os.path.join(self.tmp, "Audiobooks")
        self.addCleanup(lambda: os.environ.pop("ABS_BOOKS", None))

    def test_download_list_remove(self):
        self.login()
        out = self.run_cli("download", "b1")
        self.assertIn("2 files", out)
        self.assertIn("done", out)
        self.assertIn("The Lighthouse Keeper", self.run_cli("downloads"))
        self.assertIn("already on the card", self.run_cli("download", "b1"))
        self.assertEqual(self.run_cli("rm", "1").strip(), "removed")
        self.assertIn("no downloaded books", self.run_cli("downloads"))

    def test_podcast_info_lists_numbered_episodes_that_play_and_download(self):
        fc = FakeCmus(self)
        self.login()
        out = self.run_cli("info", "p1")
        self.assertIn("Evening Talks - 2 episodes", out)
        self.assertIn("1  Second talk", out)                                 # newest first, and the numbers refer to the episodes now
        out = self.run_cli("download", "2")
        self.assertIn("First talk", out)
        self.assertTrue(os.path.exists(os.path.join(os.environ["ABS_BOOKS"], "Evening Talks", "First talk", "01 - first.mp3")))
        self.assertIn("First talk", self.run_cli("downloads"))
        self.run_cli("info", "p1")
        out = self.run_cli("play", "1", "--player", "cmus", "--player-exe", fc.exe, "--start", "120", "--seconds", "1")
        self.assertEqual(self.fake.state.plays[-1]["episode"], "e2")
        self.assertTrue(fc.read("file").endswith("01 - second.mp3"))
        sid, body = self.fake.state.closed[0]
        self.assertEqual(sid, "s-p1_e2")
        self.assertGreaterEqual(self.fake.state.progress["p1/e2"]["currentTime"], 120)       # the position is kept for the episode
        self.assertIn("Second talk", self.run_cli("continue"))

    def test_play_with_cmus_downloads_then_plays_and_prefetches(self):
        fc = FakeCmus(self)
        self.login()
        out = self.run_cli("play", "b1", "--player", "cmus", "--player-exe", fc.exe, "--start", "100", "--seconds", "1")
        self.assertIn("downloading 01", out)
        self.assertTrue(fc.read("file").endswith("01 - 01. part.mp3"))
        self.assertFalse(fc.running())                                       # cmus started for this listening is closed again
        sid, body = self.fake.state.closed[0]
        self.assertGreaterEqual(body["currentTime"], 100)
        books = os.environ["ABS_BOOKS"]
        for _ in range(50):                                                  # the next file arrives in the background
            if os.path.exists(os.path.join(books, "Ada Example", "The Lighthouse Keeper", "02 - 02. part.mp3")):
                break
            import time
            time.sleep(0.1)
        self.assertTrue(os.path.exists(os.path.join(books, "Ada Example", "The Lighthouse Keeper", "02 - 02. part.mp3")))


if __name__ == "__main__":
    unittest.main()
