"""Logic for JP Game Box. No GUI code here, so it can be tested anywhere."""
import filecmp
import hashlib
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

BOX = "JPGameBox"
LE_URL = ("https://github.com/xupefei/Locale-Emulator/releases/download/"
          "v2.5.0.1/Locale.Emulator.2.5.0.1.zip")
LE_FILES = ("LEProc.exe", "LoaderDll.dll", "LocaleEmulator.dll")


class AppError(Exception):
    """An error whose message is meant to be shown to the user."""


# ---------- library ----------

def check_library_path(path):
    p = Path(path)
    if not p.is_absolute() or p == Path(p.anchor):
        raise AppError("Choose a folder, not a whole drive.")
    if not str(p).isascii():
        raise AppError("Use a library path with only English letters and numbers, "
                       "for example C:\\JPGames.")
    return p


LIBRARY_FOLDERS = ("Games", "Sandbox", "SaveBackups", "Tools", "Discs")


def has_other_files(root):
    """True if the folder holds things this app didn't create."""
    root = Path(root)
    ours = {n.lower() for n in (*LIBRARY_FOLDERS, "library.json")}
    return root.is_dir() and any(p.name.lower() not in ours for p in root.iterdir())


def create_library(root):
    root = Path(root)
    for name in LIBRARY_FOLDERS:
        (root / name).mkdir(parents=True, exist_ok=True)
    return root


def load_games(root):
    f = Path(root) / "library.json"
    if not f.exists():
        return []
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except ValueError as e:
        raise AppError(f"{f} is damaged. Fix or rename it, then restart.") from e


def save_games(root, games):
    f = Path(root) / "library.json"
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(games, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, f)


# ---------- archives ----------

