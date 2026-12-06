"""Widget khusus: baris profil, grup seleksi, dialog progres, hasil, dan error."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

from ffvault.models import OperationResult, ProfileInfo, ProgressUpdate  # noqa: E402
from ffvault.utils import format_bytes  # noqa: E402


def esc(text: object) -> str:
    """Escape string untuk properti Adw.PreferencesRow:title & Adw.ActionRow:subtitle (Pango markup)."""
    return GLib.markup_escape_text("" if text is None else str(text), -1)


def make_scroll_clamp(child: Gtk.Widget, max_size: int = 680) -> Gtk.ScrolledWindow:
    """Gtk.ScrolledWindow -> Adw.Clamp -> child (tanpa warning Scrollable adjustment)."""
    clamp = Adw.Clamp(maximum_size=max_size, tightening_threshold=460)
    clamp.set_child(child)
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.set_vexpand(True)
    scroll.set_child(clamp)
    return scroll


def run_in_thread(
    work: Callable,
    on_done: Callable | None = None,
    on_error: Callable | None = None,
) -> threading.Thread:
    """Jalankan work() di thread latar; kembalikan hasil ke main loop GTK via GLib.idle_add."""

    def _runner() -> None:
        try:
            result = work()
        except Exception as exc:  # noqa: BLE001 - diteruskan ke handler UI
            if on_error is not None:
                GLib.idle_add(_invoke, on_error, exc)
            else:
                import sys
                import traceback

                print("Unhandled worker thread exception:", file=sys.stderr)
                traceback.print_exc()
            return
        if on_done is not None:
            GLib.idle_add(_invoke, on_done, result)

    thread = threading.Thread(target=_runner, daemon=True)
    thread.start()
    return thread


def _invoke(fn: Callable, arg) -> bool:
    fn(arg)
    return False


def shorten_home(path: Path) -> str:
    home = str(Path.home())
    s = str(path)
    if s == home:
        return "~"
    if s.startswith(home + "/"):
        return "~" + s[len(home) :]
    return s


def build_bottom_bar(
    button_label: str, on_click: Callable[[], None]
) -> tuple[Gtk.Widget, Gtk.Label, Gtk.Button]:
    bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    bar.add_css_class("toolbar")
    bar.add_css_class("ff-bottom-bar")

    summary = Gtk.Label(label="")
    summary.set_hexpand(True)
    summary.set_xalign(0.0)
    summary.set_ellipsize(Pango.EllipsizeMode.END)
    summary.add_css_class("dim-label")
    bar.append(summary)

    btn = Gtk.Button(label=button_label)
    btn.add_css_class("suggested-action")
    btn.add_css_class("pill")
    btn.set_valign(Gtk.Align.CENTER)
    btn.connect("clicked", lambda _b: on_click())
    bar.append(btn)
    return bar, summary, btn


def make_badge(text: str, style: str = "accent") -> Gtk.Label:
    lbl = Gtk.Label(label=text)
    lbl.add_css_class("ff-badge")
    lbl.add_css_class(style)
    lbl.set_valign(Gtk.Align.CENTER)
    return lbl


class ProfileCheckRow(Adw.ActionRow):
    """Baris profil dengan CheckButton, badge Default, ukuran, dan status folder."""

    def __init__(
        self,
        profile: ProfileInfo,
        on_toggled: Callable[["ProfileCheckRow", bool], None],
    ) -> None:
        super().__init__()
        self.profile = profile
        self._on_toggled = on_toggled
        self._size_overridden = False

        self.check = Gtk.CheckButton()
        self.check.set_valign(Gtk.Align.CENTER)
        self.add_prefix(self.check)
        self.set_activatable_widget(self.check)

        self.set_title(esc(profile.name))
        self._update_subtitle()

        suffix_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        suffix_box.set_valign(Gtk.Align.CENTER)

        if profile.is_default:
            suffix_box.append(make_badge("Default Saat Ini"))

        self.size_label = Gtk.Label()
        self.size_label.add_css_class("dim-label")
        self.size_label.add_css_class("numeric")
        self.size_label.set_valign(Gtk.Align.CENTER)
        self._refresh_size_label()
        suffix_box.append(self.size_label)
        self.add_suffix(suffix_box)

        if not profile.exists:
            self.check.set_active(False)
            self.check.set_sensitive(False)
            self.set_sensitive(False)
            self.set_subtitle(esc(f"{profile.path}  •  Folder tidak ditemukan"))
            self.size_label.set_text("")
            suffix_box.append(make_badge("Hilang", "error"))
        else:
            self.check.set_active(True)

        self.check.connect("toggled", self._handle_toggled)

    def _handle_toggled(self, btn: Gtk.CheckButton) -> None:
        self._on_toggled(self, btn.get_active())

    def _refresh_size_label(self) -> None:
        if not self.profile.exists:
            return
        if self.profile.size_bytes < 0:
            self.size_label.set_text("menghitung...")
        else:
            self.size_label.set_text(format_bytes(self.profile.size_bytes))

    def _update_subtitle(self) -> None:
        unread = (
            f"  •  {self.profile.unreadable_files} file tak terbaca"
            if self.profile.unreadable_files
            else ""
        )
        self.set_subtitle(esc(f"{self.profile.path}{unread}"))

    def update_size(self) -> None:
        self._refresh_size_label()
        self._update_subtitle()

    @property
    def selected(self) -> bool:
        return self.profile.exists and self.check.get_active()

    def set_selected(self, active: bool) -> None:
        if self.profile.exists:
            self.check.set_active(active)


class ProfileSelectionGroup:
    """Adw.PreferencesGroup + tombol 'Pilih Semua' & 'Kosongkan' di header."""

    def __init__(
        self,
        title: str,
        empty_text: str = "Tidak ada profil yang tersedia.",
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self.group = Adw.PreferencesGroup(title=title)
        self.on_change = on_change
        self.rows: list[ProfileCheckRow] = []
        self._empty_text = empty_text

        btn_all = Gtk.Button(label="Pilih Semua")
        btn_all.add_css_class("flat")
        btn_all.connect("clicked", lambda _b: self.select_all(True))

        btn_none = Gtk.Button(label="Kosongkan")
        btn_none.add_css_class("flat")
        btn_none.connect("clicked", lambda _b: self.select_all(False))

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        box.set_valign(Gtk.Align.CENTER)
        box.append(btn_all)
        box.append(btn_none)
        self._btn_all = btn_all
        self._btn_none = btn_none
        self.group.set_header_suffix(box)

    @property
    def widget(self) -> Adw.PreferencesGroup:
        return self.group

    def set_profiles(self, profiles: list[ProfileInfo]) -> None:
        for row in self.rows:
            self.group.remove(row)
        self.rows.clear()
        for p in profiles:
            row = ProfileCheckRow(p, self._row_toggled)
            self.rows.append(row)
            self.group.add(row)
        self.update_description()

    def _row_toggled(self, _row: ProfileCheckRow, _active: bool) -> None:
        self.update_description()
        if self.on_change is not None:
            self.on_change()

    def select_all(self, active: bool) -> None:
        changed = False
        for row in self.rows:
            if row.profile.exists and row.selected != active:
                row.set_selected(active)
                changed = True
        if not changed and self.rows:
            # Pastikan deskripsi tetap sinkron
            self.update_description()

    def selected_profiles(self) -> list[ProfileInfo]:
        return [r.profile for r in self.rows if r.selected]

    def update_description(self) -> None:
        total_valid = sum(1 for r in self.rows if r.profile.exists)
        selected = len(self.selected_profiles())
        selected_bytes = sum(
            max(0, r.profile.size_bytes) for r in self.rows if r.selected
        )
        any_pending = any(
            r.selected and r.profile.size_bytes < 0 for r in self.rows
        )
        if not self.rows:
            desc = self._empty_text
        else:
            size_part = (
                "menghitung ukuran..."
                if any_pending
                else f"± {format_bytes(selected_bytes)}"
            )
            desc = f"{selected} dari {total_valid} profil dipilih  •  {size_part}"
        self.group.set_description(desc)
        self._btn_all.set_sensitive(total_valid > 0 and selected < total_valid)
        self._btn_none.set_sensitive(selected > 0)


class ProgressDialog(Adw.Dialog):
    """Dialog modal progres dengan dukungan pembatalan aman."""

    def __init__(self, title: str, on_cancel: Callable[[], None]) -> None:
        super().__init__()
        self.set_title(title)
        self.set_content_width(460)
        self.set_content_height(260)
        self.set_can_close(False)
        self._on_cancel = on_cancel
        self._finished = False

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_show_start_title_buttons(False)
        header.set_show_end_title_buttons(False)
        toolbar.add_top_bar(header)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        box.set_margin_top(12)
        box.set_margin_bottom(20)
        box.set_margin_start(24)
        box.set_margin_end(24)
        box.set_valign(Gtk.Align.CENTER)

        spinner = Gtk.Spinner(spinning=True, width_request=36, height_request=36)
        spinner.set_halign(Gtk.Align.CENTER)
        box.append(spinner)

        self.message_label = Gtk.Label(label="Mempersiapkan...")
        self.message_label.add_css_class("title-3")
        self.message_label.set_wrap(True)
        self.message_label.set_justify(Gtk.Justification.CENTER)
        box.append(self.message_label)

        self.bar = Gtk.ProgressBar()
        self.bar.set_show_text(False)
        box.append(self.bar)

        self.detail_label = Gtk.Label(label="")
        self.detail_label.add_css_class("dim-label")
        self.detail_label.add_css_class("caption")
        self.detail_label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        box.append(self.detail_label)

        self.cancel_btn = Gtk.Button(label="Batalkan")
        self.cancel_btn.set_halign(Gtk.Align.CENTER)
        self.cancel_btn.set_margin_top(6)
        self.cancel_btn.connect("clicked", self._handle_cancel)
        box.append(self.cancel_btn)

        toolbar.set_content(box)
        self.set_child(toolbar)
        self._pulse_source = GLib.timeout_add(120, self._pulse)

    def _pulse(self) -> bool:
        if self._indeterminate:
            self.bar.pulse()
        return True

    _indeterminate = True

    def update_progress(self, upd: ProgressUpdate) -> None:
        self.message_label.set_text(upd.message)
        self.detail_label.set_text(upd.detail)
        if upd.fraction is None:
            self._indeterminate = True
        else:
            self._indeterminate = False
            self.bar.set_fraction(max(0.0, min(1.0, upd.fraction)))

    def _handle_cancel(self, _btn: Gtk.Button) -> None:
        self.cancel_btn.set_sensitive(False)
        self.cancel_btn.set_label("Membatalkan...")
        self.detail_label.set_text("Menunggu langkah berjalan selesai & membersihkan file sementara...")
        self._on_cancel()

    def finish_and_close(self) -> None:
        self._finished = True
        self.set_can_close(True)
        if self._pulse_source:
            GLib.source_remove(self._pulse_source)
            self._pulse_source = 0
        self.close()


class ResultDialog(Adw.Dialog):
    """Dialog ringkasan hasil Backup / Restore."""

    def __init__(
        self,
        *,
        success: bool,
        heading: str,
        description: str,
        result: OperationResult | None = None,
        open_target: Path | None = None,
        open_is_file: bool = False,
        on_closed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self.set_title(heading)
        self.set_content_width(580)
        self.set_content_height(640)
        self._on_closed = on_closed
        self._open_target = open_target
        self._open_is_file = open_is_file

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.Bin.new())
        header.set_show_start_title_buttons(False)
        header.set_show_end_title_buttons(False)
        toolbar.add_top_bar(header)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.set_margin_bottom(16)

        has_warnings = bool(result and result.warnings)
        if not success:
            icon_name, icon_style = "dialog-error-symbolic", "error"
        elif has_warnings:
            icon_name, icon_style = "dialog-warning-symbolic", "warning"
        else:
            icon_name, icon_style = "object-select-symbolic", "success"

        hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        hero.set_margin_top(10)
        hero.set_margin_bottom(6)
        hero.set_margin_start(24)
        hero.set_margin_end(24)
        hero.set_halign(Gtk.Align.CENTER)

        icon_img = Gtk.Image.new_from_icon_name(icon_name)
        icon_img.add_css_class("ff-result-icon")
        icon_img.add_css_class(icon_style)
        if success and not has_warnings:
            icon_img.set_pixel_size(32)
            ring = Adw.Bin()
            ring.add_css_class("ff-success-circle")
            ring.set_halign(Gtk.Align.CENTER)
            ring.set_child(icon_img)
            hero.append(ring)
        else:
            icon_img.set_pixel_size(56)
            icon_img.set_halign(Gtk.Align.CENTER)
            hero.append(icon_img)

        h_lbl = Gtk.Label(label=heading)
        h_lbl.add_css_class("title-1")
        h_lbl.set_wrap(True)
        h_lbl.set_justify(Gtk.Justification.CENTER)
        hero.append(h_lbl)

        d_lbl = Gtk.Label(label=description)
        d_lbl.add_css_class("dim-label")
        d_lbl.set_wrap(True)
        d_lbl.set_max_width_chars(54)
        d_lbl.set_justify(Gtk.Justification.CENTER)
        hero.append(d_lbl)
        content.append(hero)

        clamp = Adw.Clamp(maximum_size=500, tightening_threshold=400)
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        inner.set_margin_start(16)
        inner.set_margin_end(16)

        if result is not None:
            grp = Adw.PreferencesGroup(title="Rincian Operasi")
            cnt_row = Adw.ActionRow(title="Jumlah Profil", subtitle=str(result.profile_count))
            grp.add(cnt_row)
            if result.default_name:
                def_row = Adw.ActionRow(title="Profil Default", subtitle=esc(result.default_name))
                grp.add(def_row)
            size_row = Adw.ActionRow(
                title="Ukuran Arsip" if open_is_file else "Total Data Dipulihkan",
                subtitle=esc(format_bytes(result.total_bytes)),
            )
            grp.add(size_row)
            if result.output_file and open_is_file:
                loc = Adw.ActionRow(title="Lokasi File Backup", subtitle=esc(result.output_file))
                grp.add(loc)
            if result.target_root:
                loc = Adw.ActionRow(title="Folder Tujuan", subtitle=esc(result.target_root))
                grp.add(loc)
            if result.safety_backup_file:
                sb = Adw.ActionRow(
                    title="Cadangan Keamanan Pra-Restore",
                    subtitle=esc(result.safety_backup_file),
                )
                grp.add(sb)
            if result.quarantine_dir:
                qd = Adw.ActionRow(
                    title="Folder Lama yang Digantikan",
                    subtitle=esc(result.quarantine_dir),
                )
                grp.add(qd)
            inner.append(grp)

            if has_warnings:
                wgrp = Adw.PreferencesGroup(title="Catatan / Peringatan")
                for w in result.warnings:
                    row = Adw.ActionRow(title=esc(w))
                    row.set_title_lines(4)
                    wgrp.add(row)
                inner.append(wgrp)

        clamp.set_child(inner)
        content.append(clamp)

        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(content)
        toolbar.set_content(scroll)

        btn_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        btn_bar.set_halign(Gtk.Align.END)
        btn_bar.set_margin_top(10)
        btn_bar.set_margin_bottom(12)
        btn_bar.set_margin_start(16)
        btn_bar.set_margin_end(16)

        if open_target is not None:
            copy_btn = Gtk.Button(label="Salin Lokasi")
            copy_btn.connect("clicked", self._copy_location)
            btn_bar.append(copy_btn)

            open_btn = Gtk.Button(label="Buka di File Manager")
            if not success:
                open_btn.add_css_class("suggested-action")
            open_btn.connect("clicked", self._open_in_file_manager)
            btn_bar.append(open_btn)

        done_btn = Gtk.Button(label="Selesai")
        if open_target is None or success:
            done_btn.add_css_class("suggested-action")
        done_btn.connect("clicked", lambda _b: self.close())
        btn_bar.append(done_btn)

        btn_bar.set_hexpand(True)
        bottom = Gtk.Box()
        bottom.add_css_class("toolbar")
        bottom.add_css_class("ff-bottom-bar")
        bottom.append(btn_bar)
        toolbar.add_bottom_bar(bottom)

        self.set_child(toolbar)
        self.connect("closed", self._handle_closed)

    def _copy_location(self, btn: Gtk.Button) -> None:
        if self._open_target is None:
            return
        display = self.get_display()
        if display is not None:
            display.get_clipboard().set(str(self._open_target))
            btn.set_label("Tersalin!")
            GLib.timeout_add(1500, lambda: (btn.set_label("Salin Lokasi"), False)[1])

    def _open_in_file_manager(self, _btn: Gtk.Button) -> None:
        if self._open_target is None:
            return
        gfile = Gio.File.new_for_path(str(self._open_target))
        launcher = Gtk.FileLauncher.new(gfile)
        launcher.set_always_ask(False)
        parent = self.get_root() if isinstance(self.get_root(), Gtk.Window) else None
        if self._open_is_file:
            launcher.launch_containing_folder(parent, None, self._launch_done)
        else:
            launcher.launch(parent, None, self._launch_done)

    def _launch_done(self, launcher: Gtk.FileLauncher, result: Gio.AsyncResult) -> None:
        try:
            launcher.launch_finish(result)
        except GLib.Error:
            pass

    def _handle_closed(self, _dlg: Adw.Dialog) -> None:
        if self._on_closed is not None:
            cb = self._on_closed
            self._on_closed = None
            cb()


def show_error(
    parent: Gtk.Widget | None,
    heading: str,
    message: str,
    detail: str = "",
) -> None:
    dlg = Adw.AlertDialog.new(heading, message)
    dlg.add_response("ok", "Mengerti")
    dlg.set_default_response("ok")
    dlg.set_close_response("ok")

    if detail:
        expander = Gtk.Expander(label="Detail teknis")
        lbl = Gtk.Label(label=detail)
        lbl.set_selectable(True)
        lbl.set_wrap(True)
        lbl.set_xalign(0.0)
        lbl.add_css_class("monospace")
        lbl.add_css_class("caption")
        lbl.set_margin_top(8)
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(90)
        scroll.set_max_content_height(200)
        scroll.set_propagate_natural_height(True)
        scroll.set_child(lbl)
        expander.set_child(scroll)
        dlg.set_extra_child(expander)

    if parent is not None:
        dlg.present(parent)
