"""Exercise the actual compact Tk window with a temporary library and clipboard."""

import time
import tkinter as tk
from tkinter import ttk
from unittest.mock import patch

from downloader import __version__, eject, gui, library, usb


def usb_smoke(app, root, capture):
    window = app.window
    store = root.parent / "UDISK"
    store.mkdir()
    drive = usb.Drive(store, "UDISK (E:)", "sample")
    other = usb.Drive(root.parent / "unused", "USB (F:)", "other")
    for genre in library.CATEGORIES.values():
        (root / genre).mkdir()
        (root / genre / f"{genre}.mp3").write_bytes(b"song")
    (store / "3-Λαικα").mkdir()
    (store / "3-Λαικα/Λαικα.mp3").write_bytes(b"old")

    def wait_for(condition):
        deadline = time.monotonic() + 8
        while not condition():
            window.update()
            assert time.monotonic() < deadline
            time.sleep(0.01)
        window.update()

    def start():
        wait_for(lambda: app.usb_button.instate(["!disabled"]))
        app.usb_button.invoke()
        assert app.busy and app.moving
        assert app.usb_button.instate(["disabled"])

    def picker():
        start()
        wait_for(lambda: app.usb_picker)
        assert app.usb_picker.winfo_ismapped()
        assert app.table.winfo_ismapped()
        children = app.usb_picker.winfo_children()
        choice = next(c for c in children if isinstance(c, ttk.Combobox))
        assert choice.current() == -1
        cancel = next(c for c in children if isinstance(c, ttk.Button))
        assert cancel.cget("text") == "Ακύρωση"
        return choice, cancel

    with (
        patch.object(usb, "drives", return_value=[]) as drives,
        patch.object(usb, "volume_info", return_value=drive),
        patch.object(eject, "safely_remove") as remove,
        patch.object(gui.messagebox, "askretrycancel", return_value=False) as retry,
        patch.object(gui.messagebox, "showinfo") as info,
        patch.object(gui.messagebox, "showwarning") as warn,
    ):
        app.reload()
        wait_for(lambda: app.usb_button.cget("text") == "Συνδέστε το USB")
        assert app.usb_button.winfo_ismapped() and app.usb_button.instate(["disabled"])
        assert app.usb_button.winfo_height() >= app.px(35)
        app.usb_button.invoke()
        assert not app.busy and len(usb.songs(root)) == 4
        if capture:
            capture(window, "usb-disconnected")
        info.assert_not_called()
        size = (window.winfo_width(), window.winfo_height())
        # Hot-plug changes the button without any user action or manual reload.
        drives.return_value = [drive]
        wait_for(lambda: app.usb_button.instate(["!disabled"]))
        assert app.usb_button.cget("text") == "Μεταφορά στο USB (4)"
        if capture:
            capture(window, "usb")
        drives.return_value = []
        wait_for(lambda: app.usb_button.instate(["disabled"]))
        assert app.usb_button.cget("text") == "Συνδέστε το USB"
        assert (window.winfo_width(), window.winfo_height()) == size

        # A newly substituted volume must not receive the previous drive's transfer.
        drives.return_value = [drive]
        wait_for(lambda: app.usb_button.instate(["!disabled"]))
        drives.return_value = [other]
        start()
        wait_for(lambda: not app.busy)
        assert not other.root.exists() and len(usb.songs(root)) == 4
        remove.assert_not_called()

        drives.return_value = [other, drive]
        choice, cancel = picker()
        assert (window.winfo_width(), window.winfo_height()) == size
        if capture:
            capture(window, "usb-picker")
        choice.event_generate("<MouseWheel>", delta=-120)
        window.update()
        assert choice.current() == -1
        cancel.invoke()
        assert not app.busy and not app.usb_picker and len(usb.songs(root)) == 4
        remove.assert_not_called()
        info.assert_not_called()
        choice, _ = picker()
        choice.current(1)
        choice.event_generate("<<ComboboxSelected>>")
        wait_for(lambda: not app.busy)
        assert not app.usb_picker
        assert not other.root.exists()
        assert (store / "3-Λαικα/Λαικα.mp3").read_bytes() == b"old"
        assert not (store / "3-Λαικα/Λαικα (2).mp3").exists()
        assert len(list(store.rglob("*.mp3"))) == 4
        remove.assert_called_once_with(drive)
        info.assert_called_once()
        info.reset_mock()
        remove.reset_mock()

        # A single drive starts immediately, even when the song list is filtered.
        drives.return_value = [drive]
        for genre in library.CATEGORIES.values():
            (root / genre / "νέο.mp3").write_bytes(b"new")
        app.reload()
        app.show_search()
        app.search.set("Λαικα")
        assert len(app.table.get_children()) == 1
        wait_for(lambda: app.usb_button.instate(["!disabled"]))
        assert app.usb_button.cget("text") == "Μεταφορά στο USB (4)"
        start()
        app.usb_button.invoke()  # A second click while busy cannot queue another move.
        app.check(manual=True)
        assert app.prompt_due and not app.update_dialog
        wait_for(lambda: not app.busy)
        warn.assert_not_called()
        remove.assert_called_once_with(drive)
        retry.assert_not_called()
        info.assert_called_once()
        assert "4 τραγούδια" in info.call_args.args[1]
        assert "Μπορείτε να βγάλετε το USB" in info.call_args.args[1]
        assert not app.files and not usb.songs(root) and not app.search.get()
        assert app.usb_button.instate(["disabled"])
        assert app.usb_button.cget("text") == "Μεταφορά στο USB (0)"
        assert app.update_dialog
        app.defer_update()
        assert len(list(store.rglob("*.mp3"))) == 8

        # If Windows refuses removal, distinguish a completed transfer from a safe unplug.
        info.reset_mock()
        remove.side_effect = eject.EjectFailed()
        track = root / "Νησιώτικα/δοκιμή.mp3"
        track.write_bytes(b"test")
        wait_for(lambda: app.usb_button.instate(["!disabled"]))
        assert app.usb_button.cget("text") == "Μεταφορά στο USB (1)"
        start()
        wait_for(lambda: not app.busy)
        retry.assert_called_once()
        assert "Μην βγάλετε" in retry.call_args.args[1]
        assert not track.exists()
        info.assert_not_called()
        retry.return_value = True
        remove.side_effect = [eject.EjectFailed(), None]
        track.write_bytes(b"test")
        app.reload()
        start()
        wait_for(lambda: not app.busy)
        assert remove.call_count == 4 and retry.call_count == 2
        assert "Μπορείτε να βγάλετε" in info.call_args.args[1]

        remove.reset_mock()
        track.write_bytes(b"test")
        app.reload()
        with patch.object(usb, "move", side_effect=usb.DriveChanged()):
            start()
            wait_for(lambda: not app.busy)
        warn.assert_called_once()
        remove.assert_not_called()
        assert track.exists()
        track.unlink()
        wait_for(lambda: app.usb_button.instate(["disabled"]) and not app.files)
        # MP3s outside the four supported categories never enable the button.
        (root / "άλλο.mp3").write_bytes(b"test")
        app.reload()
        wait_for(lambda: not app.usb_scanning)
        assert app.files and app.usb_button.instate(["disabled"])
        (root / "άλλο.mp3").unlink()
        app.reload()
        print("USB hot-plug, automatic song count, empty library and drive swap checks passed")
        print("One-click USB, inline drive selection, safe ejection and deferred restart passed")


