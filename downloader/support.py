"""Private, local F2 support window. Only user-selected actions can start a job."""

import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import __version__, diagnostics, recovery, usb


class Panel:
    def __init__(self, app, open_path):
        self.app = app
        self.open_path = open_path
        self.window = win = app.dialog("Τεχνική υποστήριξη")
        self.drives = []
        self.running = False
        self.stop = threading.Event()
        self.output = None
        px = app.px
        font = (app.font, 11)
        tk.Label(
            win,
            text=f"Έλεγχος USB    ·    {__version__}",
            font=(app.font, 14, "bold"),
            bg="white",
            fg="#182941",
        ).pack(anchor="w")
        tk.Label(win, text="Το USB παραμένει ανέπαφο.", font=font, bg="white", fg="#106848").pack(
            anchor="w", pady=(0, px(10))
        )

        row = tk.Frame(win, bg="white")
        row.pack(fill="x")
        self.choice = ttk.Combobox(row, font=font, width=23, state="readonly")
        self.choice.pack(side="left", fill="both", expand=True)
        self.choice.bind("<<ComboboxSelected>>", self.selected)
        self.refresh_button = ttk.Button(
            row, text="Ανανέωση", command=self.refresh, style="Later.TButton"
        )
        self.refresh_button.pack(side="right", padx=(px(8), 0))
        actions = tk.Frame(win, bg="white")
        actions.pack(fill="x", pady=px(10))
        self.backup_button = ttk.Button(
            actions,
            text="Αντίγραφο ασφαλείας",
            style="USB.Genre.TButton",
            command=lambda: self.start(True),
        )
        self.backup_button.pack(side="left", fill="x", expand=True)
        self.check_button = ttk.Button(
            actions, text="Έλεγχος USB", style="Genre.TButton", command=lambda: self.start(False)
        )
        self.check_button.pack(side="left", fill="x", expand=True, padx=(px(8), 0))
        self.status = tk.StringVar()
        tk.Label(
            win,
            textvariable=self.status,
            font=(app.font, 11, "bold"),
            anchor="w",
            bg="white",
            fg="#182941",
            wraplength=px(435),
            justify="left",
        ).pack(fill="x")
        self.bar = ttk.Progressbar(win, maximum=100)
        self.bar.pack(fill="x", pady=(px(5), px(9)))
        box = tk.Frame(win, bg="#eef3fa")
        box.pack(fill="both", expand=True)
        self.detail = tk.Text(
            box,
            width=48,
            height=9,
            wrap="word",
            borderwidth=0,
            bg="#eef3fa",
            fg="#182941",
            padx=px(9),
            pady=px(7),
            font=font,
            state="disabled",
            spacing3=px(3),
        )
        scroll = ttk.Scrollbar(box, command=self.detail.yview)
        scroll.pack(side="right", fill="y")
        self.detail.configure(yscrollcommand=scroll.set)
        self.detail.pack(fill="both", expand=True)
        self.share = tk.BooleanVar(value=diagnostics.enabled())
        self.send = tk.Checkbutton(
            win,
            variable=self.share,
            bg="white",
            activebackground="white",
            font=(app.font, 10),
            text="Αποστολή μετρήσεων στο Firebase χωρίς ονόματα αρχείων",
        )
        self.send.pack(anchor="w", pady=px(7))
        footer = tk.Frame(win, bg="white")
        footer.pack(fill="x")
        self.folder_button = ttk.Button(
            footer,
            text="Άνοιγμα αντιγράφου",
            style="Later.TButton",
            command=self.open_folder,
            state="disabled",
        )
        self.folder_button.pack(side="left")
        self.exit_button = ttk.Button(
            footer, text="Κλείσιμο", command=self.close, style="Later.TButton"
        )
        self.exit_button.pack(side="right")
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", self.close)
        self.refresh()
        app.present(win, self.choice)

    def describe(self, text):
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("end", text)
        self.detail.configure(state="disabled")
        self.detail.yview_moveto(0)

    def controls(self):
        chosen = self.choice.current() >= 0
        for button in (self.backup_button, self.check_button):
            button.configure(state="normal" if chosen and not self.running else "disabled")
        self.choice.configure(state="disabled" if self.running else "readonly")
        self.refresh_button.configure(state="disabled" if self.running else "normal")
        self.send.configure(
            state="normal" if diagnostics.enabled() and not self.running else "disabled"
        )
        self.exit_button.configure(text="Διακοπή" if self.running else "Κλείσιμο")
        self.folder_button.configure(state="normal" if self.output and not self.running else "disabled")

    def refresh(self):
        if self.running:
            return
        self.running = True
        self.stop.clear()
        self.controls()
        self.status.set("Αναζήτηση USB…")

        def work():
            try:
                with self.app.monitor.lock:
                    drives = usb.drives()
            except Exception:
                drives = []
            self.app.post(self.found, drives)

        threading.Thread(target=work, daemon=True).start()

    def found(self, drives):
        self.running = False
        self.drives = drives
        self.choice.configure(values=[drive.label for drive in drives])
        self.choice.set("")
        if len(drives) == 1:
            self.choice.current(0)
        self.selected()

    def selected(self, event=None):
        self.bar.configure(value=0)
        self.output = None
        self.controls()
        index = self.choice.current()
        if index < 0:
            self.status.set("Επιλέξτε USB." if self.drives else "Δεν βρέθηκε USB.")
            self.describe(
                "Επιλέξτε τη σωστή μονάδα από τη λίστα."
                if self.drives
                else "Συνδέστε το USB και πατήστε «Ανανέωση».\n\nΑν τα Windows ζητήσουν διαμόρφωση ή επιδιόρθωση, πατήστε «Άκυρο»."
            )
            return
        blocked = self.drives[index].volume in self.app.monitor.blocked
        self.status.set(
            "Σφάλμα USB · Η μεταφορά έχει απενεργοποιηθεί." if blocked else "Επιλέξτε ενέργεια."
        )
        self.describe(
            "Αντίγραφο ασφαλείας\nΑντιγράφει τα MP3 και τα αρχεία .part από το USB και τους τέσσερις φακέλους μουσικής στον υπολογιστή και ελέγχει τα αντίγραφα.\n\nΈλεγχος USB\nΔιαβάζει κεφαλίδες αρχείων και το ιστορικό του δίσκου, χωρίς αντιγραφή."
        )

    def start(self, backup):
        index = self.choice.current()
        if self.running or not 0 <= index < len(self.drives):
            return
        drive = self.drives[index]
        destination = None
        if backup:
            chosen = filedialog.askdirectory(
                parent=self.window,
                mustexist=True,
                initialdir=str(Path.home()),
                title="Επιλέξτε φάκελο στον υπολογιστή για το αντίγραφο",
            )
            if not chosen:
                return
            destination = Path(chosen)
        self.running = True
        self.output = None
        self.stop.clear()
        self.controls()
        self.progress("Προετοιμασία…", 0)
        self.describe(
            "Μην αφαιρέσετε το USB.\n\nΜπορείτε να πατήσετε «Διακοπή». Τα αρχεία που έχουν ήδη αντιγραφεί θα παραμείνουν στον υπολογιστή."
        )
        share = self.share.get() and diagnostics.enabled()
        monitor = self.app.monitor
        library = self.app.folder

        def work():
            previous = 0

            def update(text, percent):
                nonlocal previous
                now = time.monotonic()
                if now - previous >= 0.1:
                    self.app.post(self.progress, text, percent)
                    previous = now

            try:
                with monitor.lock:
                    mount, _ = monitor.connected.get(drive.volume, (-1, -1))
                    result = recovery.run(
                        drive, library, destination, self.stop, update, mount=mount, share=share
                    )
                    monitor.protect(drive, result.stats)
            except Exception:
                result = recovery.Result(backup, status="failed", message="Ο έλεγχος διακόπηκε.")
            self.app.post(self.finished, result)

        threading.Thread(target=work, daemon=True).start()

    def progress(self, text, percent):
        self.status.set(text)
        self.bar.configure(value=percent)

    def finished(self, result):
        self.running = False
        self.output = result.folder
        self.controls()
        self.status.set(result.message)
        if result.status == "complete":
            self.bar.configure(value=100)
        self.describe(result.text().split("\n", 1)[-1])

    def open_folder(self):
        if self.output:
            try:
                self.open_path(self.output)
            except OSError:
                messagebox.showwarning(
                    "Αντίγραφο ασφαλείας", "Ο φάκελος δεν είναι διαθέσιμος.", parent=self.window
                )

    def close(self, event=None):
        if self.running:
            self.stop.set()
            self.status.set("Διακοπή… Περιμένετε.")
            return
        self.window.destroy()
        self.app.support_closed()
