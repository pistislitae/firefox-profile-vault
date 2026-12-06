#!/usr/bin/env bash
# Jalankan aplikasi langsung dari source tree (tanpa Flatpak) untuk pengembangan.
# Membutuhkan: python3, python3-gi, GTK4 (gir1.2-gtk-4.0), Libadwaita (gir1.2-adw-1).
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
export PYTHONPATH="$(pwd)/src${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m ffvault "$@"
