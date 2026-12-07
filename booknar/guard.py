"""The Elite guard: Qwen and Elite Dangerous cannot share the GPU."""

import subprocess

ELITE = "EliteDangerous64.exe"


class EliteRunning(RuntimeError):
    pass


def elite_running():
    """True when `EliteDangerous64.exe` is in the process list. Raises OSError when it cannot check."""
    r = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {ELITE}", "/NH"], capture_output=True, text=True)
    if r.returncode != 0:
        raise OSError(f"cannot check for {ELITE}: tasklist exited {r.returncode}: {r.stderr.strip()}")
    return ELITE.lower() in r.stdout.lower()
