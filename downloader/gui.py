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
        self.status = tk.StringVar()
        self.notice_timer = None
        self.update_status = tk.StringVar()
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
        self.reload()
        window.bind("<FocusIn>", self.paste_on_focus, add=True)
        self.entry.focus_set()
        self.window.after_idle(lambda: self.paste(automatic=True))
        self.window.after(80, self.drain)
        if install:
            self.window.after(800, self.check)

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
            "TMenubutton",
            font=normal,
            padding=(px(8), px(7)),
            borderwidth=0,
            background="#e4ebf6",
            foreground=NAVY,
            arrowcolor=NAVY,
        )
        style.map("TMenubutton", background=[("active", "#d4e0f2")])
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
            troughcolor="#dce4ef",
            borderwidth=0,
            lightcolor="#147854",
            darkcolor="#147854",
            thickness=px(7),
        )

        # Let Tk fit the window to the controls. Only the list grows with the library.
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
        self.options = tk.Menu(
            self.window, tearoff=False, font=normal, postcommand=self.populate_options
        )
        self.menu_button = ttk.Menubutton(row, text="Μενού", menu=self.options, width=-1)
        self.menu_button.grid(row=0, column=1, sticky="ns", padx=(px(7), 0))
        self.window.bind("<Control-f>", self.show_search)
        self.window.bind("<Control-F>", self.show_search)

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
        tk.Label(
            self.feedback,
            textvariable=self.status,
            font=normal,
            foreground=NAVY,
            bg=PAPER,
            width=1,
            anchor="w",
        ).pack(fill="x")
        self.bar = ttk.Progressbar(self.feedback, mode="determinate")
        self.feedback.grid_remove()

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

        self.library_frame = tk.Frame(self.window, bg=WHITE)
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
        self.menu = tk.Menu(self.window, tearoff=False, font=normal)
        self.menu.add_command(label="Αναπαραγωγή", command=self.play)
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
        self.window.update_idletasks()
        self.min_width = max(px(320), self.choices.winfo_reqwidth() + px(20))
        self.controls_height = row.winfo_reqheight() + self.choices.winfo_reqheight() + px(28)
        self.window.minsize(self.min_width, self.controls_height)

    def scroll_tracks(self, first, last):
        self.scroll.set(first, last)
        if float(first) > 0 or float(last) < 1:
            self.scroll.grid()
        else:
            self.scroll.grid_remove()

    def fit_controls(self):
        height = self.controls_height
        for row in (self.feedback, self.search_row):
            if row.winfo_manager():
                height += row.winfo_reqheight() + self.px(8)
        if self.files:
            height += self.px(47)
        self.window.minsize(self.min_width, height)

    def link_changed(self, *_):
        if self.link.get():
            self.placeholder.place_forget()
        else:
            self.placeholder.place(x=self.px(9), rely=0.5, anchor="w")
        if self.notice_timer and not self.busy:
            self.hide_notice()

    def populate_options(self):
        menu = self.options
        menu.delete(0, "end")
        available = "disabled" if self.busy else "normal"
        menu.add_command(label="Επικόλληση", accelerator="Ctrl+V", command=self.paste, state=available)
        menu.add_command(
            label="Αναζήτηση",
            accelerator="Ctrl+F",
            command=self.show_search,
            state="normal" if self.files else "disabled",
        )
        menu.add_separator()
        menu.add_command(label="Άνοιγμα φακέλου", command=self.open_folder)
        menu.add_command(label="Αλλαγή φακέλου…", command=self.choose, state=available)
        menu.add_checkbutton(label="Πάντα μπροστά", variable=self.pin, command=self.set_pin)
        if self.install:
            menu.add_separator()
            if diagnostics.ROOT:
                menu.add_command(label="Διαγνωστικά…", command=self.diagnostic_settings)
            if self.pending:
                menu.add_command(label="Επανεκκίνηση τώρα", command=self.check, state=available)
            else:
                menu.add_command(
                    label="Έλεγχος ενημερώσεων",
                    command=lambda: self.check(manual=True),
                    state="disabled" if self.checking or self.busy else "normal",
                )
            menu.add_command(
                label=f"v{__version__}   {self.update_status.get()}".strip(), state="disabled"
            )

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
        self.files = library.tracks(self.folder)
        self.render()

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
        if self.files:
            self.library_frame.grid()
            self.library_frame.configure(height=self.px(33) * min(len(self.files), 6) + 4)
        else:
            self.library_frame.grid_remove()
            self.search_row.grid_remove()
        self.fit_controls()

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
        self.hide_tip()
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

    def start(self, category):
        if self.busy:
            return
        if not self.link.get().strip():
            self.paste()
        link = self.link.get()
        if not library.video_url(link):
            self.notice("Χρειάζεται σύνδεσμος YouTube.")
            self.entry.focus_set()
            return
        self.busy = True
        self.hide_notice()
        self.feedback.grid()
        self.bar.pack(fill="x", pady=(self.px(3), 0))
        self.status.set("Αναζήτηση…")
        self.window.after_idle(self.fit_controls)
        for button in [*self.buttons, self.entry]:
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
                self.post(self.finish, f"Αποθηκεύτηκε · {category}", None, path)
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

    def hide_notice(self):
        if self.notice_timer:
            self.window.after_cancel(self.notice_timer)
            self.notice_timer = None
        self.feedback.grid_remove()
        self.fit_controls()

    def notice(self, text):
        if not self.busy:
            self.hide_notice()
            self.status.set(text)
            self.feedback.grid()
            self.window.after_idle(self.fit_controls)
            self.notice_timer = self.window.after(4000, self.hide_notice)

    def finish(self, text, error, saved=None):
        self.busy = False
        self.bar.stop()
        self.bar.pack_forget()
        self.notice(text)
        for button in [*self.buttons, self.entry]:
            button.configure(state="normal")
        if saved:
            self.hide_search()
        self.reload()
        if saved in self.files:
            item = str(self.files.index(saved))
            self.table.selection_set(item)
            self.table.focus(item)
            self.table.see(item)
        if error:
            self.error(error, "download")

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
            self.close(restart=True)
            return
        if self.checking or not self.install:
            return
        if self.timer:
            self.window.after_cancel(self.timer)
        self.checking = True
        self.update_status.set("Έλεγχος…")
        if manual:
            self.notice("Έλεγχος ενημερώσεων…")

        def work():
            try:
                new = updates.stage(
                    self.install,
                    __version__,
                    lambda pct: self.post(self.update_status.set, f"Ενημέρωση  ·  {pct}%"),
                )
                self.post(self.checked, new, False, manual)
            except Exception as exc:
                diagnostics.report("update", exc)
                LOG.exception("Automatic update failed")
                self.post(self.checked, None, True, manual)

        threading.Thread(target=work, daemon=True).start()

    def checked(self, new, failed, manual=False):
        self.checking = False
        self.pending = new
        if new:
            self.update_status.set(f"Έτοιμη η έκδοση {new}")
        else:
            self.update_status.set("Ο έλεγχος απέτυχε." if failed else "Ενημερωμένη έκδοση")
            self.timer = self.window.after(300_000 if failed else 3_600_000, self.check)
        if manual:
            self.notice(self.update_status.get())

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
    window.withdraw()
    app = App(window, install)
    window.deiconify()
    if install:
        window.after_idle(lambda: (install / "started").touch())
    window.mainloop()
    return 42 if app.restart else 0
