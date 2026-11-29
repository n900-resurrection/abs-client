"""The command line: abs-cli login | libs | ls | search | continue | info | play | status"""
import argparse
import getpass
import json
import os
import select
import shutil
import sys
import time

from . import __version__, config
from .api import ApiError, Server, parse_server_url
from .cache import BookCache
from .player import Cmus, Mplayer, NullPlayer, PlayerError
from .playback import Playback


def hms(sec):
    sec = int(sec or 0)
    return "%d:%02d:%02d" % (sec // 3600, sec // 60 % 60, sec % 60)


def title_of(it):
    md = (it.get("media") or {}).get("metadata") or {}
    return md.get("title") or "?"


def author_of(it):
    md = (it.get("media") or {}).get("metadata") or {}
    return md.get("authorName") or md.get("author") or ""


def line(n, it, progress=None):
    d = (it.get("media") or {}).get("duration") or 0
    p = ""
    if progress:
        p = " %d%%" % round(progress * 100)
    return "%3d  %s%s%s%s" % (n, title_of(it), " - " + author_of(it) if author_of(it) else "", "  [%s]" % hms(d) if d else "", p)


def remember(items):
    with open(config.cache_path("last.json"), "w") as f:
        json.dump([i["id"] for i in items], f)


def resolve(ref):
    """A number from the last list, or an item id."""
    if ref.isdigit() and len(ref) < 5:
        try:
            with open(config.cache_path("last.json")) as f:
                ids = json.load(f)
            return ids[int(ref) - 1]
        except (OSError, ValueError, IndexError):
            sys.exit("no item number %s in the last list" % ref)
    return ref


def connect(args=None):
    cfg = config.load()
    if not cfg.get("server") or not cfg.get("token"):
        sys.exit("not logged in: abs-cli login http://server:port/audiobookshelf USER")
    return Server(cfg["server"], cfg["token"]), cfg


def pick_library(libs, ref):
    """A library by its number in `libs`, a part of its name (any case), or its id."""
    if ref.isdigit() and 1 <= int(ref) <= len(libs):
        return libs[int(ref) - 1]
    low = ref.lower()
    for lb in libs:
        if lb["id"] == ref or lb.get("name", "").lower() == low:
            return lb
    found = [lb for lb in libs if low in lb.get("name", "").lower()]
    if len(found) == 1:
        return found[0]
    sys.exit("no library (or more than one) matches %r; see: abs-cli libs" % ref)


def library_id(srv, cfg, given=None):
    if given:
        return pick_library(srv.libraries(), given)["id"]
    lib = cfg.get("library")
    if lib:
        return lib
    libs = srv.libraries()
    if not libs:
        sys.exit("the server has no library for this user")
    return libs[0]["id"]


def cmd_login(a):
    base, lib, _ = parse_server_url(a.url)
    srv = Server(base)
    try:
        srv.ping()
    except ApiError as e:
        sys.exit("cannot reach %s: %s" % (base, e))
    user = a.user or input("user: ")
    pw = os.environ.get("ABS_PASSWORD") or getpass.getpass("password: ")
    try:
        tok = srv.login(user, pw)
    except ApiError as e:
        sys.exit("login failed: %s" % e)
    cfg = {"server": base, "token": tok, "user": user}
    if lib:
        cfg["library"] = lib
    config.save(cfg)
    print("logged in as %s on %s (the token is in %s, mode 600; the password is not kept)" % (user, base, config.config_path()))


def cmd_libs(a):
    srv, cfg = connect()
    for n, lb in enumerate(srv.libraries(), 1):
        print("%d  %-20s %-8s%s" % (n, lb.get("name", ""), lb.get("mediaType", ""), "  <- in use" if lb["id"] == cfg.get("library") else ""))


def cmd_use(a):
    srv, cfg = connect()
    lb = pick_library(srv.libraries(), a.library)
    cfg["library"] = lb["id"]
    config.save(cfg)
    print("library in use: %s (%s)" % (lb.get("name"), lb.get("mediaType")))


def cmd_ls(a):
    srv, cfg = connect()
    lib = library_id(srv, cfg, a.library)
    items, total = srv.items(lib, page=a.page, limit=a.n)
    remember(items)
    for n, it in enumerate(items, 1):
        print(line(n, it))
    print("-- %d-%d of %d (page %d)" % (a.page * a.n + 1, a.page * a.n + len(items), total, a.page))


def cmd_search(a):
    srv, cfg = connect()
    items = srv.search(library_id(srv, cfg, a.library), " ".join(a.text))
    remember(items)
    for n, it in enumerate(items, 1):
        print(line(n, it))
    if not items:
        print("nothing found")


def cmd_continue(a):
    srv, _ = connect()
    items = srv.in_progress()
    remember(items)
    for n, it in enumerate(items, 1):
        pr = srv.progress(it["id"])
        print(line(n, it, pr.get("progress")))
    if not items:
        print("nothing in progress")


def cmd_info(a):
    srv, _ = connect()
    it = srv.item(resolve(a.item))
    md = it.get("media", {}).get("metadata", {})
    if it.get("mediaType") == "podcast":            # the episodes, newest first, numbered: abs-cli play N / download N / info N work on them next
        eps = srv.episodes(it["id"])
        remember(eps)
        pm = srv.progress_map()
        print("%s - %d episodes" % (title_of(it), len(eps)))
        for n, ep in enumerate(eps, 1):
            print(line(n, ep, pm.get(ep["id"])))
        return
    print(title_of(it))
    for k in ("authorName", "narratorName", "seriesName", "publishedYear", "genres"):
        if md.get(k):
            print("  %s: %s" % (k, md[k]))
    print("  duration: %s, files: %d, chapters: %d" % (hms(it["media"].get("duration")), len(it["media"].get("audioFiles", [])), len(it["media"].get("chapters", []))))
    pr = srv.progress(it["id"])
    if pr:
        print("  progress: %d%% (at %s)%s" % (round(pr.get("progress", 0) * 100), hms(pr.get("currentTime")), ", finished" if pr.get("isFinished") else ""))
    if md.get("description"):
        print("\n" + md["description"][:600])


def cmd_status(a):
    srv, cfg = connect()
    print("server: %s (%s), user %s" % (cfg["server"], srv.status().get("serverVersion", "?"), cfg.get("user", "?")))


class Keys:
    """Single keys from the terminal without Enter (nothing when the input is not a terminal)."""

    def __enter__(self):
        self.tty = sys.stdin.isatty()
        if self.tty:
            import termios
            import tty
            self.old = termios.tcgetattr(0)
            tty.setcbreak(0)
        return self

    def __exit__(self, *e):
        if self.tty:
            import termios
            termios.tcsetattr(0, termios.TCSADRAIN, self.old)

    def get(self, timeout):
        if not self.tty:
            time.sleep(timeout)
            return ""
        if not select.select([0], [], [], timeout)[0]:
            return ""
        s = os.read(0, 8).decode("utf-8", "ignore")
        return {"\x1b[C": "right", "\x1b[D": "left", "\x1b[A": "up", "\x1b[B": "down"}.get(s, s[:1])


HELP = "space pause   left/right -/+30 s   , . -/+10 s   up/down -/+5 min   q quit"


def run_playback(pb, keys, out=None, step=0.5, limit=None):
    """The loop of the listening; returns when the book ends, the user quits or `limit` seconds pass (tests)."""
    out = out or sys.stdout
    t0 = time.monotonic()
    moves = {"left": -30, "right": 30, ",": -10, ".": 10, "up": 300, "down": -300}
    try:
        pb.start()
        while not pb.finished:
            k = keys.get(step)
            if k == "q":
                break
            if k == " ":
                pb.toggle()
            elif k in moves:
                pb.seek(moves[k])
            pb.tick()
            out.write("\r%s %s / %s  %s   " % ("||" if pb.paused else ">>", hms(pb.position()), hms(pb.duration), "") )
            out.flush()
            if limit is not None and time.monotonic() - t0 >= limit:
                break
    finally:
        out.write("\n")
        pb.close()


def mb(n):
    return "%.1f MB" % (n / 1048576.0)


class Progress:
    """One line that is rewritten while a file downloads."""

    def __init__(self, label, out=None):
        self.label, self.out = label, out or sys.stdout

    def __call__(self, done, total):
        pct = " %d%%" % (done * 100 // total) if total else ""
        self.out.write("\r%s: %s%s   " % (self.label, mb(done), pct))
        self.out.flush()

    def end(self):
        self.out.write("\n")


def pick_player(name, exe=None):
    if name == "none":
        return NullPlayer(time.monotonic)
    if name == "auto":
        name = "cmus" if shutil.which("cmus-remote") and shutil.which("screen") else "mplayer"
    return Cmus(remote=exe) if name == "cmus" else Mplayer(exe)


def book_cache(srv, cfg):
    return BookCache(srv, os.environ.get("ABS_BOOKS") or cfg.get("audiobooks_dir"))


def cmd_download(a):
    srv, cfg = connect()
    cache = book_cache(srv, cfg)
    item = srv.item(resolve(a.item))
    files = cache.files(item)
    print("%s: %d files, %s -> %s" % (title_of(item), len(files), hms(item["media"].get("duration")), cache.book_dir(item)))
    cache.fetch_cover(item)
    for f in files:
        label = "%02d/%d %s" % (f.get("index", 0), len(files), f["metadata"]["filename"][:40])
        if cache.has_file(item, f):
            print(label + ": already on the card")
            continue
        pr = Progress(label)
        cache.fetch(item, f, pr)
        pr.end()
    cache.save_meta(item)
    print("done")


def cmd_downloads(a):
    srv, cfg = connect()
    books = book_cache(srv, cfg).books()
    remember([{"id": m["id"]} for _, m, _ in books])
    for n, (d, m, done) in enumerate(books, 1):
        print("%3d  %s - %s  [%s]%s" % (n, m.get("title"), m.get("author") or "", hms(m.get("duration")), "" if done else "  (incomplete)"))
    if not books:
        print("no downloaded books in %s" % book_cache(srv, cfg).root)


def cmd_rm(a):
    srv, cfg = connect()
    n = book_cache(srv, cfg).remove(resolve(a.item))
    print("removed" if n else "that book is not on the card")


def cmd_play(a):
    srv, cfg = connect()
    item_id = resolve(a.item)
    item = srv.item(item_id)
    player = pick_player(a.player, a.player_exe)
    cache = book_cache(srv, cfg)
    local = getattr(player, "local_only", False) or cache.is_complete(item)
    fetch = prefetch = None
    if local and a.player != "none":
        by_ino = {str(f["ino"]): f for f in cache.files(item)}

        def fetch(tr):
            f = by_ino[str(tr["ino"])]
            if cache.has_file(item, f):
                return cache.local_path(item, f)
            pr = Progress("downloading %02d %s" % (f.get("index", 0), f["metadata"]["filename"][:30]))
            p = cache.fetch(item, f, pr)
            pr.end()
            return p

        def prefetch(tr):
            cache.prefetch(item, by_ino[str(tr["ino"])])
        cache.fetch_cover(item)
    sess = srv.play(item_id)
    print(sess.get("displayTitle") or item_id, "-", sess.get("displayAuthor") or "")
    print("from %s of %s   (%s)" % (hms(sess.get("currentTime")), hms(sess.get("duration")), HELP))
    if a.start is not None:
        sess["currentTime"] = a.start
    with Keys() as keys:
        run_playback(Playback(srv, sess, player, fetch=fetch, prefetch=prefetch), keys, limit=a.seconds)


def main(argv=None):
    p = argparse.ArgumentParser(prog="abs-cli", description="Audiobookshelf client for the N900")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("login", help="log in; the address is the one of the web interface")
    s.add_argument("url")
    s.add_argument("user", nargs="?")
    s.set_defaults(f=cmd_login)
    sub.add_parser("libs", help="list the libraries (numbered)").set_defaults(f=cmd_libs)
    s = sub.add_parser("use", help="switch the library the other commands work on (number, name or id)")
    s.add_argument("library")
    s.set_defaults(f=cmd_use)
    s = sub.add_parser("ls", help="list a library")
    s.add_argument("-l", "--library", help="for this command only: number, name or id")
    s.add_argument("-p", "--page", type=int, default=0)
    s.add_argument("-n", type=int, default=20)
    s.set_defaults(f=cmd_ls)
    s = sub.add_parser("search", help="search a library")
    s.add_argument("-l", "--library", help="for this command only: number, name or id")
    s.add_argument("text", nargs="+")
    s.set_defaults(f=cmd_search)
    sub.add_parser("continue", help="what you are listening to").set_defaults(f=cmd_continue)
    s = sub.add_parser("info", help="details of an item (a number from the last list, or an id)")
    s.add_argument("item")
    s.set_defaults(f=cmd_info)
    s = sub.add_parser("download", help="download a book to the card (for listening later without the network)")
    s.add_argument("item")
    s.set_defaults(f=cmd_download)
    sub.add_parser("downloads", help="the books on the card").set_defaults(f=cmd_downloads)
    s = sub.add_parser("rm", help="delete a downloaded book from the card (a number from `downloads`)")
    s.add_argument("item")
    s.set_defaults(f=cmd_rm)
    sub.add_parser("status", help="the server and the user").set_defaults(f=cmd_status)
    s = sub.add_parser("play", help="play an item and report the position to the server")
    s.add_argument("item")
    s.add_argument("--player", default="auto", choices=["auto", "cmus", "mplayer", "none"],
                   help="cmus (the phone: plays the files after they are downloaded to the card), mplayer (streams), none (no sound: only the sync is tried)")
    s.add_argument("--player-exe")
    s.add_argument("--start", type=float, help="start at this second instead of the saved position")
    s.add_argument("--seconds", type=float, help="stop after this time (tests)")
    s.set_defaults(f=cmd_play)
    a = p.parse_args(argv)
    try:
        a.f(a)
    except (ApiError, PlayerError) as e:
        sys.exit("error: %s" % e)
    except KeyboardInterrupt:
        sys.exit(130)
