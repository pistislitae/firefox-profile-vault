"""Pembacaan, validasi keamanan, penulisan atomik, dan ekstraksi streaming arsip tar."""

from __future__ import annotations

from collections.abc import Callable
import errno
import io
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import shutil
import stat
import tarfile
import threading
import time

from ffvault import APP_VERSION
from ffvault.constants import COMPAT_FILE, is_lock_file
from ffvault.detector import collect_default_paths, ensure_safe_target_relative
from ffvault.errors import (
    ArchiveValidationError,
    DiskSpaceError,
    OperationCancelled,
    VaultError,
)
from ffvault.models import (
    ArchiveInspection,
    BackupOptions,
    BackupProfilePlan,
    OperationResult,
    ProfileInfo,
    ProgressUpdate,
    manifest_dict,
)
from ffvault.mozini import MozillaIni, normalize_ini_path
from ffvault.utils import format_bytes, iso_now

ProgressCb = Callable[[ProgressUpdate], None]
MIN_FREE_MARGIN = 24 * 1024 * 1024  # 24 MB ruang napas agar tidak menyentuh 0 byte


def check_cancel(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise OperationCancelled()


def _norm_member_name(name: str) -> str:
    """Normalisasi nama member tar; tolak path traversal SEBELUM normpath."""
    if not name:
        raise ArchiveValidationError("Arsip mengandung entri dengan nama kosong.")
    replaced = name.replace("\\", "/")
    if replaced.startswith("/") or re.match(r"^[A-Za-z]:", replaced):
        raise ArchiveValidationError(
            "Arsip tidak aman: mengandung path absolut.",
            detail=f"Entri: {name}",
        )
    parts = replaced.split("/")
    if ".." in parts:
        raise ArchiveValidationError(
            "Arsip tidak aman: mengandung path traversal ('..').",
            detail=f"Entri: {name}",
        )
    norm = posixpath.normpath(replaced)
    return "" if norm == "." else norm


def _read_member_bytes(tf: tarfile.TarFile, member: tarfile.TarInfo, limit: int = 8 * 1024 * 1024) -> bytes:
    if member.size > limit:
        raise ArchiveValidationError(
            "Metadata di dalam arsip terlalu besar untuk dibaca.",
            detail=f"{member.name} ({member.size} byte)",
        )
    fobj = tf.extractfile(member)
    if fobj is None:
        return b""
    with fobj:
        return fobj.read(limit + 1)


def _parse_ini_bytes(data: bytes) -> MozillaIni:
    try:
        return MozillaIni.parse(data.decode("utf-8-sig"))
    except UnicodeDecodeError:
        return MozillaIni.parse(data.decode("latin-1"))


def inspect_archive(
    archive_path: Path, cancel: threading.Event | None = None
) -> ArchiveInspection:
    """Validasi arsip & baca daftar profil beserta ukuran tiap profil (tanpa ekstraksi).

    Mendukung:
    - Arsip Firefox Profile Vault (firefox/profiles.ini + manifest.json)
    - Arsip dari backup-firefox-dynamic.sh (firefox/profiles.ini + folder profil)
    - Arsip isi folder firefox langsung (profiles.ini di root arsip)
    - Format tar.gz, tgz, tar, tar.xz, tar.bz2
    """
    if not archive_path.is_file():
        raise ArchiveValidationError(f"File arsip tidak ditemukan: {archive_path}")

    warnings: list[str] = []
    by_name: dict[str, tarfile.TarInfo] = {}
    total_uncompressed = 0

    try:
        with tarfile.open(archive_path, mode="r:*") as tf:
            for member in tf:
                check_cancel(cancel)
                norm = _norm_member_name(member.name)
                if not norm:
                    continue
                if member.isdev() or member.isfifo():
                    raise ArchiveValidationError(
                        "Arsip tidak aman: mengandung device node / FIFO.",
                        detail=member.name,
                    )
                by_name[norm] = member
                if member.isfile():
                    total_uncompressed += member.size

            profiles_ini_name: str | None = None
            root_prefix = ""
            if "firefox/profiles.ini" in by_name:
                profiles_ini_name = "firefox/profiles.ini"
                root_prefix = "firefox"
            elif "profiles.ini" in by_name:
                profiles_ini_name = "profiles.ini"
                root_prefix = ""
            else:
                # Fallback: <folder>/firefox/profiles.ini tepat satu tingkat di bawah root
                candidates = [
                    n
                    for n in by_name
                    if n.endswith("/firefox/profiles.ini") and n.count("/") == 2
                ]
                if len(candidates) == 1:
                    profiles_ini_name = candidates[0]
                    root_prefix = profiles_ini_name[: -len("/profiles.ini")]

            if profiles_ini_name is None:
                raise ArchiveValidationError(
                    "File ini bukan arsip backup profil Firefox yang valid "
                    "(profiles.ini tidak ditemukan di dalam arsip)."
                )

            ini = _parse_ini_bytes(_read_member_bytes(tf, by_name[profiles_ini_name]))

            installs_ini: MozillaIni | None = None
            installs_name = f"{root_prefix}/installs.ini" if root_prefix else "installs.ini"
            if installs_name in by_name:
                try:
                    installs_ini = _parse_ini_bytes(_read_member_bytes(tf, by_name[installs_name]))
                except VaultError as exc:
                    warnings.append(f"installs.ini di arsip dilewati: {exc.message}")

            # manifest.json berada di sebelah folder 'firefox' (root arsip) atau di dalam root_prefix
            manifest: dict = {}
            manifest_candidates = ["manifest.json"]
            if root_prefix:
                manifest_candidates.append(f"{root_prefix}/manifest.json")
            for mname in manifest_candidates:
                if mname in by_name:
                    try:
                        raw = _read_member_bytes(tf, by_name[mname])
                        loaded = json.loads(raw.decode("utf-8"))
                        if isinstance(loaded, dict):
                            manifest = loaded
                    except (ValueError, UnicodeDecodeError, VaultError):
                        warnings.append("manifest.json tidak valid; menggunakan profiles.ini sebagai acuan.")
                    break
    except VaultError:
        raise
    except (tarfile.TarError, EOFError, OSError, ValueError) as exc:
        raise ArchiveValidationError(
            "Arsip backup tidak dapat dibaca atau file rusak.",
            detail=f"{type(exc).__name__}: {exc}",
        ) from exc

    install_hashes = ini.install_hashes()
    if installs_ini is not None:
        for h in installs_ini.install_hashes():
            if h not in install_hashes:
                install_hashes.append(h)

    default_paths = collect_default_paths(ini, installs_ini)
    manifest_default = manifest.get("default_archive_path")
    if isinstance(manifest_default, str) and manifest_default:
        norm_md = normalize_ini_path(manifest_default)
        default_paths = [norm_md] + [p for p in default_paths if p != norm_md]

    manifest_profiles: dict[str, dict] = {}
    raw_m_profiles = manifest.get("profiles")
    if isinstance(raw_m_profiles, list):
        for item in raw_m_profiles:
            if isinstance(item, dict) and isinstance(item.get("archive_path"), str):
                manifest_profiles[normalize_ini_path(item["archive_path"])] = item

    profiles: list[ProfileInfo] = []
    all_names = list(by_name.keys())
    for idx, sec in enumerate(ini.profile_sections()):
        raw_path = sec.get("Path")
        if not raw_path:
            continue
        is_relative = (sec.get("IsRelative", "1") or "1").strip() != "0"
        name = sec.get("Name") or f"Profil {idx + 1}"

        # Kandidat lokasi folder profil di dalam arsip
        candidate_rels: list[str] = []
        if is_relative:
            cleaned = raw_path.replace("\\", "/")
            try:
                norm_rel = _norm_member_name(cleaned)
                if norm_rel:
                    candidate_rels.append(norm_rel)
            except ArchiveValidationError:
                pass
        safe_rel = ensure_safe_target_relative(raw_path, is_relative)
        if safe_rel not in candidate_rels:
            candidate_rels.append(safe_rel)

        chosen_rel: str | None = None
        chosen_prefix: str | None = None
        size = 0
        for cand_rel in candidate_rels:
            prefix = f"{root_prefix}/{cand_rel}" if root_prefix else cand_rel
            prefix_slash = prefix + "/"
            cand_size = 0
            found = False
            for n in all_names:
                if n == prefix:
                    found = True
                elif n.startswith(prefix_slash):
                    found = True
                    m = by_name[n]
                    if m.isfile():
                        cand_size += m.size
            if found:
                chosen_rel = cand_rel
                chosen_prefix = prefix
                size = cand_size
                break

        if chosen_rel is None or chosen_prefix is None:
            chosen_rel = safe_rel
            chosen_prefix = f"{root_prefix}/{safe_rel}" if root_prefix else safe_rel
            warnings.append(f"Folder profil '{name}' ({safe_rel}) tidak ditemukan di dalam arsip.")

        m_entry = manifest_profiles.get(normalize_ini_path(chosen_rel))
        if m_entry and isinstance(m_entry.get("name"), str) and m_entry["name"]:
            name = m_entry["name"]

        is_def = normalize_ini_path(chosen_rel) in default_paths or (
            normalize_ini_path(raw_path.replace("\\", "/")) in default_paths
        )

        profiles.append(
            ProfileInfo(
                name=name,
                path=chosen_rel,
                is_relative=True,
                section_name=sec.name,
                abs_dir=None,
                exists=(chosen_prefix is not None and size >= 0 and any(
                    n == chosen_prefix or n.startswith(chosen_prefix + "/") for n in all_names
                )),
                is_default=is_def,
                size_bytes=size,
                size_complete=True,
                archive_prefix=chosen_prefix,
            )
        )

    if default_paths:
        first = default_paths[0]
        matched = False
        for p in profiles:
            p.is_default = normalize_ini_path(p.path) == first
            matched = matched or p.is_default
        if not matched:
            for p in profiles:
                if sec_def_match(p, default_paths):
                    p.is_default = True

    if not profiles:
        raise ArchiveValidationError(
            "Arsip memiliki profiles.ini tetapi tidak berisi profil apa pun."
        )

    return ArchiveInspection(
        archive_file=archive_path,
        root_prefix=root_prefix,
        profiles=profiles,
        created_at=str(manifest.get("created_at") or ""),
        source_kind=str(manifest.get("source_kind") or ""),
        app_version=str(manifest.get("app_version") or ""),
        has_manifest=bool(manifest),
        total_uncompressed=total_uncompressed,
        install_hashes=install_hashes,
        warnings=warnings,
    )


def sec_def_match(p: ProfileInfo, default_paths: list[str]) -> bool:
    return p.is_default and normalize_ini_path(p.path) in default_paths


def _add_bytes_to_tar(tf: tarfile.TarFile, arcname: str, data: bytes, mtime: int) -> None:
    info = tarfile.TarInfo(name=arcname)
    info.size = len(data)
    info.mode = 0o600
    info.mtime = mtime
    tf.addfile(info, io.BytesIO(data))


def _ensure_dir_entries(tf: tarfile.TarFile, arcname: str, seen: set[str], mtime: int) -> None:
    parts = PurePosixPath(arcname).parts[:-1]
    accum = ""
    for part in parts:
        accum = part if not accum else f"{accum}/{part}"
        if accum not in seen:
            seen.add(accum)
            d = tarfile.TarInfo(name=accum)
            d.type = tarfile.DIRTYPE
            d.mode = 0o700
            d.mtime = mtime
            tf.addfile(d)


def write_backup_archive(
    options: BackupOptions,
    plan: list[BackupProfilePlan],
    profiles_ini_text: str,
    installs_ini_text: str | None,
    progress_cb: ProgressCb | None = None,
    cancel: threading.Event | None = None,
) -> OperationResult:
    """Tulis arsip backup secara atomik (via file .part lalu os.replace)."""
    if not plan:
        raise VaultError("Tidak ada profil yang dipilih untuk di-backup.")

    output_file = options.output_file
    try:
        output_file.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise VaultError(
            f"Tidak dapat membuat folder tujuan: {output_file.parent}",
            detail=str(exc),
        ) from exc

    def report(frac: float | None, msg: str, detail: str = "") -> None:
        if progress_cb is not None:
            progress_cb(ProgressUpdate(frac, msg, detail))

    report(None, "Menghitung ukuran profil...", "")
    check_cancel(cancel)

    # Kumpulkan daftar file terlebih dahulu agar progress bar akurat & ruang disk bisa dicek
    file_entries: list[tuple[Path, str, int]] = []
    total_bytes = 0
    warnings: list[str] = []
    mtime = int(time.time())

    for item in plan:
        check_cancel(cancel)
        src_root = item.source_dir
        if not src_root.is_dir():
            raise VaultError(
                f"Folder profil '{item.name}' tidak ditemukan: {src_root}"
            )
        base_arc = f"firefox/{item.rel_path}"
        profile_unreadable = 0

        def on_err(_e: OSError) -> None:
            nonlocal profile_unreadable
            profile_unreadable += 1

        for dirpath, dirnames, filenames in os.walk(src_root, onerror=on_err, followlinks=False):
            check_cancel(cancel)
            dp = Path(dirpath)
            rel_dir = dp.relative_to(src_root)
            kept: list[str] = []
            for d in sorted(dirnames):
                check_cancel(cancel)
                full = dp / d
                rel_parts = (*rel_dir.parts, d) if rel_dir.parts else (d,)
                if not options.include_cache:
                    from ffvault.constants import is_cache_dir

                    if is_cache_dir(rel_parts):
                        continue
                arc_sub = "/".join((item.rel_path, *rel_parts)) if rel_dir.parts else item.rel_path
                arc_d = f"firefox/{arc_sub}/{d}"
                try:
                    st = full.lstat()
                    if stat.S_ISLNK(st.st_mode) or stat.S_ISDIR(st.st_mode):
                        file_entries.append((full, arc_d, 0))
                except OSError:
                    profile_unreadable += 1
                    continue
                kept.append(d)
            dirnames[:] = kept

            for fn in sorted(filenames):
                rel_parts = (*rel_dir.parts, fn) if rel_dir.parts else (fn,)
                if is_lock_file(rel_parts):
                    continue
                full = dp / fn
                arc_sub = "/".join((item.rel_path, *rel_parts)) if rel_dir.parts else item.rel_path
                arc_f = f"firefox/{arc_sub}/{fn}"
                try:
                    st = full.lstat()
                    if stat.S_ISREG(st.st_mode):
                        sz = st.st_size
                    elif stat.S_ISLNK(st.st_mode):
                        sz = 0
                    else:
                        # Abaikan socket / FIFO / device agar arsip tetap bersih & restorable
                        continue
                    file_entries.append((full, arc_f, sz))
                    total_bytes += sz
                except OSError:
                    profile_unreadable += 1

        if profile_unreadable:
            warnings.append(
                f"{profile_unreadable} file pada profil '{item.name}' tidak dapat diakses dan dilewati."
            )

    try:
        free_bytes = shutil.disk_usage(output_file.parent).free
    except OSError:
        free_bytes = total_bytes + MIN_FREE_MARGIN

    if free_bytes < MIN_FREE_MARGIN or free_bytes < int(total_bytes * 0.30):
        raise DiskSpaceError(
            "Ruang disk di lokasi penyimpanan kemungkinan tidak cukup untuk membuat backup.",
            detail=(
                f"Perkiraan ukuran data: {format_bytes(total_bytes)}\n"
                f"Ruang kosong tersedia: {format_bytes(free_bytes)}\n"
                f"Lokasi: {output_file.parent}"
            ),
        )

    default_rel = next((p.rel_path for p in plan if p.is_default), plan[0].rel_path)
    manifest = manifest_dict(
        created_at=iso_now(),
        app_version=APP_VERSION,
        source_kind=options.installation.kind.value,
        include_cache=options.include_cache,
        default_archive_path=default_rel,
        profiles=[
            {
                "name": p.name,
                "archive_path": p.rel_path,
                "original_path": p.original_path,
                "was_default": p.is_default,
            }
            for p in plan
        ],
    )

    part_file = output_file.with_name(output_file.name + ".part")
    processed_bytes = 0
    processed_files = 0
    total_files = len(file_entries)
    last_report = 0.0
    seen_dirs: set[str] = {"firefox"}

    ff_dir_info = tarfile.TarInfo(name="firefox")

    try:
        with open(part_file, "wb") as raw_out:
            with tarfile.open(
                fileobj=raw_out,
                mode="w:gz",
                compresslevel=max(1, min(9, options.compression_level)),
                format=tarfile.PAX_FORMAT,
                dereference=False,
            ) as tf:
                ff_dir_info.type = tarfile.DIRTYPE
                ff_dir_info.mode = 0o700
                ff_dir_info.mtime = mtime
                tf.addfile(ff_dir_info)

                _add_bytes_to_tar(
                    tf,
                    "manifest.json",
                    json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
                    mtime,
                )
                _add_bytes_to_tar(tf, "firefox/profiles.ini", profiles_ini_text.encode("utf-8"), mtime)
                if installs_ini_text and options.include_installs_ini:
                    _add_bytes_to_tar(
                        tf, "firefox/installs.ini", installs_ini_text.encode("utf-8"), mtime
                    )

                current_profile = plan[0].name
                for src, arcname, sz in file_entries:
                    check_cancel(cancel)
                    # Nama profil aktif dari arcname
                    _ensure_dir_entries(tf, arcname, seen_dirs, mtime)
                    try:
                        tf.add(src, arcname=arcname, recursive=False)
                    except FileNotFoundError:
                        warnings.append(f"File berubah/hilang saat backup dan dilewati: {src.name}")
                        continue
                    processed_bytes += sz
                    processed_files += 1
                    now = time.monotonic()
                    if now - last_report >= 0.12 or processed_files == total_files:
                        last_report = now
                        frac = (processed_bytes / total_bytes) if total_bytes > 0 else (
                            processed_files / max(1, total_files)
                        )
                        for p in plan:
                            if f"firefox/{p.rel_path}/" in arcname or arcname.endswith(p.rel_path):
                                current_profile = p.name
                                break
                        report(
                            min(0.999, frac),
                            f"{options.title}: {current_profile}",
                            f"{format_bytes(processed_bytes)} / {format_bytes(total_bytes)} "
                            f"({processed_files}/{total_files} entri)",
                        )
            raw_out.flush()
            os.fsync(raw_out.fileno())

        check_cancel(cancel)
        os.replace(part_file, output_file)
    except OperationCancelled:
        _unlink_quiet(part_file)
        raise
    except OSError as exc:
        _unlink_quiet(part_file)
        if exc.errno == errno.ENOSPC:
            raise DiskSpaceError(
                "Ruang disk penuh saat menulis arsip backup. File parsial sudah dibersihkan.",
                detail=str(exc),
            ) from exc
        raise VaultError(
            "Gagal menulis file backup. Pastikan folder tujuan dapat ditulis.",
            detail=f"{type(exc).__name__}: {exc}",
        ) from exc
    except Exception:
        _unlink_quiet(part_file)
        raise

    default_name = next((p.name for p in plan if p.is_default), plan[0].name)
    try:
        written_size = output_file.stat().st_size
    except OSError:
        written_size = total_bytes

    report(1.0, f"{options.title} selesai.", output_file.name)
    return OperationResult(
        profile_count=len(plan),
        default_name=default_name,
        total_bytes=written_size,
        output_file=output_file,
        warnings=warnings,
    )


def _unlink_quiet(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def extract_selected_to_staging(
    inspection: ArchiveInspection,
    selected: list[ProfileInfo],
    rel_path_map: dict[str, str],
    staging_root: Path,
    clean_locks_and_compat: bool,
    progress_cb: ProgressCb | None = None,
    cancel: threading.Event | None = None,
) -> list[str]:
    """Ekstrak hanya profil terpilih ke staging_root dalam SATU lintasan streaming.

    rel_path_map memetakan profile.archive_prefix -> path relatif tujuan di bawah firefox root.
    Seluruh member divalidasi ulang terhadap path traversal & symlink keluar root profil.
    """
    warnings: list[str] = []
    prefix_to_profile = {p.archive_prefix: p for p in selected}
    # Urutkan prefix terpanjang dulu agar prefix bersarang tidak salah cocok
    sorted_prefixes = sorted(prefix_to_profile.keys(), key=len, reverse=True)
    target_bytes = sum(max(0, p.size_bytes) for p in selected)

    try:
        free_bytes = shutil.disk_usage(staging_root).free
    except OSError:
        free_bytes = target_bytes + MIN_FREE_MARGIN
    if free_bytes < target_bytes + MIN_FREE_MARGIN:
        raise DiskSpaceError(
            "Ruang disk pada partisi profil Firefox tidak cukup untuk mengekstrak backup.",
            detail=(
                f"Dibutuhkan minimal: {format_bytes(target_bytes + MIN_FREE_MARGIN)}\n"
                f"Tersedia: {format_bytes(free_bytes)}\n"
                f"Lokasi: {staging_root}"
            ),
        )

    processed = 0
    last_report = 0.0
    staging_resolved = staging_root.resolve()

    # Siapkan direktori root tiap profil di staging
    dest_roots: dict[str, Path] = {}
    for p in selected:
        dest = staging_root / rel_path_map[p.archive_prefix]
        dest.mkdir(parents=True, exist_ok=True)
        dest_roots[p.archive_prefix] = dest

    def report(frac: float, name: str) -> None:
        if progress_cb is not None:
            progress_cb(
                ProgressUpdate(
                    min(0.999, frac),
                    f"Mengekstrak: {name}",
                    f"{format_bytes(processed)} / {format_bytes(target_bytes)}",
                )
            )

    report(0.0, selected[0].name)

    try:
        with tarfile.open(inspection.archive_file, mode="r|*") as tf:
            for member in tf:
                check_cancel(cancel)
                norm = _norm_member_name(member.name)
                if not norm:
                    continue
                if member.isdev() or member.isfifo():
                    raise ArchiveValidationError(
                        "Arsip tidak aman: mengandung device node / FIFO.", detail=member.name
                    )

                matched_prefix: str | None = None
                for pref in sorted_prefixes:
                    if norm == pref or norm.startswith(pref + "/"):
                        matched_prefix = pref
                        break
                if matched_prefix is None:
                    continue

                prof = prefix_to_profile[matched_prefix]
                prof_root = dest_roots[matched_prefix]
                sub = norm[len(matched_prefix) :].lstrip("/")
                sub_parts = tuple(PurePosixPath(sub).parts) if sub else ()

                if is_lock_file(sub_parts):
                    continue
                if clean_locks_and_compat and sub_parts == (COMPAT_FILE,):
                    continue

                dest = prof_root if not sub_parts else prof_root.joinpath(*sub_parts)
                if not _is_within(dest.resolve(), staging_resolved):
                    raise ArchiveValidationError(
                        "Entri arsip mencoba menulis di luar direktori tujuan.",
                        detail=member.name,
                    )

                if not sub_parts:
                    continue

                if member.isdir():
                    dest.mkdir(parents=True, exist_ok=True)
                    _chmod_best_effort(dest, (member.mode & 0o777) | 0o700)
                elif member.isfile():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    src = tf.extractfile(member)
                    if src is None:
                        continue
                    with src, open(dest, "wb") as out:
                        while True:
                            check_cancel(cancel)
                            chunk = src.read(256 * 1024)
                            if not chunk:
                                break
                            out.write(chunk)
                    _chmod_best_effort(dest, (member.mode & 0o777) | 0o600)
                    processed += member.size
                elif member.issym():
                    # Hanya izinkan symlink relatif yang tetap berada di dalam root profil
                    if _is_safe_internal_symlink(sub_parts[:-1], member.linkname):
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        if os.path.lexists(dest):
                            _unlink_quiet(dest)
                        os.symlink(member.linkname, dest)
                    else:
                        warnings.append(
                            f"Symlink eksternal dilewati demi keamanan: {prof.name}/{sub}"
                        )
                elif member.islnk():
                    # Hardlink: salin dari target di dalam profil yang sama bila sudah terekstrak
                    link_norm = _norm_member_name(member.linkname)
                    if link_norm.startswith(matched_prefix + "/"):
                        rel_src = link_norm[len(matched_prefix) + 1 :]
                        src_path = prof_root / rel_src
                        if src_path.is_file() and not src_path.is_symlink():
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            os.link(src_path, dest)
                            processed += member.size

                now = time.monotonic()
                if now - last_report >= 0.12:
                    last_report = now
                    frac = (processed / target_bytes) if target_bytes > 0 else 0.5
                    report(frac, prof.name)

    except VaultError:
        raise
    except (tarfile.TarError, EOFError) as exc:
        raise ArchiveValidationError(
            "Arsip rusak saat diekstrak. Tidak ada perubahan yang diterapkan ke profil aktif.",
            detail=f"{type(exc).__name__}: {exc}",
        ) from exc
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            raise DiskSpaceError(
                "Ruang disk penuh saat ekstraksi. Perubahan dibatalkan.",
                detail=str(exc),
            ) from exc
        raise VaultError(
            "Terjadi kesalahan I/O saat mengekstrak profil.",
            detail=f"{type(exc).__name__}: {exc}",
        ) from exc

    report(1.0, selected[-1].name)
    return warnings


def _is_safe_internal_symlink(parent_parts: tuple[str, ...], linkname: str) -> bool:
    """Pastikan target symlink tidak absolut dan tidak keluar dari root profil via '..'."""
    if not linkname:
        return False
    link = linkname.replace("\\", "/")
    if link.startswith("/") or re.match(r"^[A-Za-z]:", link):
        return False
    stack = list(parent_parts)
    for part in link.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not stack:
                return False
            stack.pop()
        else:
            stack.append(part)
    return True


def _chmod_best_effort(path: Path, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass
