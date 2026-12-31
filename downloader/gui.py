"""Tk desktop UI. Only the Tk thread reads or writes widgets."""

import errno
import json
import logging
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from concurrent.futures import Future
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import __version__, diagnostics, library, updates, usb, usb_health

SUPPORT_URL = "https://remotedesktop.google.com/support"


def open_support():
    if os.name == "nt":
        for folder in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            if base := os.environ.get(folder):
                chrome = Path(base) / "Google/Chrome/Application/chrome.exe"
                if chrome.is_file():
                    subprocess.Popen([str(chrome), SUPPORT_URL])
                    return True
    return webbrowser.open(SUPPORT_URL, new=2)


NAVY = "#182941"
BLUE = "#155ccc"
MUTED = "#50627a"
PAPER = "#f3f6fb"
WHITE = "#ffffff"
LOG = logging.getLogger(__name__)


def known_folder(identifier, fallback):
    if os.name == "nt":
        import ctypes

        path = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.shell32.SHGetFolderPathW(None, identifier, None, 0, path) == 0:
            return Path(path.value)
    return Path.home() / fallback


def default_folder():
    # The original script ran from the youtube-downloader folder on the Desktop.
    relative = Path("youtube-downloader/τραγούδια")
    desktop = known_folder(16, "Desktop") / relative
    original = Path.home() / "Desktop" / relative
    return original if original.is_dir() and not desktop.is_dir() else desktop


def music_folder():
    return known_folder(13, "Music") / "τραγούδια"


def preferences():
    path = Path(os.environ.get("APPDATA", Path.home() / ".config"))
    return path / "YT Downloader/settings.json"


def open_path(path):
    if os.name == "nt":
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


