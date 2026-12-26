"""Exercise the actual compact Tk window with a temporary library and clipboard."""

import tkinter as tk
from tkinter import ttk
from unittest.mock import patch

from downloader import gui, library


def exercise(window, root, capture=None):
    root.mkdir(exist_ok=True)
    window.withdraw()
    with (
        patch.object(gui, "preferences", return_value=root / "settings.json"),
        patch.object(gui, "default_folder", return_value=root),
        patch.object(window, "clipboard_get", return_value="") as clipboard,
    ):
        app = gui.App(window)
        window.deiconify()
        window.update()
        width, height = window.winfo_width(), window.winfo_height()
        print(f"Empty library: {width} x {height}")
        assert width <= app.px(345) and height <= app.px(415)
        assert app.entry.winfo_width() >= width - app.px(24)
        assert not any(isinstance(c, ttk.Menubutton) for c in app.entry.master.winfo_children())
        assert app.library_frame.winfo_ismapped() and app.table.winfo_ismapped()
        assert app.table.winfo_height() >= app.px(160)
        assert app.empty.winfo_ismapped()
        assert app.bar.winfo_ismapped() and app.bar.winfo_height() >= app.px(14)
        assert app.status.get() == "0%"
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
        app.update_progress(75)
        assert app.status.get() == "50%" and app.bar["value"] == 50
        assert (window.winfo_width(), window.winfo_height()) == (width, height)
        if capture:
            capture(window, "download")
        app.checked("1.0.3", False)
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
            "1.0.3" in label.cget("text")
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
