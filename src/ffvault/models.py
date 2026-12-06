"""Model data untuk instalasi Firefox, profil, opsi backup/restore, dan hasil operasi."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class InstallKind(str, Enum):
    NATIVE = "native"
    FLATPAK = "flatpak"
    SNAP = "snap"
    XDG = "xdg"
    CUSTOM = "custom"


KIND_LABELS: dict[InstallKind, str] = {
    InstallKind.NATIVE: "Firefox Native (Distro)",
    InstallKind.FLATPAK: "Firefox Flatpak (Flathub)",
    InstallKind.SNAP: "Firefox Snap (Ubuntu/dll.)",
    InstallKind.XDG: "Firefox XDG Config",
    InstallKind.CUSTOM: "Folder Kustom",
}


@dataclass
class FirefoxInstallation:
    kind: InstallKind
    root: Path

    @property
    def label(self) -> str:
        return KIND_LABELS.get(self.kind, self.kind.value)

    @property
    def ini_path(self) -> Path:
        return self.root / "profiles.ini"

    @property
    def installs_ini_path(self) -> Path:
        return self.root / "installs.ini"

    @property
    def exists(self) -> bool:
        return self.root.is_dir()

    @property
    def has_ini(self) -> bool:
        return self.ini_path.is_file()


@dataclass
class ProfileInfo:
    name: str
    path: str
    is_relative: bool = True
    section_name: str = ""
    abs_dir: Path | None = None
    exists: bool = False
    is_default: bool = False
    size_bytes: int = -1
    size_complete: bool = False
    unreadable_files: int = 0
    # Prefix di dalam arsip tar, mis. "firefox/Profiles/abc.default"
    archive_prefix: str = ""


@dataclass
class ArchiveInspection:
    archive_file: Path
    root_prefix: str  # "firefox" atau "" bila profiles.ini di root arsip
    profiles: list[ProfileInfo] = field(default_factory=list)
    created_at: str = ""
    source_kind: str = ""
    app_version: str = ""
    has_manifest: bool = False
    total_uncompressed: int = 0
    install_hashes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class BackupProfilePlan:
    name: str
    rel_path: str  # path POSIX relatif terhadap folder 'firefox/' di dalam arsip
    source_dir: Path
    original_path: str
    is_default: bool = False


@dataclass
class BackupOptions:
    installation: FirefoxInstallation
    profiles: list[ProfileInfo]
    default_profile_path: str | None
    output_file: Path
    include_cache: bool = False
    compression_level: int = 6
    include_installs_ini: bool = True
    title: str = "Backup"


class RestoreMode(str, Enum):
    REPLACE = "replace"
    MERGE = "merge"


@dataclass
class RestoreOptions:
    archive_file: Path
    target: FirefoxInstallation
    profiles: list[ProfileInfo]  # profil terpilih dari arsip
    default_archive_path: str | None  # path relatif di arsip yg dijadikan default
    mode: RestoreMode = field(default_factory=lambda: RestoreMode.REPLACE)
    safety_backup: bool = True
    safety_backup_file: Path | None = None
    clean_locks_and_compat: bool = True


@dataclass
class OperationResult:
    profile_count: int = 0
    default_name: str = ""
    total_bytes: int = 0
    output_file: Path | None = None
    safety_backup_file: Path | None = None
    target_root: Path | None = None
    quarantine_dir: Path | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass
class ProgressUpdate:
    fraction: float | None  # None -> indeterminate (pulse)
    message: str
    detail: str = ""


def manifest_dict(
    *,
    created_at: str,
    app_version: str,
    source_kind: str,
    profiles: list[dict[str, Any]],
    default_archive_path: str | None,
    include_cache: bool,
) -> dict[str, Any]:
    from ffvault import APP_NAME, FORMAT_VERSION

    return {
        "format_version": FORMAT_VERSION,
        "app": APP_NAME,
        "app_version": app_version,
        "created_at": created_at,
        "source_kind": source_kind,
        "include_cache": include_cache,
        "default_archive_path": default_archive_path,
        "profiles": profiles,
    }