class App:
    def __init__(self, window, install=None):
        self.window = window
        self.install = install
        self.events = queue.SimpleQueue()
        self.busy = False
        self.moving = False
        self.recovering = False
        self.usb_picker = None
        self.usb_targets = []
        self.usb_timer = None
        self.usb_scanning = False
        self.monitor = usb_health.Monitor()
        self.library_revision = 0
        self.checking = False
        self.restart = False
        self.pending = None
        self.prompt_due = False
        self.update_dialog = None
        self.timer = None
        self.last_clipboard = ""
        self.settings = preferences()
        try:
            self.folder = Path(json.loads(self.settings.read_text("utf-8"))["folder"])
        except (OSError, ValueError, TypeError, KeyError):
            self.folder = default_folder()
        self.files = []
        self.link = tk.StringVar()
        self.search = tk.StringVar()
        self.pin = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value="0%")
        self.notice_timer = None
        window.title("YT Downloader")
        window.configure(bg=PAPER)
        self.scale = window.winfo_fpixels("1i") / 96 if os.name == "nt" else 1
        self.font = "Segoe UI" if os.name == "nt" else "Arial"
        if os.name == "nt":
            window.iconbitmap(str(Path(__file__).with_name("music.ico")))
        self.set_pin()
        window.report_callback_exception = self.callback_error
        window.protocol("WM_DELETE_WINDOW", self.close)
        self.layout()
        if install:
            diagnostics.activity("app", "opened")
        self.reload()
        window.bind("<FocusIn>", self.paste_on_focus, add=True)
        self.entry.focus_set()
        self.window.after_idle(lambda: self.paste(automatic=True))
        self.window.after(80, self.drain)
        if install:
            self.restore_previous_downloads()
            self.window.after(800, self.check)

    def restore_previous_downloads(self):
        marker = self.settings.with_name("music-recovered")
        if self.folder != default_folder() or marker.exists():
            return
        try:
            base = updates.verify((self.install / "base/latest.json").read_bytes())
            if updates.version(base["version"]) >= (1, 0, 4):
                return
        except Exception as exc:
            diagnostics.report("library", exc)
            return
        self.recovering = True
        self.set_busy(True)
        self.progress("Ανάκτηση τραγουδιών…", None)

        def work():
            try:
                usb.restore_library(music_folder(), self.folder)
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.touch()
                self.post(self.restored)
            except Exception as exc:
                self.post(self.restored, exc)

        threading.Thread(target=work, daemon=True).start()

    def restored(self, error=None):
        self.recovering = False
        self.set_busy(False)
        self.reload()
        if error:
            diagnostics.report("library", error)
            messagebox.showwarning(
                "Ανάκτηση τραγουδιών",
                "Η μεταφορά από τη Μουσική δεν ολοκληρώθηκε.\n"
                "Τα υπόλοιπα τραγούδια έμειναν εκεί. Ανοίξτε ξανά την εφαρμογή για νέα προσπάθεια.",
                parent=self.window,
            )
        if self.prompt_due:
            self.show_update()

    def px(self, n):
        return round(n * self.scale)

    def set_pin(self):
        self.window.attributes("-topmost", self.pin.get())

    def layout(self):
        px = self.px
        style = ttk.Style()
        style.theme_use("clam")
        normal = (self.font, 11)
        bold = (self.font, 12, "bold")
        style.configure(
            "TEntry", padding=px(7), bordercolor="#aab9ce", foreground=NAVY, fieldbackground=WHITE
        )
        style.map("TEntry", bordercolor=[("focus", BLUE)])
        style.configure(
            "Genre.TButton",
            font=bold,
            background=BLUE,
            foreground=WHITE,
            borderwidth=0,
            focuscolor=WHITE,
            padding=(px(5), px(10)),
        )
        style.map(
            "Genre.TButton",
            background=[("disabled", "#546881"), ("pressed", "#093778"), ("active", "#104998")],
            foreground=[("disabled", WHITE)],
        )
        style.configure("USB.Genre.TButton", background="#106848")
        style.map(
            "USB.Genre.TButton",
            background=[("disabled", "#546881"), ("pressed", "#08442e"), ("active", "#0c593d")],
        )
        style.configure(
            "Later.TButton",
            font=normal,
            padding=(px(9), px(10)),
            foreground=NAVY,
            background="#e4ebf6",
            borderwidth=0,
        )
        style.configure(
            "Treeview",
            font=normal,
            rowheight=px(33),
            background=WHITE,
            foreground=NAVY,
            borderwidth=0,
            fieldbackground=WHITE,
        )
        style.map("Treeview", background=[("selected", "#d9e8ff")], foreground=[("selected", NAVY)])
        style.configure(
            "Horizontal.TProgressbar",
            background="#147854",
            troughcolor="#d6e0ef",
            bordercolor="#93a6c1",
            borderwidth=1,
            lightcolor="#147854",
            darkcolor="#147854",
            thickness=px(16),
        )

        # Reserve the same space for progress and tracks before, during and after a download.
        self.window.columnconfigure(0, weight=1)
        self.window.rowconfigure(4, weight=1)
        row = tk.Frame(self.window, bg=PAPER)
        row.grid(row=0, column=0, sticky="ew", padx=px(10), pady=(px(10), 0))
        row.columnconfigure(0, weight=1)
        self.entry = ttk.Entry(row, font=normal, textvariable=self.link, width=1)
        self.entry.grid(row=0, column=0, sticky="nsew")
        self.entry.bind("<<Paste>>", self.paste_link)
        self.placeholder = tk.Label(
            self.entry,
            text="Σύνδεσμος YouTube",
            fg=MUTED,
            bg=WHITE,
            cursor="xterm",
            font=normal,
            anchor="w",
            padx=0,
        )
        self.placeholder.bind("<Button-1>", lambda e: self.entry.focus_set())
        self.link.trace_add("write", self.link_changed)
        self.link_changed()
        for shortcut in ("<Control-f>", "<Control-F>"):
            self.window.bind(shortcut, self.show_search)
        self.window.bind("<Control-o>", lambda e: self.open_folder())
        self.window.bind("<Control-Shift-O>", lambda e: self.choose())
        self.window.bind("<Control-t>", self.toggle_pin)
        self.window.bind("<F2>", lambda e: self.remote_support())
        if self.install:
            self.window.bind("<F5>", lambda e: self.check(manual=True))
            if diagnostics.ROOT:
                self.window.bind("<F1>", lambda e: self.diagnostic_settings())

        self.choices = tk.Frame(self.window, bg=PAPER)
        self.choices.grid(row=1, column=0, sticky="ew", padx=px(10), pady=(px(8), px(10)))
        self.buttons = []
        for i, category in enumerate(library.CATEGORIES):
            line, column = divmod(i, 2)
            self.choices.columnconfigure(column, weight=1, uniform="genre")
            button = ttk.Button(
                self.choices,
                text=category,
                style="Genre.TButton",
                command=lambda choice=category: self.start(choice),
            )
            button.grid(
                row=line,
                column=column,
                sticky="ew",
                padx=(0, px(4)) if column == 0 else (px(4), 0),
                pady=(px(8) * line, 0),
            )
            self.buttons.append(button)

        self.feedback = tk.Frame(self.window, bg=PAPER)
        self.feedback.grid(row=2, column=0, sticky="ew", padx=px(10), pady=(0, px(8)))
        self.feedback.columnconfigure(0, weight=1)
        self.bar = ttk.Progressbar(self.feedback, mode="determinate", length=px(50))
        self.bar.grid(row=0, column=0, sticky="ew")
        tk.Label(
            self.feedback,
            textvariable=self.status,
            font=normal,
            foreground=NAVY,
            bg=PAPER,
            anchor="e",
            padx=0,
            pady=0,
        ).grid(row=0, column=1, sticky="e", padx=(px(8), 0))

        self.search_row = tk.Frame(self.window, bg=PAPER)
        self.search_row.grid(row=3, column=0, sticky="ew", padx=px(10), pady=(0, px(7)))
        self.search_entry = ttk.Entry(self.search_row, textvariable=self.search, width=1, font=normal)
        self.search_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(self.search_row, text="Κλείσιμο", command=self.hide_search).pack(
            side="right", padx=(px(6), 0)
        )
        self.search.trace_add("write", self.render)
        self.search_entry.bind("<Escape>", self.hide_search)
        self.search_row.grid_remove()

        self.library_frame = tk.Frame(self.window, bg=WHITE, height=px(33) * 5 + 4)
        self.library_frame.grid(row=4, column=0, sticky="nsew", padx=px(10), pady=(0, px(10)))
        # A stretched Treeview otherwise widens the whole window when its scrollbar appears.
        self.library_frame.grid_propagate(False)
        self.library_frame.columnconfigure(0, weight=1)
        self.library_frame.rowconfigure(0, weight=1)
        self.table = ttk.Treeview(
            self.library_frame, columns=("name",), show="", selectmode="browse", height=1
        )
        self.table.column("name", minwidth=px(40), width=px(120))
        self.table.tag_configure("odd", background="#f3f6fb")
        self.scroll = ttk.Scrollbar(self.library_frame, command=self.table.yview)
        self.scroll.grid(row=0, column=1, sticky="ns")
        self.table.configure(yscrollcommand=self.scroll_tracks)
        self.table.grid(row=0, column=0, sticky="nsew")
        self.empty = tk.Label(self.library_frame, font=normal, fg=MUTED, bg=WHITE)
        self.menu = tk.Menu(self.window, tearoff=False, font=normal)
        self.menu.add_command(label="Αναπαραγωγή", command=self.play)
        self.menu.add_command(label="Άνοιγμα φακέλου", command=self.open_track_folder)
        self.menu.add_command(label="Διαγραφή…", command=self.delete)
        self.table.bind("<Button-3>", self.popup)
        self.table.bind("<Double-1>", lambda e: self.play() if self.table.identify_row(e.y) else None)
        self.table.bind("<Return>", lambda e: self.play())
        self.table.bind("<Delete>", lambda e: self.delete())
        self.table.bind("<Motion>", self.hover_track)
        self.table.bind("<Leave>", self.hide_tip)
        self.table.bind("<ButtonPress>", self.hide_tip)
        self.table.bind("<MouseWheel>", self.hide_tip)
        self.tip = self.tip_timer = self.hovered = None
        self.usb_button = ttk.Button(
            self.window,
            text="Μεταφορά στο USB (0)",
            style="USB.Genre.TButton",
            command=self.start_usb,
            state="disabled",
        )
        self.usb_button.grid(row=5, column=0, sticky="ew", padx=px(10), pady=(0, px(10)))
        self.window.update_idletasks()
        self.min_width = max(px(320), self.choices.winfo_reqwidth() + px(20))
        self.controls_height = (
            row.winfo_reqheight()
            + self.choices.winfo_reqheight()
            + self.feedback.winfo_reqheight()
            + self.usb_button.winfo_reqheight()
            + px(46)
        )
        self.fit_controls()

    def scroll_tracks(self, first, last):
        self.scroll.set(first, last)
        if float(first) > 0 or float(last) < 1:
            self.scroll.grid()
        else:
            self.scroll.grid_remove()

    def fit_controls(self):
        height = self.controls_height + self.px(33) * 2 + self.px(10) + 4
        if self.search_row.winfo_manager():
            height += self.search_row.winfo_reqheight() + self.px(7)
        self.window.minsize(self.min_width, height)

    def link_changed(self, *_):
        if self.link.get():
            self.placeholder.place_forget()
        else:
            self.placeholder.place(x=self.px(9), rely=0.5, anchor="w")
        if self.notice_timer and not self.busy:
            self.hide_notice()

    def toggle_pin(self, event):
        self.pin.set(not self.pin.get())
        self.set_pin()

    def show_search(self, event=None):
        if self.files:
            self.search_row.grid()
            self.search_entry.focus_set()
            self.search_entry.selection_range(0, "end")
            self.fit_controls()
        return "break"

    def hide_search(self, event=None):
        self.search_row.grid_remove()
        self.search.set("")
        self.entry.focus_set()
        return "break"

    def hide_tip(self, event=None):
        if self.tip_timer:
            self.window.after_cancel(self.tip_timer)
        if self.tip:
            self.tip.destroy()
        self.tip = self.tip_timer = self.hovered = None

    def hover_track(self, event):
        item = self.table.identify_row(event.y)
        if item == self.hovered:
            return
        self.hide_tip()
        if not item:
            return
        self.hovered = item
        self.tip_timer = self.window.after(650, self.show_tip)

    def show_tip(self):
        self.tip_timer = None
        x, y = self.window.winfo_pointerxy()
        if self.table.identify_row(y - self.table.winfo_rooty()) != self.hovered:
            return
        song = self.files[int(self.hovered)]
        folder = song.parent.relative_to(self.folder)
        text = song.stem if folder == Path(".") else f"{song.stem}\n{folder}"
        tip = self.tip = tk.Toplevel(self.window)
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        tk.Label(
            tip,
            text=text,
            wraplength=self.px(340),
            justify="left",
            bg=NAVY,
            fg=WHITE,
            font=(self.font, 11),
            padx=self.px(8),
            pady=self.px(6),
        ).pack()
        tip.update_idletasks()
        left = min(x, self.window.winfo_screenwidth() - tip.winfo_reqwidth())
        top = y + self.px(20)
        if top + tip.winfo_reqheight() > self.window.winfo_screenheight():
            top = y - tip.winfo_reqheight() - self.px(5)
        tip.geometry(f"+{max(0, left)}+{max(0, top)}")

    def callback_error(self, kind, value, tb):
        diagnostics.report("ui", value)
        messagebox.showerror("Σφάλμα", str(value)[:650], parent=self.window)

    def remote_support(self):
        if self.busy or self.update_dialog:
            return
        if not messagebox.askokcancel(
            "Απομακρυσμένη βοήθεια",
            "Να ανοίξει η βοήθεια της Google;\n\n"
            "Πατήστε «Δημιουργία κωδικού». Δώστε τον κωδικό μόνο σε άνθρωπο που εμπιστεύεστε. "
            "Ελέγξτε το email του πριν εγκρίνετε τον πλήρη έλεγχο του υπολογιστή.\n\n"
            "Για να σταματήσετε, πατήστε «Διακοπή κοινής χρήσης» στο Chrome.",
            parent=self.window,
        ):
            return
        try:
            if open_support():
                self.window.iconify()
                return
        except (OSError, webbrowser.Error):
            pass
        messagebox.showinfo(
            "Απομακρυσμένη βοήθεια", "Ανοίξτε στο Chrome το " + SUPPORT_URL, parent=self.window
        )

    def diagnostic_settings(self):
        state = "Ενεργή" if diagnostics.enabled() else "Ανενεργή"
        consent = messagebox.askyesnocancel(
            "Αποστολή διαγνωστικών",
            f"Αποστολή διαγνωστικών · {state}\nΚωδικός υποστήριξης · {diagnostics.device()}\n\n"
            f"Έκδοση {__version__} · Firebase\n"
            "Αποστέλλονται στοιχεία εκκίνησης, λήψεων, σφαλμάτων, σύνδεσης και εξαγωγής USB, "
            "μετρήσεις αρχείων και ενδείξεις των Windows για τον δίσκο. "
            "Χωρίς ονόματα αρχείων, συνδέσμους, ήχο ή κωδικούς πρόσβασης."
            "\n\nΝα αποστέλλονται διαγνωστικά;",
            parent=self.window,
        )
        if consent is not None:
            diagnostics.set_enabled(consent)

    def reload(self):
        self.library_revision += 1
        self.files = library.tracks(self.folder)
        self.usb_paths = {
            path
            for path in self.files
            if path.parent.parent == self.folder
            and library.normalized(path.parent.name) in usb.LOCAL_NAMES
        }
        self.render()
        self.usb_targets = []
        self.usb_button.configure(state="disabled", text=f"Μεταφορά στο USB ({len(self.usb_paths)})")
        self.scan_usb()

    def scan_usb(self):
        """Check removable media off the Tk thread, with at most one scan in flight."""
        if self.usb_timer:
            self.window.after_cancel(self.usb_timer)
            self.usb_timer = None
        if self.busy or self.usb_scanning:
            return
        self.usb_scanning = True
        revision, folder = self.library_revision, self.folder

        def scan():
            try:
                paths = {song.source for song in usb.songs(folder)} if folder.is_dir() else set()
                drives = self.monitor.discover(bool(paths))
                self.post(self.usb_scanned, revision, paths, drives)
            except Exception as exc:
                diagnostics.report("library", exc, level="warning")
                self.post(self.usb_scanned, revision, None, [])

        threading.Thread(target=scan, daemon=True).start()

    def usb_scanned(self, revision, paths, drives):
        self.usb_scanning = False
        if self.busy:
            return  # Completing a transfer or download triggers a fresh scan.
        if revision != self.library_revision:
            self.scan_usb()
            return
        if paths is not None and self.usb_paths != paths:
            self.usb_paths = paths
            self.files = library.tracks(self.folder)
            self.render()
        self.usb_targets = drives
        if paths is None:
            label = "Ελέγξτε τους φακέλους"
        elif paths and not drives:
            label = "Συνδέστε το USB"
        else:
            label = f"Μεταφορά στο USB ({len(paths)})"
        self.usb_button.configure(text=label, state="normal" if drives and paths else "disabled")
        self.usb_timer = self.window.after(1200, self.scan_usb)

    def render(self, *_):
        self.hide_tip()
        self.table.delete(*self.table.get_children())
        term = library.normalized(self.search.get())
        count = 0
        for i, path in enumerate(self.files):
            relative = path.relative_to(self.folder)
            if term and term not in library.normalized(str(relative)):
                continue
            self.table.insert(
                "",
                "end",
                iid=str(i),
                values=("  " + path.stem,),
                tags=("odd" if count % 2 else "even",),
            )
            count += 1
        if count:
            self.empty.place_forget()
        else:
            self.empty.configure(text="Δεν βρέθηκαν τραγούδια" if term else "Δεν υπάρχουν τραγούδια")
            self.empty.place(relx=0.5, rely=0.5, anchor="center")
        if not self.files:
            self.search_row.grid_remove()
        self.fit_controls()

    def choose(self):
        if self.busy:
            return
        selected = filedialog.askdirectory(
            parent=self.window,
            title="Επιλογή βιβλιοθήκης",
            initialdir=self.folder if self.folder.exists() else Path.home(),
        )
        if not selected:
            return
        path = Path(selected).resolve()
        if self.install and path.is_relative_to(self.install.resolve()):
            messagebox.showwarning("Βιβλιοθήκη", "Επιλέξτε φάκελο έξω από την εφαρμογή.")
            return
        try:
            self.settings.parent.mkdir(parents=True, exist_ok=True)
            self.settings.write_text(json.dumps({"folder": str(path)}), encoding="utf-8")
        except OSError as exc:
            self.error(exc)
            return
        self.folder = path
        self.search.set("")
        self.reload()

    def open_folder(self):
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            open_path(self.folder)
        except OSError as exc:
            self.error(exc)

    def popup(self, event):
        if self.moving or self.recovering:
            return
        self.hide_tip()
        item = self.table.identify_row(event.y)
        if item:
            self.table.selection_set(item)
            self.menu.tk_popup(event.x_root, event.y_root)

    def open_track_folder(self):
        selection = self.table.selection()
        if not selection or self.busy:
            return
        path = self.files[int(selection[0])]
        try:
            library.check_track(self.folder, path)
            open_path(path.parent)
        except (ValueError, OSError) as exc:
            self.error(exc)
            self.reload()

    def act(self, delete):
        if self.moving or self.recovering:
            return
        selection = self.table.selection()
        if not selection:
            return
        path = self.files[int(selection[0])]
        try:
            library.check_track(self.folder, path)
            if not delete:
                open_path(path)
            elif messagebox.askyesno(
                "Διαγραφή τραγουδιού",
                f"Θέλετε να διαγράψετε οριστικά το αρχείο;\n\n{path.relative_to(self.folder)}",
                parent=self.window,
                default="no",
            ):
                library.check_track(self.folder, path)
                path.unlink()
                self.reload()
        except (ValueError, OSError) as exc:
            self.error(exc)
            self.reload()

    def play(self):
        self.act(False)

    def delete(self):
        self.act(True)

    def paste_on_focus(self, event):
        if event.widget == self.window and not self.busy:
            self.paste(automatic=True)

    def paste_link(self, event):
        if not self.busy:
            self.paste()
        return "break"

    def paste(self, automatic=False):
        try:
            text = self.window.clipboard_get().strip()
        except tk.TclError:
            text = ""
        url = library.video_url(text)
        if url:
            if not automatic or text != self.last_clipboard:
                self.link.set("youtu.be/" + url.split("v=")[1])
                self.entry.xview_moveto(0)
                self.last_clipboard = text
        elif not automatic:
            self.notice("Αντιγράψτε σύνδεσμο YouTube.")

    def drain(self):
        while not self.events.empty():
            callback, args = self.events.get()
            callback(*args)
        self.window.after(80, self.drain)

    def post(self, callback, *args):
        self.events.put((callback, args))

    def confirm(self, title, matches):
        answer = Future()
        names = "\n".join(p.stem for _, p in matches[:3])
        prompt = f"Υπάρχει παρόμοιο τραγούδι.\n\n{names}\n\nΝα αποθηκευτεί και το «{title}»;"

        def ask():
            answer.set_result(
                messagebox.askyesno("Πιθανό διπλότυπο", prompt, parent=self.window, default="no")
            )

        self.post(ask)
        return answer.result()

    def set_busy(self, busy):
        self.busy = busy
        self.bar.stop()
        self.hide_notice()
        for button in [*self.buttons, self.entry]:
            button.configure(state="disabled" if busy else "normal")
        self.usb_button.configure(state="disabled")

    def start_usb(self):
        if self.busy or self.update_dialog or not self.usb_targets:
            return
        self.moving = True
        self.set_busy(True)
        self.hide_tip()
        self.progress("Αναζήτηση USB…", None)

        def find():
            try:
                batch = usb.songs(self.folder)
                self.post(self.choose_usb, batch, usb.drives() if batch else [])
            except Exception as exc:
                self.post(self.finish_usb, 0, exc)

        threading.Thread(target=find, daemon=True).start()

    def choose_usb(self, batch, drives):
        self.bar.stop()
        self.hide_notice()
        if not batch or not drives:
            self.finish_usb()
            self.notice("Συνδέστε το USB." if batch else "Δεν υπάρχουν τραγούδια.")
            return
        if len(drives) == 1:
            if drives != self.usb_targets:
                self.finish_usb()
                self.notice("Το USB άλλαξε. Δοκιμάστε ξανά.")
                return
            self.transfer(drives[0], batch)
            return

        # Use the button's space only when there is a real choice to make.
        picker = self.usb_picker = tk.Frame(self.window, bg=PAPER)
        picker.place(in_=self.usb_button, relwidth=1, relheight=1)
        cancel = ttk.Button(
            picker, text="Ακύρωση", style="Later.TButton", width=-1, command=self.finish_usb
        )
        cancel.pack(side="right", fill="y", padx=(self.px(8), 0))
        choice = ttk.Combobox(
            picker, values=[d.label for d in drives], state="readonly", font=(self.font, 12), width=1
        )
        choice.set("Επιλέξτε USB")
        choice.pack(fill="both", expand=True)

        def selected(event):
            index = choice.current()
            if index >= 0:
                self.hide_usb_picker()
                self.transfer(drives[index], batch)

        choice.bind("<<ComboboxSelected>>", selected)
        choice.bind("<MouseWheel>", lambda e: "break")
        choice.bind("<Escape>", lambda e: self.finish_usb())
        choice.focus_set()

    def hide_usb_picker(self):
        if self.usb_picker:
            self.usb_picker.destroy()
            self.usb_picker = None

    def transfer(self, drive, batch):
        self.progress("USB", 0)

        def work():
            completed = 0
            last = 0

            def progress(count, pct):
                nonlocal completed, last
                completed = count
                pct = min(99, pct)
                if pct != last:
                    self.post(self.progress, "USB", pct)
                    last = pct

            try:
                count = self.monitor.transfer(drive, batch, progress)
            except Exception as exc:
                self.post(self.finish_usb, completed, exc)
                return
            self.post(self.eject_usb, drive, count)

        threading.Thread(target=work, daemon=True).start()

    def eject_usb(self, drive, count):
        self.progress("Μην βγάλετε το USB", None)

        def work():
            try:
                self.monitor.remove(drive)
            except Exception as exc:
                self.post(self.eject_failed, drive, count, exc)
                return
            self.post(self.finish_usb, count, None, True)

        threading.Thread(target=work, daemon=True).start()

    def eject_failed(self, drive, count, error):
        self.bar.stop()
        self.status.set("Αποτυχία εξαγωγής")
        if messagebox.askretrycancel(
            "Το USB δεν εξήχθη",
            "Η μεταφορά ολοκληρώθηκε. Μην βγάλετε ακόμα το USB.\n\n"
            "Κλείστε τα ανοιχτά αρχεία και δοκιμάστε ξανά ή κάντε ασφαλή κατάργηση από τα Windows.",
            parent=self.window,
        ):
            self.eject_usb(drive, count)
        else:
            self.finish_usb(count)

    def finish_usb(self, count=0, error=None, ejected=False):
        self.hide_usb_picker()
        moved = "Μεταφέρθηκε 1 τραγούδι." if count == 1 else f"Μεταφέρθηκαν {count} τραγούδια."
        if error:
            diagnostics.report("library", error)
            reason = "Ελέγξτε το USB και δοκιμάστε ξανά."
            if isinstance(error, usb.DriveChanged):
                reason = "Συνδέστε ξανά το ίδιο USB."
            elif isinstance(error, usb.SongsRemaining):
                reason = "Υπάρχουν νέα τραγούδια. Πατήστε ξανά «Μεταφορά στο USB»."
            elif getattr(error, "errno", None) == errno.ENOSPC or getattr(error, "winerror", None) in (
                39,
                112,
            ):
                reason = "Δεν υπάρχει αρκετός χώρος στο USB."
            elif isinstance(error, usb.VerificationFailed):
                reason = "Δεν επαληθεύτηκε το αντίγραφο στο USB."
            elif isinstance(error, usb.UnsafePath):
                reason = "Ελέγξτε τους φακέλους των τραγουδιών."
            elif isinstance(error, PermissionError):
                reason = "Κλείστε τυχόν ανοιχτά τραγούδια και ελέγξτε αν το USB επιτρέπει εγγραφή."
            messagebox.showwarning(
                "Η μεταφορά σταμάτησε",
                f"{reason}\n\n{moved}\nΤα υπόλοιπα έμειναν στον υπολογιστή.",
                parent=self.window,
            )
        self.moving = False
        self.set_busy(False)
        if count:
            self.hide_search()
        self.reload()
        if ejected:
            self.notice("Ολοκληρώθηκε", complete=True)
            messagebox.showinfo(
                "Μεταφορά στο USB",
                f"{moved}\n\nΜπορείτε να βγάλετε το USB.",
                parent=self.window,
            )
        if self.prompt_due:
            self.show_update()

    def start(self, category):
        if self.busy or self.update_dialog:
            return
        if not self.link.get().strip():
            self.paste()
        link = self.link.get()
        if not library.video_url(link):
            self.notice("Χρειάζεται σύνδεσμος YouTube.")
            self.entry.focus_set()
            return
        self.set_busy(True)
        self.progress("Αναζήτηση…", None)

        def work():
            try:
                path = library.download(
                    link,
                    self.folder,
                    category,
                    self.confirm,
                    lambda *args: self.post(self.progress, *args),
                )
                self.post(self.finish, "Αποθηκεύτηκε", None, path)
            except library.Cancelled:
                self.post(self.finish, "Η λήψη ακυρώθηκε.", None)
            except Exception as exc:
                self.post(self.finish, "Η λήψη απέτυχε.", exc)

        threading.Thread(target=work, daemon=True).start()

    def progress(self, text, amount):
        if amount is None:
            if str(self.bar["mode"]) != "indeterminate":
                self.bar.configure(mode="indeterminate", value=0)
                self.bar.start()
            self.status.set(text)
        else:
            self.bar.stop()
            self.bar.configure(mode="determinate", value=amount)
            self.status.set(f"USB {amount:.0f}%" if self.moving else f"{amount:.0f}%")

    def hide_notice(self):
        if self.notice_timer:
            self.window.after_cancel(self.notice_timer)
            self.notice_timer = None
        self.status.set("0%")
        self.bar.configure(mode="determinate", value=0)

    def notice(self, text, *, complete=False):
        if not self.busy:
            self.hide_notice()
            self.status.set(text)
            if complete:
                self.bar.configure(value=100)
            self.notice_timer = self.window.after(4000, self.hide_notice)

    def finish(self, text, error, saved=None):
        self.set_busy(False)
        self.notice(text, complete=saved is not None)
        if saved:
            diagnostics.activity("download", "saved")
            self.hide_search()
        self.reload()
        if saved in self.files:
            item = str(self.files.index(saved))
            self.table.selection_set(item)
            self.table.focus(item)
            self.table.see(item)
        if error:
            self.error(error, "download")
        if self.prompt_due:
            self.show_update()

    def error(self, exc, stage="library"):
        diagnostics.report(stage, exc)
        if stage == "download":
            message = "Ελέγξτε τον σύνδεσμο και τη σύνδεση στο διαδίκτυο."
            if isinstance(exc, ValueError):
                message = str(exc)[:220]
            elif isinstance(exc, OSError):
                message = "Ελέγξτε τον φάκελο και τον ελεύθερο χώρο."
            messagebox.showerror("Η λήψη απέτυχε", message, parent=self.window)
        else:
            messagebox.showerror("Σφάλμα", str(exc)[:650], parent=self.window)

    def check(self, manual=False):
        if self.pending:
            if manual:
                self.show_update()
            return
        if self.checking or not self.install:
            return
        if self.timer:
            self.window.after_cancel(self.timer)
            self.timer = None
        self.checking = True
        if manual:
            self.notice("Έλεγχος ενημερώσεων…")

        def progress(pct):
            self.post(self.update_progress, pct)

        def work():
            try:
                new = updates.stage(self.install, __version__, progress)
                self.post(self.checked, new, False, manual)
            except Exception as exc:
                diagnostics.report("update", exc)
                LOG.exception("Automatic update failed")
                self.post(self.checked, None, True, manual)

        threading.Thread(target=work, daemon=True).start()

    def update_progress(self, percent):
        if not self.busy:
            self.notice(f"Ενημέρωση {percent}%")
            self.bar.configure(value=percent)

    def checked(self, new, failed, manual=False):
        self.checking = False
        if new and not failed:
            self.pending = new
            self.show_update()
            return
        self.timer = self.window.after(300_000 if failed else 3_600_000, self.check)
        if manual:
            self.notice("Ο έλεγχος απέτυχε." if failed else f"Ενημερωμένη έκδοση {__version__}")

    def dialog(self, title):
        dialog = tk.Toplevel(self.window)
        dialog.withdraw()
        dialog.title(title)
        dialog.transient(self.window)
        dialog.resizable(False, False)
        dialog.configure(bg=WHITE, padx=self.px(16), pady=self.px(16))
        dialog.attributes("-topmost", True)
        if os.name == "nt":
            dialog.iconbitmap(str(Path(__file__).with_name("music.ico")))
        return dialog

    def show_update(self):
        """Prompt once after verification, without interrupting an active transfer."""
        if not self.pending or self.update_dialog:
            return
        self.prompt_due = True
        if self.busy:
            return
        if self.window.grab_current():
            self.window.after(500, self.show_update)
            return
        self.prompt_due = False
        self.hide_tip()
        px = self.px
        dialog = self.update_dialog = self.dialog("Νέα ενημέρωση")
        tk.Label(
            dialog, text=f"Νέα έκδοση {self.pending}", bg=WHITE, fg=NAVY, font=(self.font, 13, "bold")
        ).pack(anchor="w")
        tk.Label(
            dialog,
            text="Κάντε επανεκκίνηση της εφαρμογής\nγια να ολοκληρωθεί η ενημέρωση.",
            bg=WHITE,
            fg=NAVY,
            font=(self.font, 11),
            justify="left",
        ).pack(anchor="w", pady=(px(6), px(16)))
        actions = tk.Frame(dialog, bg=WHITE)
        actions.pack(fill="x")
        later = ttk.Button(
            actions, text="Αργότερα", style="Later.TButton", width=-1, command=self.defer_update
        )
        later.pack(side="left", fill="y", padx=(0, px(8)))
        restart = ttk.Button(
            actions,
            text="Επανεκκίνηση τώρα",
            style="Genre.TButton",
            command=lambda: self.close(restart=True),
        )
        restart.pack(side="right", fill="both", expand=True)
        dialog.protocol("WM_DELETE_WINDOW", self.defer_update)
        dialog.bind("<Escape>", self.defer_update)
        self.present(dialog, later)

    def present(self, dialog, focus):
        dialog.update_idletasks()
        if self.window.state() == "iconic":
            self.window.deiconify()
        x = self.window.winfo_rootx() + (self.window.winfo_width() - dialog.winfo_reqwidth()) // 2
        y = self.window.winfo_rooty() + (self.window.winfo_height() - dialog.winfo_reqheight()) // 2
        dialog.geometry(f"+{max(0, x)}+{max(self.px(32), y)}")
        dialog.deiconify()
        dialog.lift()
        dialog.grab_set()
        focus.focus_set()

    def defer_update(self, event=None):
        if self.update_dialog:
            self.update_dialog.destroy()
            self.update_dialog = None

    def close(self, restart=False):
        if self.busy and not self.usb_picker:
            message = "Περιμένετε να ολοκληρωθεί η λήψη."
            if self.recovering:
                message = "Περιμένετε να ολοκληρωθεί η ανάκτηση."
            elif self.moving:
                message = "Η μεταφορά στο USB είναι σε εξέλιξη."
            messagebox.showinfo(
                "Περιμένετε",
                message,
                parent=self.window,
            )
            return
        self.restart = restart
        self.window.destroy()


def run(install):
    if os.name == "nt":
        from ctypes import windll

        windll.user32.SetProcessDPIAware()
    window = tk.Tk()
    window.withdraw()
    app = App(window, install)
    window.deiconify()
    if install:
        window.after_idle(lambda: (install / "started").touch())
    window.mainloop()
    return 42 if app.restart else 0
