"""Mesin Backup & Restore transaksional untuk profil Mozilla Firefox."""

from __future__ import annotations

import os
from pathlib import Path
import posixpath
import shutil
import tempfile
import threading
import time

from ffvault.archive import (
    ProgressCb,
    check_cancel,
    extract_selected_to_staging,
    inspect_archive,
    write_backup_archive,
)
from ffvault.detector import ensure_safe_target_relative, load_profiles
from ffvault.errors import OperationCancelled, VaultError
from ffvault.models import (
    BackupOptions,
    BackupProfilePlan,
    FirefoxInstallation,
    OperationResult,
    ProfileInfo,
    ProgressUpdate,
    RestoreMode,
    RestoreOptions,
)
from ffvault.mozini import MozillaIni, is_safe_relative_path, normalize_ini_path
from ffvault.utils import downloads_dir, timestamp_slug, unique_path


class ProfileEntry:
    """Satu entri profil untuk profiles.ini."""

    def __init__(
        self, name: str, path: str, is_relative: bool = True, is_default: bool = False
    ) -> None:
        self.name = name
        self.path = path
        self.is_relative = is_relative
        self.is_default = is_default


def collect_install_hashes(root: Path) -> list[str]:
    hashes: list[str] = []
    for filename in ("profiles.ini", "installs.ini"):
        p = root / filename
        if p.is_file():
            try:
                ini = MozillaIni.read(p)
                for h in ini.install_hashes():
                    if h not in hashes:
                        hashes.append(h)
            except OSError:
                continue
    return hashes


def build_profiles_ini(entries: list[ProfileEntry], install_hashes: list[str]) -> str:
    """Bangun profiles.ini bersih dengan Default=1 tunggal & pemetaan seluruh [Install*]."""
    ini = MozillaIni()
    gen = ini.get_or_add_section("General")
    gen.set("StartWithLastProfile", "1")
    gen.set("Version", "2")

    default_entry = next((e for e in entries if e.is_default), entries[0] if entries else None)
    for idx, entry in enumerate(entries):
        sec = ini.get_or_add_section(f"Profile{idx}")
        sec.set("Name", entry.name)
        sec.set("IsRelative", "1" if entry.is_relative else "0")
        sec.set("Path", entry.path)
        if entry is default_entry:
            sec.set("Default", "1")

    if default_entry is not None and default_entry.is_relative:
        for h in install_hashes:
            sec = ini.get_or_add_section(f"Install{h}")
            sec.set("Default", default_entry.path)
            sec.set("Locked", "1")

    return ini.dumps()


def build_installs_ini(
    install_hashes: list[str], default_entry: ProfileEntry | None
) -> str | None:
    """Bangun installs.ini agar Firefox (native/Flatpak/Snap) langsung memakai profil default."""
    if not install_hashes or default_entry is None or not default_entry.is_relative:
        return None
    ini = MozillaIni()
    for h in install_hashes:
        sec = ini.get_or_add_section(h)
        sec.set("Default", default_entry.path)
        sec.set("Locked", "1")
    return ini.dumps()


def _path_conflicts(rel: str, used: set[str]) -> bool:
    for u in used:
        if rel == u or rel.startswith(u + "/") or u.startswith(rel + "/"):
            return True
    return False


def _dedupe_rel_path(rel: str, used: set[str]) -> str:
    if not _path_conflicts(rel, used):
        return rel
    parent, _, base = rel.rpartition("/")
    counter = 2
    while True:
        new_base = f"{base}-{counter}"
        cand = f"{parent}/{new_base}" if parent else new_base
        if not _path_conflicts(cand, used):
            return cand
        counter += 1


