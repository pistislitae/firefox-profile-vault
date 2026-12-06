"""Helper dialog file (portal-friendly) dan konfirmasi keamanan sebelum operasi."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from ffvault.detector import close_firefox_gracefully  # noqa: E402
from ffvault.ui.widgets import run_in_thread, show_error  # noqa: E402


def _is_dismissed(err: GLib.Error) -> bool:
    try:
        return err.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED)
    except Exception:
        return "dismissed" in str(err).lower()


def _archive_filters() -> Gio.ListStore:
    store = Gio.ListStore.new(Gtk.FileFilter)
    f_arch = Gtk.FileFilter()
    f_arch.set_name("Arsip Backup Firefox (*.tar.gz, *.tgz, *.tar)")
    f_arch.add_pattern("*.tar.gz")
    f_arch.add_pattern("*.tgz")
    f_arch.add_pattern("*.tar")
    f_arch.add_mime_type("application/gzip")
    f_arch.add_mime_type("application/x-tar")
    store.append(f_arch)

    f_all = Gtk.FileFilter()
    f_all.set_name("Semua File")
    f_all.add_pattern("*")
    store.append(f_all)
    return store


def pick_archive_open(
    parent: Gtk.Window, initial_dir: Path | None, callback: Callable[[Path], None]
) -> None:
    dlg = Gtk.FileDialog.new()
    dlg.set_title("Pilih Arsip Backup Profil Firefox")
    filters = _archive_filters()
    dlg.set_filters(filters)
    dlg.set_default_filter(filters.get_item(0))
    if initial_dir is not None and initial_dir.is_dir():
        dlg.set_initial_folder(Gio.File.new_for_path(str(initial_dir)))

    def _done(dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            gfile = dialog.open_finish(result)
        except GLib.Error as err:
            if not _is_dismissed(err):
                show_error(parent, "Gagal Membuka Dialog File", str(err))
            return
        if gfile is not None and gfile.get_path():
            callback(Path(gfile.get_path()))

    dlg.open(parent, None, _done)


def pick_archive_save(
    parent: Gtk.Window, initial_file: Path, callback: Callable[[Path], None]
) -> None:
    dlg = Gtk.FileDialog.new()
    dlg.set_title("Simpan Arsip Backup Profil")
    filters = _archive_filters()
    dlg.set_filters(filters)
    dlg.set_default_filter(filters.get_item(0))
    if initial_file.parent.is_dir():
        dlg.set_initial_folder(Gio.File.new_for_path(str(initial_file.parent)))
    dlg.set_initial_name(initial_file.name)

    def _done(dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            gfile = dialog.save_finish(result)
        except GLib.Error as err:
            if not _is_dismissed(err):
                show_error(parent, "Gagal Membuka Dialog Simpan", str(err))
            return
        if gfile is not None and gfile.get_path():
            p = Path(gfile.get_path())
            if not p.name.endswith((".tar.gz", ".tgz", ".tar")):
                p = p.with_name(p.name + ".tar.gz")
            callback(p)

    dlg.save(parent, None, _done)


def pick_folder(
    parent: Gtk.Window, initial_dir: Path | None, callback: Callable[[Path], None]
) -> None:
    dlg = Gtk.FileDialog.new()
    dlg.set_title("Pilih Folder Profil Firefox (berisi profiles.ini)")
    if initial_dir is not None and initial_dir.is_dir():
        dlg.set_initial_folder(Gio.File.new_for_path(str(initial_dir)))

    def _done(dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            gfile = dialog.select_folder_finish(result)
        except GLib.Error as err:
            if not _is_dismissed(err):
                show_error(parent, "Gagal Memilih Folder", str(err))
            return
        if gfile is not None and gfile.get_path():
            callback(Path(gfile.get_path()))

    dlg.select_folder(parent, None, _done)


def confirm_firefox_closed(
    parent: Gtk.Window,
    *,
    is_running: bool,
    locked_names: list[str],
    can_control_host: bool,
    operation_label: str,
    on_proceed: Callable[[], None],
    on_refresh: Callable[[], None],
) -> None:
    """Jika Firefox berjalan / ada file lock, minta konfirmasi sebelum lanjut."""
    if not is_running and not locked_names:
        on_proceed()
        return

    if is_running:
        body = (
            "Mozilla Firefox terdeteksi sedang berjalan. Melakukan "
            f"{operation_label} saat Firefox terbuka berisiko membuat database "
            "bookmark/password tidak konsisten atau menimpa perubahan.\n\n"
            "Disarankan menutup Firefox terlebih dahulu (penutupan aman / SIGTERM)."
        )
    else:
        body = (
            "File lock ditemukan pada profil: "
            + ", ".join(locked_names[:5])
            + ".\n\nIni bisa berarti Firefox masih berjalan, atau lock sisa "
            "mati listrik/crash. File lock tidak ikut di-backup dan otomatis "
            "dibersihkan saat restore."
        )

    dlg = Adw.AlertDialog.new("Firefox Sedang Berjalan?" if is_running else "File Lock Terdeteksi", body)
    dlg.add_response("cancel", "Batalkan")
    if is_running and can_control_host:
        dlg.add_response("close", "Tutup Firefox & Lanjut")
        dlg.set_response_appearance("close", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("close")
    dlg.add_response("force", "Tetap Lanjutkan")
    dlg.set_response_appearance("force", Adw.ResponseAppearance.DESTRUCTIVE)
    if not (is_running and can_control_host):
        dlg.set_default_response("cancel")
    dlg.set_close_response("cancel")

    def _resp(_d: Adw.AlertDialog, response: str) -> None:
        if response == "force":
            on_proceed()
        elif response == "close":
            busy = Adw.AlertDialog.new("Menutup Firefox...", "Mengirim sinyal tutup aman dan menunggu proses selesai.")
            busy.add_response("wait", "Mohon tunggu...")
            busy.set_response_enabled("wait", False)
            busy.present(parent)

            def work() -> tuple[bool, str]:
                return close_firefox_gracefully()

            def done(res: tuple[bool, str]) -> None:
                busy.close()
                ok, msg = res
                on_refresh()
                if ok:
                    on_proceed()
                else:
                    show_error(parent, "Firefox Belum Tertutup", msg)

            def err(exc: Exception) -> None:
                busy.close()
                show_error(parent, "Gagal Menutup Firefox", str(exc))

            run_in_thread(work, done, err)

    dlg.connect("response", _resp)
    dlg.present(parent)


def confirm_restore(
    parent: Gtk.Window,
    *,
    target_path: Path,
    is_merge: bool,
    count: int,
    default_name: str,
    has_existing: bool,
    safety_enabled: bool,
    on_confirm: Callable[[], None],
) -> None:
    mode_txt = (
        "Menggabungkan dengan profil yang sudah ada (profil lama tetap dipertahankan)."
        if is_merge
        else "Mengganti daftar profil aktif agar sesuai dengan pilihan dari arsip."
    )
    safety_txt = (
        "Cadangan keamanan otomatis akan dibuat sebelum perubahan diterapkan."
        if (safety_enabled and has_existing)
        else "Folder tujuan kosong / cadangan keamanan tidak diperlukan."
        if not has_existing
        else "PERHATIAN: Cadangan keamanan otomatis DIMATIKAN."
    )
    body = (
        f"Target : {target_path}\n"
        f"Jumlah : {count} profil dari arsip\n"
        f"Default: {default_name}\n\n"
        f"Mode   : {mode_txt}\n"
        f"{safety_txt}"
    )
    dlg = Adw.AlertDialog.new("Konfirmasi Restore Profil", body)
    dlg.add_response("cancel", "Periksa Lagi")
    dlg.add_response("ok", "Mulai Restore")
    dlg.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
    dlg.set_default_response("ok")
    dlg.set_close_response("cancel")

    def _resp(_d: Adw.AlertDialog, response: str) -> None:
        if response == "ok":
            on_confirm()

    dlg.connect("response", _resp)
    dlg.present(parent)
