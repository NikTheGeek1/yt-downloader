"""Tk desktop UI. Only the Tk thread reads or writes widgets."""

import json
import logging
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from concurrent.futures import Future
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import __version__, diagnostics, library, updates

NAVY = "#182941"
BLUE = "#155ccc"
MUTED = "#50627a"
PAPER = "#f3f6fb"
WHITE = "#ffffff"
LOG = logging.getLogger(__name__)


def default_folder():
    if os.name == "nt":
        import ctypes

        music = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 13, None, 0, music) == 0:
            return Path(music.value) / "τραγούδια"
    return Path.home() / "Music/τραγούδια"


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
        self.checking = False
        self.restart = False
        self.pending = None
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
        self.status = tk.StringVar(value="Επιλέξτε κατηγορία για να ξεκινήσει η λήψη.")
        self.update_status = tk.StringVar()
        window.title("YT Downloader")
        window.configure(bg=PAPER)
        self.scale = window.winfo_fpixels("1i") / 96 if os.name == "nt" else 1
        self.font = "Segoe UI" if os.name == "nt" else "Arial"
        window.minsize(self.px(670), self.px(530))
        window.geometry(f"{self.px(790)}x{self.px(635)}")
        if os.name == "nt":
            window.iconbitmap(str(Path(__file__).with_name("music.ico")))
        self.set_pin()
        window.report_callback_exception = self.callback_error
        window.protocol("WM_DELETE_WINDOW", self.close)
        self.layout()
        self.reload()
        window.bind("<FocusIn>", self.paste_on_focus, add=True)
        self.entry.focus_set()
        self.window.after(80, self.drain)
        if install:
            self.window.after(800, self.check)
        else:
            self.update_button.pack_forget()
            self.update_status.set("Τοπική έκδοση")

    def px(self, n):
        return round(n * self.scale)

    def set_pin(self):
        self.window.attributes("-topmost", self.pin.get())

    def layout(self):
        px = self.px
        style = ttk.Style()
        style.theme_use("clam")
        normal = (self.font, 10)
        bold = (*normal, "bold")
        style.configure(
            "TButton",
            font=bold,
            background=WHITE,
            foreground=BLUE,
            borderwidth=0,
            padding=(px(12), px(7)),
            focuscolor=BLUE,
        )
        style.map("TButton", background=[("active", "#e0eafa")], foreground=[("disabled", MUTED)])
        style.configure(
            "Genre.TButton",
            foreground=WHITE,
            background=BLUE,
            padding=px(11),
            font=(self.font, 11, "bold"),
            focuscolor=WHITE,
        )
        style.map(
            "Genre.TButton",
            background=[("disabled", "#748dab"), ("active", "#104998")],
            foreground=[("disabled", WHITE)],
        )
        style.configure("TEntry", padding=px(7), bordercolor="#d3dce8", fieldbackground=WHITE)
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
        style.configure("TCheckbutton", font=normal, background=NAVY, foreground=WHITE)
        style.map("TCheckbutton", background=[("active", NAVY)])
        style.configure(
            "Horizontal.TProgressbar",
            background="#1a9473",
            troughcolor="#e2e8f1",
            borderwidth=0,
            lightcolor="#1a9473",
            darkcolor="#1a9473",
        )

        def label(parent, text="", color=NAVY, font=normal, **opts):
            return tk.Label(parent, text=text, fg=color, bg=parent["bg"], font=font, anchor="w", **opts)

        header = tk.Frame(self.window, bg=NAVY, padx=px(22), pady=px(13))
        header.pack(fill="x")
        label(header, "♫", "#70d7bd", (self.font, 20, "bold")).pack(side="left")
        label(header, "YT Downloader", WHITE, (self.font, 15, "bold")).pack(side="left", padx=px(8))
        ttk.Checkbutton(header, text="Πάντα μπροστά", variable=self.pin, command=self.set_pin).pack(
            side="right"
        )

        top = tk.Frame(self.window, bg=WHITE, padx=px(23), pady=px(15))
        top.pack(fill="x")
        line = tk.Frame(top, bg=WHITE)
        line.pack(fill="x")
        label(line, "Σύνδεσμος YouTube", font=bold).pack(side="left")
        label(line, "MP3   /   192 kbps", MUTED).pack(side="right")
        row = tk.Frame(top, bg=WHITE)
        row.pack(fill="x", pady=(px(6), px(12)))
        self.entry = ttk.Entry(row, font=(self.font, 11), textvariable=self.link)
        self.entry.pack(side="left", expand=True, fill="x")
        ttk.Button(row, text="Επικόλληση", command=self.paste).pack(side="left", padx=(px(5), 0))
        choices = tk.Frame(top, bg=WHITE)
        choices.pack(fill="x")
        self.buttons = []
        for i, category in enumerate(library.CATEGORIES):
            choices.columnconfigure(i, weight=1, uniform="genre")
            button = ttk.Button(
                choices,
                text=category,
                style="Genre.TButton",
                command=lambda choice=category: self.start(choice),
            )
            button.grid(row=0, column=i, sticky="ew", padx=(px(8) if i else 0, 0))
            self.buttons.append(button)
        self.bar = ttk.Progressbar(top, mode="determinate")
        self.bar.pack(fill="x", pady=(px(13), px(6)))
        label(top, color=MUTED, textvariable=self.status).pack(fill="x")

        footer = tk.Frame(self.window, bg=PAPER, padx=px(23), pady=px(10))
        footer.pack(side="bottom", fill="x")
        label(footer, f"v{__version__}", MUTED).pack(side="left")
        label(footer, color=MUTED, textvariable=self.update_status).pack(side="left", padx=px(12))
        self.update_button = ttk.Button(footer, text="Έλεγχος ενημερώσεων", command=self.check)
        self.update_button.pack(side="right")
        if self.install and diagnostics.ROOT:
            ttk.Button(footer, text="Διαγνωστικά", command=self.diagnostic_settings).pack(
                side="right", padx=px(5)
            )
        body = tk.Frame(self.window, bg=PAPER, padx=px(23))
        body.pack(fill="both", expand=True)
        tools = tk.Frame(body, bg=PAPER)
        tools.pack(fill="x", pady=px(10))
        self.title = label(tools, font=(self.font, 13, "bold"))
        self.title.pack(side="left")
        ttk.Entry(tools, textvariable=self.search, width=19, font=normal).pack(side="right")
        label(tools, "Αναζήτηση", MUTED).pack(side="right", padx=px(7))
        self.search.trace_add("write", self.render)
        bottom = tk.Frame(body, bg=PAPER)
        bottom.pack(side="bottom", fill="x", pady=(px(10), 0))
        self.choose_btn = ttk.Button(bottom, text="Αλλαγή", command=self.choose)
        self.choose_btn.pack(side="right")
        ttk.Button(bottom, text="Άνοιγμα φακέλου", command=self.open_folder).pack(
            side="right", padx=px(6)
        )
        self.location = label(bottom, color=MUTED)
        self.location.pack(fill="x", expand=True, side="left")
        table = tk.Frame(body, bg=WHITE)
        table.pack(fill="both", expand=True)
        self.table = ttk.Treeview(table, columns=("name", "category"), show="", selectmode="browse")
        self.table.column("name", minwidth=px(200), width=px(400))
        self.table.column("category", width=px(148), stretch=False)
        self.table.tag_configure("odd", background="#f9fbfe")
        scroll = ttk.Scrollbar(table, command=self.table.yview)
        scroll.pack(side="right", fill="y")
        self.table.configure(yscrollcommand=scroll.set)
        self.table.pack(fill="both", expand=True)
        self.empty = label(table, "Δεν υπάρχουν τραγούδια σε αυτόν τον φάκελο.", MUTED)
        self.menu = tk.Menu(self.window, tearoff=False)
        self.menu.add_command(label="Αναπαραγωγή", command=self.play)
        self.menu.add_command(label="Διαγραφή…", command=self.delete)
        self.table.bind("<Button-3>", self.popup)
        self.table.bind("<Double-1>", lambda e: self.play() if self.table.identify_row(e.y) else None)
        self.table.bind("<Return>", lambda e: self.play())
        self.table.bind("<Delete>", lambda e: self.delete())

    def callback_error(self, kind, value, tb):
        diagnostics.report("ui", value)
        messagebox.showerror("Σφάλμα", str(value)[:650], parent=self.window)

    def diagnostic_settings(self):
        state = "Ενεργή" if diagnostics.enabled() else "Ανενεργή"
        consent = messagebox.askyesnocancel(
            "Αποστολή διαγνωστικών",
            f"Αποστολή διαγνωστικών · {state}\nΚωδικός υποστήριξης · {diagnostics.device()}\n\n"
            "Σε περίπτωση προβλήματος αποστέλλονται τεχνικοί κωδικοί σφαλμάτων, εκδόσεις και ο τυχαίος "
            "κωδικός υποστήριξης στο Firebase. Δεν περιλαμβάνονται σύνδεσμοι, τραγούδια ή διαδρομές αρχείων."
            "\n\nΝα αποστέλλονται διαγνωστικά;",
            parent=self.window,
        )
        if consent is not None:
            diagnostics.set_enabled(consent)

    def reload(self):
        self.location.configure(text=str(self.folder))
        self.files = library.tracks(self.folder)
        self.render()

    def render(self, *_):
        self.table.delete(*self.table.get_children())
        term = library.normalized(self.search.get())
        count = 0
        for i, path in enumerate(self.files):
            relative = path.relative_to(self.folder)
            if term and term not in library.normalized(str(relative)):
                continue
            folder = str(relative.parent) if relative.parent != Path(".") else ""
            self.table.insert(
                "",
                "end",
                iid=str(i),
                values=("  " + path.stem, folder),
                tags=("odd" if count % 2 else "even",),
            )
            count += 1
        self.title.configure(text=f"Βιβλιοθήκη  ·  {count}")
        if count:
            self.empty.place_forget()
        else:
            self.empty.configure(
                text="Δεν βρέθηκαν αποτελέσματα."
                if term
                else "Δεν υπάρχουν τραγούδια σε αυτόν τον φάκελο."
            )
            self.empty.place(relx=0.5, rely=0.5, anchor="center")

    def choose(self):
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
        item = self.table.identify_row(event.y)
        if item:
            self.table.selection_set(item)
            self.menu.tk_popup(event.x_root, event.y_root)

    def act(self, delete):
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

    def paste(self, automatic=False):
        try:
            text = self.window.clipboard_get().strip()
        except tk.TclError:
            text = ""
        if library.video_url(text):
            if not automatic or text != self.last_clipboard:
                self.link.set(text)
                self.last_clipboard = text
        elif not automatic:
            self.status.set("Αντιγράψτε πρώτα έναν σύνδεσμο YouTube.")

    def drain(self):
        while not self.events.empty():
            callback, args = self.events.get()
            callback(*args)
        self.window.after(80, self.drain)

    def post(self, callback, *args):
        self.events.put((callback, args))

    def confirm(self, title, matches):
        answer = Future()
        lines = [f"{score:.0%}   {p.relative_to(self.folder)}" for score, p in matches]
        prompt = title + "\n\nΠαρόμοια τραγούδια στη βιβλιοθήκη\n" + "\n".join(lines)
        prompt += "\n\nΘέλετε να συνεχίσετε τη λήψη;"

        def ask():
            answer.set_result(
                messagebox.askyesno("Πιθανό διπλότυπο", prompt, parent=self.window, default="no")
            )

        self.post(ask)
        return answer.result()

    def start(self, category):
        if self.busy:
            return
        link = self.link.get()
        if not library.video_url(link):
            self.status.set("Επικολλήστε έναν σύνδεσμο για ένα βίντεο στο YouTube.")
            self.entry.focus_set()
            return
        self.busy = True
        for button in [*self.buttons, self.choose_btn]:
            button.configure(state="disabled")

        def work():
            try:
                path = library.download(
                    link,
                    self.folder,
                    category,
                    self.confirm,
                    lambda *args: self.post(self.progress, *args),
                )
                self.post(self.finish, f"Αποθηκεύτηκε στα {category} · {path.stem}", None)
            except library.Cancelled:
                self.post(self.finish, "Η λήψη ακυρώθηκε.", None)
            except Exception as exc:
                self.post(self.finish, "Η λήψη απέτυχε.", exc)

        threading.Thread(target=work, daemon=True).start()

    def progress(self, text, amount):
        if amount is None:
            self.bar.configure(mode="indeterminate")
            self.bar.start()
            self.status.set(text)
        else:
            self.bar.stop()
            self.bar.configure(mode="determinate", value=amount)
            self.status.set(f"{text}  ·  {amount:.0f}%")

    def finish(self, text, error):
        self.busy = False
        self.bar.stop()
        self.bar.configure(mode="determinate", value=0)
        self.status.set(text)
        for button in [*self.buttons, self.choose_btn]:
            button.configure(state="normal")
        self.reload()
        if error:
            self.error(error, "download")

    def error(self, exc, stage="library"):
        diagnostics.report(stage, exc)
        messagebox.showerror("Σφάλμα", str(exc)[:650], parent=self.window)

    def check(self):
        if self.pending:
            self.close(restart=True)
            return
        if self.checking or not self.install:
            return
        if self.timer:
            self.window.after_cancel(self.timer)
        self.checking = True
        self.update_button.configure(state="disabled")
        self.update_status.set("Έλεγχος ενημερώσεων…")

        def work():
            try:
                new = updates.stage(
                    self.install,
                    __version__,
                    lambda pct: self.post(self.update_status.set, f"Ενημέρωση  ·  {pct}%"),
                )
                self.post(self.checked, new, False)
            except Exception as exc:
                diagnostics.report("update", exc)
                LOG.exception("Automatic update failed")
                self.post(self.checked, None, True)

        threading.Thread(target=work, daemon=True).start()

    def checked(self, new, failed):
        self.checking = False
        self.pending = new
        self.update_button.configure(state="normal")
        if new:
            self.update_status.set(f"Η έκδοση {new} θα ανοίξει στην επόμενη εκκίνηση.")
            self.update_button.configure(text="Επανεκκίνηση τώρα")
            return
        self.update_status.set(
            "Ο έλεγχος απέτυχε. Θα γίνει νέα προσπάθεια." if failed else "Η εφαρμογή είναι ενημερωμένη."
        )
        self.timer = self.window.after(300_000 if failed else 3_600_000, self.check)

    def close(self, restart=False):
        if self.busy:
            messagebox.showinfo(
                "Λήψη σε εξέλιξη", "Περιμένετε να ολοκληρωθεί η λήψη.", parent=self.window
            )
            return
        self.restart = restart
        self.window.destroy()


def run(install):
    if os.name == "nt":
        from ctypes import windll

        windll.user32.SetProcessDPIAware()
    window = tk.Tk()
    app = App(window, install)
    if install:
        window.after_idle(lambda: (install / "started").touch())
    window.mainloop()
    return 42 if app.restart else 0
