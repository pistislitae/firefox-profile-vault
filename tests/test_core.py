"""Unit & integration tests untuk core Firefox Profile Vault (tanpa dependensi eksternal).

Jalankan:  python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import io
import os
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ffvault.archive import inspect_archive  # noqa: E402
from ffvault.detector import detect_installations, load_profiles  # noqa: E402
from ffvault.engine import run_backup, run_restore  # noqa: E402
from ffvault.errors import (  # noqa: E402
    ArchiveValidationError,
    OperationCancelled,
    VaultError,
)
from ffvault.models import (  # noqa: E402
    BackupOptions,
    FirefoxInstallation,
    InstallKind,
    RestoreMode,
    RestoreOptions,
)
from ffvault.mozini import MozillaIni  # noqa: E402


def make_profile_files(root: Path, marker: str = "v1") -> None:
    (root / "cache2" / "entries").mkdir(parents=True, exist_ok=True)
    (root / "cache2" / "entries" / "BIGCACHE").write_bytes(b"X" * 5000)
    (root / "storage" / "default" / "https+++example.com" / "cache").mkdir(
        parents=True, exist_ok=True
    )
    (root / "storage" / "default" / "https+++example.com" / "cache" / "c").write_bytes(
        b"Y" * 3000
    )
    (root / "storage" / "default" / "https+++example.com" / "idb").mkdir(
        parents=True, exist_ok=True
    )
    (root / "storage" / "default" / "https+++example.com" / "idb" / "db.sqlite").write_text(
        f"indexeddb-{marker}", encoding="utf-8"
    )
    (root / "sessionstore-backups").mkdir(parents=True, exist_ok=True)
    (root / "sessionstore-backups" / "recovery.jsonlz4").write_text(marker, encoding="utf-8")
    (root / "places.sqlite").write_text(f"places-{marker}", encoding="utf-8")
    (root / "logins.json").write_text(f'{{"marker": "{marker}"}}', encoding="utf-8")
    (root / "prefs.js").write_text(f'user_pref("test.marker", "{marker}");\n', encoding="utf-8")
    (root / "compatibility.ini").write_text(
        "[Compatibility]\nLastVersion=999.0\n", encoding="utf-8"
    )
    os.symlink("127.0.0.1:+99999", root / "lock")
    (root / ".parentlock").write_text("", encoding="utf-8")


def populate_native_home(home: Path, abs_profile_dir: Path) -> FirefoxInstallation:
    ff = home / ".mozilla" / "firefox"
    (ff / "Profiles").mkdir(parents=True, exist_ok=True)
    make_profile_files(ff / "Profiles" / "aaaa.default-release", "release")
    make_profile_files(ff / "Profiles" / "bbbb.kerja", "kerja")
    make_profile_files(abs_profile_dir, "absolut")
    (ff / "profiles.ini").write_text(
        "[Install4F96D1932A9F858E]\n"
        "Default=Profiles/aaaa.default-release\n"
        "Locked=1\n\n"
        "[Profile2]\n"
        "Name=Absolut=Keren|1\n"
        "IsRelative=0\n"
        f"Path={abs_profile_dir}\n\n"
        "[Profile10]\n"
        "Name=Kerja & Bisnis\n"
        "IsRelative=1\n"
        "Path=Profiles/bbbb.kerja\n\n"
        "[Profile0]\n"
        "Name=default-release\n"
        "IsRelative=1\n"
        "Path=Profiles/aaaa.default-release\n"
        "Default=1\n\n"
        "[General]\n"
        "StartWithLastProfile=1\n"
        "Version=2\n",
        encoding="utf-8",
    )
    (ff / "installs.ini").write_text(
        "[4F96D1932A9F858E]\nDefault=Profiles/aaaa.default-release\nLocked=1\n\n"
        "[308046B0AF4A39CB]\nDefault=Profiles/bbbb.kerja\nLocked=1\n",
        encoding="utf-8",
    )
    return FirefoxInstallation(kind=InstallKind.NATIVE, root=ff)


class MozIniTests(unittest.TestCase):
    def test_numeric_order_and_special_chars(self) -> None:
        text = (
            "\ufeff[Profile10]\r\nName=Sepuluh=a|b\r\nPath=Profiles/p10\r\n"
            "[Profile2]\r\nName=Dua\r\nPath=Profiles/p2\r\nDefault=1\r\n"
        )
        ini = MozillaIni.parse(text)
        secs = ini.profile_sections()
        self.assertEqual([s.name for s in secs], ["Profile2", "Profile10"])
        self.assertEqual(secs[1].get("Name"), "Sepuluh=a|b")
        self.assertEqual(secs[0].get("default"), "1")
        out = ini.dumps()
        self.assertIn("Name=Sepuluh=a|b", out)
        self.assertIn("[Profile2]", out)

    def test_duplicate_keys_deduplicated_on_set(self) -> None:
        ini = MozillaIni.parse("[Profile0]\nDefault=1\nDefault=1\nName=x\n")
        sec = ini.profile_sections()[0]
        sec.remove("Default")
        sec.set("Name", "baru")
        self.assertNotIn("Default=", ini.dumps())
        self.assertEqual(sec.get("Name"), "baru")


class DetectorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ffvault-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_detect_and_symlink_dedupe(self) -> None:
        home = self.tmp / "home"
        native = home / ".mozilla" / "firefox"
        native.mkdir(parents=True)
        flatpak = home / ".var" / "app" / "org.mozilla.firefox" / ".mozilla" / "firefox"
        flatpak.parent.mkdir(parents=True)
        os.symlink(native, flatpak)
        snap = home / "snap" / "firefox" / "common" / ".mozilla" / "firefox"
        snap.mkdir(parents=True)

        installs = detect_installations(home)
        kinds = [i.kind for i in installs]
        self.assertEqual(kinds, [InstallKind.NATIVE, InstallKind.SNAP])

    def test_load_profiles_priority_and_missing_folder(self) -> None:
        home = self.tmp / "home"
        abs_dir = self.tmp / "ext" / "profil-abs"
        inst = populate_native_home(home, abs_dir)
        profiles, warnings = load_profiles(inst)
        self.assertEqual(warnings, [])
        self.assertEqual(
            [p.name for p in profiles],
            ["default-release", "Absolut=Keren|1", "Kerja & Bisnis"],
        )
        # installs.ini dibaca lebih dulu: hash pertama menunjuk aaaa.default-release
        defaults = [p.name for p in profiles if p.is_default]
        self.assertEqual(defaults, ["default-release"])
        abs_p = profiles[1]
        self.assertFalse(abs_p.is_relative)
        self.assertTrue(abs_p.exists)


class BackupRestoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ffvault-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.dl = self.home / "Downloads"
        self.dl.mkdir(parents=True)
        self.abs_dir = self.tmp / "ext" / "profil-abs"
        self.inst = populate_native_home(self.home, self.abs_dir)
        self.profiles, _ = load_profiles(self.inst)

    def _backup(self, names: list[str], default_name: str, out_name: str = "backup.tar.gz") -> Path:
        selected = [p for p in self.profiles if p.name in names]
        # Pertahankan urutan names
        selected.sort(key=lambda p: names.index(p.name))
        default_path = next(p.path for p in selected if p.name == default_name)
        out = self.dl / out_name
        updates = []
        res = run_backup(
            BackupOptions(
                installation=self.inst,
                profiles=selected,
                default_profile_path=default_path,
                output_file=out,
                include_cache=False,
            ),
            progress_cb=updates.append,
        )
        self.assertEqual(res.output_file, out)
        self.assertTrue(out.is_file())
        self.assertFalse((self.dl / (out_name + ".part")).exists())
        self.assertGreater(len(updates), 0)
        self.assertEqual(updates[-1].fraction, 1.0)
        return out

    def test_backup_excludes_cache_locks_and_normalizes_absolute(self) -> None:
        out = self._backup(
            ["default-release", "Kerja & Bisnis", "Absolut=Keren|1"], "Kerja & Bisnis"
        )
        insp = inspect_archive(out)
        self.assertTrue(insp.has_manifest)
        self.assertEqual(len(insp.profiles), 3)
        by_name = {p.name: p for p in insp.profiles}
        self.assertTrue(by_name["Kerja & Bisnis"].is_default)
        self.assertEqual(by_name["Absolut=Keren|1"].path, "Profiles/profil-abs")
        # Ukuran tidak memuat cache2 (5000B) dan DOM cache (3000B)
        for p in insp.profiles:
            self.assertLess(p.size_bytes, 4000)
            self.assertGreater(p.size_bytes, 10)

        with tarfile.open(out, "r:gz") as tf:
            names = tf.getnames()
            self.assertIn("manifest.json", names)
            self.assertIn("firefox/profiles.ini", names)
            self.assertIn("firefox/installs.ini", names)
            self.assertFalse(any("cache2" in n for n in names))
            self.assertFalse(any(n.endswith("/lock") or n.endswith("/.parentlock") for n in names))
            ini_text = tf.extractfile("firefox/profiles.ini").read().decode("utf-8")
            self.assertIn("[Install308046B0AF4A39CB]\nDefault=Profiles/bbbb.kerja", ini_text)

    def test_restore_replace_fresh_flatpak_target(self) -> None:
        out = self._backup(["default-release", "Kerja & Bisnis"], "Kerja & Bisnis")
        insp = inspect_archive(out)
        target = FirefoxInstallation(
            kind=InstallKind.FLATPAK,
            root=self.home / ".var" / "app" / "org.mozilla.firefox" / ".mozilla" / "firefox",
        )
        with mock.patch("ffvault.engine.downloads_dir", return_value=self.dl):
            res = run_restore(
                RestoreOptions(
                    archive_file=out,
                    target=target,
                    profiles=insp.profiles,
                    default_archive_path="Profiles/bbbb.kerja",
                    mode=RestoreMode.REPLACE,
                    safety_backup=True,
                    clean_locks_and_compat=True,
                )
            )
        self.assertIsNone(res.safety_backup_file)  # target masih kosong
        self.assertEqual(res.default_name, "Kerja & Bisnis")
        restored_profiles, _ = load_profiles(target)
        self.assertEqual(len(restored_profiles), 2)
        self.assertEqual([p.name for p in restored_profiles if p.is_default], ["Kerja & Bisnis"])
        kerja_dir = target.root / "Profiles" / "bbbb.kerja"
        self.assertEqual((kerja_dir / "places.sqlite").read_text(), "places-kerja")
        self.assertFalse((kerja_dir / "compatibility.ini").exists())
        self.assertFalse(os.path.lexists(kerja_dir / "lock"))
        self.assertTrue((target.root / "installs.ini").is_file())
        installs_txt = (target.root / "installs.ini").read_text()
        self.assertIn("[4F96D1932A9F858E]\nDefault=Profiles/bbbb.kerja", installs_txt)
        self.assertIn("[308046B0AF4A39CB]\nDefault=Profiles/bbbb.kerja", installs_txt)
        # Tidak ada sisa staging
        self.assertFalse(list(target.root.glob(".ffvault-staging-*")))

    def test_restore_replace_existing_with_safety_and_quarantine(self) -> None:
        out = self._backup(["Kerja & Bisnis"], "Kerja & Bisnis")
        insp = inspect_archive(out)
        # Tambahkan file usang di profil kerja target agar terbukti tidak tercampur
        stale = self.inst.root / "Profiles" / "bbbb.kerja" / "STALE_OLD.txt"
        stale.write_text("usang")
        old_marker = self.inst.root / "Profiles" / "aaaa.default-release" / "places.sqlite"

        with mock.patch("ffvault.engine.downloads_dir", return_value=self.dl):
            res = run_restore(
                RestoreOptions(
                    archive_file=out,
                    target=self.inst,
                    profiles=insp.profiles,
                    default_archive_path="Profiles/bbbb.kerja",
                    mode=RestoreMode.REPLACE,
                    safety_backup=True,
                    clean_locks_and_compat=True,
                )
            )
        self.assertIsNotNone(res.safety_backup_file)
        self.assertTrue(res.safety_backup_file.is_file())
        safety_insp = inspect_archive(res.safety_backup_file)
        self.assertEqual(len(safety_insp.profiles), 3)

        self.assertIsNotNone(res.quarantine_dir)
        self.assertTrue((res.quarantine_dir / "Profiles" / "bbbb.kerja" / "STALE_OLD.txt").is_file())
        self.assertFalse(stale.exists())
        self.assertEqual(old_marker.read_text(), "places-release")  # folder lama tidak dihapus

        active, _ = load_profiles(self.inst)
        self.assertEqual([p.name for p in active], ["Kerja & Bisnis"])
        self.assertTrue(active[0].is_default)

    def test_restore_merge_keeps_existing_and_renames_collision(self) -> None:
        out = self._backup(["Kerja & Bisnis"], "Kerja & Bisnis")
        insp = inspect_archive(out)
        orig_file = self.inst.root / "Profiles" / "bbbb.kerja" / "ORIGINAL_ONLY.txt"
        orig_file.write_text("tetap-ada")

        res = run_restore(
            RestoreOptions(
                archive_file=out,
                target=self.inst,
                profiles=insp.profiles,
                default_archive_path=None,  # pertahankan default lama
                mode=RestoreMode.MERGE,
                safety_backup=False,
                clean_locks_and_compat=True,
            )
        )
        self.assertIsNone(res.quarantine_dir)
        self.assertTrue(orig_file.is_file())
        self.assertTrue((self.inst.root / "Profiles" / "bbbb.kerja-restored" / "places.sqlite").is_file())
        active, _ = load_profiles(self.inst)
        self.assertEqual(len(active), 4)
        defaults = [p.name for p in active if p.is_default]
        self.assertEqual(defaults, ["default-release"])
        self.assertEqual(res.default_name, "default-release")

    def test_legacy_bash_script_archive(self) -> None:
        # Buat arsip manual persis gaya backup-firefox-dynamic.sh (tanpa manifest, tanpa installs.ini)
        legacy = self.dl / "legacy.tar.gz"
        with tarfile.open(legacy, "w:gz") as tf:
            ini = (
                "[General]\nStartWithLastProfile=1\nVersion=2\n\n"
                "[Profile0]\nName=Kerja & Bisnis\nIsRelative=1\nPath=Profiles/bbbb.kerja\nDefault=1\n"
            )
            data = ini.encode()
            info = tarfile.TarInfo("firefox/profiles.ini")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
            tf.add(self.inst.root / "Profiles" / "bbbb.kerja", arcname="firefox/Profiles/bbbb.kerja")

        insp = inspect_archive(legacy)
        self.assertFalse(insp.has_manifest)
        self.assertEqual(len(insp.profiles), 1)
        self.assertTrue(insp.profiles[0].is_default)

        target = FirefoxInstallation(InstallKind.SNAP, self.home / "snap" / "firefox" / "common" / ".mozilla" / "firefox")
        res = run_restore(
            RestoreOptions(
                archive_file=legacy,
                target=target,
                profiles=insp.profiles,
                default_archive_path=insp.profiles[0].path,
                mode=RestoreMode.REPLACE,
                safety_backup=True,
                clean_locks_and_compat=True,
            )
        )
        self.assertEqual(res.default_name, "Kerja & Bisnis")
        self.assertTrue((target.root / "Profiles" / "bbbb.kerja" / "logins.json").is_file())

    def test_malicious_path_traversal_rejected(self) -> None:
        evil = self.dl / "evil.tar.gz"
        with tarfile.open(evil, "w:gz") as tf:
            ini = b"[Profile0]\nName=x\nPath=Profiles/x\nDefault=1\n"
            i0 = tarfile.TarInfo("firefox/profiles.ini")
            i0.size = len(ini)
            tf.addfile(i0, io.BytesIO(ini))
            payload = b"pwned"
            i1 = tarfile.TarInfo("firefox/Profiles/x/../../../../escaped.txt")
            i1.size = len(payload)
            tf.addfile(i1, io.BytesIO(payload))
        with self.assertRaises(ArchiveValidationError):
            inspect_archive(evil)
        self.assertFalse((self.tmp / "escaped.txt").exists())

    def test_external_symlink_skipped_safely(self) -> None:
        evil = self.dl / "symlink.tar.gz"
        with tarfile.open(evil, "w:gz") as tf:
            ini = b"[Profile0]\nName=x\nPath=Profiles/x\nDefault=1\n"
            i0 = tarfile.TarInfo("firefox/profiles.ini")
            i0.size = len(ini)
            tf.addfile(i0, io.BytesIO(ini))
            d = tarfile.TarInfo("firefox/Profiles/x")
            d.type = tarfile.DIRTYPE
            tf.addfile(d)
            f = tarfile.TarInfo("firefox/Profiles/x/prefs.js")
            f.size = 3
            tf.addfile(f, io.BytesIO(b"ok\n"))
            s1 = tarfile.TarInfo("firefox/Profiles/x/bad_abs")
            s1.type = tarfile.SYMTYPE
            s1.linkname = "/etc"
            tf.addfile(s1)
            s2 = tarfile.TarInfo("firefox/Profiles/x/bad_rel")
            s2.type = tarfile.SYMTYPE
            s2.linkname = "../../../../outside"
            tf.addfile(s2)
            s3 = tarfile.TarInfo("firefox/Profiles/x/good_rel")
            s3.type = tarfile.SYMTYPE
            s3.linkname = "prefs.js"
            tf.addfile(s3)

        insp = inspect_archive(evil)
        target = FirefoxInstallation(InstallKind.CUSTOM, self.tmp / "target-sym")
        res = run_restore(
            RestoreOptions(
                archive_file=evil,
                target=target,
                profiles=insp.profiles,
                default_archive_path="Profiles/x",
                mode=RestoreMode.REPLACE,
                safety_backup=False,
            )
        )
        prof = target.root / "Profiles" / "x"
        self.assertFalse(os.path.lexists(prof / "bad_abs"))
        self.assertFalse(os.path.lexists(prof / "bad_rel"))
        self.assertTrue((prof / "good_rel").is_symlink())
        self.assertEqual(len([w for w in res.warnings if "Symlink eksternal" in w]), 2)

    def test_cancel_backup_cleans_part_file(self) -> None:
        cancel = threading.Event()
        cancel.set()
        out = self.dl / "cancelled.tar.gz"
        with self.assertRaises(OperationCancelled):
            run_backup(
                BackupOptions(
                    installation=self.inst,
                    profiles=self.profiles[:1],
                    default_profile_path=self.profiles[0].path,
                    output_file=out,
                ),
                cancel=cancel,
            )
        self.assertFalse(out.exists())
        self.assertFalse((self.dl / "cancelled.tar.gz.part").exists())

    def test_rollback_on_commit_failure(self) -> None:
        out = self._backup(["Kerja & Bisnis"], "Kerja & Bisnis")
        insp = inspect_archive(out)
        old_ini = (self.inst.root / "profiles.ini").read_bytes()
        old_installs = (self.inst.root / "installs.ini").read_bytes()
        stale = self.inst.root / "Profiles" / "bbbb.kerja" / "STALE.txt"
        stale.write_text("jangan-hilang")

        with mock.patch.object(MozillaIni, "write_atomic", side_effect=OSError("disk error simulasi")):
            with self.assertRaises(VaultError) as ctx:
                run_restore(
                    RestoreOptions(
                        archive_file=out,
                        target=self.inst,
                        profiles=insp.profiles,
                        default_archive_path="Profiles/bbbb.kerja",
                        mode=RestoreMode.REPLACE,
                        safety_backup=False,
                    )
                )
        self.assertIn("dikembalikan", ctx.exception.message)
        self.assertEqual((self.inst.root / "profiles.ini").read_bytes(), old_ini)
        self.assertEqual((self.inst.root / "installs.ini").read_bytes(), old_installs)
        self.assertTrue(stale.is_file())
        self.assertEqual(stale.read_text(), "jangan-hilang")
        self.assertFalse(list(self.inst.root.glob(".ffvault-staging-*")))
        self.assertFalse(list(self.inst.root.glob("OldProfiles-*")))

    def test_empty_selection_rejected(self) -> None:
        with self.assertRaises(VaultError):
            run_backup(
                BackupOptions(
                    installation=self.inst,
                    profiles=[],
                    default_profile_path=None,
                    output_file=self.dl / "empty.tar.gz",
                )
            )


if __name__ == "__main__":
    unittest.main()
