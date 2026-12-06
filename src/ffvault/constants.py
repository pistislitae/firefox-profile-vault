"""Konstanta filter file profil Firefox."""

# Direktori cache murni di root profil — aman dibuat ulang oleh Firefox.
ROOT_CACHE_DIRS: frozenset[str] = frozenset(
    {
        "cache2",
        "startupCache",
        "shader-cache",
        "thumbnails",
        "OfflineCache",
        "jumpListCache",
    }
)

# File lock lintas platform: lock/.parentlock (Linux/macOS), parent.lock (Windows).
LOCK_FILES: frozenset[str] = frozenset({"lock", ".parentlock", "parent.lock"})

# File penanda versi terakhir; dihapus opsional saat restore agar tidak memicu
# dialog "downgrade" saat berpindah distro / channel / Flatpak <-> Native.
COMPAT_FILE = "compatibility.ini"


def is_cache_dir(rel_parts: tuple[str, ...]) -> bool:
    """True bila rel_parts (relatif terhadap root profil) adalah direktori cache.

    Hanya mengecualikan cache di lokasi yang dikenal agar tidak menghapus folder
    situs di dalam IndexedDB/storage yang kebetulan bernama 'cache2'.
    """
    if not rel_parts:
        return False
    if len(rel_parts) == 1 and rel_parts[0] in ROOT_CACHE_DIRS:
        return True
    # DOM Cache API: storage/default/<origin>/cache (bisa ratusan MB)
    if (
        len(rel_parts) == 4
        and rel_parts[0] == "storage"
        and rel_parts[1] in ("default", "temporary")
        and rel_parts[3] == "cache"
    ):
        return True
    return False


def is_lock_file(rel_parts: tuple[str, ...]) -> bool:
    return len(rel_parts) == 1 and rel_parts[0] in LOCK_FILES
