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
              text="Where should your games be kept?\nLocale Emulator is downloaded "
                   "into it from GitHub when first needed.").pack(anchor="w")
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
        window.geometry("760x420")

        bar = ttk.Frame(window, padding=8)
        bar.pack(fill="x")
        for row, items in enumerate((
            (("Add ISO / ZIP", self.add_file), ("Add folder", self.add_folder),
             ("Play", self.play), ("Uninstall", self.uninstall)),
            (("Choose program", self.choose_program),
             ("Japanese locale on/off", self.toggle_locale),
             ("Open game folder", self.open_folder), ("Library...", self.change_library)),
        )):
            for col, (text, action) in enumerate(items):
                b = ttk.Button(bar, text=text, command=self.guard(action))
                b.grid(row=row, column=col, padx=2, pady=2, sticky="ew")
                bar.columnconfigure(col, weight=1)
                self.buttons.append(b)

        self.tree = ttk.Treeview(window, columns=("locale", "program"))
        self.tree.heading("#0", text="Game")
        self.tree.heading("locale", text="Japanese locale")
        self.tree.heading("program", text="Starts")
        self.tree.column("locale", width=110, stretch=False)
        self.tree.pack(fill="both", expand=True, padx=8)
        self.tree.bind("<Double-Button-1>", lambda _e: self.guard(self.play)())

        self.status = tk.StringVar(value="Add a game to begin.")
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

    def background(self, message, work, done, failed=None):
        """Run slow work off the window thread so the app stays responsive."""
        outcome = []

        def worker():
            try:
                outcome.append((True, work()))
            except Exception as e:
                outcome.append((False, e))

        def poll():
            if not self.window.winfo_exists():
                return  # the window was closed while this job was running
            if not outcome:
                self.window.after(100, poll)
                return
            self.working = False
            for b in self.buttons:
                b.state(["!disabled"])
            ok, value = outcome[0]
            self.status.set("Ready." if ok else "That did not finish.")

            def finish():
                if ok:
                    done(value)
                elif failed and failed(value):
                    return
                else:
                    raise value
            self.guard(finish)()

        for b in self.buttons:
            b.state(["disabled"])
        self.working = True
        self.status.set(message)
        threading.Thread(target=worker, daemon=True).start()
        self.window.after(100, poll)

    def enable_drop(self):
        self.window.drop_target_register(DND_FILES)
        self.window.dnd_bind("<<Drop>>", self.on_drop)
        self.status.set("Drag an ISO, ZIP or game folder onto this window.")

    def on_drop(self, event):
        paths = self.window.tk.splitlist(event.data)
        if self.working or self.depth or not paths:
            self.window.bell()
        else:  # return to Explorer first, then open any dialogs
            self.window.after(50, self.guard(lambda: self.handle_drop(paths)))
        return event.action

    def handle_drop(self, paths):
        if len(paths) != 1:
            raise core.AppError("Drop one item at a time.")
        self.add(Path(paths[0]))

    # ---------- library ----------

    def open_library(self, path):
        self.root_dir = core.create_library(path)
        self.refresh()
        self.status.set(f"Library: {self.root_dir}")

    def start_up(self):
        try:
            saved = json.loads(CONFIG.read_text(encoding="utf-8"))["library"]
        except (OSError, ValueError, KeyError):
            saved = None
        if saved and Path(saved).is_dir():
            self.open_library(saved)
        else:
            self.change_library()

    def change_library(self):
        chosen = ask_library_folder(self.window, str(self.root_dir or "C:\\JPGames"))
        if not chosen:
            return
        path = core.check_library_path(chosen)
        other = path.is_dir() and any(
            p.name not in ("Games", "Tools") for p in path.iterdir())
        if other and not messagebox.askyesno(
                TITLE, f"{path} already has other files in it. Use it anyway?"):
            return
        self.open_library(path)
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        CONFIG.write_text(json.dumps({"library": str(path)}), encoding="utf-8")

    def need_library(self):
        if not self.root_dir:
            self.change_library()
        if not self.root_dir:
            raise core.AppError("Choose a library folder first.")
        return self.root_dir

    def refresh(self):
        self.games = core.list_games(self.root_dir)
        self.tree.delete(*self.tree.get_children())
        for i, game in enumerate(self.games):
            self.tree.insert("", "end", iid=str(i), text=game["name"],
                             values=("On" if game["locale"] else "Off",
                                     game["exe"] or "(choose program)"))

    def selected(self):
        self.need_library()
        if not self.tree.selection():
            raise core.AppError("Select a game in the list first.")
        return self.games[int(self.tree.selection()[0])]

    # ---------- adding ----------

    def add_file(self):
        picked = filedialog.askopenfilename(
            filetypes=[("Disc image or ZIP", "*.iso *.zip")])
        if picked:
            self.add(Path(picked))

    def add_folder(self):
        picked = filedialog.askdirectory(title="Game folder (it will be copied)")
        if picked:
            self.add(Path(picked))

    def add(self, source):
        root = self.need_library()
        kind = core.classify(source)
        if kind == "disc":
            raise core.AppError("Only .iso disc images can be opened.")
        if kind is None:
            raise core.AppError("Use an .iso, .zip or a game folder.")
        name = simpledialog.askstring(
            TITLE, "Name for this game:",
            initialvalue=source.name if kind == "folder" else source.stem)
        if not name:
            return
        keep = False
        if kind == "iso":
            size = source.stat().st_size / 1024 ** 3
            keep = messagebox.askyesno(
                TITLE, f"Keep a copy of the disc with the game ({size:.1f} GB)?\n\n"
                "Choose Yes if unsure: some games need their disc to start.")
        self.install(root, source, name, keep, "")

    def install(self, root, source, name, keep, password):
        def work():
            game = core.install_game(root, source, name, password, keep)
            try:
                core.ensure_locale_emulator(root)
            except core.AppError as e:
                return game, str(e)
            return game, None

        def done(value):
            game, warning = value
            self.refresh()
            if warning:
                messagebox.showwarning(TITLE, f"The game was added, but: {warning}")
            self.pick_program(game)

        def failed(error):
            if not isinstance(error, core.PasswordNeeded):
                return False
            again = simpledialog.askstring(TITLE, "ZIP password:", show="*")
            if again:
                self.install(root, source, name, keep, again)
            return True

        self.background("Installing. Large discs take a while...", work, done, failed)

    def pick_program(self, game):
        exes = core.find_exes(game["folder"])
        if not exes:
            raise core.AppError("No program was found in this game's folder.")
        exe = exes[0] if len(exes) == 1 else choose_exe_from_list(
            self.window, game["folder"], exes)
        if exe:
            core.set_program(game, exe)
            self.refresh()
            self.status.set(f"{game['name']} is ready. Double-click it to play.")

    def choose_program(self):
        self.pick_program(self.selected())

    # ---------- using ----------

    def play(self):
        game = self.selected()
        root = self.root_dir

        def work():
            if game["locale"]:
                core.ensure_locale_emulator(root)
            if game["disc"]:
                image = game["folder"] / game["disc"]
                if image.is_file() and core.mount_iso(image)[1]:
                    self.mounted.add(image)

        def start(_value):
            core.play(root, game)
            self.status.set(f"Starting {game['name']}...")

        self.background("Getting ready...", work, start)

    def toggle_locale(self):
        game = self.selected()
        game["locale"] = not game["locale"]
        core.write_game(game)
        self.refresh()

    def open_folder(self):
        os.startfile(self.selected()["folder"])

    def eject(self, image):
        if image in self.mounted:
            core.dismount_iso(image)
            self.mounted.discard(image)

    def uninstall(self):
        game = self.selected()
        if not messagebox.askyesno(
                TITLE, f"Delete '{game['name']}' and everything in this folder?\n\n"
                f"{game['folder']}\n\nSaves kept inside it are deleted too. Saves the "
                "game wrote elsewhere (Documents, AppData) are not touched.",
                default="no", icon="warning"):
            return
        if game["disc"]:
            self.eject(game["folder"] / game["disc"])
        try:
            core.uninstall(self.root_dir, game["folder"])
        finally:
            self.refresh()

    def close(self):
        if self.working and not messagebox.askyesno(
                TITLE, "Something is still being installed. Quit anyway?"):
            return
        if self.mounted and messagebox.askyesno(
                TITLE, "Eject the discs this app mounted? Choose No if a game is "
                "still running."):
            for image in list(self.mounted):
                self.guard(lambda i=image: self.eject(i))()
        self.window.destroy()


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
        app.guard(app.start_up)()
        window.mainloop()
        return 0
    except Exception:
        if smoke:
            return 1
        raise


if __name__ == "__main__":
    sys.exit(main())
