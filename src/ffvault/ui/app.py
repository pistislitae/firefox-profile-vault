"""Titik masuk Adw.Application, gaya CSS, dan dialog Tentang."""

from __future__ import annotations

import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, Gtk  # noqa: E402

from ffvault import APP_ID, APP_NAME, APP_VERSION  # noqa: E402
from ffvault.ui.window import VaultWindow  # noqa: E402

APP_CSS = b"""
.ff-big-btn {
    min-height: 48px;
    font-weight: 700;
}
.ff-bottom-bar {
    padding: 10px 16px;
}
.ff-badge {
    padding: 2px 9px;
    border-radius: 999px;
    font-size: 0.75em;
    font-weight: 700;
}
.ff-badge.accent {
    background-color: alpha(@accent_bg_color, 0.18);
    color: @accent_color;
}
.ff-badge.error {
    background-color: alpha(@error_bg_color, 0.15);
    color: @error_color;
}
.ff-result-icon.success {
    color: @success_color;
}
.ff-result-icon.warning {
    color: @warning_color;
}
.ff-result-icon.error {
    color: @error_color;
}
.ff-success-circle {
    background-color: alpha(@success_bg_color, 0.16);
    border-radius: 999px;
    padding: 14px;
}
"""


class VaultApplication(Adw.Application):
    def __init__(self) -> None:
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
        )
        self.window: VaultWindow | None = None

        about = Gio.SimpleAction.new("about", None)
        about.connect("activate", self._on_about)
        self.add_action(about)

        quit_act = Gio.SimpleAction.new("quit", None)
        quit_act.connect("activate", lambda *_a: self.quit())
        self.add_action(quit_act)

        self.set_accels_for_action("app.quit", ["<Primary>q"])
        self.set_accels_for_action("win.refresh", ["F5", "<Primary>r"])
        self.set_accels_for_action("win.backup", ["<Primary>b"])
        self.set_accels_for_action("win.restore", ["<Primary>o"])
        self.set_accels_for_action("win.guide", ["F1"])

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        display = Gdk.Display.get_default()
        if display is not None:
            provider = Gtk.CssProvider()
            provider.load_from_data(APP_CSS)
            Gtk.StyleContext.add_provider_for_display(
                display,
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )

    def do_activate(self) -> None:
        if self.window is None:
            self.window = VaultWindow(self)
        self.window.present()

    def _on_about(self, *_args) -> None:
        dlg = Adw.AboutDialog.new()
        dlg.set_application_name(APP_NAME)
        dlg.set_application_icon(APP_ID)
        dlg.set_version(APP_VERSION)
        dlg.set_developer_name("pistislitae")
        dlg.set_license_type(Gtk.License.MIT_X11)
        dlg.set_comments(
            "Aplikasi Flatpak lintas distro Linux untuk mencadangkan dan memulihkan "
            "profil Mozilla Firefox secara dinamis (Native, Flatpak, Snap)."
        )
        dlg.set_website("https://github.com/pistislitae/firefox-profile-vault")
        dlg.set_issue_url("https://github.com/pistislitae/firefox-profile-vault/issues")
        if self.window is not None:
            dlg.present(self.window)


def main(argv: list[str] | None = None) -> int:
    Adw.init()
    app = VaultApplication()
    return app.run(argv if argv is not None else sys.argv)
