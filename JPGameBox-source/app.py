"""JP Game Box: window and buttons. The real work is in core.py."""
import json
import os
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

import core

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


class App:
    def __init__(self, window):
        self.window = window
        self.root_dir = None
        self.games = []
        self.buttons = []
        window.title(TITLE)
        window.geometry("720x420")

        bar = ttk.Frame(window, padding=8)
        bar.pack(fill="x")
        for row, items in enumerate((
            (("1. Set up", self.setup), ("Add ZIP", self.add_zip),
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
            try:
                action()
            except core.AppError as e:
                messagebox.showerror(TITLE, str(e))
            except Exception as e:  # show it instead of failing silently
                messagebox.showerror(TITLE, f"Unexpected error:\n{e!r}")
        return run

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
            self.status.set("Ready." if ok else "That did not finish.")

            def finish():
                if not ok:
                    raise value
                done(value)
            self.guard(finish)()

        for b in self.buttons:
            b.state(["disabled"])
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

    def add_game(self, exe_on_disk, launch_path, folder, default_name):
        bits = core.exe_bits(exe_on_disk)
        name = simpledialog.askstring(TITLE, "Name for this game:",
                                      initialvalue=default_name) or default_name
        self.games.append({"name": name, "path": str(launch_path),
                           "locale": bits != 64, "folder": folder})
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
        if not self.root_dir:
            chosen = simpledialog.askstring(
                TITLE, "Folder for your game library:", initialvalue="C:\\JPGames")
            if not chosen:
                return
            path = core.check_library_path(chosen)
        else:
            path = self.root_dir
        if not messagebox.askokcancel(
                TITLE,
                "Setup will:\n"
                f"- create folders in {path}\n"
                "- install Sandboxie-Plus with winget if missing, accepting its "
                "license and source agreements (Windows will ask for permission)\n"
                "- download Locale Emulator 2.5.0.1 from its GitHub releases "
                "(archived project, no published checksum)\n"
                f"- create a sandbox named {core.BOX}\n\nContinue?"):
            return

        self.root_dir = core.create_library(path)
        self.games = core.load_games(path)
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        CONFIG.write_text(json.dumps({"library": str(path)}), encoding="utf-8")
        self.refresh()

        def work():
            if not core.find_sandboxie():
                core.install_sandboxie()
            digest = None
            if not core.find_locale_emulator(path):
                digest = core.install_locale_emulator(path)
                (Path(path) / "Tools" / "LocaleEmulator.sha256.txt").write_text(digest)
            core.configure_box(core.find_sandboxie(), path)

        self.background("Setting up. This can take a few minutes...", work,
                        lambda _v: messagebox.showinfo(TITLE, "Setup finished."))

    def add_zip(self):
        root = self.need_library()
        archive = filedialog.askopenfilename(filetypes=[("ZIP archive", "*.zip")])
        if not archive:
            return
        password = simpledialog.askstring(
            TITLE, "ZIP password (leave empty if none):") or ""
        dest = core.unique_dir(root / "Games", Path(archive).stem)
        self.background("Extracting...",
                        lambda: core.extract_zip(archive, dest, password),
                        self.register_folder)

    def add_folder(self):
        root = self.need_library()
        source = filedialog.askdirectory(title="Game folder (it will be copied)")
        if source:
            self.background("Copying...",
                            lambda: core.copy_folder(source, root / "Games"),
                            self.register_folder)

    def run_installer(self):
        root = self.need_library()
        exe = filedialog.askopenfilename(title="Choose the installer",
                                         filetypes=[("Installer", "*.exe")])
        if not exe:
            return
        exe = Path(exe)
        core.launch(root, exe, core.exe_bits(exe) != 64)
        messagebox.showinfo(TITLE, "The installer is starting inside the sandbox.\n\n"
                            "When it has finished, click 'Add installed game'.")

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
        core.launch(root, game["path"], game["locale"])
        self.status.set(f"Starting {game['name']}...")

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
        window = tk.Tk()
        app = App(window)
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