def safe_name(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name or "Game"


def unique_dir(parent, name):
    base = safe_name(name)
    candidate, n = Path(parent) / base, 2
    while candidate.exists():
        candidate, n = Path(parent) / f"{base} ({n})", n + 1
    return candidate


def extract_zip(archive, dest, password=""):
    """Extract a ZIP, reading non-Unicode file names as Shift-JIS (cp932).

    dest must not exist yet. Nothing is left behind if extraction fails.
    """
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
            raise AppError("This ZIP needs a password, or the password is wrong.") from e
        raise
    except (zipfile.BadZipFile, UnicodeError) as e:
        raise AppError(f"Could not read this ZIP: {e}") from e
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
    return dest


def copy_folder(source, games_dir, name=None):
    source, games_dir = Path(source).resolve(), Path(games_dir).resolve()
    if source == games_dir or source in games_dir.parents or games_dir in source.parents:
        raise AppError("Choose a game folder outside the library.")
    dest = unique_dir(games_dir, name or source.name)
    try:
        shutil.copytree(source, dest)
        for f in dest.rglob("*"):  # files copied from a disc arrive read-only
            if f.is_file():
                f.chmod(f.stat().st_mode | stat.S_IWRITE)
    except OSError:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    return dest


# ---------- disc images ----------

UNSUPPORTED_DISCS = (".mdf", ".mds", ".bin", ".cue", ".img", ".ccd", ".nrg")


def classify(path):
    """What kind of thing was dropped on the window."""
    path = Path(path)
    if path.is_dir():
        return "folder"
    suffix = path.suffix.lower()
    if suffix in (".iso", ".zip", ".exe"):
        return suffix[1:]
    return "disc" if suffix in UNSUPPORTED_DISCS else None


def store_disc(iso, root):
    """Keep a copy of the disc image in the library so it can be remounted."""
    iso, discs = Path(iso), Path(root) / "Discs"
    if iso.resolve().parent == discs.resolve():
        return iso
    dest, n = discs / iso.name, 2
    while dest.exists():
        if filecmp.cmp(iso, dest, shallow=False):
            return dest
        dest, n = discs / f"{iso.stem} ({n}){iso.suffix}", n + 1
    part = dest.with_name(dest.name + ".part")
    try:
        shutil.copyfile(iso, part)
        part.rename(dest)
    finally:
        part.unlink(missing_ok=True)
    return dest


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


def _child(folder, relative):
    """Find a file below folder ignoring case. None if absent or outside it."""
    current = Path(folder)
    parts = PureWindowsPath(relative).parts
    if not parts or any(p == ".." or ":" in p or p.startswith("\\") for p in parts):
        return None
    for part in parts:
        if not current.is_dir():
            return None
        current = next((c for c in current.iterdir()
                        if c.name.lower() == part.lower()), None)
        if current is None:
            return None
    return current if current.is_file() else None


def autorun_target(disc):
    """The program named by autorun.inf, if it is an .exe on this disc."""
    inf = _child(disc, "autorun.inf")
    if not inf:
        return None
    raw = inf.read_bytes()
    encoding = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "cp932"
    section = ""
    for line in raw.decode(encoding, errors="replace").splitlines():
        line = line.strip()
        if line.startswith("["):
            section = line.lower()
        key, eq, value = line.partition("=")
        if section == "[autorun]" and eq and key.strip().lower() in ("open", "shellexecute"):
            match = re.match(r'\s*"([^"]+)"|\s*(.+?\.exe)(?=\s|$)', value, re.IGNORECASE)
            if match:
                name = (match.group(1) or match.group(2)).lstrip("\\/")
                if name.lower().endswith(".exe"):
                    return _child(disc, name)
    return None


def find_installer(disc):
    return (_child(disc, "setup.exe") or _child(disc, "install.exe")
            or autorun_target(disc))


def snapshot_exes(box):
    """Programs currently installed in the sandbox, ignoring Windows and temp files."""
    found = set()
    for top in ("drive", "user"):
        for p in (Path(box) / top).rglob("*"):
            parts = [x.lower() for x in p.relative_to(box).parts]
            if (p.suffix.lower() == ".exe" and p.is_file()
                    and "windows" not in parts and "temp" not in parts
                    and not p.name.lower().startswith(("unins", "アンインストール"))):
                found.add(p)
    return found


# ---------- executables ----------

def find_exes(folder):
    skip = ("unins", "アンインストール")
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


def box_to_virtual(path, box_root, env=None):
    """Turn a file inside the sandbox folder into the path the game itself sees.

    Sandboxie stores C:\\x as <box>\\drive\\C\\x and the profile folder as
    <box>\\user\\current. Paths outside the box are returned unchanged.
    """
    env = os.environ if env is None else env
    p = PureWindowsPath(path)
    try:
        parts = p.relative_to(PureWindowsPath(box_root)).parts
    except ValueError:
        return str(p)
    if len(parts) > 2 and parts[0].lower() == "drive" and len(parts[1]) == 1:
        return str(PureWindowsPath(parts[1].upper() + ":\\", *parts[2:]))
    if len(parts) > 2 and parts[0].lower() == "user":
        var = {"current": "USERPROFILE", "all": "PROGRAMDATA",
               "public": "PUBLIC"}.get(parts[1].lower())
        if var and env.get(var):
            return str(PureWindowsPath(env[var], *parts[2:]))
    raise AppError("That file is in a part of the sandbox this app can't launch from.")


# ---------- Sandboxie and Locale Emulator ----------

def find_sandboxie():
    for var in ("ProgramW6432", "ProgramFiles"):
        if os.environ.get(var):
            d = Path(os.environ[var]) / "Sandboxie-Plus"
            if (d / "Start.exe").exists() and (d / "SbieIni.exe").exists():
                return d
    return None


def find_locale_emulator(root):
    for proc in (Path(root) / "Tools").rglob("LEProc.exe"):
        if all((proc.parent / n).exists() for n in LE_FILES):
            return proc
    return None


def install_sandboxie():
    if not shutil.which("winget"):
        raise AppError("winget was not found. Install Sandboxie-Plus from "
                       "https://github.com/sandboxie-plus/Sandboxie/releases and "
                       "then run setup again.")
    subprocess.run(["winget", "install", "-e", "--id", "Sandboxie.Plus",
                    "--source", "winget", "--accept-source-agreements",
                    "--accept-package-agreements"],
                   creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    if not find_sandboxie():
        raise AppError("Sandboxie-Plus is not installed yet. If Windows asked you "
                       "to restart, do that, then run setup again.")


def install_locale_emulator(root):
    """Download the official release. Returns the SHA-256 of what was downloaded."""
    tools = Path(root) / "Tools"
    with tempfile.TemporaryDirectory(dir=tools) as tmp:
        archive = Path(tmp) / "le.zip"
        try:
            with urllib.request.urlopen(LE_URL, timeout=60) as r, open(archive, "wb") as f:
                shutil.copyfileobj(r, f)
        except OSError as e:
            raise AppError(f"Could not download Locale Emulator: {e}") from e
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        dest = tools / "LocaleEmulator"
        shutil.rmtree(dest, ignore_errors=True)
        extract_zip(archive, dest)
    if not find_locale_emulator(root):
        raise AppError("Locale Emulator files are missing after download. Check "
                       "whether your antivirus removed them.")
    return digest


def box_commands(sandboxie, root):
    ini = str(Path(sandboxie) / "SbieIni.exe")
    settings = (("Enabled", "y"), ("ConfigLevel", "10"), ("AutoDelete", "n"),
                ("FileRootPath", str(Path(root) / "Sandbox")),
                ("ClosedFilePath", "InternetAccessDevices"))  # no network
    commands = [[ini, "set", BOX, key, value] for key, value in settings]
    commands.append([str(Path(sandboxie) / "Start.exe"), "/reload"])
    return commands


def configure_box(sandboxie, root):
    for command in box_commands(sandboxie, root):
        if subprocess.run(command, capture_output=True).returncode != 0:
            raise AppError("Sandboxie rejected a setting: " + " ".join(command[1:]))


def launch_command(sandboxie, le_proc, target, use_locale):
    """Every launch goes through the sandbox. There is no unsandboxed fallback."""
    if not sandboxie:
        raise AppError("Sandboxie-Plus was not found. Run setup first.")
    command = [str(Path(sandboxie) / "Start.exe"), f"/box:{BOX}"]
    if use_locale:
        if not le_proc:
            raise AppError("Locale Emulator was not found. Run setup first.")
        command.append(str(le_proc))
    command.append(str(target))
    return command


def ensure_sandbox(root):
    """Re-apply the sandbox settings, so nothing starts with them missing."""
    sandboxie = find_sandboxie()
    if not sandboxie:
        raise AppError("Sandboxie-Plus was not found. Run setup first.")
    configure_box(sandboxie, root)


def launch(root, target, use_locale):
    ensure_sandbox(root)
    command = launch_command(find_sandboxie(), find_locale_emulator(root),
                             target, use_locale)
    parent = Path(target).parent
    subprocess.Popen(command, cwd=parent if parent.is_dir() else None)


def stop_all():
    sandboxie = find_sandboxie()
    if sandboxie:
        subprocess.run([str(sandboxie / "Start.exe"), f"/box:{BOX}", "/terminate"])
        time.sleep(2)  # give Windows a moment to release the registry file


def backup_saves(root):
    """Zip the whole sandbox folder (saves, registry, sandbox-installed games)."""
    root = Path(root)
    box = root / "Sandbox"
    files = [p for p in box.rglob("*") if p.is_file()]
    if not files:
        raise AppError("The sandbox is empty, so there is nothing to back up yet.")
    out = root / "SaveBackups" / f"sandbox-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    try:
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED,
                             strict_timestamps=False) as zf:
            for p in files:
                zf.write(p, p.relative_to(box))
    except OSError as e:
        out.unlink(missing_ok=True)
        raise AppError(f"Backup failed; close all games and retry. {e}") from e
    return out
