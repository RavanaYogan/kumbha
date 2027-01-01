"""Opening Kumbha while he already runs: the second start only tells the running one, then ends.

It goes through a named Windows event, which only programs of the same signed-in user can reach, and no website.
Nothing heavy is imported here: kumbha.app asks this first, so a click on the icon works at once instead of after
the seconds his speech and AI libraries take to load.
"""

import ctypes
import ctypes.wintypes as W
import logging
import os
import threading

log = logging.getLogger(__name__)

EVENT = f"Local\\Kumbha-opened-{os.getenv('KUMBHA_PORT', '8765')}"
EVENT_MODIFY_STATE, FOREVER = 0x0002, 0xFFFFFFFF


def _kernel32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateEventW.argtypes, k.CreateEventW.restype = [ctypes.c_void_p, W.BOOL, W.BOOL, W.LPCWSTR], W.HANDLE
    k.OpenEventW.argtypes, k.OpenEventW.restype = [W.DWORD, W.BOOL, W.LPCWSTR], W.HANDLE
    k.SetEvent.argtypes = k.CloseHandle.argtypes = [W.HANDLE]
    k.WaitForSingleObject.argtypes, k.WaitForSingleObject.restype = [W.HANDLE, W.DWORD], W.DWORD
    return k


def tell_running() -> bool:
    """Tell the Kumbha that already runs that he was opened again. False when none runs."""
    if os.name != "nt":
        return False
    k = _kernel32()
    event = k.OpenEventW(EVENT_MODIFY_STATE, False, EVENT)
    if not event:
        return False
    try:
        return bool(k.SetEvent(event))
    finally:
        k.CloseHandle(event)


def when_opened_again(do) -> None:
    """Call do() every time Kumbha is opened while this one runs."""
    if os.name != "nt":
        return
    k = _kernel32()
    event = k.CreateEventW(None, False, False, EVENT)
    if not event:
        log.warning("A click on the icon won't reach him while he runs: %s", ctypes.WinError(ctypes.get_last_error()))
        return

    def watch() -> None:
        while k.WaitForSingleObject(event, FOREVER) == 0:
            try:
                do()
            except Exception:
                log.exception("Handling a click on the icon failed")
    threading.Thread(target=watch, name="opened", daemon=True).start()
