"""Logic for JP Game Box. No GUI code here, so it can be tested anywhere.

Layout of a library:
    Games/<name>/files/     the game
    Games/<name>/disc.iso   optional copy of its disc
    Games/<name>/game.json  how to start it
    Tools/                  Locale Emulator, shared by all games
Uninstalling a game is deleting its Games/<name> folder.
"""
import json
import os
import shutil
import stat
import struct
import subprocess
import tempfile
import urllib.request
import zipfile
import re
from pathlib import Path, PurePosixPath

LE_URL = ("https://github.com/xupefei/Locale-Emulator/releases/download/"
          "v2.5.0.1/Locale.Emulator.2.5.0.1.zip")
LE_FILES = ("LEProc.exe", "LoaderDll.dll", "LocaleEmulator.dll", "LECommonLibrary.dll")
UNSUPPORTED_DISCS = (".mdf", ".mds", ".bin", ".cue", ".img", ".ccd", ".nrg")


class AppError(Exception):
    """An error whose message is meant to be shown to the user."""


class PasswordNeeded(AppError):
    pass


# ---------- library ----------

def check_library_path(path):
    p = Path(path)
    if not p.is_absolute() or p == Path(p.anchor):
        raise AppError("Choose a folder, not a whole drive.")
    if not str(p).isascii():
        raise AppError("Use a library path with only English letters and numbers, "
                       "for example D:\\JPGames.")
    return p


def create_library(root):
    root = Path(root)
    for name in ("Games", "Tools"):
        (root / name).mkdir(parents=True, exist_ok=True)
    return root