def make_backup_plan(
    profiles: list[ProfileInfo], default_profile_path: str | None
) -> list[BackupProfilePlan]:
    """Petakan profil sumber ke path relatif aman & unik di dalam arsip."""
    if not profiles:
        raise VaultError("Pilih minimal satu profil untuk di-backup.")

    used_rel: set[str] = set()
    seen_sources: set[str] = set()
    plan: list[BackupProfilePlan] = []

    norm_def = normalize_ini_path(default_profile_path) if default_profile_path else None
    default_assigned = False

    for p in profiles:
        if not p.exists or p.abs_dir is None or not p.abs_dir.is_dir():
            raise VaultError(
                f"Folder profil '{p.name}' tidak ditemukan atau tidak dapat diakses.",
                detail=str(p.abs_dir),
            )
        try:
            src_key = str(p.abs_dir.resolve())
        except OSError:
            src_key = str(p.abs_dir.absolute())
        if src_key in seen_sources:
            raise VaultError(f"Profil '{p.name}' menunjuk ke folder yang sama dengan profil lain.")
        seen_sources.add(src_key)

        rel = ensure_safe_target_relative(p.path, p.is_relative)
        rel = _dedupe_rel_path(rel, used_rel)
        used_rel.add(rel)

        is_def = False
        if not default_assigned:
            if norm_def is not None:
                is_def = normalize_ini_path(p.path.replace("\\", "/")) == norm_def
            else:
                is_def = p.is_default
            if is_def:
                default_assigned = True

        plan.append(
            BackupProfilePlan(
                name=p.name,
                rel_path=rel,
                source_dir=p.abs_dir,
                original_path=p.path,
                is_default=is_def,
            )
        )

    if not default_assigned:
        plan[0].is_default = True
    return plan


def run_backup(
    options: BackupOptions,
    progress_cb: ProgressCb | None = None,
    cancel: threading.Event | None = None,
) -> OperationResult:
    check_cancel(cancel)
    plan = make_backup_plan(options.profiles, options.default_profile_path)
    install_hashes = (
        collect_install_hashes(options.installation.root)
        if options.include_installs_ini
        else []
    )
    entries = [ProfileEntry(p.name, p.rel_path, True, p.is_default) for p in plan]
    default_entry = next((e for e in entries if e.is_default), entries[0])
    profiles_ini_text = build_profiles_ini(entries, install_hashes)
    installs_ini_text = build_installs_ini(install_hashes, default_entry)
    return write_backup_archive(
        options=options,
        plan=plan,
        profiles_ini_text=profiles_ini_text,
        installs_ini_text=installs_ini_text,
        progress_cb=progress_cb,
        cancel=cancel,
    )


def _unique_merge_rel(target_root: Path, desired_rel: str, reserved: set[str]) -> str:
    """Cari nama folder baru yang belum ada di disk maupun di reserved (untuk mode Gabung)."""
    def available(rel: str) -> bool:
        return rel not in reserved and not os.path.lexists(target_root / rel)

    if available(desired_rel):
        return desired_rel

    parent, _, base = desired_rel.rpartition("/")
    prefix_dir = parent if parent else "Profiles"
    for counter in range(1, 1000):
        suffix = "-restored" if counter == 1 else f"-restored-{counter}"
        cand = f"{prefix_dir}/{base}{suffix}"
        if available(cand):
            return cand
    raise VaultError(f"Tidak dapat menemukan nama folder kosong untuk '{desired_rel}'.")


def _read_bytes_if_exists(path: Path) -> bytes | None:
    try:
        return path.read_bytes() if path.is_file() else None
    except OSError as exc:
        raise VaultError(f"Tidak dapat membaca {path.name} pada instalasi tujuan.", str(exc)) from exc


