"""JP Game Box: window and buttons. The real work is in core.py."""
import json
import os
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

import core

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
except ImportError:  # the window still works, just without drag and drop
    DND_FILES = TkinterDnD = None

TITLE = "JP Game Box"
CONFIG = Path(os.environ.get("APPDATA", Path.home())) / "JPGameBox" / "config.json"


def choose_exe_from_list(parent, folder, exes):
    """Small dialog to pick which program starts the game."""
    win = tk.Toplevel(parent)
    win.title("Which file starts the game?")
    win.geometry("520x300")
    box = tk.Listbox(win)
    box.pack(fill="both", expand=True, padx=8, pady=8)
    for exe in exes:
        box.insert("end", str(exe.relative_to(folder)))
    box.selection_set(0)
    result = []

    def ok(_event=None):
        if box.curselection():
            result.append(exes[box.curselection()[0]])
        win.destroy()

    ttk.Button(win, text="Use this file", command=ok).pack(pady=(0, 8))
    box.bind("<Double-Button-1>", ok)
    win.transient(parent)
    win.grab_set()
    parent.wait_window(win)
    return result[0] if result else None


def ask_library_folder(parent, current):
    """Type or browse for the library folder. Returns None if cancelled."""
    win = tk.Toplevel(parent)
    win.title("Library folder")
    ttk.Label(win, padding=(10, 10, 10, 4),
              text="Where should your games be kept?").pack(anchor="w")
    row = ttk.Frame(win, padding=(10, 0))
    row.pack(fill="x")
    value = tk.StringVar(value=current)
    ttk.Entry(row, textvariable=value, width=48).pack(side="left", fill="x", expand=True)

    def browse():
        picked = filedialog.askdirectory(parent=win, title="Library folder")
        if picked:
            value.set(os.path.normpath(picked))

    ttk.Button(row, text="Browse...", command=browse).pack(side="left", padx=(6, 0))
    result = []

    def ok():
        result.append(value.get().strip().strip('"'))
        win.destroy()

    buttons = ttk.Frame(win, padding=10)
    buttons.pack(anchor="e")
    ttk.Button(buttons, text="Next", command=ok).pack(side="left", padx=4)
    ttk.Button(buttons, text="Cancel", command=win.destroy).pack(side="left")
    win.transient(parent)
    win.grab_set()
    parent.wait_window(win)
    return result[0] if result else None


def wait_for_installer(parent, can_swap):
    """Stay open while the installer runs. Returns 'done', 'swap' or None."""
    win = tk.Toplevel(parent)
    win.title("Installing in the sandbox")
    ttk.Label(win, padding=12, wraplength=420, text=(
        "Finish the installer first, keeping the default folder. Don't start the "
        "game from the installer. Then click 'Installer finished'.")).pack()
    result = []

    def pick(value):
        result.append(value)
        win.destroy()

    buttons = [("Installer finished", "done"), ("Cancel", None)]
    if can_swap:
        buttons.insert(1, ("Insert another disc", "swap"))
    for text, value in buttons:
        ttk.Button(win, text=text, command=lambda v=value: pick(v)).pack(
            side="left", expand=True, padx=6, pady=(0, 10))
    win.transient(parent)
    win.grab_set()
    parent.wait_window(win)
    return result[0] if result else None


