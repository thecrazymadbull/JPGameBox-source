import io
import stat
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core  # noqa: E402


def make_exe(path, machine=0x014C):
    data = bytearray(128)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 64)
    data[64:68] = b"PE\0\0"
    struct.pack_into("<H", data, 68, machine)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name).resolve()
        self.root = core.create_library(self.dir / "lib")

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, *names):
        folder = self.dir / "source"
        for name in names:
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(b"x")
        return folder

    def leftovers(self):
        return list((self.root / "Games").iterdir())

    def test_shift_jis_zip_names(self):
        # "表" ends in the byte 0x5C (a backslash), a classic source of breakage.
        raw = "ゲーム/表示.txt".encode("cp932")
        placeholder = b"x" * len(raw)
        path = self.dir / "a.zip"
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr(placeholder.decode(), "data")
        path.write_bytes(path.read_bytes().replace(placeholder, raw))
        out = core.extract_zip(path, self.dir / "out")
        self.assertEqual((out / "ゲーム" / "表示.txt").read_text(), "data")

    def test_unsafe_zip_leaves_nothing(self):
        path = self.dir / "bad.zip"
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("../evil.txt", "x")
        with self.assertRaises(core.AppError):
            core.install_game(self.root, path, "Bad")
        self.assertEqual(self.leftovers(), [])
        self.assertFalse((self.dir / "evil.txt").exists())

    def test_inspect(self):
        disc = self.make("setup.exe", "instmsiw.exe", "ゲーム.msi", "Data1.cab")
        self.assertEqual(core.inspect(disc, True)[1].name, "ゲーム.msi")
        for case, names, from_disc, kind in (
                ("a", ["setup.exe", "data1.hdr"], True, "installer"),
                ("b", ["game.exe", "setup.exe"], False, "ready"),
                ("c", ["Title/game.exe", "Title/redist.msi"], False, "ready")):
            folder = self.dir / case
            for name in names:
                (folder / name).parent.mkdir(parents=True, exist_ok=True)
                (folder / name).touch()
            self.assertEqual(core.inspect(folder, from_disc)[0], kind, case)

    def test_msiexec_command_unpacks_only(self):
        command = core.msiexec_command(r"F:\ゲーム.msi", r"D:\My Games\x\files", "log.txt")
        self.assertIn(r' /a "F:\ゲーム.msi" ', command)
        self.assertIn(r'TARGETDIR="D:\My Games\x\files"', command)
        self.assertNotIn(" /i ", command)

    def test_iso_install_dismounts_and_keeps_disc(self):
        disc = self.make("setup.exe", "game.msi")
        iso = self.dir / "g.iso"
        iso.write_bytes(b"iso")
        ejected = []

        def unpack(msi, target, log):
            make_exe(Path(target) / "game.exe")

        with mock.patch.object(core, "mount_iso", lambda p: (disc, True)), \
                mock.patch.object(core, "dismount_iso", ejected.append), \
                mock.patch.object(core, "unpack_msi", unpack):
            game = core.install_game(self.root, iso, "ゲーム", keep_disc=True)
        self.assertEqual(ejected, [game["folder"] / "disc.iso"])
        self.assertEqual(core.list_games(self.root)[0]["disc"], "disc.iso")

    def test_failed_install_leaves_nothing(self):
        disc = self.make("setup.exe", "game.msi")
        with mock.patch.object(core, "unpack_msi",
                               side_effect=core.AppError("nope")):
            with self.assertRaises(core.AppError):
                core.install_game(self.root, disc, "G")
        self.assertEqual(self.leftovers(), [])

    def test_add_choose_and_uninstall(self):
        source = self.dir / "src"
        make_exe(source / "game.exe", 0x8664)
        (source / "readonly.dat").write_text("x")
        (source / "readonly.dat").chmod(stat.S_IREAD)
        game = core.install_game(self.root, source, "G")
        core.set_program(game, core.find_exes(game["folder"])[0])
        listed = core.list_games(self.root)[0]
        self.assertEqual(Path(listed["exe"]).name, "game.exe")
        self.assertFalse(listed["locale"])  # 64-bit
        (game["folder"] / "files" / "readonly.dat").chmod(stat.S_IREAD)
        core.uninstall(self.root, game["folder"])
        self.assertEqual(self.leftovers(), [])
        self.assertTrue((source / "game.exe").exists())

    def test_copy_files_clears_read_only(self):
        source = self.dir / "src2"
        source.mkdir()
        locked = source / "locked.dat"
        locked.write_bytes(b"x")
        locked.chmod(stat.S_IREAD)
        dest = self.dir / "dest"
        core.copy_files(source, dest)
        copied = dest / "locked.dat"
        self.assertTrue(copied.exists())
        self.assertTrue(copied.stat().st_mode & stat.S_IWRITE)

    def test_find_locale_emulator_requires_all_files(self):
        le = self.root / "Tools" / "LocaleEmulator"
        le.mkdir(parents=True)
        for name in ("LEProc.exe", "LoaderDll.dll", "LocaleEmulator.dll"):
            (le / name).write_bytes(b"x")
        # LECommonLibrary.dll missing: LEProc.exe can still launch a game
        # without it, it just silently fails to apply any locale emulation
        # at all (no error, no dialog -- the game just runs unemulated).
        # An install missing it must not be reported as usable.
        self.assertIsNone(core.find_locale_emulator(self.root))
        (le / "LECommonLibrary.dll").write_bytes(b"x")
        self.assertEqual(core.find_locale_emulator(self.root), le / "LEProc.exe")

    def test_find_exes_skips_bundled_installers(self):
        folder = self.make(
            "Game/game.exe",
            "Game/AUTORUN.EXE",
            "Game/DXSETUP.exe",
            "Game/vcredist_x86.exe",
            "Game/dotnetfx.exe",
            "Game/oalinst.exe",
            "Game/unins000.exe",
        )
        self.assertEqual([p.name for p in core.find_exes(folder)], ["game.exe"])

    def test_uninstall_refuses_other_folders(self):
        for target in (self.root, self.root / "Games", self.dir):
            with self.assertRaises(core.AppError):
                core.uninstall(self.root, target)
        self.assertTrue(self.root.exists())

    def test_download_file_retries_then_succeeds(self):
        calls = []

        def fake_urlopen(url, timeout=None):
            calls.append(url)
            if len(calls) < 3:
                raise OSError("connection dropped")
            return _FakeResponse(b"the-bytes")

        dest = self.dir / "out.bin"
        with mock.patch.object(core.urllib.request, "urlopen", fake_urlopen):
            core.download_file("http://example/test", dest, attempts=3, timeout=1)
        self.assertEqual(dest.read_bytes(), b"the-bytes")
        self.assertEqual(len(calls), 3)

    def test_download_file_fails_after_all_attempts_leaves_nothing(self):
        def fake_urlopen(url, timeout=None):
            raise OSError("connection dropped")

        dest = self.dir / "out.bin"
        with mock.patch.object(core.urllib.request, "urlopen", fake_urlopen):
            with self.assertRaises(core.AppError):
                core.download_file("http://example/test", dest, attempts=2, timeout=1)
        self.assertFalse(dest.exists())


class _FakeResponse:
    """Stands in for the object urllib.request.urlopen() returns."""

    def __init__(self, data):
        self._data = io.BytesIO(data)

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def read(self, size=-1):
        return self._data.read(size)


if __name__ == "__main__":
    unittest.main()