def safe_name(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name or "Game"


def unique_dir(parent, name):
    base = safe_name(name)
    candidate, n = Path(parent) / base, 2
    while candidate.exists():
        candidate, n = Path(parent) / f"{base} ({n})", n + 1
    return candidate


def read_game(folder):
    """Folders without a readable game.json are still listed, so they can be removed."""
    folder = Path(folder)
    game = {"name": folder.name, "exe": "", "locale": True, "disc": None}
    try:
        game.update(json.loads((folder / "game.json").read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    game["folder"] = folder
    return game


def list_games(root):
    games = Path(root) / "Games"
    return [read_game(p) for p in sorted(games.iterdir())
            if p.is_dir() and not p.name.startswith(".")]


def write_game(game):
    data = {k: game[k] for k in ("name", "exe", "locale", "disc")}
    target = game["folder"] / "game.json"
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, target)


def set_program(game, exe):
    game["exe"] = str(Path(exe).relative_to(game["folder"]))
    game["locale"] = exe_bits(exe) != 64  # Locale Emulator is 32-bit only
    write_game(game)


def _force_remove(function, path, _error):
    os.chmod(path, stat.S_IWRITE)  # files from discs are often read-only
    function(path)


def remove_tree(folder):
    shutil.rmtree(folder, onexc=_force_remove)


def uninstall(root, folder):
    folder = Path(folder)
    if folder.resolve().parent != (Path(root) / "Games").resolve():
        raise AppError("That folder is not a game in this library, so it was kept.")
    try:
        remove_tree(folder)
    except OSError as e:
        raise AppError(f"Could not delete everything. Close the game and retry.\n{e}") from e


# ---------- archives and files ----------

def extract_zip(archive, dest, password=""):
    """Extract a ZIP, reading non-Unicode file names as Shift-JIS (cp932)."""
    dest = Path(dest)
    if dest.exists():
        raise AppError(f"{dest} already exists.")
    tmp = Path(tempfile.mkdtemp(prefix=".extract-", dir=dest.parent))
    try:
        with zipfile.ZipFile(archive, metadata_encoding="cp932") as zf:
            for info in zf.infolist():
                p = PurePosixPath(info.filename.replace("\\", "/"))
                if p.is_absolute() or ".." in p.parts or any(":" in x for x in p.parts):
                    raise AppError(f"Unsafe file path in archive: {info.filename}")
            zf.extractall(tmp, pwd=password.encode("cp932") if password else None)
        tmp.rename(dest)
    except NotImplementedError as e:
        raise AppError("This ZIP uses a method this app can't open (often AES "
                       "encryption). Extract it with 7-Zip using code page 932, "
                       "then use 'Add folder'.") from e
    except RuntimeError as e:
        if "password" in str(e).lower():
            raise PasswordNeeded("This ZIP needs a password.") from e
        raise
    except (zipfile.BadZipFile, UnicodeError) as e:
        raise AppError(f"Could not read this ZIP: {e}") from e
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
    return dest


def copy_files(source, dest):
    """Copy a game's files, clearing the read-only bit discs often leave on.

    Unlocking each file as it's copied, instead of walking the whole tree a
    second time afterward, matters for real installs: a voice-heavy visual
    novel or RPG can easily be tens of thousands of files, so skipping a
    second full directory walk is a real difference in install time, not
    just a style choice.
    """
    def copy_and_unlock(src, dst):
        shutil.copy2(src, dst)
        os.chmod(dst, os.stat(dst).st_mode | stat.S_IWRITE)
    shutil.copytree(source, dest, copy_function=copy_and_unlock)


def find_exes(folder):
    # Besides uninstallers, skip the redistributable installers and the
    # autorun launcher that ride along on almost every older Japanese PC
    # game disc (DirectX, Visual C++/.NET runtimes, OpenAL, QuickTime...).
    # None of these start the actual game, so leaving them out keeps the
    # "pick the program that starts this game" list honest and short.
    skip = ("unins", "アンインストール", "instmsi", "autorun",
            "dxsetup", "dxwebsetup", "vcredist", "dotnetfx",
            "oalinst", "quicktimeinstaller", "wmfdist")
    found = [p for p in Path(folder).rglob("*")
             if p.is_file() and p.suffix.lower() == ".exe"
             and not p.name.lower().startswith(skip)]
    return sorted(found, key=lambda p: (len(p.parts), p.name.lower()))


def exe_bits(path):
    """Return 32 or 64 from the PE header, or None if it can't be read."""
    try:
        with open(path, "rb") as f:
            head = f.read(64)
            if head[:2] != b"MZ":
                return None
            f.seek(struct.unpack_from("<I", head, 0x3C)[0])
            sig = f.read(6)
        if sig[:4] != b"PE\0\0":
            return None
        return {0x014C: 32, 0x8664: 64, 0xAA64: 64}.get(struct.unpack_from("<H", sig, 4)[0])
    except (OSError, struct.error):
        return None


# ---------- installing ----------

def classify(path):
    """What kind of thing was dropped on the window."""
    path = Path(path)
    if path.is_dir():
        return "folder"
    suffix = path.suffix.lower()
    if suffix in (".iso", ".zip"):
        return suffix[1:]
    return "disc" if suffix in UNSUPPORTED_DISCS else None


def inspect(folder, from_disc):
    """Decide how to get the game out of a folder.

    Returns ("msi", file), ("installer", file) or ("ready", folder).
    """
    base = Path(folder)
    while True:  # step through wrapper folders such as zip/Title/...
        entries = list(base.iterdir())
        if len(entries) != 1 or not entries[0].is_dir():
            break
        base = entries[0]
    files = [p for p in entries if p.is_file()]
    msis = [p for p in files if p.suffix.lower() == ".msi"]
    exes = [p for p in files if p.suffix.lower() == ".exe"]
    setups = [p for p in exes if p.name.lower() in ("setup.exe", "install.exe")]
    others = [p for p in exes if p not in setups
              and not p.name.lower().startswith(("instmsi", "autorun"))]
    if msis and (setups or not others):
        return "msi", max(msis, key=lambda p: p.stat().st_size)
    if setups and (from_disc or not others):
        return "installer", setups[0]
    return "ready", base


def msiexec_command(msi, target, log):
    """An "administrative install": unpacks the files without installing them.

    Built as one string because msiexec needs the quotes after TARGETDIR=.
    """
    exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                       "System32", "msiexec.exe")
    return f'"{exe}" /a "{msi}" /qb TARGETDIR="{target}" /L*v "{log}"'


def unpack_msi(msi, target, log):
    code = subprocess.run(msiexec_command(msi, target, log)).returncode
    if code == 1602:
        raise AppError("Unpacking was cancelled.")
    if code not in (0, 3010):
        raise AppError(f"Windows Installer could not unpack this game (error {code}).")


def _place(source, files, log, from_disc):
    kind, item = inspect(source, from_disc)
    if kind == "msi":
        unpack_msi(item, files, log)
    elif kind == "installer":
        raise AppError("This game uses an installer that can't be unpacked into one "
                       "folder, so nothing was installed.")
    else:
        copy_files(item, files)


def install_game(root, source, name, password="", keep_disc=False):
    """Put a game from an ISO, ZIP or folder into its own folder.

    Nothing is left behind if it fails.
    """
    source = Path(source)
    kind = classify(source)
    if kind not in ("iso", "zip", "folder"):
        raise AppError("Use an .iso, .zip or a game folder.")
    games = (Path(root) / "Games").resolve()
    if kind == "folder":
        resolved = source.resolve()
        if resolved == games or resolved in games.parents or games in resolved.parents:
            raise AppError("Choose a game folder outside the library.")
    folder = unique_dir(games, name)
    folder.mkdir()
    try:
        files, log = folder / "files", folder / "install.log"
        disc = None
        if kind == "iso":
            image = source
            if keep_disc:
                disc = "disc.iso"
                image = folder / disc
                shutil.copyfile(source, image)
            drive, ours = mount_iso(image)
            try:
                _place(drive, files, log, from_disc=True)
            finally:
                if ours:
                    try:
                        dismount_iso(image)
                    except AppError:
                        pass  # a stuck disc must not throw away a good install
        elif kind == "zip":
            with tempfile.TemporaryDirectory(prefix=".unzip-", dir=games) as tmp:
                unzipped = extract_zip(source, Path(tmp) / "z", password)
                _place(unzipped, files, log, from_disc=False)
        else:
            _place(source, files, log, from_disc=False)
        if not find_exes(files):
            raise AppError("No program was found after unpacking.")
        game = {"name": name, "exe": "", "locale": True, "disc": disc, "folder": folder}
        write_game(game)
        return game
    except BaseException:
        try:
            remove_tree(folder)
        except OSError:
            pass  # whatever is left stays listed, so it can be uninstalled
        raise


# ---------- disc images ----------

def _powershell(script, iso):
    # The path travels in an environment variable, so it is never parsed as code.
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         "$ErrorActionPreference='Stop'; " + script],
        env={**os.environ, "JPGB_ISO": str(iso)}, capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode != 0:
        detail = result.stderr.decode(errors="replace").strip()[:500]
        raise AppError(f"Windows could not open the disc image:\n{detail}")
    return result.stdout.decode(errors="replace").strip()