def support_smoke(app, root, capture):
    def wait_for(condition):
        deadline = time.monotonic() + 10
        while not condition():
            app.window.update()
            assert time.monotonic() < deadline
            time.sleep(0.01)
        app.window.update()

    drive = usb.Drive(root.parent / "Support", "UDISK (E:)", "support")
    drive.root.mkdir()
    track = drive.root / "δοκιμή.part"
    track.write_bytes(b"partial")
    with (
        patch.object(usb, "drives", return_value=[]) as detect,
        patch.object(usb, "volume_info", return_value=drive),
        patch.object(gui.usb_health, "volume_stats", return_value={"disk": -1}),
        patch.object(gui.filedialog, "askdirectory", return_value=""),
    ):
        wait_for(lambda: not app.usb_scanning)
        app.usb_support()
        panel = app.support
        wait_for(lambda: not panel.running)
        assert panel.window.winfo_ismapped() and app.busy
        assert panel.backup_button.instate(["disabled"])
        detect.return_value = [drive, usb.Drive(root, "other", "other")]
        panel.refresh_button.invoke()
        wait_for(lambda: not panel.running)
        assert panel.choice.current() == -1 and panel.check_button.instate(["disabled"])
        panel.choice.current(0)
        panel.choice.event_generate("<<ComboboxSelected>>")
        app.window.update()
        assert panel.backup_button.instate(["!disabled"])
        panel.backup_button.invoke()
        assert not panel.running and panel.output is None
        if capture:
            capture(panel.window, "support")
        panel.check_button.invoke()
        assert panel.running and panel.backup_button.instate(["disabled"])
        wait_for(lambda: not panel.running)
        assert "δοκιμή.part" in panel.detail.get("1.0", "end")
        assert track.read_bytes() == b"partial"
        panel.close()
        assert not app.busy and app.support is None
        wait_for(lambda: not app.usb_scanning)
        print("F2 native support, empty library, selection, cancel and read-only inspection passed")


