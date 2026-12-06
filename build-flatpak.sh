#!/usr/bin/env bash
# =============================================================================
# build-flatpak.sh — Build & kemas Firefox Profile Vault menjadi file .flatpak
# Berfungsi di semua distro Linux (Ubuntu/Debian/Mint, Fedora, Arch, openSUSE, dll.)
#
# Penggunaan:
#   ./build-flatpak.sh               # uji + build + buat file .flatpak
#   ./build-flatpak.sh --install     # build lalu langsung instal ke user saat ini
#   ./build-flatpak.sh --skip-tests  # lewati unit test
#   ./build-flatpak.sh --system      # gunakan instalasi Flatpak system (default: --user)
# =============================================================================
set -euo pipefail

APP_ID="io.github.firefoxprofilevault.App"
MANIFEST="${APP_ID}.json"
RUNTIME_VERSION="$(/usr/bin/env python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["runtime-version"])' "$MANIFEST" 2>/dev/null || echo "50")"
APP_VERSION="$(python3 -c 'import sys; sys.path.insert(0, "src"); import ffvault; print(ffvault.APP_VERSION)' 2>/dev/null || echo "1.0.0")"

DO_INSTALL=0
RUN_TESTS=1
FLATPAK_MODE="--user"

for arg in "$@"; do
    case "$arg" in
        --install) DO_INSTALL=1 ;;
        --skip-tests) RUN_TESTS=0 ;;
        --system) FLATPAK_MODE="--system" ;;
        -h|--help)
            grep '^# ' "$0" | head -n 11 | sed 's/^# //'
            exit 0
            ;;
        *) echo "[!] Opsi tidak dikenal: $arg" >&2; exit 2 ;;
    esac
done

cd "$(dirname "$(readlink -f "$0")")"

echo "=========================================================="
echo " Firefox Profile Vault — Flatpak Builder"
echo " Runtime : org.gnome.Platform//${RUNTIME_VERSION}"
echo " Mode    : ${FLATPAK_MODE}"
echo "=========================================================="

# 1. Periksa dependensi alat build
MISSING=()
command -v flatpak >/dev/null 2>&1 || MISSING+=("flatpak")
command -v flatpak-builder >/dev/null 2>&1 || MISSING+=("flatpak-builder")

if [ "${#MISSING[@]}" -gt 0 ]; then
    echo "[!] Alat berikut belum terpasang: ${MISSING[*]}"
    echo ""
    echo "Instal sesuai distro Anda:"
    echo "  • Ubuntu / Debian / Linux Mint / Pop!_OS :"
    echo "      sudo apt update && sudo apt install flatpak flatpak-builder"
    echo "  • Fedora / Nobara / RHEL (EPEL)          :"
    echo "      sudo dnf install flatpak flatpak-builder"
    echo "  • Arch / Manjaro / EndeavourOS           :"
    echo "      sudo pacman -S flatpak flatpak-builder"
    echo "  • openSUSE Tumbleweed / Leap             :"
    echo "      sudo zypper install flatpak flatpak-builder"
    exit 1
fi

# 2. Jalankan unit test core (stdlib saja, tanpa dependensi tambahan)
if [ "$RUN_TESTS" -eq 1 ]; then
    if command -v python3 >/dev/null 2>&1; then
        echo ""
        echo "[*] Menjalankan unit test mesin backup & restore..."
        python3 -m unittest discover -s tests -v
    else
        echo "[!] python3 tidak ditemukan; unit test dilewati."
    fi
fi

# 3. Pastikan remote Flathub tersedia
if ! flatpak "${FLATPAK_MODE}" remotes --columns=name 2>/dev/null | grep -qx "flathub"; then
    echo ""
    echo "[*] Menambahkan remote Flathub..."
    flatpak "${FLATPAK_MODE}" remote-add --if-not-exists flathub \
        https://flathub.org/repo/flathub.flatpakrepo
fi

# 4. Pastikan runtime & SDK tersedia
ARCH="$(flatpak --default-arch)"
for ref in "runtime/org.gnome.Platform/${ARCH}/${RUNTIME_VERSION}" "runtime/org.gnome.Sdk/${ARCH}/${RUNTIME_VERSION}"; do
    if ! flatpak "${FLATPAK_MODE}" info "$ref" >/dev/null 2>&1; then
        echo ""
        echo "[*] Menginstal $ref dari Flathub..."
        flatpak "${FLATPAK_MODE}" install -y --noninteractive flathub "$ref"
    fi
