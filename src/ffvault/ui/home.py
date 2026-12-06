"""Halaman Beranda: deteksi instalasi, status proses, dan pratinjau profil."""

from __future__ import annotations

from typing import TYPE_CHECKING

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ffvault.detector import FirefoxProcessStatus, FirefoxRunState  # noqa: E402
from ffvault.models import FirefoxInstallation, ProfileInfo  # noqa: E402
from ffvault.ui.widgets import esc, make_badge, make_scroll_clamp, shorten_home  # noqa: E402
from ffvault.utils import format_bytes  # noqa: E402

if TYPE_CHECKING:
    from ffvault.ui.window import VaultWindow


class HomePage(Adw.NavigationPage):
    def __init__(self, win: "VaultWindow") -> None:
        super().__init__(title="Beranda")
        self.win = win
        self._combo_guard = False
        self._installs: list[FirefoxInstallation] = []
        self._size_labels: list[tuple[ProfileInfo, Gtk.Label]] = []
        self._preview_rows: list[Adw.ActionRow] = []

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        title = Adw.WindowTitle(
            title="Firefox Profile Vault",
            subtitle="Backup & Restore Profil Lintas Distro",
        )
        header.set_title_widget(title)

        refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic")
        refresh_btn.set_tooltip_text("Deteksi ulang instalasi & profil (F5)")
        refresh_btn.connect("clicked", lambda _b: self.win.refresh_source(reset_installations=True))
        header.pack_start(refresh_btn)
        header.pack_end(win.create_primary_menu())
        toolbar.add_top_bar(header)

        self.banner = Adw.Banner()
        self.banner.set_title("Firefox sedang berjalan. Tutup dulu agar backup/restore aman.")
        self.banner.set_button_label("Tutup Firefox")
        self.banner.set_revealed(False)
        self.banner.connect("button-clicked", lambda _b: self.win.close_firefox_clicked())
        toolbar.add_top_bar(self.banner)

        content_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        for m in ("top", "bottom", "start", "end"):
            getattr(content_box, f"set_margin_{m}")(18)

        # Grup sumber instalasi
        grp_src = Adw.PreferencesGroup(
            title="Sumber Profil Firefox",
            description="Otomatis mendeteksi Firefox Native, Flatpak (Flathub), Snap, dan XDG.",
        )
        self.install_model = Gtk.StringList()
        self.install_combo = Adw.ComboRow(
            title="Instalasi Terdeteksi",
            subtitle="Pilih instalasi atau folder profiles.ini secara manual",
        )
        self.install_combo.set_model(self.install_model)
        self.install_combo.connect("notify::selected", self._on_install_changed)
        grp_src.add(self.install_combo)

        self.path_row = Adw.ActionRow(title="Lokasi Folder", subtitle="Mendeteksi...")
        if hasattr(self.path_row, "set_subtitle_selectable"):
            self.path_row.set_subtitle_selectable(True)
        folder_icon = Gtk.Image.new_from_icon_name("folder-symbolic")
        folder_icon.add_css_class("dim-label")
        self.path_row.add_prefix(folder_icon)
        grp_src.add(self.path_row)
        content_box.append(grp_src)

        # Tombol aksi utama
        action_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        action_box.set_homogeneous(True)

        self.btn_backup = Gtk.Button()
        self.btn_backup.set_child(
            Adw.ButtonContent(icon_name="document-save-symbolic", label="Backup Profil")
        )
        self.btn_backup.add_css_class("suggested-action")
        self.btn_backup.add_css_class("pill")
        self.btn_backup.add_css_class("ff-big-btn")
        self.btn_backup.set_tooltip_text("Pilih profil & simpan menjadi arsip .tar.gz")
        self.btn_backup.connect("clicked", lambda _b: self.win.open_backup())

        self.btn_restore = Gtk.Button()
        self.btn_restore.set_child(
            Adw.ButtonContent(icon_name="document-open-symbolic", label="Restore Profil")
        )
        self.btn_restore.add_css_class("pill")
        self.btn_restore.add_css_class("ff-big-btn")
        self.btn_restore.set_tooltip_text("Pulihkan profil dari arsip backup (.tar.gz)")
        self.btn_restore.connect("clicked", lambda _b: self.win.open_restore())

        action_box.append(self.btn_backup)
        action_box.append(self.btn_restore)
        content_box.append(action_box)

        # Grup daftar profil (read-only preview)
        self.grp_profiles = Adw.PreferencesGroup(
            title="Profil Ditemukan",
            description="Memindai profiles.ini...",
        )
        content_box.append(self.grp_profiles)

        # Kartu info ringkas
        grp_info = Adw.PreferencesGroup(title="Keamanan Data")
        r1 = Adw.ActionRow(
            title="Cadangan Keamanan Otomatis",
            subtitle="Sebelum restore, kondisi tujuan saat ini otomatis di-backup lebih dulu.",
        )
        r1.add_prefix(Gtk.Image.new_from_icon_name("security-high-symbolic"))
        grp_info.add(r1)
        r2 = Adw.ActionRow(
            title="Bebas File Lock &amp; Cache Berlebih",
            subtitle="File lock dilewati dan cache opsional agar arsip ringkas serta bebas error 'already running'.",
        )
        r2.add_prefix(Gtk.Image.new_from_icon_name("object-select-symbolic"))
        grp_info.add(r2)
        content_box.append(grp_info)

        toolbar.set_content(make_scroll_clamp(content_box))
        self.set_child(toolbar)

        self.btn_backup.set_sensitive(False)

    def _on_install_changed(self, _combo: Adw.ComboRow, _pspec) -> None:
        if self._combo_guard:
            return
        idx = self.install_combo.get_selected()
        if idx == len(self._installs):
            # Kembalikan tampilan combo ke pilihan saat ini selama dialog folder terbuka
            cur_idx = next(
                (
                    i
                    for i, inst in enumerate(self._installs)
                    if self.win.current_install is not None
                    and inst.root == self.win.current_install.root
                ),
                0,
            )
            self._combo_guard = True
            self.install_combo.set_selected(cur_idx)
            self._combo_guard = False
            self.win.choose_custom_installation()
        elif 0 <= idx < len(self._installs):
            self.win.select_installation(self._installs[idx])

    def set_installations(
        self,
        installs: list[FirefoxInstallation],
        current: FirefoxInstallation | None,
    ) -> None:
        self._combo_guard = True
        self._installs = list(installs)
        while self.install_model.get_n_items() > 0:
            self.install_model.remove(self.install_model.get_n_items() - 1)

        selected_idx = 0
        for idx, inst in enumerate(installs):
            self.install_model.append(f"{inst.label}  —  {shorten_home(inst.root)}")
            if current is not None and inst.root == current.root:
                selected_idx = idx
        self.install_model.append("Pilih Folder Manual...")
        self.install_combo.set_selected(selected_idx if installs else len(installs))
        self._combo_guard = False

    def set_profiles(
        self,
        install: FirefoxInstallation | None,
        profiles: list[ProfileInfo],
        warnings: list[str],
    ) -> None:
        self._size_labels.clear()
        for row in self._preview_rows:
            self.grp_profiles.remove(row)
        self._preview_rows.clear()

        if install is None:
            self.path_row.set_subtitle(esc("Tidak ada instalasi Firefox yang ditemukan otomatis."))
            self.grp_profiles.set_description(
                "Pilih 'Pilih Folder Manual...' jika Firefox berada di lokasi kustom, "
                "atau gunakan Restore Profil untuk membuat profil baru."
            )
            self.btn_backup.set_sensitive(False)
            return

        self.path_row.set_subtitle(esc(install.root))
        valid_count = sum(1 for p in profiles if p.exists)

        for w in warnings:
            wrow = Adw.ActionRow(title=esc(w))
            wrow.set_title_lines(3)
            wrow.add_prefix(Gtk.Image.new_from_icon_name("dialog-information-symbolic"))
            self.grp_profiles.add(wrow)
            self._preview_rows.append(wrow)

        default_name = next((p.name for p in profiles if p.is_default and p.exists), "-")
        if profiles:
            self.grp_profiles.set_description(
                f"{valid_count} profil tersedia di disk  •  Default saat ini: {default_name}"
            )
        elif not warnings:
            self.grp_profiles.set_description("Belum ada profil pada instalasi ini.")

        for p in profiles:
            row = Adw.ActionRow(title=esc(p.name), subtitle=esc(p.path))
            icon = Gtk.Image.new_from_icon_name("avatar-default-symbolic")
            icon.add_css_class("dim-label")
            row.add_prefix(icon)

            suffix = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            suffix.set_valign(Gtk.Align.CENTER)
            if p.is_default:
                suffix.append(make_badge("Default"))
            if not p.exists:
                suffix.append(make_badge("Folder Hilang", "error"))
                row.set_sensitive(False)
            size_lbl = Gtk.Label(
                label=(format_bytes(p.size_bytes) if p.size_bytes >= 0 else "menghitung...")
                if p.exists
                else ""
            )
            size_lbl.add_css_class("dim-label")
            size_lbl.add_css_class("numeric")
            size_lbl.set_valign(Gtk.Align.CENTER)
            suffix.append(size_lbl)
            row.add_suffix(suffix)

            self.grp_profiles.add(row)
            self._preview_rows.append(row)
            self._size_labels.append((p, size_lbl))

        self.btn_backup.set_sensitive(valid_count > 0)

    def refresh_size_labels(self, profiles: list[ProfileInfo]) -> None:
        by_id = {id(p): p for p in profiles}
        for p, lbl in self._size_labels:
            cur = by_id.get(id(p))
            if cur is not None and cur.exists and cur.size_bytes >= 0:
                lbl.set_text(format_bytes(cur.size_bytes))

    def set_process_status(self, status: FirefoxProcessStatus) -> None:
        if status.state == FirefoxRunState.RUNNING:
            self.banner.set_button_label(
                "Tutup Firefox" if status.can_control_host else ""
            )
            self.banner.set_revealed(True)
        else:
            self.banner.set_revealed(False)
