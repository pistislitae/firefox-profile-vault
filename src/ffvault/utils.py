"""Fungsi utilitas umum (format ukuran, waktu, folder Downloads)."""

from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import re


def format_bytes(num: int | float) -> str:
    if num < 0:
        return "menghitung..."
    value = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} TB"


def timestamp_slug() -> str:
    return datetime.now().strftime("%Y-%m-%d_%H%M%S")


def iso_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def format_iso_for_display(iso: str) -> str:
    if not iso:
        return "-"
    try:
        dt = datetime.fromisoformat(iso)
        return dt.strftime("%d %b %Y, %H:%M:%S")
    except ValueError:
        # Kompatibel dengan format dari skrip bash: 2026-12-06_1430
        m = re.match(r"(\d{4}-\d{2}-\d{2})_(\d{2})(\d{2})", iso)
        if m:
            return f"{m.group(1)} {m.group(2)}:{m.group(3)}"
        return iso


def downloads_dir(home: Path | None = None) -> Path:
    """Deteksi folder Downloads (menghormati XDG user dirs bila tersedia)."""
    home = home or Path.home()
    cfg = home / ".config" / "user-dirs.dirs"
    if cfg.is_file():
        try:
            for line in cfg.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if line.startswith("XDG_DOWNLOAD_DIR="):
                    val = line.partition("=")[2].strip().strip('"')
                    val = val.replace("$HOME", str(home))
                    if val and os.path.isabs(val):
                        p = Path(val)
                        if p.is_dir():
                            return p
        except OSError:
            pass
    for name in ("Downloads", "Unduhan"):
        p = home / name
        if p.is_dir():
            return p
    return home / "Downloads"


def unique_path(path: Path) -> Path:
    """Jika path sudah ada, tambahkan -2, -3, dst. sebelum ekstensi .tar.gz."""
    if not path.exists():
        return path
    name = path.name
    if name.endswith(".tar.gz"):
        stem, suffix = name[:-7], ".tar.gz"
    else:
        stem, suffix = path.stem, path.suffix
    parent = path.parent
    counter = 2
    while True:
        cand = parent / f"{stem}-{counter}{suffix}"
        if not cand.exists():
            return cand
        counter += 1