done

# 5. Build aplikasi ke repo lokal
# OSTree membutuhkan O_TMPFILE/fsync native; jika proyek berada di FUSE (sshfs,
# JuiceFS, gocryptfs, dll.), alihkan build+repo+state ke filesystem native yang sama.
FS_TYPE="$(stat -f -c %T . 2>/dev/null || echo unknown)"
EXTRA_BUILDER_ARGS=()
if [[ "$FS_TYPE" == *fuse* || -n "${FFVAULT_BUILD_ROOT:-}" ]]; then
    WORK_ROOT="${FFVAULT_BUILD_ROOT:-${TMPDIR:-/var/tmp}/ffvault-flatpak-build-$(id -u)}"
    mkdir -p "${WORK_ROOT}"
    BUILD_DIR="${WORK_ROOT}/_build"
    REPO_DIR="${WORK_ROOT}/_repo"
    EXTRA_BUILDER_ARGS=(--state-dir="${WORK_ROOT}/_state" --disable-rofiles-fuse)
    echo "[i] Filesystem '${FS_TYPE}' terdeteksi; menggunakan area build: ${WORK_ROOT}"
else
    BUILD_DIR="_build"
    REPO_DIR="_repo"
fi

echo ""
echo "[*] Membangun paket Flatpak..."
flatpak-builder "${FLATPAK_MODE}" --force-clean \
    "${EXTRA_BUILDER_ARGS[@]}" \
    --repo="${REPO_DIR}" \
    "${BUILD_DIR}" "${MANIFEST}"

# 6. Ekspor menjadi satu file .flatpak portabel
# Buat bundle di sebelah REPO_DIR (filesystem native) karena OSTree memakai O_TMPFILE,
# lalu salin ke direktori proyek secara aman (kompatibel juga dengan FUSE).
BUNDLE="FirefoxProfileVault-v${APP_VERSION}-${ARCH}.flatpak"
NATIVE_BUNDLE="$(dirname "${REPO_DIR}")/${BUNDLE}"
rm -f "${NATIVE_BUNDLE}"
echo ""
echo "[*] Mengekspor bundle: ${BUNDLE}"
flatpak build-bundle \
    --runtime-repo=https://flathub.org/repo/flathub.flatpakrepo \
    "${REPO_DIR}" "${NATIVE_BUNDLE}" "${APP_ID}"

if [ ! -s "${NATIVE_BUNDLE}" ]; then
    echo "[!] Gagal membuat bundle .flatpak (file kosong/tidak ada)." >&2
    exit 1
fi

STAGE_BUNDLE="./${BUNDLE}.new.$$"
trap 'rm -f "${STAGE_BUNDLE}"' EXIT
cat "${NATIVE_BUNDLE}" > "${STAGE_BUNDLE}"
mv -f "${STAGE_BUNDLE}" "${BUNDLE}"
trap - EXIT

echo ""
echo "=========================================================="
echo " BUILD BERHASIL!"
echo " File     : $(pwd)/${BUNDLE}"
echo " Ukuran   : $(du -h "${BUNDLE}" | cut -f1)"
if command -v sha256sum >/dev/null 2>&1; then
    echo " SHA-256  : $(sha256sum "${BUNDLE}" | cut -d' ' -f1)"
fi
echo "=========================================================="

if [ "$DO_INSTALL" -eq 1 ]; then
    echo ""
    echo "[*] Menginstal aplikasi (${FLATPAK_MODE})..."
    flatpak "${FLATPAK_MODE}" install -y "${BUNDLE}"
    echo ""
    echo "[✓] Terpasang! Jalankan dari menu aplikasi desktop Anda, atau:"
    echo "    flatpak run ${APP_ID}"
else
    echo ""
    echo "Untuk menginstal sekarang:"
    echo "  flatpak ${FLATPAK_MODE} install ${BUNDLE}"
    echo "Lalu jalankan:"
    echo "  flatpak run ${APP_ID}"
fi
