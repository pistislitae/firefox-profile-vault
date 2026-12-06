"""Hierarki exception dengan pesan ramah pengguna (Bahasa Indonesia) + detail teknis."""

from __future__ import annotations


class VaultError(Exception):
    """Kesalahan operasional yang aman ditampilkan ke pengguna."""

    def __init__(self, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail

    def __str__(self) -> str:
        return self.message


class OperationCancelled(VaultError):
    """Operasi dibatalkan pengguna; file sementara harus dibersihkan."""

    def __init__(self, message: str = "Operasi dibatalkan oleh pengguna.") -> None:
        super().__init__(message)


class ArchiveValidationError(VaultError):
    """Arsip backup rusak, tidak dikenali, atau mengandung path berbahaya."""


class DiskSpaceError(VaultError):
    """Ruang disk kosong tidak mencukupi."""


class ProfileNotFoundError(VaultError):
    """Folder profil atau profiles.ini tidak ditemukan."""
