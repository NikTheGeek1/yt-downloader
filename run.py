"""Isolated Windows desktop entry point and build smoke test."""

import logging
import os
import sys
from pathlib import Path

APP = Path(__file__).resolve().parent
sys.path.insert(0, str(APP))


def main():
    # pythonw has no console. Some downloader libraries expect writable streams.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    from downloader import diagnostics

    if sys.argv[1:2] in (["--launch"], ["--desktop"]):
        diagnostics.configure(directory)
    from downloader import __version__, updates

    if sys.argv[1:] == ["--launch"]:
        updates.supervise(APP.parent.parent)
        return 0
    if sys.argv[1:2] == ["--probe"]:
        import tkinter

        import av
        import yt_dlp_ejs
        from yt_dlp.utils._jsruntime import DenoJsRuntime

        from downloader import gui

        deno = Path(sys.executable).parent / "Scripts/deno.exe"
        info = DenoJsRuntime(str(deno)).info
        if not (
            info
            and info.supported
            and av.Codec("libmp3lame", "w")
            and tkinter.Tcl().eval("info patchlevel")
            and gui.App
            and yt_dlp_ejs
            and sys.argv[2:] == [__version__, bytes(updates.KEY).hex()]
        ):
            raise RuntimeError("Package check failed")
        return 0

    from downloader.gui import run

    if sys.argv[1:2] == ["--desktop"]:
        if sys.argv[3] != __version__:
            raise RuntimeError("Incorrect application version")
        return run(Path(sys.argv[2]))
    return run(None)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        directory = Path(sys.argv[2]) if sys.argv[1] == "--desktop" else APP.parent.parent
        logging.basicConfig(filename=directory / "desktop.log", encoding="utf-8", level=logging.WARNING)
    try:
        sys.exit(main())
    except Exception:
        from downloader import diagnostics

        diagnostics.report("startup", sys.exception(), level="fatal")
        logging.exception("Desktop startup failed")
        if sys.argv[1:] == ["--launch"]:
            from ctypes import windll

            windll.user32.MessageBoxW(
                None, "Αποτυχία εκκίνησης. Δείτε το αρχείο desktop.log.", "YT Downloader", 16
            )
        raise
