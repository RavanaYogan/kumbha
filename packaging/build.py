"""Builds the Windows installer, dist/Kumbha-Setup-<version>.exe (README: "Install as an app").

    uv run python packaging/build.py

Only committed files go in (git archive HEAD): never .env, data/, engines/ or logs/, because the installer is meant
to be published on GitHub. It stops if a key or a personal file ends up in the copy anyway. The installer carries uv,
which fetches Python and the packages from uv.lock on the user's PC. NSIS comes from MAKENSIS, the copy
electron-builder keeps in its cache (Nyabagam's build fetched it), or makensis on PATH.
"""

import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
STAGE, DIST = ROOT / "build" / "stage", ROOT / "dist"
SHIP = ["src", "pyproject.toml", "uv.lock", "README.md", "LICENSE", ".env.example"]
KEYS = re.compile(r"AIza[0-9A-Za-z_\-]{30,}|\bsk[-_][A-Za-z0-9_\-]{20,}|gsk_[A-Za-z0-9]{20,}|hf_[A-Za-z0-9]{30,}"
                  r"|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{30,}")
PERSONAL = re.compile(r"(^|/)(\.env|.*\.db|.*\.sqlite3?|contacts\.json|settings\.json|.*\.log)$|(^|/)(data|engines|logs)/")


def makensis() -> Path:
    if os.getenv("MAKENSIS"):
        return Path(os.environ["MAKENSIS"])
    cache = Path(os.environ.get("LOCALAPPDATA", "")) / "electron-builder" / "Cache"
    found = sorted(cache.glob("nsis-*/nsis-*/makensis.exe")) or [Path(p) for p in [shutil.which("makensis")] if p]
    if not found:
        sys.exit("makensis not found: install NSIS, or set MAKENSIS to makensis.exe")
    return found[-1]


def icon(dest: Path) -> None:
    """The tray's face glyph in Kumbha's red on a dark round tile, at the sizes Windows asks for."""
    src = HERE / "kumbha.ico"
    if not src.exists():
        from PIL import Image, ImageDraw
        from kumbha.shell import face_icon
        S = 256
        tile = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        ImageDraw.Draw(tile).ellipse([4, 4, S - 4, S - 4], fill=(14, 14, 18, 255))
        glyph = face_icon((255, 59, 59), 172)
        tile.alpha_composite(glyph, ((S - 172) // 2, (S - 172) // 2))
        tile.save(src, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    shutil.copyfile(src, dest)


def main() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    changed = subprocess.run(["git", "status", "--porcelain", "--", *SHIP], cwd=ROOT, capture_output=True, text=True).stdout
    if changed.strip():
        print("Not committed, so not in the installer:\n" + changed)

    shutil.rmtree(STAGE, ignore_errors=True)
    STAGE.mkdir(parents=True)
    tar = subprocess.run(["git", "archive", "--format=tar", "HEAD", *SHIP], cwd=ROOT, capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        t.extractall(STAGE, filter="data")
    (STAGE / ".python-version").write_text("3.11\n", encoding="utf-8")
    (STAGE / "installed.txt").write_text(
        f"Kumbha {version}, installed by Kumbha-Setup-{version}.exe.\n"
        "His settings, keys (.env), memory, models and logs live in Documents\\Kumbha (or KUMBHA_HOME).\n",
        encoding="utf-8")
    uv = shutil.which("uv")
    if not uv:
        sys.exit("uv not found")
    shutil.copyfile(uv, STAGE / "uv.exe")
    icon(STAGE / "kumbha.ico")

    bad = []
    for f in STAGE.rglob("*"):
        rel = f.relative_to(STAGE).as_posix()
        if f.is_dir():
            continue
        if PERSONAL.search(rel) and rel != ".env.example":
            bad.append(f"{rel}: personal file")
        elif f.suffix.lower() in (".py", ".html", ".js", ".md", ".toml", ".lock", ".txt", ".json", ".example", ".css") \
                and f.stat().st_size < 8_000_000 and KEYS.search(f.read_text(encoding="utf-8", errors="ignore")):
            bad.append(f"{rel}: looks like an API key")
    if bad:
        sys.exit("Stopped, the installer would publish:\n  " + "\n  ".join(bad))

    DIST.mkdir(exist_ok=True)
    out = DIST / f"Kumbha-Setup-{version}.exe"
    subprocess.run([str(makensis()), "/V2", f"/DVERSION={version}", f"/DSTAGE={STAGE}", f"/DOUTFILE={out}",
                    str(HERE / "kumbha.nsi")], check=True)
    sha = hashlib.sha256(out.read_bytes()).hexdigest()
    print(f"{out}\n  {out.stat().st_size / 1e6:.1f} MB, SHA-256 {sha}")


if __name__ == "__main__":
    main()
