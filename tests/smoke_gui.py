"""Smoke test GUI end-to-end di bawah Xvfb + tangkapan layar setiap halaman.

Menjalankan aplikasi GTK4/Libadwaita sungguhan, menekan tombol asli, melakukan
backup -> restore -> validasi arsip rusak, lalu menyimpan screenshot ke screenshots/.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

TMP_ROOT = Path(tempfile.mkdtemp(prefix="ffvault-gui-", dir="/var/tmp"))
FAKE_HOME = TMP_ROOT / "home"
SHOTS = PROJECT / "screenshots"
SHOTS.mkdir(exist_ok=True)

# Siapkan HOME tiruan SEBELUM memuat modul aplikasi
(FAKE_HOME / "Downloads").mkdir(parents=True, exist_ok=True)
os.environ["HOME"] = str(FAKE_HOME)
os.environ["GTK_A11Y"] = "none"
os.environ.pop("WAYLAND_DISPLAY", None)

from test_core import make_profile_files  # noqa: E402

FF_NATIVE = FAKE_HOME / ".mozilla" / "firefox"
FF_FLATPAK = FAKE_HOME / ".var" / "app" / "org.mozilla.firefox" / ".mozilla" / "firefox"
(FF_NATIVE / "Profiles").mkdir(parents=True, exist_ok=True)
(FF_FLATPAK / "Profiles").mkdir(parents=True, exist_ok=True)

for folder, marker, size_kb in (
    ("aaaa.default-release", "release", 240),
    ("bbbb.kerja", "kerja", 180),
    ("cccc.hobi", "hobi", 90),
):
    pdir = FF_NATIVE / "Profiles" / folder
    make_profile_files(pdir, marker)
    (pdir / "places.sqlite").write_bytes(os.urandom(size_kb * 1024))

(FF_NATIVE / "profiles.ini").write_text(
    "[Install4F96D1932A9F858E]\nDefault=Profiles/aaaa.default-release\nLocked=1\n\n"
    "[Profile0]\nName=default-release\nIsRelative=1\nPath=Profiles/aaaa.default-release\nDefault=1\n\n"
    "[Profile1]\nName=Kerja & Bisnis\nIsRelative=1\nPath=Profiles/bbbb.kerja\n\n"
    "[Profile2]\nName=Hobi & Riset\nIsRelative=1\nPath=Profiles/cccc.hobi\n\n"
    "[General]\nStartWithLastProfile=1\nVersion=2\n",
    encoding="utf-8",
)
# Target Flatpak sudah punya 1 profil lama agar cadangan keamanan ikut teruji
make_profile_files(FF_FLATPAK / "Profiles" / "flatpak-old", "lama")
(FF_FLATPAK / "profiles.ini").write_text(
    "[Install308046B0AF4A39CB]\nDefault=Profiles/flatpak-old\nLocked=1\n\n"
    "[Profile0]\nName=flatpak-old\nIsRelative=1\nPath=Profiles/flatpak-old\nDefault=1\n\n"
    "[General]\nStartWithLastProfile=1\nVersion=2\n",
    encoding="utf-8",
)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from ffvault.detector import load_profiles  # noqa: E402
from ffvault.models import FirefoxInstallation, InstallKind  # noqa: E402
from ffvault.ui.app import VaultApplication  # noqa: E402
from ffvault.ui.widgets import ResultDialog  # noqa: E402


def pump(duration: float = 0.15) -> None:
    deadline = time.monotonic() + duration
    ctx = GLib.MainContext.default()
    while time.monotonic() < deadline:
        while ctx.pending():
            ctx.iteration(False)
        time.sleep(0.01)


def wait_until(predicate, timeout: float = 8.0, desc: str = "kondisi") -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        pump(0.05)
        if predicate():
            return
    raise RuntimeError(f"Timeout menunggu {desc}")


def snapshot_widget(widget: Gtk.Widget, filename: str) -> None:
    pump(0.35)
    root = widget.get_root()
    target = root if isinstance(root, Gtk.Window) else widget
    wait_until(
        lambda: target.get_width() > 0 and target.get_height() > 0,
        timeout=2.0,
        desc=f"alokasi ukuran {filename}",
    )
    w = max(640, target.get_width())
    h = max(400, target.get_height())
    node = None
    for _ in range(3):
        paintable = Gtk.WidgetPaintable.new(target)
        snap = Gtk.Snapshot.new()
        paintable.snapshot(snap, float(w), float(h))
        node = snap.to_node()
        if node is not None:
            break
        pump(0.2)
    if node is None:
        raise RuntimeError(f"RenderNode kosong untuk {filename}")
    native = target.get_native()
    renderer = native.get_renderer()
    texture = renderer.render_texture(node, None)
    out = SHOTS / filename
    if not texture.save_to_png(str(out)):
        raise RuntimeError(f"Gagal menyimpan {out}")
    print(f"[screenshot] {out.relative_to(PROJECT)} ({w}x{h})")


def find_presented_dialog(app: VaultApplication):
    for win in Gtk.Window.list_toplevels():
        if not win.get_visible():
            continue
        if isinstance(win, Adw.Dialog):
            return win
        stack = [win]
        while stack:
            cur = stack.pop()
            if isinstance(cur, Adw.Dialog) and cur.get_visible():
                return cur
            child = cur.get_first_child()
            while child is not None:
                stack.append(child)
                child = child.get_next_sibling()
    return None


def dismiss_alert_if_present(app: VaultApplication, response: str, shot_name: str | None = None) -> bool:
    dlg = find_presented_dialog(app)
    if isinstance(dlg, Adw.AlertDialog):
        if shot_name:
            snapshot_widget(dlg, shot_name)
        dlg.emit("response", response)
        dlg.close()
        pump(0.2)
        return True
    return False


def main() -> int:
    Adw.init()
    app = VaultApplication()

    holder = {}

    def on_activate(a: VaultApplication) -> None:
        holder["app"] = a
        GLib.timeout_add(150, run_scenario, a)

    def watchdog(a: VaultApplication) -> bool:
        print("GUI_SMOKE_FAILED: watchdog timeout 30 detik")
        a.exit_code = 2
        a.quit()
        return False

    app.connect_after("activate", on_activate)
    GLib.timeout_add_seconds(30, watchdog, app)
    app.run([])
    return getattr(app, "exit_code", 0)


def run_scenario(app: VaultApplication) -> bool:
    try:
        win = app.window
        assert win is not None

        # 1. Beranda: tunggu deteksi 3 profil & ukuran selesai
        wait_until(
            lambda: len(win.current_profiles) == 3
            and all(p.size_bytes >= 0 for p in win.current_profiles),
            desc="deteksi profil di Beranda",
        )
        assert len(win.installations) == 2, f"Ekspektasi 2 instalasi, dapat {len(win.installations)}"
        snapshot_widget(win, "01-home.png")

        # 2. Buka halaman Backup lewat tombol Beranda
        win.home_page.btn_backup.emit("clicked")
        wait_until(lambda: win.nav.get_visible_page().get_title() == "Backup Profil", desc="halaman Backup")
        bpage = win.nav.get_visible_page()
        wait_until(
            lambda: all(r.profile.size_bytes >= 0 for r in bpage.selection.rows if r.profile.exists),
            desc="hitung ukuran di Backup",
        )

        # Uji tombol 'Kosongkan' lalu pilih 2 profil (default-release & Kerja & Bisnis)
        bpage.selection.select_all(False)
        assert not bpage.run_btn.get_sensitive(), "Tombol Mulai Backup harus nonaktif saat 0 dipilih"
        bpage.selection.rows[0].set_selected(True)
        bpage.selection.rows[1].set_selected(True)
        bpage.default_combo.set_selected(1)  # Kerja & Bisnis jadi Default
        pump(0.2)
        assert bpage.run_btn.get_sensitive()
        snapshot_widget(win, "02-backup-selected.png")

        # Uji 'Pilih Semua' juga bekerja
        bpage.selection.select_all(True)
        assert len(bpage.selection.selected_profiles()) == 3
        bpage.selection.rows[2].set_selected(False)  # kembali ke 2 profil
        pump(0.1)

        # 3. Jalankan Backup sungguhan (lewati peringatan file lock bila muncul)
        bpage.run_btn.emit("clicked")
        pump(0.4)
        dismiss_alert_if_present(app, "force", "02b-lock-warning.png")
        wait_until(lambda: isinstance(find_presented_dialog(app), ResultDialog), desc="dialog hasil Backup")
        rdlg = find_presented_dialog(app)
        # Cari teks peringatan bila ada untuk keperluan diagnostik
        snapshot_widget(rdlg, "03-backup-success.png")
        backups = list((FAKE_HOME / "Downloads").glob("firefox-backup-*.tar.gz"))
        assert len(backups) == 1, f"Backup tidak ditemukan: {backups}"
        rdlg.close()
        pump(0.2)

        # 4. Kembali ke Beranda lalu buka Restore (otomatis menemukan backup terbaru)
        win.nav.pop()
        pump(0.3)
        win.home_page.btn_restore.emit("clicked")
        rpage = win.nav.get_visible_page()
        wait_until(lambda: rpage.inspection is not None, desc="auto-load arsip di Restore")
        assert len(rpage.selection.selected_profiles()) == 2

        # Pilih target Firefox Flatpak
        target_idx = next(
            i for i, t in enumerate(rpage._targets) if t.kind == InstallKind.FLATPAK
        )
        rpage.target_combo.set_selected(target_idx)
        pump(0.2)
        snapshot_widget(win, "04-restore-ready.png")

        # 5. Jalankan Restore -> (peringatan lock bila ada) -> dialog konfirmasi -> pilih 'ok'
        rpage.run_btn.emit("clicked")
        pump(0.4)
        dismiss_alert_if_present(app, "force")
        wait_until(
            lambda: isinstance(find_presented_dialog(app), Adw.AlertDialog),
            desc="dialog konfirmasi restore",
        )
        confirm = find_presented_dialog(app)
        snapshot_widget(confirm, "05-restore-confirm.png")
        confirm.emit("response", "ok")
        confirm.close()
        wait_until(lambda: isinstance(find_presented_dialog(app), ResultDialog), desc="dialog hasil Restore")
        rdlg2 = find_presented_dialog(app)
        snapshot_widget(rdlg2, "06-restore-success.png")
        rdlg2.close()
        pump(0.2)

        # Verifikasi hasil restore nyata di disk
        restored, _ = load_profiles(FirefoxInstallation(InstallKind.FLATPAK, FF_FLATPAK))
        assert len(restored) == 2, f"Jumlah profil restored salah: {len(restored)}"
        assert [p.name for p in restored if p.is_default] == ["Kerja & Bisnis"]
        assert (FF_FLATPAK / "Profiles" / "bbbb.kerja" / "logins.json").is_file()
        assert list((FAKE_HOME / "Downloads").glob("firefox-pre-restore-*.tar.gz")), "Safety backup tidak dibuat"

        # 6. Uji penanganan arsip rusak di GUI
        bad = FAKE_HOME / "Downloads" / "rusak.tar.gz"
        bad.write_bytes(b"ini bukan gzip valid" * 20)
        rpage.load_archive(bad)
        wait_until(
            lambda: isinstance(find_presented_dialog(app), Adw.AlertDialog),
            desc="dialog error arsip rusak",
        )
        edlg = find_presented_dialog(app)
        snapshot_widget(edlg, "07-invalid-archive-error.png")
        edlg.emit("response", "ok")
        edlg.close()
        pump(0.2)

        print("\nGUI_SMOKE_ALL_OK")
    except Exception as exc:
        import traceback

        traceback.print_exc()
        if "bpage" in locals():
            print(
                "DIAG bpage:",
                "gen=", bpage._size_gen,
                "cancelled=", bpage._size_cancel.is_set(),
                "mapped=", bpage.get_mapped(),
                "rows=", [(r.profile.name, r.profile.exists, r.profile.size_bytes) for r in bpage.selection.rows],
            )
        print(f"\nGUI_SMOKE_FAILED: {exc}")
        app.exit_code = 1
    finally:
        app.quit()
        shutil.rmtree(TMP_ROOT, ignore_errors=True)
    return False


if __name__ == "__main__":
    raise SystemExit(main())
