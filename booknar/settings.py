"""The machine's settings: a JSON file naming the Python, the models and the programs the guard watches.

The default file is `settings.json` in the repository root; `settings.example.json` lists every key.
A relative path is relative to the file's folder; a program named without a folder (`ffmpeg`) is
looked up on PATH. A missing file has no keys: a key with a default takes it, and a required key
raises `SettingsError` naming the file and the key. The file is read once, on first use, and again
after `reload`; a missing file is looked for again on each use. `stored`, `save` and `update` read the
file as it is now.
"""

import json
import os

from booknar import atomic
from booknar.guard import ELITE

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILE = os.path.join(REPO, "settings.json")
PROGRAMS = ("python", "ffmpeg")
FOLDERS = ("base_model", "design_model", "speakers_model", "speakers_setup", "hf_home", "books", "state")
FILES = ("pip_wheel",)
DEFAULTS = {"hf_home": ".hf-home", "books": "books", "state": "state", "ffmpeg": "ffmpeg", "guarded_programs": [ELITE]}


class SettingsError(Exception):
    pass


class Settings:
    def __init__(self, path=FILE, data=None):
        """`data`, when given, stands in for the file's contents."""
        self.path = os.path.abspath(path)
        self._data = data
        self._given = data is not None

    def _read(self, key):
        if self._data is not None:
            return self._data
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return {}
        except ValueError as e:
            raise SettingsError(f"{self.path}: not valid JSON ({e}); cannot read \"{key}\"") from None
        except OSError as e:
            raise SettingsError(f"{self.path}: cannot read \"{key}\": {e.strerror or e}") from None
        if not isinstance(data, dict):
            raise SettingsError(f"{self.path}: must hold a JSON object; cannot read \"{key}\"")
        self._data = data
        return data

    def _missing(self, key):
        if os.path.isfile(self.path) or self._data:
            return SettingsError(f"{self.path}: no \"{key}\" setting")
        return SettingsError(f"{self.path}: not found; it must name \"{key}\" (see settings.example.json)")

    def has(self, key):
        return key in self._read(key)

    def get(self, key):
        """The key's value, with paths resolved. Raises `SettingsError` when it is missing and has no
        default, or is not the right type."""
        data = self._read(key)
        if key not in data:
            if key not in DEFAULTS:
                raise self._missing(key)
            value = DEFAULTS[key]
        else:
            value = data[key]
        if key == "guarded_programs":
            if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
                raise SettingsError(f"{self.path}: \"{key}\" must be a list of program names, "
                                    f"such as [\"{ELITE}\"]")
            return [v.strip() for v in value]
        if not isinstance(value, str) or not value.strip():
            raise SettingsError(f"{self.path}: \"{key}\" must be a path")
        return self.resolve(key, value)

    def stored(self, key):
        """`get` from the file as it is now."""
        return Settings(self.path).get(key)

    def save(self, key, value):
        """Sets `key` in the file, keeping every other key and its value, and creates a missing file.
        Raises `SettingsError`, writing nothing, for a file that is not a JSON object."""
        self.update({key: value})

    def update(self, values):
        """Sets every key of the dict `values` in one write, as `save` sets one."""
        data = dict(Settings(self.path)._read(next(iter(values), "")))
        data.update(values)
        atomic.write_json(os.path.realpath(self.path), data)

    def for_speakers(self):
        """The settings speaker attribution runs with: those in the folder that `speakers_setup` names,
        or these when it is absent or empty."""
        if self._read("speakers_setup").get("speakers_setup") in (None, ""):
            return self
        return Settings(os.path.join(self.get("speakers_setup"), "settings.json"))

    def reload(self):
        """Reads the file again on the next use. Does nothing when `data` was given."""
        if not self._given:
            self._data = None

    def resolve(self, key, value):
        if key in PROGRAMS and not os.path.dirname(value):
            return value
        if key in PROGRAMS or key in FOLDERS or key in FILES:
            return os.path.normpath(os.path.join(os.path.dirname(self.path), value))
        return value

    @property
    def python(self):
        return self.get("python")

    @property
    def base_model(self):
        return self.get("base_model")

    @property
    def design_model(self):
        return self.get("design_model")

    @property
    def speakers_model(self):
        return self.get("speakers_model")

    @property
    def hf_home(self):
        return self.get("hf_home")

    @property
    def books(self):
        return self.get("books")

    @property
    def state(self):
        return self.get("state")

    @property
    def ffmpeg(self):
        return self.get("ffmpeg")

    @property
    def pip_wheel(self):
        return self.get("pip_wheel")

    @property
    def guarded_programs(self):
        return self.get("guarded_programs")
