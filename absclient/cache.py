"""Books on the card: the audio files of a book and its cover in a folder the user can see (Audiobooks/<author>/<title>/), so a book plays without
the network and the files can be copied elsewhere."""
import json
import os
import re
import threading

META = "book.json"


def safe(name):
    """A name that is fine as a file or folder name on the vfat card as well."""
    return (re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name or "").strip(" .")[:80]) or "_"


def default_dir():
    docs = os.path.join(os.path.expanduser("~"), "MyDocs")
    base = docs if os.path.isdir(docs) else os.path.join(os.path.expanduser("~"), ".local", "share", "abs-client")
    return os.path.join(base, "Audiobooks")


class BookCache:
    def __init__(self, server, root=None):
        self.server = server
        self.root = root or default_dir()
        self._lock = threading.Lock()
        self._locks = {}

    # --- where things are ---
    def book_dir(self, item):
        md = item["media"]["metadata"]
        return os.path.join(self.root, safe(md.get("authorName") or "Unknown"), safe(md.get("title")))

    def files(self, item):
        return sorted(item["media"].get("audioFiles", []), key=lambda f: f.get("index", 0))

    def local_path(self, item, f):
        return os.path.join(self.book_dir(item), "%02d - %s" % (f.get("index", 0), safe(f["metadata"]["filename"])))

    def has_file(self, item, f):
        p = self.local_path(item, f)
        size = f["metadata"].get("size")
        return os.path.exists(p) and (not size or os.path.getsize(p) == size)

    def is_complete(self, item):
        fs = self.files(item)
        return bool(fs) and all(self.has_file(item, f) for f in fs)

    def cover_path(self, item):
        return os.path.join(self.book_dir(item), "cover.jpg")

    # --- getting them ---
    def _lock_for(self, path):
        with self._lock:
            return self._locks.setdefault(path, threading.Lock())

    def fetch(self, item, f, progress=None):
        """The local path of an audio file of the book, downloaded first when it is not on the card yet."""
        p = self.local_path(item, f)
        with self._lock_for(p):
            if not self.has_file(item, f):
                os.makedirs(os.path.dirname(p), exist_ok=True)
                self.server.download(self.server.file_path(item["id"], f["ino"]), p, progress)
                self.save_meta(item)
        return p

    def prefetch(self, item, f):
        """Start downloading a file in the background (the next one of the book) unless it is there."""
        if self.has_file(item, f):
            return None
        t = threading.Thread(target=lambda: self._quiet(item, f), daemon=True)
        t.start()
        return t

    def _quiet(self, item, f):
        try:
            self.fetch(item, f)
        except Exception:                # the next fetch in the foreground reports the problem
            pass

    def fetch_cover(self, item):
        p = self.cover_path(item)
        if not os.path.exists(p):
            os.makedirs(os.path.dirname(p), exist_ok=True)
            try:
                self.server.download(self.server.cover_path(item["id"]), p)
            except Exception:
                return None
        return p

    def save_meta(self, item):
        md = item["media"]["metadata"]
        meta = {"id": item["id"], "title": md.get("title"), "author": md.get("authorName"), "duration": item["media"].get("duration"),
                "narrator": md.get("narratorName"), "series": md.get("seriesName"), "description": md.get("description"), "genres": md.get("genres"),
                "year": md.get("publishedYear"),
                "chapters": [{"start": c.get("start"), "end": c.get("end"), "title": c.get("title")} for c in item["media"].get("chapters") or []],
                "files": [{"index": f.get("index"), "file": os.path.basename(self.local_path(item, f)), "size": f["metadata"].get("size"),
                           "duration": f.get("duration")} for f in self.files(item)]}
        os.makedirs(self.book_dir(item), exist_ok=True)
        tmp = os.path.join(self.book_dir(item), META + ".tmp")
        with open(tmp, "w") as fh:
            json.dump(meta, fh, indent=1, ensure_ascii=False)
        os.replace(tmp, os.path.join(self.book_dir(item), META))

    # --- the books on the card ---
    def books(self):
        """[(folder, meta, complete)] for every book folder below the root."""
        out = []
        if not os.path.isdir(self.root):
            return out
        for a in sorted(os.listdir(self.root)):
            for b in sorted(os.listdir(os.path.join(self.root, a))) if os.path.isdir(os.path.join(self.root, a)) else []:
                d = os.path.join(self.root, a, b)
                try:
                    with open(os.path.join(d, META)) as fh:
                        meta = json.load(fh)
                except (OSError, ValueError):
                    continue
                done = all(os.path.exists(os.path.join(d, f["file"])) and (not f.get("size") or os.path.getsize(os.path.join(d, f["file"])) == f["size"])
                           for f in meta.get("files", []))
                out.append((d, meta, done))
        return out

    def remove(self, item_id):
        import shutil
        n = 0
        for d, meta, _ in self.books():
            if meta.get("id") == item_id:
                shutil.rmtree(d)
                n += 1
                parent = os.path.dirname(d)
                if not os.listdir(parent):
                    os.rmdir(parent)
        return n
