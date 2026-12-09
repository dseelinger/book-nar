"""The guard: Qwen cannot share the GPU with the programs it watches, Elite Dangerous by default.

`running(programs)` returns the watched programs that are running, as the list names them. Callers
treat any true value as "running"; `is_running` words it for a message.
"""

import ctypes
from ctypes import wintypes

ELITE = "EliteDangerous64.exe"
DEFAULT = (ELITE,)

_SNAPPROCESS = 0x2
_NO_MORE_FILES = 18
_INVALID_HANDLE = ctypes.c_void_p(-1).value


class EliteRunning(RuntimeError):
    pass


class _ProcessEntry(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260)]


def list_processes():
    """(image name, thread count) for every process, from one Toolhelp snapshot. Raises OSError when
    the snapshot cannot be taken or read."""
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    except (AttributeError, OSError) as e:
        raise OSError(f"no kernel32: {e}") from None
    snapshot = kernel32.CreateToolhelp32Snapshot
    snapshot.argtypes, snapshot.restype = [wintypes.DWORD, wintypes.DWORD], ctypes.c_void_p
    first, following = kernel32.Process32FirstW, kernel32.Process32NextW
    for f in (first, following):
        f.argtypes, f.restype = [ctypes.c_void_p, ctypes.POINTER(_ProcessEntry)], wintypes.BOOL
    close = kernel32.CloseHandle
    close.argtypes, close.restype = [ctypes.c_void_p], wintypes.BOOL

    handle = snapshot(_SNAPPROCESS, 0)
    if handle is None or handle == _INVALID_HANDLE:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(_ProcessEntry)
        found = []
        ok = first(handle, ctypes.byref(entry))
        while ok:
            found.append((entry.szExeFile, entry.cntThreads))
            ok = following(handle, ctypes.byref(entry))
        error = ctypes.get_last_error()
        if error != _NO_MORE_FILES:
            raise ctypes.WinError(error)
        return found
    finally:
        close(handle)


def running_in(listed, programs):
    """The members of `programs` that have a process with at least one thread in `listed`, (image name,
    thread count) pairs. Names match without regard to letter case."""
    live = {name.strip().casefold() for name, threads in listed if threads > 0}
    return [p for p in programs if p.casefold() in live]


def running(programs=DEFAULT, processes=None):
    """The members of `programs` that are running, from one call to `processes` (`list_processes`
    by default); none is made for an empty list. Raises OSError naming the programs when it cannot check."""
    programs = list(programs)
    if not programs:
        return []
    try:
        listed = (processes or list_processes)()
    except OSError as e:
        raise OSError(f"cannot check for {', '.join(programs)}: {e}") from None
    return running_in(listed, programs)


def elite_running(processes=None):
    """`running` with the default list."""
    return running(DEFAULT, processes)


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
