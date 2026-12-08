"""The Library page's data: every book directly inside the books folder, and where each stands.

Chapter and sentence counts leave out front matter. A book's files are read again only when one of
them changes size or modification time.
"""

import os

from booknar import book, design, listen, manifest, narration, narrator


def _stamp(path):
    try:
        s = os.stat(path)
    except OSError:
        return None
    return s.st_mtime_ns, s.st_size


class Library:
    def __init__(self, root):
        self.root = root
        self._cache = {}  # folder name to (paths, their stamps, facts)

    def view(self, queue):
        """`{"running", "active", "books"}` for `queue`, a `Runner.queue_view()`.

        Books in the queue come first, in queue order, then the others by title. A book's `queue` is
        the 1-based position and the ID of its first job, or None; `active` is true while one of its
        narration jobs runs.
        """
        queued, active = {}, set()
        for position, job in enumerate(queue["jobs"], 1):
            queued.setdefault(job["book"], {"position": position, "job": job["id"]})
            if job["id"] == queue["active"] and job.get("kind", "narrate") == "narrate":
                active.add(job["book"])
        try:
            names = os.listdir(self.root)
        except FileNotFoundError:
            names = []
        books = []
        for name in names:
            facts = self._facts(name)
            if facts is not None:
                books.append(dict(facts, queue=queued.get(name), active=name in active))
        books.sort(key=lambda b: (0, b["queue"]["position"]) if b["queue"]
                   else (1, b["title"].casefold(), b["book"]))
        return {"running": queue["running"], "active": queue["active"], "books": books}

    def _facts(self, name):
        cached = self._cache.get(name)
        if cached and [_stamp(p) for p in cached[0]] == cached[1]:
            return cached[2]
        folder = os.path.join(self.root, name)
        paths = [os.path.join(folder, book.FILE), os.path.join(folder, narrator.FOLDER, narrator.FILE),
                 os.path.join(folder, manifest.FILE)]
        stamps = [_stamp(p) for p in paths]
        try:
            b = narration.load_book(folder)
            chapters = [c for c in b["chapters"] if not c["front_matter"]]
            facts = {"book": name, "title": str(b["title"]), "author": str(b["author"]), "has_narrator": False,
                     "chapters": {"total": len(chapters), "complete": 0, "duration_s": 0},
                     "sentences": {"total": sum(len(p["sentences"]) for c in chapters for p in c["paragraphs"]),
                                   "done": 0}}
            done = [os.path.join(folder, narration.WORK, c["id"], narration.DONE) for c in chapters]
        except (narration.NarrationError, OSError, ValueError, KeyError, TypeError, AttributeError):
            return None
        paths += done
        stamps += [_stamp(p) for p in done]
        whole = True  # False after a failure that another read may not repeat
        try:
            record = design.current_narrator(folder)
            facts["has_narrator"] = record is not None
            if record is not None and record.get("narrator_hash"):
                facts["sentences"]["done"] = design.done_count(folder, record["narrator_hash"], front_matter=False)
        except OSError:
            whole = False
        except (ValueError, KeyError, TypeError):
            pass
        try:
            ids = {c["id"] for c in chapters}
            complete = [c for c in listen.read_manifest(folder)["chapters"] if c["complete"] and c["id"] in ids]
            facts["chapters"].update(complete=len(complete),
                                     duration_s=round(sum(c["duration_s"] for c in complete), 3))
        except OSError:
            whole = False
        except (listen.ListenError, KeyError, TypeError):
            pass
        if whole:
            self._cache[name] = paths, stamps, facts
        return facts
