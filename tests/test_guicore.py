import os
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
from absclient.cache import BookCache
from absclient.guicore import Covers, Downloads, Listener, Task, chapter_index, chapters_of, hms, short_duration
from absclient.player import NullPlayer
from fakeserver import TOKEN
from test_abs import Clock, FakeCmus, ServerCase, tempdir


def wait(cond, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


class FormatTest(unittest.TestCase):
    def test_times(self):
        self.assertEqual(hms(3725), "1:02:05")
        self.assertEqual(short_duration(43500), "12 h 05 min")
        self.assertEqual(short_duration(2700), "45 min")


class ChaptersTest(unittest.TestCase):
    def test_chapters_or_files(self):
        item = {"media": {"chapters": [{"start": 0, "end": 10, "title": "A"}, {"start": 10, "end": 30, "title": ""}]}}
        ch = chapters_of(item)
        self.assertEqual([(c["start"], c["end"], c["title"]) for c in ch], [(0, 10, "A"), (10, 30, "Chapter 2")])
        sess = {"audioTracks": [{"startOffset": 0, "duration": 100, "metadata": {"filename": "01. Intro.mp3"}}, {"startOffset": 100, "duration": 50, "title": "Two"}]}
        ch = chapters_of({"media": {}}, sess)
        self.assertEqual([(c["start"], c["end"], c["title"]) for c in ch], [(0, 100, "01. Intro"), (100, 150, "Two")])
        self.assertEqual(chapter_index(ch, 0), 0)
        self.assertEqual(chapter_index(ch, 99.7), 1)            # half a second early still counts as the next one
        self.assertEqual(chapter_index(ch, 120), 1)


class TaskTest(unittest.TestCase):
    def test_result_and_error(self):
        t = Task(lambda a, b: a + b, 1, 2)
        self.assertTrue(wait(lambda: t.poll()[0]))
        self.assertEqual(t.poll(), (True, 3, None))
        t = Task(lambda: 1 / 0)
        wait(lambda: t.poll()[0])
        self.assertEqual(t.poll()[2], "division by zero")


class GuiCase(ServerCase):
    def setUp(self):
        super().setUp()
        self.srv.token = TOKEN
        self.cache = BookCache(self.srv, os.path.join(self.tmp, "Audiobooks"))


class MarksTest(GuiCase):
    def test_progress_map(self):
        self.assertEqual(self.srv.progress_map(), {})
        self.fake.state.progress["b2"] = {"currentTime": 10, "progress": 0.25}
        self.assertEqual(self.srv.progress_map(), {"b2": 0.25})


class PodcastListenerTest(GuiCase):
    """A podcast is a book whose chapters are the episodes: when one ends, the next one goes on."""

    def start(self, key="p1/e1", **kw):
        self.clock = Clock()
        self.pl = NullPlayer(self.clock)
        ln = Listener(self.srv, self.cache, key, self.pl, clock=self.clock, **kw)
        self.assertTrue(wait(lambda: ln.state["status"] == "playing"))
        return ln

    def test_the_podcast_is_the_book_and_the_episodes_are_its_chapters(self):
        ln = self.start()
        self.assertEqual(ln.state["title"], "Evening Talks")
        self.assertEqual([(c["title"], c["start"], c["end"]) for c in ln.state["chapters"]], [("First talk", 0.0, 600.0), ("Second talk", 600.0, 1500.0)])
        self.assertEqual(ln.state["duration"], 1500.0)
        ln.stop()
        ln.join()

    def test_when_an_episode_ends_the_next_one_begins(self):
        ln = self.start()
        self.clock.t += 601
        self.assertTrue(wait(lambda: ln.qi == 1 and self.fake.state.closed and self.fake.state.plays[-1]["episode"] == "e2"))
        self.assertTrue(wait(lambda: self.pl._t0 == self.clock.t))                 # the second episode really plays now (it began at this time)
        self.assertTrue(wait(lambda: ln.state["chapter"] == 1 and ln.state["status"] == "playing"))
        self.assertGreaterEqual(ln.state["pos"], 600)
        sid, body = self.fake.state.closed[0]
        self.assertEqual(sid, "s-p1_e1")
        self.assertEqual(body["currentTime"], 600.0)                              # the first one is reported as heard to its end
        self.assertEqual(self.fake.state.plays[-1]["episode"], "e2")
        self.clock.t += 901                                                       # the last one ends: the listening ends
        self.assertTrue(wait(lambda: ln.state["done"]))
        self.assertEqual(ln.state["status"], "finished")
        self.assertEqual({c[0] for c in self.fake.state.closed}, {"s-p1_e1", "s-p1_e2"})

    def test_chapter_buttons_and_list_jump_between_episodes(self):
        ln = self.start()
        ln.chapter(1)
        self.assertTrue(wait(lambda: ln.state["chapter"] == 1 and 600 <= ln.state["pos"] < 700))
        ln.seek_to(30)                                                            # a time in the first episode
        self.assertTrue(wait(lambda: ln.state["chapter"] == 0 and 29 <= ln.state["pos"] < 40))
        ln.seek(700)                                                              # +700 s of the whole podcast: in the second episode
        self.assertTrue(wait(lambda: ln.state["chapter"] == 1 and 700 <= ln.state["pos"] < 760))
        ln.stop()
        ln.join()
        self.assertEqual(self.fake.state.plays[-1]["episode"], "e2")

    def test_the_next_episode_continues_where_it_was_left_but_a_heard_one_starts_again(self):
        for saved, begins_at in ((300.0, 300.0), (895.0, 0.0)):                     # 895 of 900 s: heard to the end, so it begins again
            self.fake.state.progress["p1/e2"] = {"currentTime": saved, "progress": saved / 900}
            self.clock = Clock()
            pl = NullPlayer(self.clock)
            ln = Listener(self.srv, self.cache, "p1/e1", pl, clock=self.clock)
            self.assertTrue(wait(lambda: ln.state["status"] == "playing"))
            self.clock.t += 601
            self.assertTrue(wait(lambda: ln.qi == 1 and pl._base == begins_at))
            self.assertTrue(wait(lambda: ln.state["pos"] >= 600 + begins_at))
            ln.stop()
            ln.join()

    def test_newest_first_order(self):
        ln = self.start("p1/e2", newest_first=True)
        self.assertEqual([c["title"] for c in ln.state["chapters"]], ["Second talk", "First talk"])
        self.clock.t += 901
        self.assertTrue(wait(lambda: ln.state["chapter"] == 1))
        ln.stop()
        ln.join()

    def test_downloads_the_next_episode_in_the_background(self):
        fc = FakeCmus(self)
        from absclient.player import Cmus
        ln = Listener(self.srv, self.cache, "p1/e1", Cmus(remote=fc.exe))
        self.assertTrue(wait(lambda: ln.state["status"] == "playing"))
        nxt = os.path.join(self.tmp, "Audiobooks", "Evening Talks", "Second talk", "01 - second.mp3")
        self.assertTrue(wait(lambda: os.path.exists(nxt)))
        ln.stop()
        ln.join()


class DownloadsTest(GuiCase):
    def test_queue_runs_one_after_another(self):
        d = Downloads(self.srv, self.cache)
        self.assertTrue(d.add("b1", "One"))
        self.assertTrue(d.add("b2", "Two"))
        self.assertFalse(d.add("b2", "Two"))                 # already waiting
        self.assertTrue(wait(lambda: not d.busy()))
        done = d.finished()
        self.assertEqual([(i, e) for i, _t, e in done], [("b1", None), ("b2", None)])
        self.assertEqual(len(self.cache.books()), 2)
        self.assertTrue(all(c for _d, _m, c in self.cache.books()))
        self.assertEqual(d.finished(), [])

    def test_error_is_reported_and_the_queue_goes_on(self):
        d = Downloads(self.srv, self.cache)
        d.add("nope", "Missing")
        d.add("b2", "Two")
        self.assertTrue(wait(lambda: not d.busy()))
        res = {i: e for i, _t, e in d.finished()}
        self.assertIn("404", res["nope"])
        self.assertIsNone(res["b2"])

    def test_cancel_keeps_the_part_and_empties_the_queue(self):
        gate = threading.Event()
        real = self.srv.download

        def slow(path, dest, progress=None, chunk=65536):
            return real(path, dest, lambda done, total: (gate.wait(5), progress(done, total)), chunk=1000)
        self.srv.download = slow
        d = Downloads(self.srv, self.cache)
        d.add("b1", "One")
        d.add("b2", "Two")
        self.assertTrue(wait(lambda: d.current is not None))
        d.cancel()
        gate.set()
        self.assertTrue(wait(lambda: not d.busy()))
        res = d.finished()
        self.assertEqual([(i, e) for i, _t, e in res], [("b1", "cancelled")])
        self.assertEqual(d.waiting(), 0)


class CoversTest(GuiCase):
    def test_fetched_once_and_reported(self):
        c = Covers(self.srv, os.path.join(self.tmp, "covers"))
        c.want(["b1", "b2"])
        got = []
        self.assertTrue(wait(lambda: got.extend(c.poll()) or len(got) >= 2))
        self.assertEqual(sorted(got), ["b1", "b2"])
        self.assertTrue(os.path.getsize(c.path("b1")) > 0)
        c.want(["b1", "b2"])                                  # on disk: nothing to fetch
        time.sleep(0.3)
        self.assertEqual(c.poll(), [])


class ListenerTest(GuiCase):
    def test_commands_and_progress_reported_on_stop(self):
        self.fake.state.progress["b1"] = {"currentTime": 100, "progress": 0}
        pl = NullPlayer(time.monotonic)
        ln = Listener(self.srv, self.cache, "b1", pl)
        self.assertTrue(wait(lambda: ln.state["status"] == "playing"))
        self.assertEqual(ln.state["title"], "The Lighthouse Keeper")
        self.assertEqual(ln.state["duration"], 3600.0)
        ln.seek_to(2000)
        self.assertTrue(wait(lambda: ln.state["pos"] >= 2000))
        ln.toggle()
        self.assertTrue(wait(lambda: ln.state["paused"]))
        ln.stop()
        ln.join()
        self.assertTrue(ln.state["done"])
        sid, body = self.fake.state.closed[0]
        self.assertGreaterEqual(body["currentTime"], 2000)

    def test_chapters_navigation(self):
        self.fake.state.progress["b2"] = {"currentTime": 2500, "progress": 0}
        ln = Listener(self.srv, self.cache, "b2", NullPlayer(time.monotonic))
        self.assertTrue(wait(lambda: ln.state["status"] == "playing"))
        self.assertEqual([c["title"] for c in ln.state["chapters"]], ["Prologue", "The Map Room", "Epilogue"])
        self.assertTrue(wait(lambda: ln.state["chapter"] == 1))
        ln.chapter(1)
        self.assertTrue(wait(lambda: ln.state["chapter"] == 2 and ln.state["pos"] >= 5000))
        ln.chapter(-1)                                         # more than 3 s into the chapter: its start
        self.assertTrue(wait(lambda: 5000 <= ln.state["pos"] < 5010 and ln.state["chapter"] == 2))
        ln.seek_to(5001)
        ln.chapter(-1)                                         # right at the start: the previous one
        self.assertTrue(wait(lambda: ln.state["chapter"] == 1 and ln.state["pos"] < 2010 + 1000 and ln.state["pos"] >= 2000))
        ln.stop()
        ln.join()

    def test_book_without_chapters_uses_its_files(self):
        ln = Listener(self.srv, self.cache, "b1", NullPlayer(time.monotonic))
        self.assertTrue(wait(lambda: ln.state["status"] == "playing"))
        self.assertEqual([(c["start"], c["end"]) for c in ln.state["chapters"]], [(0, 1800), (1800, 3600)])
        ln.stop()
        ln.join()

    def test_sleep_timer_pauses_and_reports(self):
        clock = Clock()
        ln = Listener(self.srv, self.cache, "b1", NullPlayer(clock), clock=clock)
        self.assertTrue(wait(lambda: ln.state["status"] == "playing"))
        ln.sleep_after(10)
        self.assertTrue(wait(lambda: ln.state["sleep"] is not None))
        clock.t += 300
        self.assertTrue(wait(lambda: 290 < (ln.state["sleep"] or 0) < 310))
        clock.t += 301
        self.assertTrue(wait(lambda: ln.state["slept"]))
        self.assertTrue(ln.state["paused"])
        self.assertIsNone(ln.state["sleep"])
        self.assertTrue(self.fake.state.syncs)                 # the position went to the server at once
        ln.stop()
        ln.join()

    def test_sleep_at_the_end_of_the_chapter_and_off(self):
        clock = Clock()
        self.fake.state.progress["b2"] = {"currentTime": 1990, "progress": 0}
        ln = Listener(self.srv, self.cache, "b2", NullPlayer(clock), clock=clock)
        self.assertTrue(wait(lambda: ln.state["status"] == "playing"))
        ln.sleep_after(5)
        ln.sleep_after(0)                                      # off again
        self.assertTrue(wait(lambda: ln.state["sleep"] is None))
        ln.sleep_at_chapter_end()
        self.assertTrue(wait(lambda: ln.state["sleep"] == "chapter"))
        clock.t += 15                                          # 1990 + 15 s passes the end of the prologue (2000)
        self.assertTrue(wait(lambda: ln.state["slept"]))
        self.assertTrue(ln.state["pos"] >= 2000)
        ln.stop()
        ln.join()

    def test_cmus_downloads_the_chapter_first(self):
        fc = FakeCmus(self)
        from absclient.player import Cmus
        ln = Listener(self.srv, self.cache, "b1", Cmus(remote=fc.exe))
        self.assertTrue(wait(lambda: ln.state["status"] == "playing"))
        self.assertTrue(fc.read("file").endswith("01 - 01. part.mp3"))
        ln.stop()
        ln.join()
        self.assertFalse(fc.running())

    def test_error_ends_the_listening_cleanly(self):
        ln = Listener(self.srv, self.cache, "nope", NullPlayer(time.monotonic))
        ln.join()
        self.assertEqual(ln.state["status"], "error")
        self.assertIn("404", ln.state["error"])
        self.assertTrue(ln.state["done"])


if __name__ == "__main__":
    unittest.main()
