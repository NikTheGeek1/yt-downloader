"""Exercise the actual compact Tk window with a temporary library and clipboard."""

import tkinter as tk
from unittest.mock import patch

from downloader import gui, library


def exercise(window, root):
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
        assert width <= app.px(345) and height <= app.px(200)
        assert not app.library_frame.winfo_ismapped()
        assert not app.feedback.winfo_ismapped()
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
        assert window.winfo_height() <= app.px(415)
        assert window.winfo_width() == width
        print(f"Full library: {width} x {window.winfo_height()}")
        app.show_search()
        app.search.set("τραγουδι 3")
        window.update()
        assert app.table.get_children() == ("3",)
        assert not app.scroll.winfo_ismapped()
        app.hide_search()
        assert len(app.table.get_children()) == 10
        app.populate_options()
        assert app.options.index("Αλλαγή φακέλου…") is not None

        # No network or audio required for UI state transitions.
        with patch.object(gui.threading, "Thread"):
            app.buttons[0].invoke()
        app.progress("Λήψη", 50)
        window.update()
        assert app.bar.winfo_ismapped() and app.busy
        assert all(b.instate(["disabled"]) for b in app.buttons)
        assert window.winfo_width() == width
        app.finish("Αποθηκεύτηκε", None, root / "Τραγούδι 8.mp3")
        window.update()
        assert app.table.selection() == ("8",)
        assert not app.bar.winfo_ismapped() and not app.busy
        assert app.feedback.winfo_ismapped()
        app.hide_notice()
        for path in app.files:
            path.unlink()
        app.reload()
        window.update()
        assert not app.feedback.winfo_ismapped()
        assert (window.winfo_width(), window.winfo_height()) == (width, height)
        print("Compact layout, paste, search and download feedback passed")


def compact_smoke(root):
    window = tk.Tk()
    try:
        exercise(window, root)
    finally:
        window.destroy()
