import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core  # noqa: E402


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def make_sjis_zip(self, name):
        """Build a ZIP whose file name is raw Shift-JIS without the UTF-8 flag."""
        raw = name.encode("cp932")
        placeholder = b"x" * len(raw)
        path = self.dir / "a.zip"
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr(placeholder.decode(), "data")
        path.write_bytes(path.read_bytes().replace(placeholder, raw))
        return path

    def test_shift_jis_names(self):
        # "表" ends in the byte 0x5C (a backslash), a classic source of breakage.
        out = core.extract_zip(self.make_sjis_zip("ゲーム/表示.txt"), self.dir / "out")
        self.assertEqual((out / "ゲーム" / "表示.txt").read_text(), "data")

    def test_zip_traversal_rejected_and_cleaned_up(self):
        path = self.dir / "bad.zip"
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("../evil.txt", "x")
        with self.assertRaises(core.AppError):
            core.extract_zip(path, self.dir / "out")
        self.assertEqual([p.name for p in self.dir.iterdir()], ["bad.zip"])

    def test_bad_zip(self):
        path = self.dir / "junk.zip"
        path.write_bytes(b"not a zip")
        with self.assertRaises(core.AppError):
            core.extract_zip(path, self.dir / "out")

    def test_exe_bits(self):
        for machine, bits in ((0x014C, 32), (0x8664, 64)):
            data = bytearray(128)
            data[:2] = b"MZ"
            struct.pack_into("<I", data, 0x3C, 64)
            data[64:68] = b"PE\0\0"
            struct.pack_into("<H", data, 68, machine)
            f = self.dir / "g.exe"
            f.write_bytes(data)
            self.assertEqual(core.exe_bits(f), bits)
        f.write_bytes(b"MZ")
        self.assertIsNone(core.exe_bits(f))

    def test_box_paths(self):
        box = r"C:\JPGames\Sandbox"
        env = {"USERPROFILE": r"C:\Users\me"}
        self.assertEqual(core.box_to_virtual(box + r"\drive\C\Game\g.exe", box, env),
                         r"C:\Game\g.exe")
        self.assertEqual(core.box_to_virtual(box + r"\user\current\Game\g.exe", box, env),
                         r"C:\Users\me\Game\g.exe")
        self.assertEqual(core.box_to_virtual(r"D:\x\g.exe", box, env), r"D:\x\g.exe")
        with self.assertRaises(core.AppError):
            core.box_to_virtual(box + r"\share\server\g.exe", box, env)

    def test_never_launches_outside_sandbox(self):
        with self.assertRaises(core.AppError):
            core.launch_command(None, "LEProc.exe", "g.exe", True)
        with self.assertRaises(core.AppError):
            core.launch_command("S", None, "g.exe", True)
        cmd = core.launch_command("S", "LEProc.exe", "g.exe", True)
        self.assertEqual(cmd[1:], ["/box:JPGameBox", "LEProc.exe", "g.exe"])
        cmd = core.launch_command("S", None, "g.exe", False)
        self.assertEqual(cmd[1:], ["/box:JPGameBox", "g.exe"])

    def test_library_backup_and_listing(self):
        root = core.create_library(self.dir / "lib")
        core.save_games(root, [{"name": "東方"}])
        self.assertEqual(core.load_games(root)[0]["name"], "東方")
        with self.assertRaises(core.AppError):
            core.backup_saves(root)
        (root / "Sandbox" / "save.dat").write_text("s")
        with zipfile.ZipFile(core.backup_saves(root)) as zf:
            self.assertEqual(zf.namelist(), ["save.dat"])
        game = root / "Games" / "g"
        game.mkdir()
        (game / "game.EXE").touch()
        (game / "unins000.exe").touch()
        self.assertEqual([p.name for p in core.find_exes(game)], ["game.EXE"])
        with self.assertRaises(core.AppError):
            core.copy_folder(root, root / "Games")


if __name__ == "__main__":
    unittest.main()
