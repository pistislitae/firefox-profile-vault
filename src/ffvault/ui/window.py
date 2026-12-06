"""Jendela utama & kontroler navigasi/asinkron Firefox Profile Vault."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import threading
import traceback

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from ffvault import APP_NAME  # noqa: E402
from ffvault.detector import (  # noqa: E402
    FirefoxProcessStatus,
    FirefoxRunState,
    calculate_dir_size,
    check_firefox_running,
    close_firefox_gracefully,
    default_installation,
    detect_installations,
    load_profiles,
)
from ffvault.errors import OperationCancelled, VaultError  # noqa: E402
from ffvault.models import (  # noqa: E402
    FirefoxInstallation,
    InstallKind,
    OperationResult,
    ProfileInfo,
    ProgressUpdate,
)
from ffvault.ui.backup_page import BackupPage  # noqa: E402
from ffvault.ui.home import HomePage  # noqa: E402
from ffvault.ui.io_helpers import (  # noqa: E402
    confirm_firefox_closed as _confirm_ff_closed,
    pick_folder,
)
from ffvault.ui.restore_page import RestorePage  # noqa: E402
from ffvault.ui.widgets import (  # noqa: E402
    ProgressDialog,
    ResultDialog,
    esc,
    make_scroll_clamp,
    run_in_thread,
    show_error,
)


class VaultWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application) -> None:
        super().__init__(application=app, title=APP_NAME)
        self.set_default_size(920, 740)
        self.set_size_request(640, 480)

        self.installations: list[FirefoxInstallation] = []
        self.current_install: FirefoxInstallation | None = None
        self.current_profiles: list[ProfileInfo] = []
        self.proc_status = FirefoxProcessStatus(FirefoxRunState.UNKNOWN)
        self._custom_install: FirefoxInstallation | None = None
        self._scan_gen = 0
        self._size_gen = 0
        self._restore_page: RestorePage | None = None
        self._busy = False

        self.toast_overlay = Adw.ToastOverlay()
        self.nav = Adw.NavigationView()
        self.toast_overlay.set_child(self.nav)
        self.set_content(self.toast_overlay)

        self.home_page = HomePage(self)
        self.nav.add(self.home_page)
        self.nav.connect("popped", self._on_popped)

        self._install_actions()
        GLib.idle_add(self._initial_load)

    # ------------------------------------------------------------------ setup
    def _install_actions(self) -> None:
        for name, cb in (
            ("refresh", lambda *_a: self.refresh_source(reset_installations=True)),
            ("backup", lambda *_a: self.open_backup()),
            ("restore", lambda *_a: self.open_restore()),
            ("guide", lambda *_a: self.show_guide()),
        ):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self.add_action(act)

    def create_primary_menu(self) -> Gtk.MenuButton:
        menu = Gio.Menu()
        sec1 = Gio.Menu()
        sec1.append("Backup Profil", "win.backup")
        sec1.append("Restore Profil", "win.restore")
        sec1.append("Deteksi Ulang", "win.refresh")
        menu.append_section(None, sec1)

        sec2 = Gio.Menu()
        sec2.append("Panduan Penggunaan", "win.guide")
        sec2.append(f"Tentang {APP_NAME}", "app.about")
        menu.append_section(None, sec2)

        btn = Gtk.MenuButton(icon_name="open-menu-symbolic")
        btn.set_menu_model(menu)
        btn.set_primary(True)
        btn.set_tooltip_text("Menu Utama")
        return btn

    def _initial_load(self) -> bool:
        self.refresh_source(reset_installations=True)
        return False

    def show_toast(self, message: str, timeout: int = 4) -> None:
        self.toast_overlay.add_toast(Adw.Toast.new(message))

    # ------------------------------------------------------------- detection
    def refresh_source(self, reset_installations: bool = True) -> None:
        self._scan_gen += 1
        gen = self._scan_gen
        prev_root = self.current_install.root if self.current_install else None

        def work():
            installs = detect_installations()
            if self._custom_install is not None and all(
                i.root != self._custom_install.root for i in installs
            ):
                installs.append(self._custom_install)

            chosen: FirefoxInstallation | None = None
            if prev_root is not None:
                chosen = next((i for i in installs if i.root == prev_root), None)
            if chosen is None:
                chosen = default_installation(installs)

            profiles: list[ProfileInfo] = []
            warnings: list[str] = []
            if chosen is not None:
                profiles, warnings = load_profiles(chosen)
            proc = check_firefox_running()
            return installs, chosen, profiles, warnings, proc

        def done(bundle) -> None:
            if gen != self._scan_gen:
                return
            installs, chosen, profiles, warnings, proc = bundle
            self.installations = installs
            self.current_install = chosen
            self.current_profiles = profiles
            self.proc_status = proc

            self.home_page.set_installations(installs, chosen)
            self.home_page.set_profiles(chosen, profiles, warnings)
            self.home_page.set_process_status(proc)
            if self._restore_page is not None:
                self._restore_page.set_installations(installs, chosen)
            self._start_home_size_scan(profiles, gen)

        def err(exc: Exception) -> None:
            if gen == self._scan_gen:
                show_error(self, "Gagal Mendeteksi Profil", str(exc), traceback.format_exc())

        run_in_thread(work, done, err)

    def _start_home_size_scan(self, profiles: list[ProfileInfo], scan_gen: int) -> None:
        self._size_gen += 1
        gen = self._size_gen
        cancel = threading.Event()
        self._home_size_cancel = cancel

        def work() -> None:
            for p in profiles:
                if cancel.is_set() or gen != self._size_gen or scan_gen != self._scan_gen:
                    return
                if not p.exists or p.abs_dir is None:
                    continue
                size, unread = calculate_dir_size(p.abs_dir, False, cancel)
                p.size_bytes = size
                p.unreadable_files = unread
                if gen == self._size_gen:
                    GLib.idle_add(self._notify_sizes, profiles, gen)

        run_in_thread(work)

    def _notify_sizes(self, profiles: list[ProfileInfo], gen: int) -> bool:
        if gen == self._size_gen and profiles is self.current_profiles:
            self.home_page.refresh_size_labels(profiles)
        return False

    def select_installation(self, install: FirefoxInstallation) -> None:
        self._scan_gen += 1
        gen = self._scan_gen
        self.current_install = install
        self.home_page.set_profiles(install, [], ["Membaca profiles.ini..."])
        self.home_page.btn_backup.set_sensitive(False)

        def work():
            profiles, warnings = load_profiles(install)
            return profiles, warnings

        def done(res) -> None:
            if gen != self._scan_gen:
                return
            profiles, warnings = res
            self.current_profiles = profiles
            self.home_page.set_profiles(install, profiles, warnings)
            if self._restore_page is not None:
                self._restore_page.set_installations(self.installations, install)
            self._start_home_size_scan(profiles, gen)

        run_in_thread(work, done, lambda e: show_error(self, "Gagal Membaca Profil", str(e)))

    def choose_custom_installation(self) -> None:
        initial = Path.home() / ".mozilla"

        def _picked(folder: Path) -> None:
            target_dir = folder
            if (folder / "firefox" / "profiles.ini").is_file() and not (
                folder / "profiles.ini"
            ).exists():
                target_dir = folder / "firefox"
            inst = FirefoxInstallation(InstallKind.CUSTOM, target_dir)
            self._custom_install = inst
            self.refresh_source(reset_installations=True)
            # Pastikan instalasi kustom langsung dipilih
            self.select_installation(inst)

        pick_folder(
            self, initial if initial.is_dir() else Path.home(), _picked
        )

    def close_firefox_clicked(self) -> None:
        self.home_page.banner.set_button_label("Menutup...")

        def done(res: tuple[bool, str]) -> None:
            ok, msg = res
            self.refresh_source()
            if ok:
                self.show_toast(msg)
            else:
                show_error(self, "Firefox Belum Tertutup", msg)

        run_in_thread(
            close_firefox_gracefully,
            done,
            lambda e: show_error(self, "Gagal Menutup Firefox", str(e)),
        )

    # ------------------------------------------------------------ navigation
    def open_backup(self) -> None:
        if self._busy:
            return
        if self.current_install is None or not any(
            p.exists for p in self.current_profiles
        ):
            self.show_toast("Tidak ada profil valid untuk di-backup pada sumber ini.")
            return
        page = BackupPage(self, self.current_install, self.current_profiles)
        self.nav.push(page)

    def open_restore(self) -> None:
        if self._busy:
            return
        if self._restore_page is None:
            self._restore_page = RestorePage(self)
        self._restore_page.set_installations(self.installations, self.current_install)
        if self.nav.get_visible_page() is self._restore_page:
            self._restore_page.on_shown()
            return
        self.nav.push(self._restore_page)
        self._restore_page.on_shown()

    def _on_popped(self, _nav: Adw.NavigationView, page: Adw.NavigationPage) -> None:
        cancel_cb = getattr(page, "cancel_background", None)
        if callable(cancel_cb):
            cancel_cb()
        if self.nav.get_visible_page() is self.home_page:
            self.refresh_source()

    def confirm_firefox_closed(
        self,
        *,
        is_running: bool,
        locked_names: list[str],
        can_control_host: bool,
        operation_label: str,
        on_proceed: Callable[[], None],
    ) -> None:
        _confirm_ff_closed(
            self,
            is_running=is_running,
            locked_names=locked_names,
            can_control_host=can_control_host,
            operation_label=operation_label,
            on_proceed=on_proceed,
            on_refresh=self.refresh_source,
        )

    # ------------------------------------------------------------- execution
    def run_operation(
        self,
        *,
        title: str,
        worker: Callable[[Callable[[ProgressUpdate], None], threading.Event], OperationResult],
        result_heading: str,
        result_description: str,
        open_target: Callable[[OperationResult], Path | None],
        open_is_file: bool,
        after_done: Callable[[OperationResult], None] | None = None,
    ) -> None:
        if self._busy:
            return
        self._busy = True
        cancel = threading.Event()
        dlg = ProgressDialog(title, on_cancel=cancel.set)
        state = {"open": True}
        dlg.present(self)

        def progress_cb(upd: ProgressUpdate) -> None:
            GLib.idle_add(_update_dlg_if_open, dlg, state, upd)

        def work() -> OperationResult:
            return worker(progress_cb, cancel)

        def done(res: OperationResult) -> None:
            self._busy = False
            state["open"] = False
            dlg.finish_and_close()
            if after_done is not None:
                after_done(res)
            ResultDialog(
                success=True,
                heading=result_heading,
                description=result_description,
                result=res,
                open_target=open_target(res),
                open_is_file=open_is_file,
            ).present(self)

        def err(exc: Exception) -> None:
            self._busy = False
            state["open"] = False
            dlg.finish_and_close()
            self.refresh_source()
            if isinstance(exc, OperationCancelled):
                self.show_toast("Operasi dibatalkan. File sementara telah dibersihkan.")
            elif isinstance(exc, VaultError):
                show_error(self, "Operasi Tidak Dapat Diselesaikan", exc.message, exc.detail)
            else:
                show_error(
                    self,
                    "Kesalahan Tak Terduga",
                    str(exc) or type(exc).__name__,
                    traceback.format_exc(),
                )

        run_in_thread(work, done, err)

    # ----------------------------------------------------------------- guide
    def show_guide(self) -> None:
        dlg = Adw.Dialog(title="Panduan Penggunaan")
        dlg.set_content_width(600)
        dlg.set_content_height(580)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        for m in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{m}")(16)

        g1 = Adw.PreferencesGroup(title="Cara Backup Profil")
        for txt in (
            "1. Di Beranda, pastikan 'Instalasi Terdeteksi' menunjuk ke Firefox yang benar (Native, Flatpak, atau Snap).",
            "2. Klik 'Backup Profil'. Gunakan tombol 'Pilih Semua' atau centang profil tertentu saja.",
            "3. Tentukan 'Profil Default di Backup', lalu pilih lokasi penyimpanan .tar.gz (default: folder Downloads).",
            "4. Klik 'Mulai Backup'. File arsip ditulis secara atomik sehingga tidak akan rusak setengah jadi.",
        ):
            r = Adw.ActionRow(title=esc(txt))
            r.set_title_lines(4)
            g1.add(r)
        box.append(g1)

        g2 = Adw.PreferencesGroup(title="Cara Restore (termasuk pindah distro)")
        for txt in (
            "1. Salin file .tar.gz ke komputer/distro tujuan, lalu klik 'Restore Profil'.",
            "2. Aplikasi otomatis menemukan backup terbaru di Downloads, atau klik 'Pilih File...'.",
            "3. Centang profil yang ingin dipulihkan, pilih Instalasi Tujuan, mode Ganti/Gabung, dan profil Default.",
            "4. Biarkan 'Cadangan Keamanan Otomatis' aktif. Klik 'Mulai Restore' dan konfirmasi.",
            "5. Buka Firefox — profil default pilihan Anda langsung aktif pada Native maupun Flatpak.",
        ):
            r = Adw.ActionRow(title=esc(txt))
            r.set_title_lines(4)
            g2.add(r)
        box.append(g2)

        toolbar.set_content(make_scroll_clamp(box, max_size=600))
        dlg.set_child(toolbar)
        dlg.present(self)


def _update_dlg_if_open(
    dlg: ProgressDialog, state: dict, upd: ProgressUpdate
) -> bool:
    if state["open"]:
        dlg.update_progress(upd)
    return False
