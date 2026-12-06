# Firefox Profile Vault

[![Test & Build Flatpak](https://github.com/pistislitae/firefox-profile-vault/actions/workflows/build-flatpak.yml/badge.svg)](https://github.com/pistislitae/firefox-profile-vault/actions/workflows/build-flatpak.yml)
[![GitHub Release](https://img.shields.io/github/v/release/pistislitae/firefox-profile-vault)](https://github.com/pistislitae/firefox-profile-vault/releases/latest)
[![Runtime: GNOME 50](https://img.shields.io/badge/Flatpak-GNOME%2050-4a86cf)](https://flathub.org)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**Aplikasi Flatpak lintas distro Linux untuk Backup & Restore profil Mozilla Firefox secara dinamis, interaktif, dan aman.**

Dibangun dengan **Python 3 + GTK4 + Libadwaita** di atas runtime **GNOME 50** (`org.gnome.Platform//50`). Tidak ada nama profil yang di-hardcode: aplikasi membaca `profiles.ini` dan `installs.ini` secara langsung saat dijalankan, mendeteksi instalasi Firefox Native, Flatpak, Snap, maupun XDG secara otomatis, lalu menyediakan menu grafis untuk memilih profil (termasuk **Pilih Semua**) dan profil **Default** saat backup maupun restore.

![Beranda Firefox Profile Vault](screenshots/01-home.png)

---

## ✨ Fitur Utama

| Fitur | Keterangan |
|---|---|
| **Deteksi Otomatis Semua Instalasi** | Native (`~/.mozilla/firefox`), Flatpak (`~/.var/app/org.mozilla.firefox/.mozilla/firefox`), Snap (`~/snap/firefox/common/.mozilla/firefox`), XDG (`~/.config/mozilla/firefox`), plus **Pilih Folder Manual**. |
| **Pilih Profil / Pilih Semua** | Checkbox per profil + tombol **Pilih Semua** dan **Kosongkan**, baik saat **Backup** maupun **Restore**. |
| **Pilih Profil Default** | Menentukan profil yang langsung dibuka Firefox setelah restore — diperbarui pada **`profiles.ini` DAN `installs.ini`** agar dikenali oleh Firefox Native maupun Flatpak/Snap. |
| **Estimasi Ukuran Real-time** | Ukuran tiap profil dan total pilihan dihitung di latar belakang (UI tidak pernah macet). |
| **Filter Cache & Lock Cerdas** | File lock (`lock`, `.parentlock`, `parent.lock`) selalu dilewati. Cache (`cache2`, `startupCache`, `shader-cache`, `thumbnails`, DOM Cache) opsional — default **nonaktif** agar arsip jauh lebih kecil. |
| **Cadangan Keamanan Pra-Restore** | Sebelum restore menimpa instalasi tujuan, kondisi tujuan saat ini otomatis di-backup ke `firefox-pre-restore-<waktu>.tar.gz`. |
| **Dua Mode Restore** | **Ganti daftar profil aktif** (folder lama tidak dihapus; yang bertabrakan dipindah ke `OldProfiles-<waktu>`) atau **Gabungkan** (folder bentrok otomatis diberi akhiran `-restored`). |
| **Transaksional + Rollback** | Ekstrak ke staging di partisi yang sama, commit atomik, dan **rollback otomatis** jika terjadi kegagalan disk/I/O di tengah jalan. |
| **Arsip Atomik** | Backup ditulis ke `<nama>.tar.gz.part` lalu di-rename secara atomik — tidak ada file `.tar.gz` setengah jadi yang tampak valid. |
| **Bebas Error Versi & Lock** | Opsi membersihkan `compatibility.ini` & file lock saat restore mencegah dialog *"Firefox is already running"* dan konflik *downgrade* saat pindah versi/distro. |
| **Keamanan Arsip** | Menolak *path traversal* (`../`, path absolut) dan melewati symlink berbahaya yang keluar dari root profil. |
| **Kompatibel Skrip Bash Lama** | Bisa membaca & me-restore arsip `.tar.gz` yang dibuat dengan `backup-firefox-dynamic.sh` maupun arsip standar folder `firefox/`. |
| **Deteksi Firefox Berjalan** | Mendeteksi proses Firefox di host dan menyediakan tombol **Tutup Firefox** secara aman (`SIGTERM`, tanpa `SIGKILL` paksa yang berisiko merusak SQLite). |

---

## 📦 Cara 1 — Instal Langsung dari File `.flatpak` Siap Pakai (x86_64)

Unduh paket terbaru dari halaman **[GitHub Releases](https://github.com/pistislitae/firefox-profile-vault/releases/latest)**:

```text
FirefoxProfileVault-v1.0.0-x86_64.flatpak
```

Atau unduh langsung via terminal:

```bash
curl -fLO https://github.com/pistislitae/firefox-profile-vault/releases/download/v1.0.0/FirefoxProfileVault-v1.0.0-x86_64.flatpak
```

### Langkah A — Pastikan Flatpak & Flathub tersedia (sekali saja)

Jika Flatpak sudah terpasang dan remote `flathub` sudah ada, lompat ke **Langkah B**.

- **Ubuntu / Debian / Linux Mint / Pop!_OS / Zorin:**
  ```bash
  sudo apt update
  sudo apt install flatpak
  ```
  *(Khusus Ubuntu/Mint yang ingin integrasi toko aplikasi GNOME Software, opsional: `sudo apt install gnome-software-plugin-flatpak`)*

- **Fedora / Nobara:**
  ```bash
  sudo dnf install flatpak
  ```

- **Arch Linux / Manjaro / EndeavourOS / CachyOS:**
  ```bash
  sudo pacman -S flatpak
  ```

- **openSUSE Tumbleweed / Leap:**
  ```bash
  sudo zypper install flatpak
  ```

Tambahkan repositori **Flathub** (sumber runtime GNOME 50):

```bash
flatpak --user remote-add --if-not-exists flathub https://flathub.org/repo/flathub.flatpakrepo
```

### Langkah B — Instal paket aplikasi

```bash
flatpak --user install FirefoxProfileVault-v1.0.0-x86_64.flatpak
```

> Jika `org.gnome.Platform//50` belum ada di komputer Anda, Flatpak otomatis menawarkan untuk mengunduhnya dari Flathub (cukup jawab `y`).

### Langkah C — Jalankan aplikasi

Buka **menu aplikasi desktop** Anda (GNOME, KDE Plasma, XFCE, Cinnamon, Budgie, dll.) lalu cari **Firefox Profile Vault**, atau jalankan lewat terminal:

```bash
flatpak run io.github.firefoxprofilevault.App
```

> Jika ikon belum langsung muncul di menu pada sebagian distro, logout–login sekali atau jalankan `update-desktop-database ~/.local/share/applications`.

---

## 🛠️ Cara 2 — Build Sendiri dari Source (Semua Arsitektur, termasuk ARM64)

Cocok jika Anda memodifikasi kode atau memakai perangkat **ARM64/aarch64** (mis. Raspberry Pi 4/5, Pinebook, Apple Silicon VM, Asahi Linux).

1. Instal alat build:
   ```bash
   # Ubuntu/Debian/Mint:
   sudo apt install flatpak flatpak-builder python3
   # Fedora:
   sudo dnf install flatpak flatpak-builder python3
   # Arch/Manjaro:
   sudo pacman -S flatpak flatpak-builder python
   # openSUSE:
   sudo zypper install flatpak flatpak-builder python3
   ```
2. Clone repositori lalu jalankan skrip build otomatis:
   ```bash
   git clone https://github.com/pistislitae/firefox-profile-vault.git
   cd firefox-profile-vault
   chmod +x build-flatpak.sh
   ./build-flatpak.sh --install
   ```

Skrip tersebut otomatis:
1. Menjalankan **14 unit & integration test** mesin backup/restore.
2. Menambahkan remote Flathub bila belum ada.
3. Mengunduh `org.gnome.Platform//50` & `org.gnome.Sdk//50` sesuai arsitektur CPU Anda.
4. Mem-build aplikasi dengan `flatpak-builder`.
5. Menghasilkan `FirefoxProfileVault-v1.0.0-<arsitektur>.flatpak` beserta **SHA-256**.
6. Langsung menginstalnya jika diberi opsi `--install`.

---

## 📖 Cara Menggunakan

### Melakukan Backup

![Halaman Backup](screenshots/02-backup-selected.png)

1. Di **Beranda**, pastikan **Instalasi Terdeteksi** menunjuk ke Firefox yang ingin Anda cadangkan.
2. Klik **Backup Profil**.
3. Centang profil yang diinginkan — atau klik **Pilih Semua** untuk seluruh profil.
4. Pada **Profil Default di Backup**, pilih profil yang nantinya akan menjadi default saat direstore.
5. Biarkan **Sertakan File Cache** nonaktif agar ukuran arsip kecil (aktifkan hanya jika benar-benar perlu).
6. Periksa **Simpan ke File** (default: `~/Downloads/firefox-backup-YYYY-MM-DD_HHMMSS.tar.gz`), klik **Ubah...** bila ingin menyimpan ke flashdisk/partisi lain.
7. Klik **Mulai Backup**. Jika Firefox masih berjalan, pilih **Tutup Firefox & Lanjut** agar database tersimpan rapi sebelum disalin.

### Melakukan Restore (Termasuk Pindah ke Distro Baru)

![Halaman Restore](screenshots/04-restore-ready.png)

1. Salin file `.tar.gz` hasil backup ke komputer/distro tujuan (mis. ke folder `Downloads`).
2. Buka aplikasi → klik **Restore Profil**.
   - Aplikasi otomatis memuat arsip backup terbaru di `Downloads`, atau klik **Pilih File...**.
3. Centang profil dari arsip yang ingin dipulihkan (atau **Pilih Semua**).
4. Pilih **Instalasi Firefox Tujuan**:
   - Pilih **Native** jika Anda memakai Firefox dari repo distro.
   - Pilih **Flatpak** jika Anda memakai Firefox dari Flathub.
   - Jika Firefox belum pernah dijalankan sama sekali, folder tujuan akan dibuat otomatis.
5. Pilih **Mode Pemulihan**:
   - **Ganti daftar profil aktif** *(disarankan saat pindah mesin/distro)*: daftar profil aktif disamakan dengan pilihan Anda. Folder lama tetap aman di disk & di dalam cadangan keamanan.
   - **Gabungkan dengan profil yang sudah ada**: profil lama dipertahankan; jika nama folder sama, hasil restore diberi akhiran `-restored`.
6. Pilih **Profil Default Setelah Restore**.
7. Biarkan **Cadangan Keamanan Otomatis** dan **Bersihkan File Lock & Penanda Versi** aktif.
8. Klik **Mulai Restore** → periksa ringkasan → **Mulai Restore**.
9. Selesai! Buka Mozilla Firefox — profil pilihan Anda langsung aktif lengkap dengan bookmark, password (`logins.json` + `key4.db`), ekstensi, pengaturan, dan sesi tab.

---

## 🛡️ Bagaimana Aplikasi Ini Mencegah Error

| Masalah umum pada skrip manual | Solusi di Firefox Profile Vault |
|---|---|
| `awk` gagal jika urutan `Name`/`Path` terbalik, ada karakter `=` / `\|` pada nama, atau CRLF | Parser INI khusus Mozilla (`mozini.py`): menunggu akhir section, memisah pada `=` pertama, mendukung BOM & CRLF, mengurutkan `[ProfileN]` secara numerik. |
| Memilih nomor yang sama dua kali (`1 1 3`) menggandakan entri `Path` | Checkbox GUI secara struktur tidak mungkin menduplikasi profil; engine juga memvalidasi `realpath` sumber. |
| Profil `IsRelative=0` (path absolut) rusak saat pindah komputer | Otomatis dinormalisasi ke `Profiles/<nama-folder>` di dalam arsip. |
| Setelah restore ke Flatpak/distro lain, Firefox malah membuat profil kosong baru | Seluruh hash `[Install*]` dari target **dan** arsip diperbarui di `profiles.ini` + `installs.ini` menuju profil Default pilihan, ditambah `Default=1` tunggal. |
| Error *"Firefox is already running"* setelah restore | `lock` / `.parentlock` / `parent.lock` dilewati saat backup dan dibersihkan saat restore. |
| Peringatan *"older version of Firefox"* | Opsi pembersihan `compatibility.ini` saat restore. |
| File lama tercampur dengan hasil restore dan merusak database | Mode Ganti memindahkan folder bertabrakan ke `OldProfiles-<waktu>` terlebih dahulu, bukan menimpa file di dalamnya. |
| Arsip korup setengah jadi saat disk penuh / dibatalkan | Cek ruang disk di awal + penulisan `.part` + `fsync` + `os.replace()` atomik; file `.part` dihapus saat gagal/batal. |
| Restore gagal di tengah jalan merusak profil aktif | Staging di partisi tujuan + pencatatan seluruh pemindahan + **rollback otomatis** folder & file INI ke kondisi semula. |
| Arsip jahat menimpa file di luar folder (`../../etc/...`) | Validasi ketat seluruh nama member tar & pelacakan stack komponen symlink sebelum menulis apa pun. |

---

## 🔐 Catatan Izin Sandbox Flatpak

Secara default aplikasi hanya diberi akses ke lokasi yang diperlukan:
- `~/.mozilla` (Firefox Native)
- `~/.config/mozilla` (XDG)
- `~/.var/app/org.mozilla.firefox` (Firefox Flatpak)
- `~/snap/firefox` (Firefox Snap)
- `xdg-download` & `xdg-documents`
- **XDG Desktop Portal** (`Gtk.FileDialog`): tombol **Ubah... / Pilih File... / Pilih Folder Manual...** memberi akses aman ke lokasi lain yang Anda pilih sendiri tanpa membuka seluruh isi home.
- `org.freedesktop.Flatpak`: hanya dipakai `flatpak-spawn --host` untuk memeriksa & menutup Firefox secara aman (`SIGTERM`). Jika izin ini Anda cabut lewat Flatseal, aplikasi tetap berjalan normal — hanya saja Anda diminta menutup Firefox secara manual.

Jika Anda memakai **portable Firefox di lokasi kustom permanen** (mis. `/opt/firefox-profiles`) dan ingin akses permanen tanpa memilih ulang lewat portal:

```bash
flatpak --user override --filesystem=/opt/firefox-profiles io.github.firefoxprofilevault.App
```

---

## 🧪 Mode Pengembangan & Pengujian

Menjalankan langsung dari source tanpa Flatpak (butuh `python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1` ≥ 1.5):

```bash
# Debian/Ubuntu: sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1
# Fedora:        sudo dnf install python3-gobject gtk4 libadwaita
# Arch:          sudo pacman -S python-gobject gtk4 libadwaita

./run-dev.sh
```

Menjalankan pengujian:

```bash
# 14 unit & integration test core (tanpa dependensi eksternal)
python3 -m unittest discover -s tests -v

# Smoke test GUI end-to-end + screenshot otomatis (butuh xvfb & dbus-run-session)
GSK_RENDERER=cairo GTK_A11Y=none xvfb-run -a dbus-run-session -- python3 tests/smoke_gui.py
```

---

## 📁 Struktur Proyek

```text
FirefoxProfileVault/
├── FirefoxProfileVault-v1.0.0-x86_64.flatpak   # Paket siap instal (x86_64)
├── io.github.firefoxprofilevault.App.json      # Manifest Flatpak (GNOME 50)
├── build-flatpak.sh                            # Skrip build + test + bundle 1 perintah
├── run-dev.sh                                  # Jalankan dari source tanpa Flatpak
├── data/
│   ├── io.github.firefoxprofilevault.App.desktop
│   ├── io.github.firefoxprofilevault.App.metainfo.xml
│   └── io.github.firefoxprofilevault.App.svg
├── src/
│   ├── firefox-profile-vault                   # Peluncur utama
│   └── ffvault/
│       ├── mozini.py                           # Parser/penulis profiles.ini & installs.ini
│       ├── detector.py                         # Deteksi instalasi, ukuran, lock, & proses host
│       ├── archive.py                          # Validasi tar, penulisan atomik, ekstrak streaming
│       ├── engine.py                           # Backup plan & restore transaksional + rollback
│       ├── models.py / constants.py / errors.py / utils.py
│       └── ui/                                 # GTK4 / Libadwaita (Beranda, Backup, Restore, Dialog)
├── tests/
│   ├── test_core.py                            # 14 unit & integration test
│   └── smoke_gui.py                            # Uji GUI end-to-end + screenshot
└── screenshots/                                # Hasil tangkapan layar uji nyata (termasuk di dalam Flatpak)
```

---

## 🗑️ Uninstall

```bash
flatpak --user uninstall io.github.firefoxprofilevault.App
# Opsional, hapus runtime GNOME 50 yang tidak terpakai aplikasi lain:
flatpak --user uninstall --unused
```

## 📄 Lisensi

Dirilis di bawah lisensi **MIT** — lihat berkas [LICENSE](LICENSE).
*Mozilla Firefox adalah merek dagang Mozilla Foundation; proyek ini adalah alat utilitas independen dan tidak berafiliasi dengan Mozilla.*
