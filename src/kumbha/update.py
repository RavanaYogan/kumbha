"""Updates for the installed app, from the GitHub releases of RavanaYogan/kumbha, the way Nyabagam updates.

A few seconds after he starts, then twice a day, and from "Check for updates" in the tray and the widget, it asks
GitHub for the latest release. A newer version's installer (Kumbha-Setup-<version>.exe) downloads in the background
and must match the SHA-256 that GitHub keeps for it. Then the tray and the widget offer "Restart to update"; if you
quit Kumbha instead, it installs then. The installer runs silently and starts him again.

Run from a git checkout, there is nothing to install: update with git pull.
"""

import hashlib
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import requests

from kumbha import INSTALLED, VERSION

log = logging.getLogger(__name__)

REPO = os.getenv("KUMBHA_UPDATE_REPO", "RavanaYogan/kumbha")
API = os.getenv("KUMBHA_UPDATE_API", "https://api.github.com").rstrip("/")  # a test server can stand in
FIRST_CHECK_S, EVERY_S = 8, 12 * 3600
DOWNLOADS = Path(tempfile.gettempdir()) / "Kumbha-update"
HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "Kumbha-updater"}


def parse(v: str) -> tuple[int, ...]:
    """'v0.2.10' -> (0, 2, 10); anything else after the numbers (a '-beta') is ignored."""
    m = re.match(r"v?(\d+(?:\.\d+)*)", v.strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def newer(latest: str, current: str) -> bool:
    a, b = parse(latest), parse(current)
    n = max(len(a), len(b))
    return bool(a) and a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


class Updater:
    """state: source (a git checkout), idle, checking, latest, downloading, ready (installer downloaded and checked),
    installing (waiting for Kumbha to close) or failed."""

    def __init__(self, on_change=None, installed: bool = INSTALLED, current: str = VERSION) -> None:
        self.installed, self.current, self.on_change = installed, current, on_change
        self.state = "idle" if installed else "source"
        self.latest = ""  # the newer version, once found
        self.progress = 0  # percent downloaded
        self.file: Path | None = None
        self.lock = threading.Lock()

    def info(self) -> dict:
        return {"state": self.state, "current": self.current, "latest": self.latest, "progress": self.progress}

    def _set(self, state: str, **kw) -> None:
        self.state = state
        for k, v in kw.items():
            setattr(self, k, v)
        if self.on_change:
            try:
                self.on_change()
            except Exception:
                log.exception("Update listener failed")

    def start(self) -> None:
        """Check soon after start, then twice a day (quietly: no internet just waits for the next time)."""
        if not self.installed:
            return

        def loop() -> None:
            time.sleep(FIRST_CHECK_S)
            while True:
                self.check()
                time.sleep(EVERY_S)
        threading.Thread(target=loop, name="updates", daemon=True).start()

    def check_soon(self) -> None:
        """For the tray and the widget: check now, in the background."""
        threading.Thread(target=self.check, name="update-check", daemon=True).start()

    def check(self) -> str:
        if not self.installed or not self.lock.acquire(blocking=False):
            return self.state  # from source, or a check already running
        try:
            if self.state in ("ready", "installing"):
                return self.state
            self._set("checking")
            r = requests.get(f"{API}/repos/{REPO}/releases/latest", headers=HEADERS, timeout=15)
            if r.status_code == 404:  # no release yet
                self._set("latest")
                return self.state
            r.raise_for_status()
            rel = r.json()
            tag = rel.get("tag_name", "")
            if not newer(tag, self.current):
                log.info("Updates: %s is the latest (latest release %s)", self.current, tag or "none")
                self._set("latest")
                return self.state
            version = ".".join(map(str, parse(tag)))
            name = f"Kumbha-Setup-{version}.exe"
            asset = next((a for a in rel.get("assets", []) if a.get("name") == name), None)
            digest = (asset or {}).get("digest") or ""
            if not asset or not digest.startswith("sha256:"):
                raise RuntimeError(f"release {tag} has no {name} with a SHA-256")
            self._download(asset["browser_download_url"], name, digest.split(":", 1)[1].lower(), asset.get("size", 0), version)
        except Exception as e:  # no internet, GitHub down, a bad download: try again next time
            log.warning("Update check failed: %s", e)
            self._set("failed")
        finally:
            self.lock.release()
        return self.state

    def _download(self, url: str, name: str, sha: str, size: int, version: str) -> None:
        DOWNLOADS.mkdir(parents=True, exist_ok=True)
        dest = DOWNLOADS / name
        if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() == sha:
            self._set("ready", latest=version, file=dest, progress=100)
            return
        log.info("Updates: downloading %s", name)
        self._set("downloading", latest=version, progress=0)
        part, h, got = dest.with_suffix(".part"), hashlib.sha256(), 0
        with requests.get(url, headers={"User-Agent": HEADERS["User-Agent"]}, stream=True, timeout=30) as r, \
                open(part, "wb") as f:
            r.raise_for_status()
            total = size or int(r.headers.get("Content-Length") or 0)
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
                h.update(chunk)
                got += len(chunk)
                pct = int(got * 100 / total) if total else 0
                if pct != self.progress:
                    self._set("downloading", progress=min(pct, 99))
        if h.hexdigest() != sha:
            part.unlink(missing_ok=True)
            raise RuntimeError(f"{name} does not match its SHA-256")
        part.replace(dest)
        log.info("Updates: %s is ready", name)
        self._set("ready", file=dest, progress=100)

    def install(self, restart: bool = True) -> bool:
        """Start the installer once this process has ended (the files it replaces are in use until then). True if it
        will run: the caller then quits. `restart`: the installer starts Kumbha again afterwards."""
        if self.state != "ready" or not self.file or not self.file.exists():
            return False
        args = "'/S','/R'" if restart else "'/S'"
        ps = (f"Wait-Process -Id {os.getpid()} -Timeout 120 -ErrorAction SilentlyContinue; "
              f"Start-Process -FilePath $env:K_SETUP -ArgumentList {args}")
        subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps],
                         env=os.environ | {"K_SETUP": str(self.file)},
                         # a hidden console, not DETACHED_PROCESS: PowerShell without any console does nothing
                         creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP, close_fds=True)
        log.info("Updates: installing %s after Kumbha closes", self.latest)
        self._set("installing")
        return True
