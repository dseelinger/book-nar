"""The Library page's data: every book directly inside the books folder, and where each stands.

Chapter and sentence counts leave out front matter. Those of a book that this PC can only play (see
`home.play_only`) come from its manifest and audio alone. A book's files are read again only when one
of them changes size or modification time.

A deleted book's folder is renamed into a trash folder in the books folder. Then its work files are
removed from the state folder, and last the trash folder.
"""

import collections
import os
import shutil
import tempfile

from booknar import book, cast, casting, design, home, listen, manifest, narration, narrator

TRASH = ".booknar-delete-"
TRASHED = "book"  # the deleted book's folder in a trash folder


def empty(trash):
    """Removes the trash folder `trash` and the book in it, with the book's work files unless another
    book in the books folder has its ID. What cannot be removed is left for `sweep`."""
    deleted = os.path.join(trash, TRASHED)
    try:
        if not home.remove_work(deleted, os.path.dirname(trash)):
            return  # `home.json` in the trash is what finds them again
    except OSError:
        pass
    shutil.rmtree(trash, ignore_errors=True)


def sweep(root):
    """Removes the trash folders in `root`. One may belong to another PC's server, whose book is
    already being deleted."""
    for entry in os.scandir(root):
        if entry.name.startswith(TRASH) and entry.is_dir(follow_symlinks=False):
            empty(entry.path)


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
        self._ids = {}  # folder name to (the stamp of its `home.json`, the book's ID)

    def view(self, queue):
        """`{"running", "active", "books"}` for `queue`, a `Runner.queue_view()`.

        Books in the queue come first, in queue order, then the others by title. A book's `queue` is
        the 1-based position and the ID of its first job, or None; `active` is true while one of its
        narration or speakers jobs runs, and `finding` while it is a speakers job. `review` is how
        many quotations have no speaker, 0 with speakers off. `play_only` is why this PC can only play
        the book, or None, and `elsewhere` is true when that is because it belongs to another PC.
        `copying` is true while the book is being copied, and `refused` when it must not be changed or
        copied (see `home.refusal`).
        """
        queued, active, finding = {}, set(), set()
        for position, job in enumerate(queue["jobs"], 1):
            queued.setdefault(job["book"], {"position": position, "job": job["id"]})
            kind = job.get("kind", "narrate")
            if job["id"] == queue["active"] and kind in ("narrate", "speakers"):
                active.add(job["book"])
                if kind == "speakers":
                    finding.add(job["book"])
        try:
            names = os.listdir(self.root)
        except FileNotFoundError:
            names = []
        ids = {name: self._id(name) for name in names}
        shared = collections.Counter(ids.values())
        books = []
        for name in names:
            facts = self._facts(name)
            if facts is not None:
                refused = (facts["play_only"] is not None or ids[name] is not None and shared[ids[name]] > 1
                           or home.in_the_book(os.path.join(self.root, name)) is not None)
                books.append(dict(facts, queue=queued.get(name), active=name in active, finding=name in finding,
                                  copying=name in queue.get("copying", ()), refused=refused))
        books.sort(key=lambda b: (0, b["queue"]["position"]) if b["queue"]
                   else (1, b["title"].casefold(), b["book"]))
        return {"running": queue["running"], "active": queue["active"], "books": books}

    def discard(self, name):
        """Takes the book folder `name` out of the library and returns the trash folder that holds
        it, for `empty`. Raises OSError, leaving the book as it was, when the folder cannot be
        renamed; on Windows that is while a program has one of its files open."""
        trash = tempfile.mkdtemp(prefix=TRASH, dir=self.root)
        try:
            os.rename(os.path.join(self.root, name), os.path.join(trash, TRASHED))
        except OSError as e:
            empty(trash)
            raise OSError(f"{name} was not deleted: {e.strerror or e}. "
                          f"Close any program that has one of its files open.") from None
        self._cache.pop(name, None)
        return trash

    def _id(self, name):
        """The ID in the folder's `home.json`, or None when there is none that can be read."""
        folder = os.path.join(self.root, name)
        stamp = _stamp(os.path.join(folder, home.FILE))
        if stamp is None:
            return None
        cached = self._ids.get(name)
        if cached and cached[0] == stamp:
            return cached[1]
        try:
            found = home.read(folder)["id"]
        except (OSError, TypeError):  # cannot be read, or gone meanwhile
            return None
        self._ids[name] = stamp, found
        return found

    def _facts(self, name):
        cached = self._cache.get(name)
        if cached and [_stamp(p) for p in cached[0]] == cached[1]:
            return cached[2]
        folder = os.path.join(self.root, name)
        paths = [os.path.join(folder, book.FILE), os.path.join(folder, home.FILE),
                 os.path.join(folder, narrator.FOLDER, narrator.FILE),
                 os.path.join(folder, manifest.FILE), cast.path(folder)]
        stamps = [_stamp(p) for p in paths]
        try:
            b = narration.load_book(folder)
            chapters = [c for c in b["chapters"] if not c["front_matter"]]
            facts = {"book": name, "title": str(b["title"]), "author": str(b["author"]), "has_narrator": False,
                     "chapters": {"total": len(chapters), "complete": 0, "duration_s": 0},
                     "sentences": {"total": sum(len(p["sentences"]) for c in chapters for p in c["paragraphs"]),
                                   "done": 0}, "review": 0, "play_only": None, "elsewhere": False}
        except (narration.NarrationError, OSError, ValueError, KeyError, TypeError, AttributeError):
            return None
        whole = True  # False after a failure that another read may not repeat
        done = []
        try:
            mine = home.folder(folder)
            if mine is not None:  # whether it exists decides `play_only`
                done.append(mine)
            work = narration.work_dir(folder)
            done += [os.path.join(work, c["id"], narration.DONE) for c in chapters]
            facts["elsewhere"] = home.elsewhere(folder) is not None
        except OSError:
            whole = False
        facts["play_only"] = home.play_only(folder)
        if facts["play_only"]:
            return self._played(name, folder, chapters, facts, paths + done, stamps + [_stamp(p) for p in done], whole)
        try:
            if cast.is_on(cast.read(folder)):
                done += [cast.speakers_path(folder, c["id"]) for c in b["chapters"]] + [cast.assigned_path(folder)]
                found = casting.resolver(folder)
                facts["review"] = sum(len(casting.unattributed(found, c)) for c in b["chapters"]
                                      if cast.read_speakers(folder, c) is not None)
        except OSError:
            whole = False
        except (ValueError, KeyError, TypeError):
            pass
        paths += done
        stamps += [_stamp(p) for p in done]
        try:
            record = design.current_narrator(folder)
            facts["has_narrator"] = record is not None
            if record is not None and record.get("narrator_hash"):
                facts["sentences"]["done"] = design.done_count(folder, record, front_matter=False)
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

    def _played(self, name, folder, chapters, facts, paths, stamps, whole):
        """Finishes the `facts` of a book that this PC can only play. `paths` and `stamps` are those of
        the files read so far, and `whole` is false when the facts must not be kept."""
        try:
            facts["has_narrator"] = design.current_narrator(folder) is not None
        except OSError:
            whole = False
        except ValueError:
            pass
        try:
            listed = {c["id"]: c for c in listen.read_manifest(folder)["chapters"] if c["complete"]}
            audio = [os.path.join(folder, c["file"]) for c in listed.values()]
            paths = paths + audio
            stamps = stamps + [_stamp(p) for p in audio]
            ready = [c for c in chapters if c["id"] in listed and listen.arrived(folder, listed[c["id"]])]
            facts["chapters"].update(complete=len(ready),
                                     duration_s=round(sum(listed[c["id"]]["duration_s"] for c in ready), 3))
            facts["sentences"]["done"] = sum(len(p["sentences"]) for c in ready for p in c["paragraphs"])
        except OSError:
            whole = False
        except (listen.ListenError, KeyError, TypeError):
            pass
        if whole:
            self._cache[name] = paths, stamps, facts
        return facts
