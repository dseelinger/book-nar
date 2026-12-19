"""Finds books in Project Gutenberg's catalog and adds a public-domain one to the books folder.

The catalog is a weekly CSV that is downloaded when a search needs it and is over a week old. A book
is downloaded only when its RDF record says `Public domain in the USA.`. Nothing is fetched ahead of
a request, and no request is repeated in a loop.
"""

import csv
import gzip
import io
import os
import re
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

from booknar import atomic, upload

CATALOG_URL = "https://www.gutenberg.org/cache/epub/feeds/pg_catalog.csv.gz"
RDF_URL = "https://www.gutenberg.org/cache/epub/{0}/pg{0}.rdf"
EPUB_URL = "https://www.gutenberg.org/ebooks/{0}.epub3.images"
CATALOG_FILE = ".gutenberg-catalog.csv.gz"
PUBLIC_DOMAIN = "Public domain in the USA."
RIGHTS = "{http://purl.org/dc/terms/}rights"
MAX_AGE = 7 * 24 * 3600
RETRY_AFTER = 3600
MAX_CATALOG = 64 * 1024 * 1024
MAX_RDF = 1024 * 1024
SHOWN = 100
SORTS = ("title", "author", "date")
COLUMNS = ("Text#", "Type", "Issued", "Title", "Language", "Authors")
USER_AGENT = "book-nar (public-domain audiobook tool; fetches the catalog weekly and one book per request)"
TIMEOUT = 60


class GutenbergError(ValueError):
    pass


def fetch(url, limit):
    """The body of `url`, at most `limit + 1` bytes of it, so a caller can tell that it was longer.
    A body that announces more than `limit` bytes is refused unread."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            announced = response.headers.get("Content-Length") or ""
            if announced.isdigit() and int(announced) > limit:
                raise GutenbergError(f"{url} is larger than {limit // (1024 * 1024)} MB")
            return response.read(limit + 1)
    except urllib.error.HTTPError as e:
        raise GutenbergError(f"gutenberg.org answered {e.code} for {url}") from None
    except (urllib.error.URLError, OSError) as e:
        raise GutenbergError(f"cannot reach gutenberg.org: {getattr(e, 'reason', e)}") from None


class Finder:
    """Searches the catalog stored in `folder`, by default `root`, and adds books to `root`. `pc` is
    the ID in the names of the staging folders."""

    def __init__(self, root, folder=None, pc="", *, fetch=fetch, now=time.time):
        self.root = root
        self.pc = pc
        self.path = os.path.join(folder or root, CATALOG_FILE)
        self._fetch = fetch
        self._now = now
        self._catalog = threading.Lock()  # one catalog download at a time
        self._failed = None  # when the last refresh failed

    def search(self, query="", language="en", sort="title"):
        """`{"total", "books", "warning"}`: the matches of `query`, at most `SHOWN` of them, as
        dicts with `number`, `title`, `author`, `language` and `issued`. `language` "" or "all"
        matches every language. `warning` is None, or says why the stored catalog was used as it is."""
        if sort not in SORTS:
            raise GutenbergError(f"sort by {', '.join(SORTS)}")
        warning = self._refresh()
        words = (query or "").casefold().split()
        language = (language or "").strip().casefold()
        found = []
        with self._catalog:  # a refresh renames over the file, which Windows refuses while it is read
            rows = list(self._rows())
        for row in rows:
            if row["Type"] != "Text":
                continue
            if language not in ("", "all") and \
                    language not in (code.strip().casefold() for code in row["Language"].split(";")):
                continue
            haystack = f"{row['Title']} {row['Authors']}".casefold()
            if all(word in haystack for word in words):
                found.append(row)
        if sort == "title":
            found.sort(key=lambda r: (r["Title"].casefold(), _number(r)))
        elif sort == "author":
            found.sort(key=lambda r: (r["Authors"].casefold(), r["Title"].casefold(), _number(r)))
        else:
            found.sort(key=lambda r: (r["Issued"], -_number(r)), reverse=True)
        books = [{"number": _number(r), "title": r["Title"], "author": r["Authors"],
                  "language": r["Language"], "issued": r["Issued"]} for r in found[:SHOWN]]
        return {"total": len(found), "books": books, "warning": warning}

    def add(self, number):
        """Downloads book `number` if it is public domain in the US and imports it as
        `upload.add` does; returns `(folder, book)`."""
        if not isinstance(number, int) or isinstance(number, bool) or number < 1:
            raise GutenbergError("give the book's number")
        rdf = self._fetch(RDF_URL.format(number), MAX_RDF)
        if len(rdf) > MAX_RDF:
            raise GutenbergError(f"the record of #{number} is too large")
        if not public_domain(rdf):
            raise GutenbergError(f"#{number} is still under US copyright and is not downloaded")
        most = upload.MAX_BYTES[".epub"]
        data = self._fetch(EPUB_URL.format(number), most)
        if len(data) > most:
            raise GutenbergError(f"#{number} is larger than {most // (1024 * 1024)} MB")
        return upload.add(self.root, io.BytesIO(data), len(data), f"pg{number}.epub",
                          source=f"Project Gutenberg #{number}", pc=self.pc)

    def _refresh(self):
        """Downloads the catalog when it is missing or old; returns a warning when that failed."""
        with self._catalog:
            age = self._age()
            if age is not None and age <= MAX_AGE:
                return None
            if self._failed is not None and self._now() - self._failed < RETRY_AFTER:
                return self._stale(age, "an earlier download failed")
            try:
                data = self._fetch(CATALOG_URL, MAX_CATALOG)
                if len(data) > MAX_CATALOG:
                    raise GutenbergError("the catalog is too large")
                _check(data)
            except (GutenbergError, OSError) as e:
                self._failed = self._now()
                return self._stale(age, str(e))
            atomic.write_bytes(self.path, data)
            self._failed = None
            return None

    def _age(self):
        try:
            return self._now() - os.stat(self.path).st_mtime
        except FileNotFoundError:
            return None

    def _stale(self, age, reason):
        if age is None:
            raise GutenbergError(f"the catalog cannot be downloaded: {reason}")
        return f"The catalog could not be refreshed ({reason}); the copy from {int(age // 86400)} days ago is used."

    def _rows(self):
        with gzip.open(self.path, "rt", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                if (row.get("Text#") or "").isdigit():
                    yield row


def public_domain(rdf):
    """Whether the RDF record `rdf` gives `Public domain in the USA.` as its only rights."""
    try:
        root = ET.fromstring(rdf)
    except ET.ParseError:
        return False
    return {(e.text or "").strip() for e in root.iter(RIGHTS)} == {PUBLIC_DOMAIN}


def _number(row):
    return int(row["Text#"])


def _check(data):
    """Raises GutenbergError unless `data` is a whole gzipped CSV with the catalog's columns."""
    try:
        with gzip.open(io.BytesIO(data), "rt", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            if not set(COLUMNS) <= set(reader.fieldnames or []):
                raise GutenbergError("the catalog has other columns than expected")
            for _ in reader:
                pass
    except (OSError, EOFError, UnicodeDecodeError, csv.Error):
        raise GutenbergError("the catalog is not a whole gzipped CSV") from None
