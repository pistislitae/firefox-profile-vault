"""Halaman Restore: pilih arsip, profil di dalamnya, target instalasi, mode, dan default."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ffvault.archive import inspect_archive  # noqa: E402
from ffvault.detector import locked_profile_names  # noqa: E402
from ffvault.errors import VaultError  # noqa: E402
from ffvault.models import (  # noqa: E402
    ArchiveInspection,
    FirefoxInstallation,
    InstallKind,
    RestoreMode,
    RestoreOptions,
)
from ffvault.mozini import normalize_ini_path  # noqa: E402
from ffvault.ui.io_helpers import (  # noqa: E402
    confirm_restore,
    pick_archive_open,
    pick_folder,
)
from ffvault.ui.widgets import (  # noqa: E402
    ProfileSelectionGroup,
    build_bottom_bar,
    esc,
    make_scroll_clamp,
    run_in_thread,
    shorten_home,
    show_error,
)
from ffvault.utils import downloads_dir, format_bytes, format_iso_for_display  # noqa: E402

if TYPE_CHECKING:
    from ffvault.ui.window import VaultWindow

CUSTOM_SENTINEL = "Pilih / Buat Folder Lain..."


class RestorePage(Adw.NavigationPage):
    def __init__(self, win: "VaultWindow") -> None:
        super().__init__(title="Restore Profil")
        self.win = win
        self.inspection: ArchiveInspection | None = None
        self.archive_file: Path | None = None
        self._inspect_gen = 0
        self._default_guard = False
        self._target_guard = False
        self._targets: list[FirefoxInstallation] = []
        self._custom_target: FirefoxInstallation | None = None
        self._chosen_default_path: str | None = None
        self._keep_existing_default: bool = False

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_title_widget(
            Adw.WindowTitle(title="Restore Profil", subtitle="Pulihkan dari arsip .tar.gz")
        )
        toolbar.add_top_bar(header)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        for m in ("top", "bottom", "start", "end"):
            getattr(content, f"set_margin_{m}")(16)

        # 1. Arsip
        grp_arch = Adw.PreferencesGroup(
            title="1. Arsip Backup",
            description="Kompatibel dengan arsip aplikasi ini maupun backup-firefox-dynamic.sh.",
        )
        self.archive_row = Adw.ActionRow(
            title="File Arsip (.tar.gz)",
            subtitle="Mencari backup terbaru di folder Downloads...",
        )
        self.archive_row.add_prefix(Gtk.Image.new_from_icon_name("package-x-generic-symbolic"))
        browse_btn = Gtk.Button(label="Pilih File...")
        browse_btn.set_valign(Gtk.Align.CENTER)
        browse_btn.connect("clicked", self._browse_archive)
        self.archive_row.add_suffix(browse_btn)
        self.archive_row.set_activatable_widget(browse_btn)
        grp_arch.add(self.archive_row)

        self.meta_row = Adw.ActionRow(title="Informasi Arsip", subtitle="-")
        self.meta_row.set_visible(False)
        self.meta_row.add_prefix(Gtk.Image.new_from_icon_name("dialog-information-symbolic"))
        grp_arch.add(self.meta_row)
        content.append(grp_arch)

        # 2. Profil dalam arsip
        self.selection = ProfileSelectionGroup(
            title="2. Pilih Profil dari Arsip",
            empty_text="Pilih file arsip backup terlebih dahulu.",
            on_change=self._on_selection_change,
        )
        content.append(self.selection.widget)

        # 3. Tujuan & opsi
        grp_opts = Adw.PreferencesGroup(title="3. Tujuan &amp; Opsi Pemulihan")

        self.target_model = Gtk.StringList()
        self.target_combo = Adw.ComboRow(
            title="Instalasi Firefox Tujuan",
            subtitle="Lokasi tempat profil akan dipulihkan",
        )
        self.target_combo.set_model(self.target_model)
        self.target_combo.connect("notify::selected", self._on_target_changed)
        grp_opts.add(self.target_combo)

        self.mode_model = Gtk.StringList()
        self.mode_model.append("Ganti daftar profil aktif (sesuai pilihan)")
        self.mode_model.append("Gabungkan dengan profil yang sudah ada")
        self.mode_combo = Adw.ComboRow(title="Mode Pemulihan")
        self.mode_combo.set_model(self.mode_model)
        self.mode_combo.set_selected(0)
        self.mode_combo.connect("notify::selected", self._on_mode_changed)
        grp_opts.add(self.mode_combo)

        self.default_model = Gtk.StringList()
        self.default_combo = Adw.ComboRow(
            title="Profil Default Setelah Restore",
            subtitle="Profil yang akan dibuka otomatis oleh Firefox",
        )
        self.default_combo.set_model(self.default_model)
        self.default_combo.connect("notify::selected", self._on_default_changed)
        grp_opts.add(self.default_combo)

        self.safety_switch = Adw.SwitchRow(
            title="Cadangan Keamanan Otomatis",
            subtitle="Simpan kondisi tujuan saat ini ke .tar.gz sebelum menimpa",
        )
        self.safety_switch.set_active(True)
        grp_opts.add(self.safety_switch)

        self.clean_switch = Adw.SwitchRow(
            title="Bersihkan File Lock &amp; Penanda Versi",
            subtitle="Hapus lock &amp; compatibility.ini agar bebas error lintas versi/distro",
        )
        self.clean_switch.set_active(True)
        grp_opts.add(self.clean_switch)

        content.append(grp_opts)

        toolbar.set_content(make_scroll_clamp(content))

        bottom_bar, self.summary_label, self.run_btn = build_bottom_bar(
            "Mulai Restore", self._start_restore
        )
        toolbar.add_bottom_bar(bottom_bar)
        self.set_child(toolbar)

        self._on_mode_changed()
        self._on_selection_change()
        self.run_btn.set_sensitive(False)

    def on_shown(self) -> None:
        self.set_installations(self.win.installations, self.win.current_install)
        if self.inspection is None and self.archive_file is None:
            newest = self._find_latest_backup()
            if newest is not None:
                self.load_archive(newest)
            else:
                self.archive_row.set_subtitle(
                    "Klik 'Pilih File...' untuk memilih arsip .tar.gz"
                )

    @staticmethod
    def _find_latest_backup() -> Path | None:
        dl = downloads_dir()
        if not dl.is_dir():
            return None
        candidates: list[Path] = []
        try:
            for pattern in (
                "firefox-backup-*.tar.gz",
                "firefox-custom-backup-*.tar.gz",
                "firefox*backup*.tar.gz",
                "*firefox*.tar.gz",
            ):
                for p in dl.glob(pattern):
                    if p.is_file() and p not in candidates:
                        candidates.append(p)
        except OSError:
            return None
        if not candidates:
            return None
        candidates.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
        return candidates[0]

    def _browse_archive(self, _btn: Gtk.Button) -> None:
        initial = (
            self.archive_file.parent
            if self.archive_file is not None
            else downloads_dir()
        )
        pick_archive_open(self.win, initial, self.load_archive)

    def load_archive(self, path: Path) -> None:
        self._inspect_gen += 1
        gen = self._inspect_gen
        self.archive_file = path
        self.inspection = None
        self.archive_row.set_subtitle(esc(f"Memvalidasi {path.name}..."))
        self.meta_row.set_visible(False)
        self.selection.set_profiles([])
        self.run_btn.set_sensitive(False)
        self.summary_label.set_text("Membaca isi arsip backup...")

        def work() -> ArchiveInspection:
            return inspect_archive(path)

        def done(insp: ArchiveInspection) -> None:
            if gen != self._inspect_gen:
                return
            self.inspection = insp
            self.archive_row.set_subtitle(esc(path))
            src = insp.source_kind or "arsip standar"
            created = (
                format_iso_for_display(insp.created_at)
                if insp.created_at
                else "tidak tercatat (arsip legacy)"
            )
            self.meta_row.set_subtitle(
                esc(f"Dibuat: {created}  •  Sumber: {src}  •  Total: {format_bytes(insp.total_uncompressed)}")
            )
            self.meta_row.set_visible(True)
            self._chosen_default_path = None
            self.selection.set_profiles(insp.profiles)
            self.set_installations(self.win.installations, self.win.current_install)
            self._on_selection_change()

        def err(exc: Exception) -> None:
            if gen != self._inspect_gen:
                return
            self.inspection = None
            self.archive_row.set_subtitle(esc(f"Gagal membaca: {path.name}"))
            self.summary_label.set_text("Arsip tidak valid. Pilih file backup yang benar.")
            self.run_btn.set_sensitive(False)
            if isinstance(exc, VaultError):
                show_error(self.win, "Arsip Tidak Dapat Digunakan", exc.message, exc.detail)
            else:
                show_error(self.win, "Kesalahan Membaca Arsip", str(exc))

        run_in_thread(work, done, err)

    def set_installations(
        self,
        installs: list[FirefoxInstallation],
        current: FirefoxInstallation | None,
    ) -> None:
        prev_root = self.get_target().root if self.get_target() is not None else None

        items: list[FirefoxInstallation] = list(installs)
        if not items:
            # Mesin baru: siapkan target default ~/.mozilla/firefox walau folder belum ada
            items.append(
                FirefoxInstallation(InstallKind.NATIVE, Path.home() / ".mozilla" / "firefox")
            )
        if self._custom_target is not None and all(
            i.root != self._custom_target.root for i in items
        ):
            items.append(self._custom_target)

        self._targets = items
        self._target_guard = True
        while self.target_model.get_n_items() > 0:
            self.target_model.remove(self.target_model.get_n_items() - 1)

        preferred_root: Path | None = None
        if self.inspection is not None and self.inspection.source_kind:
            for i in items:
                if i.kind.value == self.inspection.source_kind:
                    preferred_root = i.root
                    break
        if preferred_root is None and prev_root is not None:
            if any(i.root == prev_root for i in items):
                preferred_root = prev_root
        if preferred_root is None and current is not None:
            if any(i.root == current.root for i in items):
                preferred_root = current.root

        sel_idx = 0
        for idx, inst in enumerate(items):
            suffix = "" if inst.has_ini else "  (folder baru / belum ada profiles.ini)"
            self.target_model.append(f"{inst.label}  —  {shorten_home(inst.root)}{suffix}")
            if preferred_root is not None and inst.root == preferred_root:
                sel_idx = idx

        self.target_model.append(CUSTOM_SENTINEL)
        self.target_combo.set_selected(sel_idx)
        self._target_guard = False
        self.run_btn.set_sensitive(
            bool(self.selection.selected_profiles()) and self.get_target() is not None
        )
        self._update_bottom_summary()

    def get_target(self) -> FirefoxInstallation | None:
        idx = self.target_combo.get_selected()
        if 0 <= idx < len(self._targets):
            return self._targets[idx]
        return None

    def _on_target_changed(self, _combo: Adw.ComboRow, _pspec) -> None:
        if self._target_guard:
            return
        idx = self.target_combo.get_selected()
        if idx == len(self._targets):  # sentinel "Pilih / Buat Folder Lain..."
            initial = Path.home() / ".mozilla"

            def _picked(folder: Path) -> None:
                # Jika pengguna memilih folder induk yang berisi 'firefox/profiles.ini', arahkan otomatis
                target_dir = folder
                if (folder / "firefox" / "profiles.ini").is_file() and not (
                    folder / "profiles.ini"
                ).exists():
                    target_dir = folder / "firefox"
                self._custom_target = FirefoxInstallation(InstallKind.CUSTOM, target_dir)
                self.set_installations(self.win.installations, self._custom_target)

            # Kembalikan sementara ke item valid agar combo tidak tertahan di sentinel bila batal
            self._target_guard = True
            self.target_combo.set_selected(0)
            self._target_guard = False
            pick_folder(self.win, initial if initial.is_dir() else Path.home(), _picked)
        self._update_bottom_summary()

    def _on_mode_changed(self, *_args) -> None:
        is_merge = self.mode_combo.get_selected() == 1
        self.mode_combo.set_subtitle(
            "Profil lama dipertahankan; nama folder yang bentrok otomatis diberi akhiran -restored."
            if is_merge
            else "Daftar profil aktif disamakan dengan pilihan; folder lama tidak dihapus dari disk."
        )
        self._on_selection_change()

    def _on_default_changed(self, *_args) -> None:
        if self._default_guard:
            return
        selected = self.selection.selected_profiles()
        idx = self.default_combo.get_selected()
        is_merge = self.mode_combo.get_selected() == 1
        if is_merge:
            if idx == 0:
                self._keep_existing_default = True
                self._chosen_default_path = None
            elif 1 <= idx <= len(selected):
                self._keep_existing_default = False
                self._chosen_default_path = selected[idx - 1].path
        else:
            self._keep_existing_default = False
            if 0 <= idx < len(selected):
                self._chosen_default_path = selected[idx].path
        self._update_bottom_summary()

    def _on_selection_change(self) -> None:
        selected = self.selection.selected_profiles()
        is_merge = self.mode_combo.get_selected() == 1
        prev_path = self._chosen_default_path
        prev_keep = self._keep_existing_default

        self._default_guard = True
        while self.default_model.get_n_items() > 0:
            self.default_model.remove(self.default_model.get_n_items() - 1)

        if is_merge:
            self.default_model.append("Pertahankan profil default tujuan saat ini")

        chosen_profile_idx = 0
        norm_prev = normalize_ini_path(prev_path) if prev_path else None
        matched = False
        if norm_prev:
            for i, p in enumerate(selected):
                if normalize_ini_path(p.path) == norm_prev:
                    chosen_profile_idx = i
                    matched = True
                    break
        if not matched:
            for i, p in enumerate(selected):
                if p.is_default:
                    chosen_profile_idx = i
                    break

        for p in selected:
            self.default_model.append(f"{p.name}  ({p.path})")

        if not selected:
            self.default_combo.set_selected(
                0 if is_merge else Gtk.INVALID_LIST_POSITION
            )
            self._keep_existing_default = is_merge
            self._chosen_default_path = None
        elif is_merge:
            if prev_keep:
                self.default_combo.set_selected(0)
                self._keep_existing_default = True
                self._chosen_default_path = None
            else:
                self.default_combo.set_selected(chosen_profile_idx + 1)
                self._keep_existing_default = False
                self._chosen_default_path = selected[chosen_profile_idx].path
        else:
            self.default_combo.set_selected(chosen_profile_idx)
            self._keep_existing_default = False
            self._chosen_default_path = selected[chosen_profile_idx].path

        self._default_guard = False
        self.default_combo.set_sensitive(bool(selected) or is_merge)
        self.run_btn.set_sensitive(bool(selected) and self.get_target() is not None)
        self._update_bottom_summary()

    def _update_bottom_summary(self) -> None:
        selected = self.selection.selected_profiles()
        target = self.get_target()
        if not selected:
            self.summary_label.set_text(
                "Pilih arsip & minimal satu profil untuk melanjutkan."
            )
            return
        total = sum(max(0, p.size_bytes) for p in selected)
        tgt_txt = shorten_home(target.root) if target is not None else "-"
        self.summary_label.set_text(
            f"{len(selected)} profil  •  {format_bytes(total)}  →  {tgt_txt}"
        )

    def _start_restore(self) -> None:
        selected = self.selection.selected_profiles()
        target = self.get_target()
        if not selected or target is None:
            return

        existing_locks: list[str] = []
        if target.has_ini:
            from ffvault.detector import load_profiles

            existing_profiles, _ = load_profiles(target)
            existing_locks = locked_profile_names(target, existing_profiles)

        status = self.win.proc_status
        self.win.confirm_firefox_closed(
            is_running=(status.state.value == "running"),
            locked_names=existing_locks,
            can_control_host=status.can_control_host,
            operation_label="restore",
            on_proceed=lambda: self._confirm_then_execute(selected, target),
        )

    def _confirm_then_execute(self, selected, target: FirefoxInstallation) -> None:
        is_merge = self.mode_combo.get_selected() == 1
        if self._keep_existing_default and is_merge:
            default_name = "Default tujuan saat ini"
        else:
            default_path = self._chosen_default_path or selected[0].path
            default_name = next(
                (p.name for p in selected if p.path == default_path), selected[0].name
            )

        confirm_restore(
            self.win,
            target_path=target.root,
            is_merge=is_merge,
            count=len(selected),
            default_name=default_name,
            has_existing=target.has_ini,
            safety_enabled=self.safety_switch.get_active(),
            on_confirm=lambda: self._execute(selected, target),
        )

    def _execute(self, selected, target: FirefoxInstallation) -> None:
        assert self.archive_file is not None
        is_merge = self.mode_combo.get_selected() == 1
        default_archive_path = (
            None
            if (is_merge and self._keep_existing_default)
            else (self._chosen_default_path or selected[0].path)
        )

        opts = RestoreOptions(
            archive_file=self.archive_file,
            target=target,
            profiles=selected,
            default_archive_path=default_archive_path,
            mode=RestoreMode.MERGE if is_merge else RestoreMode.REPLACE,
            safety_backup=self.safety_switch.get_active(),
            safety_backup_file=None,
            clean_locks_and_compat=self.clean_switch.get_active(),
        )

        def worker(progress_cb, cancel):
            from ffvault.engine import run_restore

            return run_restore(opts, progress_cb=progress_cb, cancel=cancel)

        self.win.run_operation(
            title="Restore Profil Firefox",
            worker=worker,
            result_heading="Restore Berhasil!",
            result_description=(
                "Profil telah dipulihkan. Anda kini dapat membuka Mozilla Firefox "
                "dan profil default pilihan Anda akan langsung aktif."
            ),
            open_target=lambda res: res.target_root,
            open_is_file=False,
            after_done=lambda _res: self.win.refresh_source(),
        )
