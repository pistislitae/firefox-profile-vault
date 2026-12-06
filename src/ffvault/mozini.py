"""Parser & penulis INI khusus Mozilla (profiles.ini dan installs.ini).

Berbeda dengan configparser standar:
- Mempertahankan huruf besar/kecil key (Name, Path, IsRelative, Default, Locked).
- Tidak gagal pada key duplikat atau karakter '=' / '|' / '%' di dalam nilai.
- Urutan [ProfileN] diurutkan secara numerik (Profile2 sebelum Profile10).
- Mendukung BOM UTF-8 dan line ending CRLF/LF.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re

_PROFILE_RE = re.compile(r"^Profile(\d+)$", re.IGNORECASE)
_INSTALL_SECTION_RE = re.compile(r"^Install([0-9A-Fa-f]{8,})$")
_INSTALL_HASH_RE = re.compile(r"^[0-9A-Fa-f]{8,}$")


@dataclass
class IniSection:
    name: str
    entries: list[tuple[str, str]] = field(default_factory=list)

    def get(self, key: str, default: str | None = None) -> str | None:
        key_l = key.lower()
        for k, v in self.entries:
            if k.lower() == key_l:
                return v
        return default

    def set(self, key: str, value: str) -> None:
        key_l = key.lower()
        replaced = False
        new_entries: list[tuple[str, str]] = []
        for k, v in self.entries:
            if k.lower() == key_l:
                if not replaced:
                    new_entries.append((key, value))
                    replaced = True
                # buang duplikat key yang sama
            else:
                new_entries.append((k, v))
        if not replaced:
            new_entries.append((key, value))
        self.entries = new_entries

    def remove(self, key: str) -> None:
        key_l = key.lower()
        self.entries = [(k, v) for k, v in self.entries if k.lower() != key_l]


@dataclass
class MozillaIni:
    sections: list[IniSection] = field(default_factory=list)
    preamble: list[str] = field(default_factory=list)

    @classmethod
    def parse(cls, text: str) -> "MozillaIni":
        if text.startswith("\ufeff"):
            text = text[1:]
        ini = cls()
        current: IniSection | None = None
        for raw in text.splitlines():
            line = raw.strip()
            if not line:
                continue
            if line.startswith((";", "#")):
                if current is None:
                    ini.preamble.append(line)
                continue
            if line.startswith("[") and line.endswith("]"):
                sec_name = line[1:-1].strip()
                current = ini.get_or_add_section(sec_name)
                continue
            if current is not None and "=" in raw:
                key, _, value = raw.partition("=")
                key = key.strip()
                if key:
                    current.entries.append((key, value.strip()))
        return ini

    @classmethod
    def read(cls, path) -> "MozillaIni":
        data = path.read_bytes()
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
        return cls.parse(text)

    def dumps(self) -> str:
        blocks: list[str] = []
        for sec in self.sections:
            lines = [f"[{sec.name}]"]
            for k, v in sec.entries:
                lines.append(f"{k}={v}")
            blocks.append("\n".join(lines))
        if not blocks:
            return ""
        return "\n\n".join(blocks) + "\n"

    def write_atomic(self, path) -> None:
        """Tulis ke file sementara di direktori yang sama lalu rename atomik."""
        import os

        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".ffvault-new")
        payload = self.dumps().encode("utf-8")
        with open(tmp, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    def get_section(self, name: str) -> IniSection | None:
        name_l = name.lower()
        for sec in self.sections:
            if sec.name.lower() == name_l:
                return sec
        return None

    def get_or_add_section(self, name: str) -> IniSection:
        existing = self.get_section(name)
        if existing is not None:
            return existing
        sec = IniSection(name)
        self.sections.append(sec)
        return sec

    def remove_section(self, name: str) -> None:
        name_l = name.lower()
        self.sections = [s for s in self.sections if s.name.lower() != name_l]

    def profile_sections(self) -> list[IniSection]:
        numbered: list[tuple[int, int, IniSection]] = []
        others: list[IniSection] = []
        for pos, sec in enumerate(self.sections):
            m = _PROFILE_RE.match(sec.name)
            if m:
                numbered.append((int(m.group(1)), pos, sec))
            elif sec.name.lower().startswith("profile"):
                others.append(sec)
        numbered.sort(key=lambda t: (t[0], t[1]))
        return [s for _, _, s in numbered] + others

    def install_hashes(self) -> list[str]:
        """Ambil hash instalasi dari [Install<HASH>] maupun [<HASH>] (installs.ini)."""
        hashes: list[str] = []
        for sec in self.sections:
            m = _INSTALL_SECTION_RE.match(sec.name)
            h = m.group(1) if m else (sec.name if _INSTALL_HASH_RE.match(sec.name) else None)
            if h and h not in hashes:
                hashes.append(h)
        return hashes


def normalize_ini_path(value: str) -> str:
    """Normalisasi pemisah path dari INI ke format POSIX tanpa './' atau trailing '/'."""
    import posixpath

    v = value.strip().replace("\\", "/")
    # Jangan ubah root '/' atau drive Windows menjadi relatif secara paksa di sini;
    # cukup normpath untuk perbandingan.
    norm = posixpath.normpath(v)
    return norm


def is_safe_relative_path(value: str) -> bool:
    """True bila value adalah path relatif aman (tanpa '..', root, atau drive)."""
    import posixpath

    if not value or value.strip() == "":
        return False
    v = value.replace("\\", "/")
    if v.startswith("/") or re.match(r"^[A-Za-z]:", v):
        return False
    parts = [p for p in v.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return False
    return posixpath.normpath("/".join(parts)) not in (".", "..", "")