class App:
    def __init__(self, window):
        self.window = window
        self.root_dir = None
        self.games = []
        self.buttons = []
        self.working = False  # a background job is running
        self.depth = 0        # a button or drop is being handled
        self.mounted = set()  # disc images this app mounted
        window.title(TITLE)
        window.geometry("780x420")

        bar = ttk.Frame(window, padding=8)
        bar.pack(fill="x")
        for row, items in enumerate((
            (("1. Set up", self.setup), ("Add ISO", self.add_iso), ("Add ZIP", self.add_zip),
             ("Add folder", self.add_folder), ("Run installer", self.run_installer),
             ("Add installed game", self.add_installed)),
            (("Play", self.play), ("Japanese locale on/off", self.toggle_locale),
             ("Remove", self.remove), ("Back up saves", self.backup),
             ("Open library", self.open_library)),
        )):
            for col, (text, action) in enumerate(items):
                b = ttk.Button(bar, text=text, command=self.guard(action))
                b.grid(row=row, column=col, padx=2, pady=2, sticky="ew")
                bar.columnconfigure(col, weight=1)
                self.buttons.append(b)

        self.tree = ttk.Treeview(window, columns=("locale", "path"))
        self.tree.heading("#0", text="Game")
        self.tree.heading("locale", text="Japanese locale")
        self.tree.heading("path", text="Starts")
        self.tree.column("locale", width=110, stretch=False)
        self.tree.pack(fill="both", expand=True, padx=8)
        self.tree.bind("<Double-Button-1>", lambda _e: self.guard(self.play)())

        self.status = tk.StringVar(value="Start with '1. Set up'.")
        ttk.Label(window, textvariable=self.status, padding=8).pack(fill="x")

    # ---------- plumbing ----------

    def guard(self, action):
        def run():
            self.depth += 1
            try:
                action()
            except core.AppError as e:
                messagebox.showerror(TITLE, str(e))
            except Exception as e:  # show it instead of failing silently
                messagebox.showerror(TITLE, f"Unexpected error:\n{e!r}")
            finally:
                self.depth -= 1
        return run

    def enable_drop(self):
        self.window.drop_target_register(DND_FILES)
        self.window.dnd_bind("<<Drop>>", self.on_drop)
        self.status.set("Start with '1. Set up'. Then drag a game onto this window.")

    def on_drop(self, event):
        paths = self.window.tk.splitlist(event.data)
        if self.working or self.depth or not paths:
            self.window.bell()
        else:  # return to Explorer first, then open any dialogs
            self.window.after(50, self.guard(lambda: self.handle_drop(paths)))
        return event.action

    def handle_drop(self, paths):
        self.need_library()
        if len(paths) != 1:
            raise core.AppError("Drop one item at a time.")
        path = Path(paths[0])
        kind = core.classify(path)
        if kind == "iso":
            self.install_iso(path)
        elif kind == "zip":
            self.install_zip(path)
        elif kind == "folder":
            self.install_folder(path)
        elif kind == "exe":
            if messagebox.askyesno(TITLE, f"Run {path.name} as an installer in the sandbox?"):
                self.install(path, path.parent.name)
        elif kind == "disc":
            raise core.AppError("Only .iso disc images can be opened. This format "
                                "is not supported.")
        else:
            raise core.AppError("Drop an .iso, .zip, installer .exe or game folder.")

    def background(self, message, work, done):
        """Run slow work off the window thread so the app stays responsive."""
        outcome = []

        def worker():
            try:
                outcome.append((True, work()))
            except Exception as e:
                outcome.append((False, e))

        def poll():
            if not outcome:
                self.window.after(100, poll)
                return
            for b in self.buttons:
                b.state(["!disabled"])
            ok, value = outcome[0]
            self.working = False
            self.status.set("Ready." if ok else "That did not finish.")

            def finish():
                if not ok:
                    raise value
                done(value)
            self.guard(finish)()

        for b in self.buttons:
            b.state(["disabled"])
        self.working = True
        self.status.set(message)
        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        self.window.after(100, poll)

    def load_library(self):
        try:
            saved = json.loads(CONFIG.read_text(encoding="utf-8"))["library"]
        except (OSError, ValueError, KeyError):
            return
        if Path(saved).is_dir():
            self.root_dir = core.create_library(saved)
            self.games = core.load_games(saved)
            self.refresh()
            self.status.set(f"Library: {saved}")

    def need_library(self):
        if not self.root_dir:
            raise core.AppError("Run '1. Set up' first.")
        return self.root_dir

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        for i, game in enumerate(self.games):
            self.tree.insert("", "end", iid=str(i), text=game["name"],
                             values=("On" if game["locale"] else "Off", game["path"]))

    def selected(self):
        if not self.tree.selection():
            raise core.AppError("Select a game in the list first.")
        return int(self.tree.selection()[0])

    def add_game(self, exe_on_disk, launch_path, folder, default_name, disc=None):
        bits = core.exe_bits(exe_on_disk)
        name = simpledialog.askstring(TITLE, "Name for this game:",
                                      initialvalue=default_name) or default_name
        self.games.append({"name": name, "path": str(launch_path),
                           "locale": bits != 64, "folder": folder, "disc": disc})
        core.save_games(self.root_dir, self.games)
        self.refresh()
        if bits == 64:
            messagebox.showinfo(TITLE, "This is a 64-bit game. Locale Emulator only "
                                "handles 32-bit games, so it will run in the sandbox "
                                "with Japanese locale OFF.")

    def register_folder(self, folder):
        exes = core.find_exes(folder)
        if not exes:
            messagebox.showwarning(TITLE, f"No .exe found. The files are in:\n{folder}")
            return
        exe = choose_exe_from_list(self.window, folder, exes)
        if exe:
            self.add_game(exe, exe, str(folder), folder.name)
        else:
            messagebox.showinfo(TITLE, f"Not added. The files are still in:\n{folder}")

    # ---------- buttons ----------

    def setup(self):
        current = self.root_dir
        chosen = ask_library_folder(self.window, str(current or "C:\\JPGames"))
        if not chosen:
            return
        path = core.check_library_path(chosen)
        moving = current is not None and path != current
        notes = ""
        if core.has_other_files(path):
            notes += ("NOTE: this folder already has other files in it. A new, empty "
                      "folder is tidier.\n\n")
        if moving:
            notes += (f"You are changing from {current}. Nothing is moved or deleted: "
                      "games and saves stay with their folder, and you can switch "
                      "back here. Save and close any running game first.\n\n")
        if not messagebox.askokcancel(
                TITLE,
                f"{notes}Setup will:\n"
                f"- create folders in {path}\n"
                "- install Sandboxie-Plus with winget if missing, accepting its "
                "license and source agreements (Windows will ask for permission)\n"
                "- download Locale Emulator 2.5.0.1 from its GitHub releases if "
                "missing (archived project, no published checksum)\n"
                f"- point the sandbox {core.BOX} at this folder\n\nContinue?"):
            return

        games = core.load_games(path)
        self.root_dir, self.games = core.create_library(path), games
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        CONFIG.write_text(json.dumps({"library": str(path)}), encoding="utf-8")
        self.refresh()

        def work():
            if moving:
                core.stop_all()  # the sandbox must be idle before it moves
            if not core.find_sandboxie():
                core.install_sandboxie()
            digest = None
            if not core.find_locale_emulator(path):
                digest = core.install_locale_emulator(path)
                (Path(path) / "Tools" / "LocaleEmulator.sha256.txt").write_text(digest)
            core.configure_box(core.find_sandboxie(), path)

        self.background("Setting up. This can take a few minutes...", work,
                        lambda _v: messagebox.showinfo(TITLE, f"Setup finished.\nLibrary: {path}"))

    def add_iso(self):
        self.need_library()
        iso = filedialog.askopenfilename(filetypes=[("Disc image", "*.iso")])
        if iso:
            self.install_iso(Path(iso))

    def add_zip(self):
        self.need_library()
        archive = filedialog.askopenfilename(filetypes=[("ZIP archive", "*.zip")])
        if archive:
            self.install_zip(Path(archive))

    def add_folder(self):
        self.need_library()
        source = filedialog.askdirectory(title="Game folder (it will be copied)")
        if source:
            self.install_folder(Path(source))

    def run_installer(self):
        self.need_library()
        exe = filedialog.askopenfilename(title="Choose the installer",
                                         filetypes=[("Installer", "*.exe")])
        if exe:
            self.install(Path(exe), Path(exe).parent.name)

    def install_zip(self, archive):
        root = self.need_library()
        password = simpledialog.askstring(
            TITLE, "ZIP password (leave empty if none):")
        if password is None:
            return
        dest = core.unique_dir(root / "Games", archive.stem)
        self.background("Extracting...",
                        lambda: core.extract_zip(archive, dest, password),
                        self.register_folder)

    def install_folder(self, source):
        root = self.need_library()
        self.background("Copying...",
                        lambda: core.copy_folder(source, root / "Games"),
                        self.register_folder)

    def mount(self, iso):
        drive, ours = core.mount_iso(iso)
        if ours:
            self.mounted.add(str(iso))
        return drive

    def eject(self, iso):
        if str(iso) in self.mounted:
            core.dismount_iso(iso)
            self.mounted.discard(str(iso))

    def install_iso(self, source):
        root = self.need_library()

        def work():
            iso = core.store_disc(source, root)
            return iso, self.mount(iso)

        def mounted(value):
            iso, drive = value
            installer = core.find_installer(drive)
            if not installer:
                exes = core.find_exes(drive)
                if exes and messagebox.askyesno(
                        TITLE, "No obvious installer on this disc. Choose a program "
                        "to run as the installer?"):
                    installer = choose_exe_from_list(self.window, drive, exes)
                elif messagebox.askyesno(TITLE, "Copy the disc's files into the "
                                         "library as a ready-to-play game?"):
                    self.background(
                        "Copying the disc...",
                        lambda: core.copy_folder(drive, root / "Games", source.stem),
                        self.register_folder)
                    return
            if installer and messagebox.askyesno(
                    TITLE, f"Run {installer.name} from this disc in the sandbox?"):
                self.install(installer, source.stem, iso)

        self.background("Copying and opening the disc image...", work, mounted)

    def install(self, installer, name, iso=None):
        """Run an installer in the sandbox, then find what it installed."""
        root = self.need_library()
        box = root / "Sandbox"
        before = core.snapshot_exes(box)
        core.launch(root, installer, core.exe_bits(installer) != 64)
        current = iso
        while True:
            choice = wait_for_installer(self.window, iso is not None)
            if choice != "swap":
                break
            picked = filedialog.askopenfilename(title="Choose the next disc",
                                                filetypes=[("Disc image", "*.iso")])
            if picked:
                self.status.set("Changing disc...")
                self.window.update_idletasks()
                following = core.store_disc(picked, root)
                self.eject(current)
                self.mount(following)
                current = following
        if choice != "done":
            self.status.set("Not added. The installer may still be open.")
            return
        if current:  # a failed eject must not stop the game being added
            self.guard(lambda: self.eject(current))()
        exes = sorted(core.snapshot_exes(box) - before)
        if not exes:
            messagebox.showwarning(TITLE, "No newly installed program was found. Use "
                                   "'Add installed game' if you know where it went.")
            return
        exe = choose_exe_from_list(self.window, box, exes)
        if exe:
            self.add_game(exe, core.box_to_virtual(exe, box), None, name,
                          str(iso) if iso else None)

    def add_installed(self):
        root = self.need_library()
        box = root / "Sandbox"
        exe = filedialog.askopenfilename(
            title="Choose the installed game (look under drive or user)",
            initialdir=box, filetypes=[("Program", "*.exe")])
        if not exe:
            return
        if box.resolve() not in Path(exe).resolve().parents:
            raise core.AppError(f"Choose a file inside {box}.")
        self.add_game(exe, core.box_to_virtual(exe, box), None, Path(exe).parent.name)

    def play(self):
        root = self.need_library()
        game = self.games[self.selected()]

        def start(_value=None):
            core.launch(root, game["path"], game["locale"])
            self.status.set(f"Starting {game['name']}...")

        disc = game.get("disc")
        if disc and Path(disc).is_file():
            self.background("Inserting the disc...", lambda: self.mount(disc), start)
        else:
            start()

    def close(self):
        if self.mounted and messagebox.askyesno(
                TITLE, "Eject the discs this app mounted? Choose No if a game is "
                "still running."):
            for iso in list(self.mounted):
                self.guard(lambda i=iso: self.eject(i))()
        self.window.destroy()

    def toggle_locale(self):
        i = self.selected()
        self.games[i]["locale"] = not self.games[i]["locale"]
        core.save_games(self.root_dir, self.games)
        self.refresh()

    def remove(self):
        i = self.selected()
        game = self.games[i]
        if not messagebox.askyesno(TITLE, f"Remove '{game['name']}' from the list?"):
            return
        # Only ever delete a folder that sits directly inside the library's Games.
        folder = Path(game["folder"]) if game.get("folder") else None
        del self.games[i]
        core.save_games(self.root_dir, self.games)
        self.refresh()
        if (folder and folder.is_dir()
                and folder.resolve().parent == (self.root_dir / "Games").resolve()
                and not any(g.get("folder") == str(folder) for g in self.games)):
            messagebox.showinfo(TITLE, "The game files were kept. Delete them "
                                f"yourself if you no longer want them:\n{folder}")

    def backup(self):
        root = self.need_library()
        if not messagebox.askokcancel(TITLE, "All programs in the game sandbox will "
                                      "be closed. Save your game first. Continue?"):
            return

        def work():
            core.stop_all()
            return core.backup_saves(root)

        self.background("Backing up...", work,
                        lambda out: messagebox.showinfo(TITLE, f"Saved to:\n{out}"))

    def open_library(self):
        os.startfile(self.need_library())


def main():
    smoke = "--smoke-test" in sys.argv
    try:
        window, drop = None, False
        if TkinterDnD:
            try:
                window, drop = TkinterDnD.Tk(), True
            except RuntimeError:
                if smoke:
                    raise
        elif smoke:
            return 1  # a build without drag and drop is a failed build
        window = window or tk.Tk()
        app = App(window)
        if drop:
            app.enable_drop()
        window.protocol("WM_DELETE_WINDOW", app.close)
        if smoke:  # used by the build to prove the exe can start
            window.update()
            window.destroy()
            return 0
        app.guard(app.load_library)()
        window.mainloop()
        return 0
    except Exception:
        if smoke:
            return 1
        raise


if __name__ == "__main__":
    sys.exit(main())
