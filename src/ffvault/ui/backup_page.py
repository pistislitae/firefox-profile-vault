"""Halaman Backup: pilih profil (semua/sebagian), default, cache, dan lokasi arsip."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import threading
from typing import TYPE_CHECKING

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from ffvault.detector import calculate_dir_size, locked_profile_names  # noqa: E402
from ffvault.models import (  # noqa: E402
    BackupOptions,
    FirefoxInstallation,
    OperationResult,
    ProfileInfo,
)
from ffvault.mozini import normalize_ini_path  # noqa: E402
from ffvault.ui.io_helpers import pick_archive_save  # noqa: E402
from ffvault.ui.widgets import (  # noqa: E402
    ProfileSelectionGroup,
    build_bottom_bar,
    esc,
    make_scroll_clamp,
    run_in_thread,
    shorten_home,
)
from ffvault.utils import (  # noqa: E402
    downloads_dir,
    format_bytes,
    timestamp_slug,
    unique_path,
)

if TYPE_CHECKING:
    from ffvault.ui.window import VaultWindow


class BackupPage(Adw.NavigationPage):
    def __init__(
        self,
        win: "VaultWindow",
        installation: FirefoxInstallation,
        profiles: list[ProfileInfo],
    ) -> None:
        super().__init__(title="Backup Profil")
        self.win = win
        self.installation = installation
        self.profiles = [replace(p) for p in profiles]
        self._size_gen = 0
        self._size_cancel = threading.Event()
        self._default_guard = False
        self._selected_default_path: str | None = None

        dl = downloads_dir()
        self.output_file: Path = unique_path(
            dl / f"firefox-backup-{timestamp_slug()}.tar.gz"
        )

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_title_widget(
            Adw.WindowTitle(
                title="Backup Profil",
                subtitle=installation.label,
            )
        )
        toolbar.add_top_bar(header)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        for m in ("top", "bottom", "start", "end"):
            getattr(content, f"set_margin_{m}")(16)

        grp_src = Adw.PreferencesGroup()
        src_row = Adw.ActionRow(
            title="Sumber Profil",
            subtitle=esc(shorten_home(installation.root)),
        )
        src_row.add_prefix(Gtk.Image.new_from_icon_name("folder-symbolic"))
        grp_src.add(src_row)
        content.append(grp_src)

        self.selection = ProfileSelectionGroup(
            title="Pilih Profil untuk Di-Backup",
            empty_text="Tidak ada profil valid di instalasi ini.",
            on_change=self._on_selection_change,
        )
        content.append(self.selection.widget)

        grp_opts = Adw.PreferencesGroup(
            title="Pengaturan Backup",
            description="File lock (lock / .parentlock) selalu dilewati secara otomatis.",
        )
        self.default_model = Gtk.StringList()
        self.default_combo = Adw.ComboRow(
            title="Profil Default di Backup",
            subtitle="Profil yang langsung dibuka Firefox setelah restore",
        )
        self.default_combo.set_model(self.default_model)
        self.default_combo.connect("notify::selected", self._on_default_combo_changed)
        grp_opts.add(self.default_combo)

        self.cache_switch = Adw.SwitchRow(
            title="Sertakan File Cache",
            subtitle="Nonaktif (disarankan): arsip lebih kecil &amp; proses lebih cepat",
        )
        self.cache_switch.set_active(False)
        self.cache_switch.connect("notify::active", lambda *_a: self.refresh_sizes())
        grp_opts.add(self.cache_switch)

        self.output_row = Adw.ActionRow(
            title="Simpan ke File",
            subtitle=esc(self.output_file),
        )
        if hasattr(self.output_row, "set_subtitle_selectable"):
            self.output_row.set_subtitle_selectable(True)
        self.output_row.add_prefix(Gtk.Image.new_from_icon_name("document-save-symbolic"))
        change_btn = Gtk.Button(label="Ubah...")
        change_btn.set_valign(Gtk.Align.CENTER)
        change_btn.connect("clicked", self._choose_output)
        self.output_row.add_suffix(change_btn)
        self.output_row.set_activatable_widget(change_btn)
        grp_opts.add(self.output_row)

        content.append(grp_opts)

        toolbar.set_content(make_scroll_clamp(content))

        bottom_bar, self.summary_label, self.run_btn = build_bottom_bar(
            "Mulai Backup", self._start_backup
        )
        toolbar.add_bottom_bar(bottom_bar)

        self.set_child(toolbar)
        self.connect("destroy", lambda *_a: self.cancel_background())

        # Isi daftar setelah signal terpasang (hindari pemanggilan ganda saat konstruksi)
        self.selection.set_profiles(self.profiles)
        self._on_selection_change()
        self.refresh_sizes()

    def cancel_background(self) -> None:
        self._size_gen += 1
        self._size_cancel.set()

    def _choose_output(self, _btn: Gtk.Button) -> None:
        def _picked(path: Path) -> None:
            self.output_file = path
            self.output_row.set_subtitle(esc(path))

        pick_archive_save(self.win, self.output_file, _picked)

    def _on_default_combo_changed(self, _combo: Adw.ComboRow, _pspec) -> None:
        if self._default_guard:
            return
        idx = self.default_combo.get_selected()
        selected = self.selection.selected_profiles()
        if 0 <= idx < len(selected):
            self._selected_default_path = selected[idx].path

    def _on_selection_change(self) -> None:
        selected = self.selection.selected_profiles()
        prev_path = self._selected_default_path

        self._default_guard = True
        while self.default_model.get_n_items() > 0:
            self.default_model.remove(self.default_model.get_n_items() - 1)

        chosen_idx = 0
        for idx, p in enumerate(selected):
            label = f"{p.name}  ({p.path})"
            self.default_model.append(label)

        norm_prev = normalize_ini_path(prev_path) if prev_path else None
        matched = False
        for idx, p in enumerate(selected):
            if norm_prev and normalize_ini_path(p.path) == norm_prev:
                chosen_idx = idx
                matched = True
                break
        if not matched:
            for idx, p in enumerate(selected):
                if p.is_default:
                    chosen_idx = idx
                    break

        if selected:
            self.default_combo.set_selected(chosen_idx)
            self._selected_default_path = selected[chosen_idx].path
        else:
            self.default_combo.set_selected(Gtk.INVALID_LIST_POSITION)
            self._selected_default_path = None
        self._default_guard = False

        self.default_combo.set_sensitive(bool(selected))
        self.run_btn.set_sensitive(bool(selected))
        self._update_bottom_summary()

    def _update_bottom_summary(self) -> None:
        selected = self.selection.selected_profiles()
        if not selected:
            self.summary_label.set_text("Pilih minimal satu profil untuk melanjutkan.")
            return
        if any(p.size_bytes < 0 for p in selected):
            size_txt = "menghitung ukuran..."
        else:
            size_txt = f"± {format_bytes(sum(max(0, p.size_bytes) for p in selected))}"
        self.summary_label.set_text(
            f"{len(selected)} profil dipilih  •  {size_txt}  •  {self.output_file.name}"
        )

    def refresh_sizes(self) -> None:
        self._size_gen += 1
        gen = self._size_gen
        self._size_cancel.set()
        cancel = threading.Event()
        self._size_cancel = cancel
        include_cache = self.cache_switch.get_active()

        for p in self.profiles:
            if p.exists:
                p.size_bytes = -1
                p.unreadable_files = 0
        for row in self.selection.rows:
            row.update_size()
        self.selection.update_description()
        self._update_bottom_summary()

        def work() -> None:
            for p in self.profiles:
                if cancel.is_set() or gen != self._size_gen:
                    return
                if not p.exists or p.abs_dir is None:
                    continue
                size, unread = calculate_dir_size(p.abs_dir, include_cache, cancel)
                if cancel.is_set() or gen != self._size_gen:
                    return
                GLib.idle_add(self._apply_size, gen, p, size, unread)

        run_in_thread(work)

    def _apply_size(self, gen: int, prof: ProfileInfo, size: int, unread: int) -> bool:
        if gen != self._size_gen:
            return False
        prof.size_bytes = size
        prof.unreadable_files = unread
        for row in self.selection.rows:
            if row.profile is prof:
                row.update_size()
                break
        self.selection.update_description()
        self._update_bottom_summary()
        return False

    def _start_backup(self) -> None:
        selected = self.selection.selected_profiles()
        if not selected:
            return
        locks = locked_profile_names(self.installation, selected)
        status = self.win.proc_status
        self.win.confirm_firefox_closed(
            is_running=(status.state.value == "running"),
            locked_names=locks,
            can_control_host=status.can_control_host,
            operation_label="backup",
            on_proceed=self._execute,
        )

    def _execute(self) -> None:
        selected = self.selection.selected_profiles()
        default_path = self._selected_default_path or (selected[0].path if selected else None)
        opts = BackupOptions(
            installation=self.installation,
            profiles=selected,
            default_profile_path=default_path,
            output_file=self.output_file,
            include_cache=self.cache_switch.get_active(),
            compression_level=6,
        )

        def worker(progress_cb, cancel):
            from ffvault.engine import run_backup

            return run_backup(opts, progress_cb=progress_cb, cancel=cancel)

        self.win.run_operation(
            title="Backup Profil Firefox",
            worker=worker,
            result_heading="Backup Berhasil!",
            result_description="Arsip profil Firefox Anda telah dibuat dengan aman.",
            open_target=lambda res: res.output_file,
            open_is_file=True,
        )
