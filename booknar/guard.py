"""The Elite guard: Qwen and Elite Dangerous cannot share the GPU."""

import subprocess

ELITE = "EliteDangerous64.exe"
TIMEOUT_S = 60


class EliteRunning(RuntimeError):
    pass


def elite_in(tasklist_output):
    """True when `tasklist` output lists `EliteDangerous64.exe`."""
    return any(line.strip().lower().startswith(ELITE.lower()) for line in tasklist_output.splitlines())


def elite_running(run=subprocess.run):
    """True when `EliteDangerous64.exe` is in the process list. Raises OSError when it cannot check."""
    try:
        r = run(["tasklist", "/FI", f"IMAGENAME eq {ELITE}", "/NH"], capture_output=True, text=True,
                timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise OSError(f"cannot check for {ELITE}: tasklist did not answer in {TIMEOUT_S} s") from None
    if r.returncode != 0:
        raise OSError(f"cannot check for {ELITE}: tasklist exited {r.returncode}: {r.stderr.strip()}")
    return elite_in(r.stdout)
