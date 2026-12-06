# Changelog

Semua perubahan penting pada proyek ini didokumentasikan di berkas ini.

## [1.0.0] - 2026-12-06

### Added
- Aplikasi desktop GTK4 / Libadwaita berbahasa Indonesia, dikemas sebagai Flatpak di atas `org.gnome.Platform//50`.
- Deteksi otomatis instalasi Firefox Native, Flatpak (Flathub), Snap, XDG, dan folder kustom.
- Dynamic parsing `profiles.ini` & `installs.ini` tanpa hardcode nama profil (termasuk normalisasi `IsRelative=0`).
- Menu pilih profil satu per satu / **Pilih Semua** / **Kosongkan** pada Backup maupun Restore.
- Pemilihan profil **Default** yang disinkronkan ke `profiles.ini` dan `installs.ini` lintas instalasi.
- Estimasi ukuran profil asinkron, pengecualian file lock wajib, dan pengecualian cache opsional.
- Cadangan keamanan otomatis pra-restore, mode **Ganti** / **Gabung**, karantina `OldProfiles-<waktu>`.
- Restore transaksional dengan **rollback otomatis** dan penulisan arsip atomik (`.part` + `fsync` + `os.replace`).
- Validasi keamanan arsip tar terhadap path traversal, device node/FIFO, dan symlink eksternal.
- Dukungan membaca arsip `.tar.gz` dari skrip `backup-firefox-dynamic.sh`.
- Deteksi proses Firefox di host & penutupan aman (`SIGTERM`) via `flatpak-spawn --host` bila diizinkan.
- 14 unit & integration test (`tests/test_core.py`), smoke test GUI end-to-end (`tests/smoke_gui.py`), dan GitHub Actions CI.
