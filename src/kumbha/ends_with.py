"""Programs that must end when Kumbha ends, however he ends.

Ollama holds about 4 GB of graphics memory. Clean-up code at exit is not enough for that: it never runs when Kumbha
crashes or is ended from Task Manager. A Windows job object covers every case: Windows closes the programs in the
job when the job's last handle closes, and the only handle is Kumbha's own, which closes with his process.
"""

import atexit
import ctypes
import ctypes.wintypes as W
import logging
import os
import subprocess

import psutil

log = logging.getLogger(__name__)

KILL_ON_JOB_CLOSE = 0x2000
EXTENDED_LIMITS = 9  # JobObjectExtendedLimitInformation
SET_QUOTA, TERMINATE = 0x0100, 0x0001  # the rights Windows asks for to put a process in a job


class BASIC_LIMITS(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", W.LARGE_INTEGER), ("PerJobUserTimeLimit", W.LARGE_INTEGER),
                ("LimitFlags", W.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", W.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", W.DWORD), ("SchedulingClass", W.DWORD)]


class LIMITS(ctypes.Structure):
    _fields_ = [("Basic", BASIC_LIMITS), ("IoCounters", ctypes.c_ulonglong * 6),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


_job = None  # the job's handle: never closed here, Windows closes it with Kumbha's process
_pids: set[int] = set()


def _kernel32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.argtypes, k.CreateJobObjectW.restype = [ctypes.c_void_p, W.LPCWSTR], W.HANDLE
    k.SetInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]
    k.OpenProcess.argtypes, k.OpenProcess.restype = [W.DWORD, W.BOOL, W.DWORD], W.HANDLE
    k.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
    k.CloseHandle.argtypes = [W.HANDLE]
    return k


def _put_in_job(pid: int) -> None:
    global _job
    k = _kernel32()
    if _job is None:
        job = k.CreateJobObjectW(None, None)
        if not job:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = LIMITS()
        limits.Basic.LimitFlags = KILL_ON_JOB_CLOSE
        if not k.SetInformationJobObject(job, EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)):
            error = ctypes.WinError(ctypes.get_last_error())
            k.CloseHandle(job)
            raise error
        _job = job
    process = k.OpenProcess(SET_QUOTA | TERMINATE, False, pid)
    if not process:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not k.AssignProcessToJobObject(_job, process):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        k.CloseHandle(process)


def _stop(pid: int, started: float) -> None:
    """End a program and the ones it started. `started` makes sure the number wasn't given to another program since."""
    try:
        if psutil.Process(pid).create_time() != started:
            return
    except psutil.Error:
        return
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def ends_with_kumbha(pid: int) -> None:
    """Windows ends this program, and every program it starts from now on, when Kumbha's process ends."""
    if pid in _pids:
        return
    try:
        started = psutil.Process(pid).create_time()
    except psutil.Error:
        return  # it has ended already
    _pids.add(pid)
    try:
        if os.name != "nt":
            raise OSError("jobs are a Windows feature")
        _put_in_job(pid)
    except OSError as e:  # at least a normal quit stops it
        log.warning("Process %d only ends with a normal quit: %s", pid, e)
        atexit.register(_stop, pid, started)