def exercise(window, root, capture=None):
    root.mkdir(exist_ok=True)
    window.withdraw()
    with (
        patch.object(gui, "preferences", return_value=root / "settings.json"),
        patch.object(gui, "default_folder", return_value=root),
        patch.object(window, "clipboard_get", return_value="") as clipboard,
    ):
        app = gui.App(window)
        assert window.bind("<F2>")
        window.deiconify()
        window.update()
        width, height = window.winfo_width(), window.winfo_height()
        print(f"Empty library: {width} x {height}")
        assert width <= app.px(345) and height <= app.px(435)
        assert app.entry.winfo_width() >= width - app.px(24)
        assert not any(isinstance(c, ttk.Menubutton) for c in app.entry.master.winfo_children())
        assert app.library_frame.winfo_ismapped() and app.table.winfo_ismapped()
        assert app.table.winfo_height() >= app.px(160)
        assert app.empty.winfo_ismapped()
        assert app.bar.winfo_ismapped() and app.bar.winfo_height() >= app.px(14)
        assert app.status.get() == "0%"
        assert app.usb_button.instate(["disabled"])
        assert not app.search_row.winfo_ismapped()
        assert app.placeholder.winfo_ismapped()
        assert app.placeholder.winfo_width() < app.entry.winfo_width()
        assert [button.cget("text") for button in app.buttons] == list(library.CATEGORIES)
        for button in app.buttons:
            assert button.winfo_ismapped()
            assert button.winfo_width() >= button.winfo_reqwidth()
            assert button.winfo_height() >= app.px(35)
        assert len({b.winfo_x() for b in app.buttons}) == 2
        assert len({b.winfo_y() for b in app.buttons}) == 2
        clipboard.return_value = "https://www.youtube.com/watch?v=aBCd_234-56&list=example"
        app.paste(automatic=True)
        assert app.link.get() == "youtu.be/aBCd_234-56"
        assert library.video_url(app.link.get()) == library.video_url(clipboard.return_value)
        clipboard.return_value = "https://youtu.be/12345678901"
        app.entry.event_generate("<<Paste>>")
        assert app.link.get() == "youtu.be/12345678901"
        assert not app.placeholder.winfo_ismapped()

        for n in range(10):
            (root / f"Τραγούδι {n}.mp3").touch()
        app.reload()
        window.update()
        assert app.table.winfo_ismapped() and app.scroll.winfo_ismapped()
        assert not app.empty.winfo_ismapped()
        assert (window.winfo_width(), window.winfo_height()) == (width, height)
        print(f"Full library: {width} x {window.winfo_height()}")
        app.show_search()
        app.search.set("τραγουδι 3")
        window.update()
        assert app.table.get_children() == ("3",)
        assert not app.scroll.winfo_ismapped()
        app.hide_search()
        assert len(app.table.get_children()) == 10
        app.update_progress(25)
        assert app.bar["value"] == 25 and app.status.get() == "Ενημέρωση 25%"
        app.hide_notice()
        app.checked(None, False)
        assert app.update_dialog is None
        app.checked(None, True)
        assert app.update_dialog is None

        # No network or audio required for UI state transitions.
        with patch.object(gui.threading, "Thread"):
            app.buttons[0].invoke()
        assert str(app.bar["mode"]) == "indeterminate"
        app.progress("Λήψη", 50)
        window.update()
        assert app.bar.winfo_ismapped() and app.busy
        assert app.usb_button.instate(["disabled"])
        app.update_progress(75)
        assert app.status.get() == "50%" and app.bar["value"] == 50
        assert (window.winfo_width(), window.winfo_height()) == (width, height)
        if capture:
            capture(window, "download")
        major, minor, patch_number = __version__.split(".")
        upcoming = f"{major}.{minor}.{int(patch_number) + 1}"
        app.checked(upcoming, False)
        assert app.update_dialog is None and app.prompt_due
        app.progress("Μετατροπή σε MP3…", None)
        assert str(app.bar["mode"]) == "indeterminate"
        assert all(b.instate(["disabled"]) for b in app.buttons)
        assert window.winfo_width() == width
        app.finish("Αποθηκεύτηκε", None, root / "Τραγούδι 8.mp3")
        window.update()
        assert app.table.selection() == ("8",)
        assert app.bar.winfo_ismapped() and not app.busy
        assert app.bar["value"] == 100
        assert app.feedback.winfo_ismapped()
        prompt = app.update_dialog
        assert prompt and prompt.winfo_ismapped() and prompt.title() == "Νέα ενημέρωση"
        assert not app.prompt_due
        assert any(
            upcoming in label.cget("text")
            for label in prompt.winfo_children()
            if isinstance(label, tk.Label)
        )
        actions = {
            b.cget("text"): b for child in prompt.winfo_children() for b in child.winfo_children()
        }
        assert set(actions) == {"Αργότερα", "Επανεκκίνηση τώρα"}
        if capture:
            capture(prompt, "restart")
        actions["Αργότερα"].invoke()
        assert not app.update_dialog and not app.restart
        app.finish("Ακυρώθηκε", None)
        assert not app.update_dialog
        app.hide_notice()
        for path in app.files:
            path.unlink()
        app.reload()
        window.update()
        assert app.table.winfo_ismapped() and app.bar.winfo_ismapped()
        assert app.bar["value"] == 0
        assert (window.winfo_width(), window.winfo_height()) == (width, height)
        support_smoke(app, root, capture)
        usb_smoke(app, root, capture)
        app.check(manual=True)
        window.update()
        actions = {
            b.cget("text"): b
            for child in app.update_dialog.winfo_children()
            for b in child.winfo_children()
        }
        with patch.object(window, "destroy") as destroy:
            actions["Επανεκκίνηση τώρα"].invoke()
            destroy.assert_called_once()
            assert app.restart
        print("Persistent list, progress, Greek restart prompt, deferral and restart passed")


def compact_smoke(root, capture=None):
    window = tk.Tk()
    try:
        exercise(window, root, capture)
    finally:
        window.destroy()
