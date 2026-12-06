"""Deteksi otomatis instalasi Firefox, pembacaan profil, ukuran folder, & proses berjalan."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time

from ffvault.constants import is_cache_dir, is_lock_file
from ffvault.models import FirefoxInstallation, InstallKind, ProfileInfo
from ffvault.mozini import MozillaIni, is_safe_relative_path, normalize_ini_path


@dataclass(frozen=True)
class InstallCandidate:
    kind: InstallKind
    relative_to_home: str


CANDIDATES: tuple[InstallCandidate, ...] = (
    InstallCandidate(InstallKind.NATIVE, ".mozilla/firefox"),
    InstallCandidate(InstallKind.FLATPAK, ".var/app/org.mozilla.firefox/.mozilla/firefox"),
    InstallCandidate(InstallKind.SNAP, "snap/firefox/common/.mozilla/firefox"),
    InstallCandidate(InstallKind.XDG, ".config/mozilla/firefox"),
)


def detect_installations(
    home: Path | None = None, include_missing: bool = False
) -> list[FirefoxInstallation]:
    """Temukan semua instalasi Firefox yang foldernya ada di sistem.

    Deduplikasi berdasarkan realpath (jika ada symlink antar lokasi).
    """
    home = home or Path.home()
    found: list[FirefoxInstallation] = []
    seen: set[str] = set()
    for cand in CANDIDATES:
        root = home / cand.relative_to_home
        exists = root.is_dir()
        if not exists and not include_missing:
            continue
        try:
            key = str(root.resolve()) if exists else str(root.absolute())
        except OSError:
            key = str(root.absolute())
        if key in seen:
            continue
        seen.add(key)
        found.append(FirefoxInstallation(kind=cand.kind, root=root))
    return found


def default_installation(installs: list[FirefoxInstallation]) -> FirefoxInstallation | None:
    """Pilih instalasi utama: yang punya profiles.ini valid, prioritas Native > Flatpak > Snap."""
    if not installs:
        return None
    with_ini = [i for i in installs if i.has_ini]
    return with_ini[0] if with_ini else installs[0]


def collect_default_paths(
    ini: MozillaIni, installs_ini: MozillaIni | None = None
) -> list[str]:
    """Kumpulkan path profil default dari installs.ini, [Install*], lalu [Profile*] Default=1."""
    defaults: list[str] = []

    def add(val: str | None) -> None:
        if val:
            norm = normalize_ini_path(val)
            if norm not in defaults:
                defaults.append(norm)

    if installs_ini is not None:
        for sec in installs_ini.sections:
            add(sec.get("Default"))

    for sec in ini.sections:
        if sec.name.lower().startswith("install") and sec.name[7:]:
            add(sec.get("Default"))

    for sec in ini.profile_sections():
        if sec.get("Default") == "1":
            add(sec.get("Path"))

    return defaults


def _collect_default_paths(root: Path, ini: MozillaIni) -> list[str]:
    installs_ini: MozillaIni | None = None
    installs_file = root / "installs.ini"
    if installs_file.is_file():
        try:
            installs_ini = MozillaIni.read(installs_file)
        except OSError:
            installs_ini = None
    return collect_default_paths(ini, installs_ini)


def load_profiles(installation: FirefoxInstallation) -> tuple[list[ProfileInfo], list[str]]:
    """Baca semua profil dari profiles.ini beserta status folder & default-nya.

    Mengembalikan (profiles, warnings). Tidak melempar exception untuk folder hilang;
    profil yang foldernya hilang tetap ditampilkan dengan exists=False agar pengguna tahu.
    """
    warnings: list[str] = []
    ini_file = installation.ini_path
    if not ini_file.is_file():
        return [], ["File profiles.ini belum ada di lokasi ini."]

    try:
        ini = MozillaIni.read(ini_file)
    except OSError as exc:
        return [], [f"Gagal membaca profiles.ini: {exc.strerror or exc}"]

    default_paths = _collect_default_paths(installation.root, ini)
    profiles: list[ProfileInfo] = []
    for idx, sec in enumerate(ini.profile_sections()):
        raw_path = sec.get("Path")
        if not raw_path:
            warnings.append(f"Bagian [{sec.name}] dilewati karena tidak memiliki Path.")
            continue
        name = sec.get("Name") or f"Profil {idx + 1}"
        is_relative = (sec.get("IsRelative", "1") or "1").strip() != "0"
        raw_norm = raw_path.replace("\\", "/") if not is_relative else raw_path
        if is_relative:
            # Normalisasi pemisah Windows -> POSIX jika INI berasal dari mesin lain
            rel = raw_norm.replace("\\", "/")
            abs_dir = installation.root / rel
        else:
            abs_dir = Path(raw_norm)

        exists = False
        try:
            exists = abs_dir.is_dir()
        except OSError:
            exists = False

        norm_for_cmp = normalize_ini_path(raw_norm)
        is_default = norm_for_cmp in default_paths
        profiles.append(
            ProfileInfo(
                name=name,
                path=raw_path,
                is_relative=is_relative,
                section_name=sec.name,
                abs_dir=abs_dir,
                exists=exists,
                is_default=is_default,
            )
        )

    # Jika ada >1 profil ditandai default (mis. sisa Default=1 lama), tandai yang prioritas pertama
    # sesuai urutan installs.ini -> [Install*] -> Default=1.
    if default_paths:
        first_def = default_paths[0]
        for p in profiles:
            p.is_default = normalize_ini_path(p.path.replace("\\", "/")) == first_def

    if not profiles:
        warnings.append("Tidak ada entri [Profile*] yang valid di profiles.ini.")
    return profiles, warnings


def calculate_dir_size(
    root: Path,
    include_cache: bool = True,
    cancel: threading.Event | None = None,
) -> tuple[int, int]:
    """Hitung total byte file (lstat, tanpa mengikuti symlink).

    Mengembalikan (total_bytes, unreadable_count).
    """
    total = 0
    unreadable = 0
    if cancel is not None and cancel.is_set():
        return 0, 0

    def on_error(_exc: OSError) -> None:
        nonlocal unreadable
        unreadable += 1

    for dirpath, dirnames, filenames in os.walk(root, onerror=on_error, followlinks=False):
        if cancel is not None and cancel.is_set():
            return total, unreadable
        dp = Path(dirpath)
        try:
            rel_dir = dp.relative_to(root)
        except ValueError:
            rel_dir = Path()
        kept_dirs: list[str] = []
        for d in dirnames:
            full = dp / d
            rel_parts = (*rel_dir.parts, d) if rel_dir.parts else (d,)
            if not include_cache and is_cache_dir(rel_parts):
                continue
            try:
                if full.is_symlink():
                    # Symlink ke direktori dihitung sebagai link (kecil), tidak diikuti
                    total += full.lstat().st_size
                    continue
            except OSError:
                unreadable += 1
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for fn in filenames:
            rel_parts = (*rel_dir.parts, fn) if rel_dir.parts else (fn,)
            if is_lock_file(rel_parts):
                continue
            try:
                total += (dp / fn).lstat().st_size
            except OSError:
                unreadable += 1
    return total, unreadable


def locked_profile_names(
    installation: FirefoxInstallation, profiles: list[ProfileInfo]
) -> list[str]:
    names: list[str] = []
    for p in profiles:
        if not p.exists or p.abs_dir is None:
            continue
        for lock_name in ("lock", ".parentlock", "parent.lock"):
            try:
                if os.path.lexists(p.abs_dir / lock_name):
                    names.append(p.name)
                    break
            except OSError:
                continue
    return names


class FirefoxRunState(str, Enum):
    RUNNING = "running"
    NOT_RUNNING = "not_running"
    UNKNOWN = "unknown"


@dataclass
class FirefoxProcessStatus:
    state: FirefoxRunState
    detail: str = ""
    can_control_host: bool = False


def _host_command_prefix() -> list[str] | None:
    if Path("/.flatpak-info").is_file():
        spawn = shutil.which("flatpak-spawn") or (
            "/usr/bin/flatpak-spawn" if Path("/usr/bin/flatpak-spawn").exists() else None
        )
        if spawn:
            return [spawn, "--host"]
        return None
    return []


def check_firefox_running(timeout: float = 3.0) -> FirefoxProcessStatus:
    """Deteksi proses Firefox di host (native maupun Flatpak) secara best-effort."""
    prefix = _host_command_prefix()
    if prefix is None:
        return FirefoxProcessStatus(
            FirefoxRunState.UNKNOWN,
            "Akses proses host tidak tersedia di dalam sandbox.",
            can_control_host=False,
        )
    cmd = [
        *prefix,
        "sh",
        "-c",
        "pgrep -x firefox >/dev/null 2>&1 || pgrep -x firefox-bin >/dev/null 2>&1 || "
        "pgrep -x firefox-esr >/dev/null 2>&1",
    ]
    try:
        proc = subprocess.run(cmd, timeout=timeout, capture_output=True)
        if proc.returncode == 0:
            return FirefoxProcessStatus(
                FirefoxRunState.RUNNING,
                "Proses Mozilla Firefox terdeteksi sedang berjalan.",
                can_control_host=True,
            )
        if proc.returncode == 1:
            return FirefoxProcessStatus(
                FirefoxRunState.NOT_RUNNING,
                "Firefox tidak sedang berjalan.",
                can_control_host=True,
            )
        return FirefoxProcessStatus(
            FirefoxRunState.UNKNOWN,
            "Tidak dapat memeriksa proses host (izin sandbox mungkin dibatasi).",
            can_control_host=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return FirefoxProcessStatus(
            FirefoxRunState.UNKNOWN, str(exc), can_control_host=False
        )


def close_firefox_gracefully(max_wait: float = 8.0) -> tuple[bool, str]:
    """Kirim SIGTERM (penutupan aman agar SQLite/sessionstore tersimpan), tunggu hingga keluar.

    Tidak pernah mengirim SIGKILL secara otomatis demi mencegah korupsi database.
    """
    prefix = _host_command_prefix()
    if prefix is None:
        return False, "Tidak dapat mengirim perintah tutup dari dalam sandbox. Tutup Firefox secara manual."

    # 1) SIGTERM ke proses native; 2) minta instance Flatpak berhenti dengan aman (flatpak kill = SIGTERM)
    script = (
        "pkill -TERM -x firefox 2>/dev/null; "
        "pkill -TERM -x firefox-bin 2>/dev/null; "
        "pkill -TERM -x firefox-esr 2>/dev/null; "
        "if command -v flatpak >/dev/null 2>&1; then "
        "  flatpak kill org.mozilla.firefox 2>/dev/null; "
        "fi; true"
    )
    try:
        subprocess.run([*prefix, "sh", "-c", script], timeout=4.0, capture_output=True)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"Gagal mengirim sinyal tutup: {exc}"

    deadline = time.monotonic() + max_wait
    while time.monotonic() < deadline:
        status = check_firefox_running()
        if status.state == FirefoxRunState.NOT_RUNNING:
            return True, "Mozilla Firefox berhasil ditutup dengan aman."
        time.sleep(0.4)

    status = check_firefox_running()
    if status.state == FirefoxRunState.NOT_RUNNING:
        return True, "Mozilla Firefox berhasil ditutup dengan aman."
    return (
        False,
        "Firefox belum menutup semua prosesnya. Simpan pekerjaan Anda lalu tutup jendela Firefox secara manual.",
    )


def ensure_safe_target_relative(raw_path: str, is_relative: bool) -> str:
    """Ubah Path dari INI menjadi path relatif POSIX yang aman di bawah folder firefox.

    - Path relatif valid dipertahankan (mis. 'Profiles/abc' atau 'abc').
    - Path absolut (IsRelative=0) atau path tidak aman ('../x') dinormalisasi ke
      'Profiles/<nama-folder>' agar arsip/portabilitas selalu aman.
    """
    if is_relative and is_safe_relative_path(raw_path):
        return normalize_ini_path(raw_path)
    cleaned = raw_path.replace("\\", "/").rstrip("/")
    base = posix_basename(cleaned) or "profile"
    safe_base = sanitize_folder_name(base)
    return f"Profiles/{safe_base}"


def posix_basename(p: str) -> str:
    return p.rsplit("/", 1)[-1] if "/" in p else p


def sanitize_folder_name(name: str) -> str:
    """Bersihkan nama folder dari karakter kontrol / pemisah path berbahaya."""
    cleaned = "".join(ch if (ch.isprintable() and ch not in "/\\:*?\"<>|") else "_" for ch in name)
    cleaned = cleaned.strip().strip(".")
    if cleaned in ("", "..", "."):
        return "profile"
    return cleaned[:120]