MOUNT_SCRIPT = (
    "$i = Get-DiskImage -ImagePath $env:JPGB_ISO; $was = $i.Attached; "
    "if (-not $was) { $i = Mount-DiskImage -ImagePath $env:JPGB_ISO -PassThru }; "
    "$l = $null; for ($n = 0; $n -lt 20 -and -not $l; $n++) { "
    "$l = ($i | Get-Volume).DriveLetter; if (-not $l) { Start-Sleep -Milliseconds 250 } }; "
    'Write-Output "$l|$was"')


def mount_iso(iso):
    """Mount with Windows' own tool. Returns (drive root, whether we mounted it)."""
    letter, _, was = _powershell(MOUNT_SCRIPT, iso).partition("|")
    if len(letter) != 1 or not letter.isalpha():
        raise AppError("The disc image mounted but got no drive letter.")
    return Path(f"{letter}:\\"), was.strip().lower() != "true"


def dismount_iso(iso):
    _powershell("Dismount-DiskImage -ImagePath $env:JPGB_ISO | Out-Null", iso)


# ---------- Locale Emulator and playing ----------

def find_locale_emulator(root):
    for proc in (Path(root) / "Tools").rglob("LEProc.exe"):
        if all((proc.parent / n).exists() for n in LE_FILES):
            return proc
    return None


def download_file(url, dest, attempts=3, timeout=60):
    """Download url to dest, retrying a dropped connection a few times.

    Each attempt writes to a fresh temp file so a failed or partial attempt
    never leaves a half-written file at dest.
    """
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r, open(dest, "wb") as f:
                shutil.copyfileobj(r, f)
            return
        except OSError as e:
            last_error = e
            dest.unlink(missing_ok=True)
    raise AppError(
        f"Could not download {url} after {attempts} tries: {last_error}") from last_error


def ensure_locale_emulator(root):
    """Return LEProc.exe, downloading the official release the first time."""
    found = find_locale_emulator(root)
    if found:
        return found
    tools = Path(root) / "Tools"
    with tempfile.TemporaryDirectory(dir=tools) as tmp:
        archive = Path(tmp) / "le.zip"
        download_file(LE_URL, archive)
        dest = tools / "LocaleEmulator"
        shutil.rmtree(dest, ignore_errors=True)
        extract_zip(archive, dest)
    found = find_locale_emulator(root)
    if not found:
        raise AppError(
            "Locale Emulator's files are missing after download. Your antivirus "
            "most likely quarantined or deleted them right after extraction -- "
            "this is a well-known false positive for Locale Emulator because it "
            "works by injecting a loader DLL into the game's process, which is "
            "also what real malware does. Check your antivirus's quarantine/"
            "history, restore LEProc.exe, LoaderDll.dll, LocaleEmulator.dll and "
            "LECommonLibrary.dll if they're there, and add this library's Tools "
            "folder as an antivirus exclusion so it stops happening. Even one of "
            "these files missing can break Japanese locale emulation without any "
            "obvious error -- a game can still launch, just without the locale "
            "actually applied, so garbled/mojibake text in-game is worth checking "
            "against this before assuming it's something else.")
    return found


def play(root, game):
    exe = game["folder"] / game["exe"]
    if not game["exe"] or not exe.is_file():
        raise AppError("Use 'Choose program' to pick the file that starts this game.")
    if game["locale"]:
        proc = find_locale_emulator(root)
        if not proc:
            raise AppError("Locale Emulator is missing.")
        subprocess.Popen([str(proc), str(exe)], cwd=exe.parent)
    else:
        os.startfile(exe, cwd=exe.parent)