def _restore_bytes_atomic(path: Path, data: bytes | None) -> None:
    if data is None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        return
    tmp = path.with_name(path.name + ".ffvault-rollback")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def run_restore(
    options: RestoreOptions,
    progress_cb: ProgressCb | None = None,
    cancel: threading.Event | None = None,
) -> OperationResult:
    """Pulihkan profil dari arsip secara aman & transaksional.

    Tahapan:
    1. Validasi arsip & profil terpilih.
    2. (Opsional) Cadangan keamanan penuh dari profil tujuan saat ini.
    3. Ekstrak profil terpilih ke folder staging di dalam partisi tujuan.
    4. Commit: karantina folder bertabrakan (mode Ganti), pindahkan staging secara atomik,
       lalu tulis profiles.ini & installs.ini baru. Rollback otomatis jika ada kegagalan.
    """
    if not options.profiles:
        raise VaultError("Pilih minimal satu profil dari arsip untuk dipulihkan.")

    def report(frac: float | None, msg: str, detail: str = "") -> None:
        if progress_cb is not None:
            progress_cb(ProgressUpdate(frac, msg, detail))

    warnings: list[str] = []
    report(None, "Memvalidasi arsip backup...", options.archive_file.name)
    inspection = inspect_archive(options.archive_file, cancel)

    valid_prefixes = {p.archive_prefix for p in inspection.profiles if p.exists}
    for p in options.profiles:
        if p.archive_prefix not in valid_prefixes:
            raise VaultError(f"Profil '{p.name}' tidak memiliki folder yang valid di dalam arsip.")

    target_root = options.target.root
    if target_root.exists() and not target_root.is_dir():
        raise VaultError(
            f"Lokasi tujuan bukan sebuah direktori: {target_root}"
        )
    try:
        target_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise VaultError(
            "Tidak dapat membuat/mengakses folder profil Firefox tujuan. Periksa izin folder.",
            detail=f"{target_root}\n{exc}",
        ) from exc

    profiles_ini_path = target_root / "profiles.ini"
    installs_ini_path = target_root / "installs.ini"
    old_profiles_bytes = _read_bytes_if_exists(profiles_ini_path)
    old_installs_bytes = _read_bytes_if_exists(installs_ini_path)

    existing_profiles: list[ProfileInfo] = []
    if old_profiles_bytes is not None:
        existing_profiles, _ = load_profiles(options.target)

    target_hashes = collect_install_hashes(target_root)
    all_hashes = list(target_hashes)
    for h in inspection.install_hashes:
        if h not in all_hashes:
            all_hashes.append(h)

    # --- Tahap 2: Cadangan keamanan otomatis ---
    safety_file: Path | None = None
    restorable_existing = [p for p in existing_profiles if p.exists and p.abs_dir is not None]
    if options.safety_backup and restorable_existing:
        check_cancel(cancel)
        dl_dir = downloads_dir()
        default_safety = unique_path(
            dl_dir / f"firefox-pre-restore-{timestamp_slug()}.tar.gz"
        )
        safety_target = options.safety_backup_file or default_safety
        current_default = next((p.path for p in restorable_existing if p.is_default), None)
        safety_opts = BackupOptions(
            installation=options.target,
            profiles=restorable_existing,
            default_profile_path=current_default,
            output_file=safety_target,
            include_cache=False,
            compression_level=6,
            title="Cadangan keamanan",
        )

        def safety_progress(upd: ProgressUpdate) -> None:
            scaled = (upd.fraction * 0.35) if upd.fraction is not None else None
            report(scaled, upd.message, upd.detail)

        safety_res = run_backup(safety_opts, progress_cb=safety_progress, cancel=cancel)
        safety_file = safety_res.output_file
        warnings.extend(safety_res.warnings)
        check_cancel(cancel)

    # --- Rencanakan path tujuan untuk setiap profil yang dipilih ---
    rel_path_map: dict[str, str] = {}
    reserved: set[str] = set()
    if options.mode == RestoreMode.MERGE:
        for ep in existing_profiles:
            if ep.is_relative:
                rel = ensure_safe_target_relative(ep.path, True)
                reserved.add(rel)

    collisions_to_quarantine: list[str] = []
    for p in options.profiles:
        desired = ensure_safe_target_relative(p.path, True)
        if options.mode == RestoreMode.MERGE:
            assigned = _unique_merge_rel(target_root, desired, reserved)
        else:
            assigned = _dedupe_rel_path(desired, reserved)
        reserved.add(assigned)
        rel_path_map[p.archive_prefix] = assigned
        if os.path.lexists(target_root / assigned):
            collisions_to_quarantine.append(assigned)

    # --- Tahap 3: Ekstrak ke staging di filesystem yang sama ---
    staging_root: Path | None = None
    moves: list[tuple[Path, Path]] = []  # (sumber_saat_dipindah, tujuan) -> rollback dibalik
    inis_written = False
    quarantine_dir: Path | None = None

    try:
        staging_root = Path(tempfile.mkdtemp(prefix=".ffvault-staging-", dir=target_root))
        base_frac = 0.35 if safety_file is not None else 0.0
        span_frac = 0.55 if safety_file is not None else 0.90

        def extract_progress(upd: ProgressUpdate) -> None:
            frac = base_frac + (upd.fraction * span_frac) if upd.fraction is not None else None
            report(frac, upd.message, upd.detail)

        extract_warnings = extract_selected_to_staging(
            inspection=inspection,
            selected=options.profiles,
            rel_path_map=rel_path_map,
            staging_root=staging_root,
            clean_locks_and_compat=options.clean_locks_and_compat,
            progress_cb=extract_progress,
            cancel=cancel,
        )
        warnings.extend(extract_warnings)
        check_cancel(cancel)

        # --- Tahap 4: Commit transaksional ---
        report(0.93, "Menerapkan profil & memperbarui konfigurasi...", "")
        if collisions_to_quarantine:
            qdir = target_root / f"OldProfiles-{timestamp_slug()}"
            counter = 2
            while qdir.exists():
                qdir = target_root / f"OldProfiles-{timestamp_slug()}-{counter}"
                counter += 1
            quarantine_dir = qdir

        restored_entries: list[ProfileEntry] = []
        chosen_default_rel: str | None = None
        chosen_default_name: str = ""
        norm_wanted_def = (
            normalize_ini_path(options.default_archive_path)
            if options.default_archive_path
            else None
        )

        for p in options.profiles:
            check_cancel(cancel)
            assigned = rel_path_map[p.archive_prefix]
            staged_src = staging_root / assigned
            final_dest = target_root / assigned

            if not staged_src.is_dir():
                raise VaultError(f"Hasil ekstraksi profil '{p.name}' tidak ditemukan di staging.")

            final_dest.parent.mkdir(parents=True, exist_ok=True)
            if os.path.lexists(final_dest):
                assert quarantine_dir is not None
                quar_dest = quarantine_dir / assigned
                quar_dest.parent.mkdir(parents=True, exist_ok=True)
                os.rename(final_dest, quar_dest)
                moves.append((quar_dest, final_dest))

            os.rename(staged_src, final_dest)
            moves.append((final_dest, staged_src))

            is_def = False
            if norm_wanted_def is not None:
                is_def = normalize_ini_path(p.path) == norm_wanted_def
            elif len(restored_entries) == 0:
                is_def = True

            entry = ProfileEntry(p.name, assigned, True, is_def)
            restored_entries.append(entry)
            if is_def:
                chosen_default_rel = assigned
                chosen_default_name = p.name

        if restored_entries and not any(e.is_default for e in restored_entries):
            if norm_wanted_def is not None or options.mode == RestoreMode.REPLACE:
                restored_entries[0].is_default = True
                chosen_default_rel = restored_entries[0].path
                chosen_default_name = restored_entries[0].name

        # Susun daftar entri akhir
        final_entries: list[ProfileEntry] = []
        default_entry: ProfileEntry | None = None

        if options.mode == RestoreMode.REPLACE:
            final_entries = restored_entries
            default_entry = next((e for e in final_entries if e.is_default), final_entries[0])
            default_entry.is_default = True
            chosen_default_name = default_entry.name
        else:
            # MERGE: pertahankan profil lama yang foldernya masih ada
            kept_existing: list[ProfileEntry] = []
            for ep in existing_profiles:
                if not ep.exists:
                    continue
                if ep.is_relative:
                    path_val = ensure_safe_target_relative(ep.path, True)
                else:
                    path_val = ep.path
                kept_existing.append(ProfileEntry(ep.name, path_val, ep.is_relative, ep.is_default))

            if norm_wanted_def is not None:
                # Default baru diarahkan ke profil hasil restore
                for e in kept_existing:
                    e.is_default = False
                final_entries = kept_existing + restored_entries
                default_entry = next(
                    (e for e in restored_entries if e.is_default), restored_entries[0]
                )
                default_entry.is_default = True
                chosen_default_name = default_entry.name
            else:
                # Pertahankan default lama bila masih ada; jika tidak, pakai profil pertama
                old_def = next((e for e in kept_existing if e.is_default), None)
                if old_def is None and kept_existing:
                    old_def = kept_existing[0]
                    old_def.is_default = True
                if old_def is not None:
                    for e in restored_entries:
                        e.is_default = False
                    default_entry = old_def
                    chosen_default_name = old_def.name
                else:
                    default_entry = next(
                        (e for e in restored_entries if e.is_default), restored_entries[0]
                    )
                    default_entry.is_default = True
                    chosen_default_name = default_entry.name
                final_entries = kept_existing + restored_entries

        check_cancel(cancel)
        new_profiles_ini = MozillaIni.parse(build_profiles_ini(final_entries, all_hashes))
        new_profiles_ini.write_atomic(profiles_ini_path)

        new_installs_text = build_installs_ini(all_hashes, default_entry)
        if new_installs_text is not None:
            MozillaIni.parse(new_installs_text).write_atomic(installs_ini_path)
        elif old_installs_bytes is not None:
            # Default berupa path absolut: hapus installs.ini lama agar tidak menunjuk path usang
            installs_ini_path.unlink(missing_ok=True)
        inis_written = True

        total_restored_bytes = sum(max(0, p.size_bytes) for p in options.profiles)

        if options.mode == RestoreMode.REPLACE and existing_profiles:
            kept_on_disk = [
                ep.path
                for ep in existing_profiles
                if ep.exists
                and ep.is_relative
                and ensure_safe_target_relative(ep.path, True)
                not in {e.path for e in final_entries}
            ]
            if kept_on_disk:
                warnings.append(
                    f"{len(kept_on_disk)} folder profil lama yang tidak dipilih tetap tersimpan "
                    "di disk (tidak dihapus), namun tidak lagi tercantum sebagai profil aktif."
                )

        report(1.0, "Restore selesai.", chosen_default_name)
        return OperationResult(
            profile_count=len(options.profiles),
            default_name=chosen_default_name,
            total_bytes=total_restored_bytes,
            output_file=options.archive_file,
            safety_backup_file=safety_file,
            target_root=target_root,
            quarantine_dir=quarantine_dir,
            warnings=warnings,
        )

    except Exception as exc:
        # Rollback berurutan terbalik
        if inis_written or profiles_ini_path.exists() or installs_ini_path.exists():
            try:
                _restore_bytes_atomic(profiles_ini_path, old_profiles_bytes)
                _restore_bytes_atomic(installs_ini_path, old_installs_bytes)
            except OSError:
                pass
        for src, dst in reversed(moves):
            try:
                if os.path.lexists(src):
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    if os.path.lexists(dst):
                        if dst.is_dir() and not dst.is_symlink():
                            shutil.rmtree(dst, ignore_errors=True)
                        else:
                            dst.unlink(missing_ok=True)
                    os.rename(src, dst)
            except OSError:
                pass
        if quarantine_dir is not None and quarantine_dir.exists():
            # Hapus folder karantina hanya jika kosong setelah rollback
            try:
                for root, dirs, _files in os.walk(quarantine_dir, topdown=False):
                    for d in dirs:
                        try:
                            os.rmdir(Path(root) / d)
                        except OSError:
                            pass
                os.rmdir(quarantine_dir)
            except OSError:
                pass

        if isinstance(exc, (VaultError, OperationCancelled)):
            raise
        raise VaultError(
            "Terjadi kesalahan saat menerapkan restore. Perubahan telah dikembalikan "
            "ke kondisi semula.",
            detail=f"{type(exc).__name__}: {exc}",
        ) from exc
    finally:
        if staging_root is not None:
            shutil.rmtree(staging_root, ignore_errors=True)
