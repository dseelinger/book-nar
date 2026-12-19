"""Every test process has one temporary state folder, so that none writes to this checkout's. Books do
not meet in it, since each has a random ID. A test that looks at the folder itself uses its own."""

import atexit
import tempfile

from booknar import home

_state = tempfile.TemporaryDirectory(prefix="booknar-tests-", ignore_cleanup_errors=True)
atexit.register(_state.cleanup)
home.use(_state.name)
