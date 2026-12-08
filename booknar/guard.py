"""The guard: Qwen cannot share the GPU with the programs it watches, Elite Dangerous by default.

`running(programs)` returns the watched programs that are running, as the list names them. Callers
treat any true value as "running"; `is_running` words it for a message.
"""

import csv
import subprocess

ELITE = "EliteDangerous64.exe"
DEFAULT = (ELITE,)
TIMEOUT_S = 60


class EliteRunning(RuntimeError):
    pass


def running_in(tasklist_output, programs):
    """The members of `programs` that `tasklist /FO CSV /NH` output lists, matched without regard to
    letter case."""
    images = {row[0].strip().lower() for row in csv.reader(tasklist_output.splitlines()) if row}
    return [p for p in programs if p.lower() in images]


def running(programs=DEFAULT, run=subprocess.run):
    """The members of `programs` that are running, from one `tasklist` call; none is made for an empty
    list. Raises OSError when it cannot check."""
    programs = list(programs)
    if not programs:
        return []
    try:
        r = run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, encoding="oem", errors="replace",
                timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise OSError(f"cannot check for {', '.join(programs)}: tasklist did not answer in {TIMEOUT_S} s") from None
    if r.returncode != 0:
        raise OSError(f"cannot check for {', '.join(programs)}: tasklist exited {r.returncode}: {r.stderr.strip()}")
    return running_in(r.stdout, programs)


def elite_running(run=subprocess.run):
    """`running` with the default list."""
    return running(DEFAULT, run)


def _said(found, one, several):
    if not isinstance(found, (list, tuple)) or not found:
        return f"a guarded program {one}"
    if len(found) == 1:
        return f"{found[0]} {one}"
    return f"{', '.join(found[:-1])} and {found[-1]} {several}"


def is_running(found):
    """`found`, a `running` result, as "X is running" or "X and Y are running"."""
    return _said(found, "is running", "are running")


def has_exited(found):
    """`found`, a `running` result, as "X has exited" or "X and Y have exited"."""
    return _said(found, "has exited", "have exited")
