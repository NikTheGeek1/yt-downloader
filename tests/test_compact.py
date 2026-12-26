import tkinter as tk

import pytest
from compact_smoke import exercise


def test_compact_library(tmp_path):
    try:
        window = tk.Tk()
    except tk.TclError as exc:
        if "display" in str(exc):
            pytest.skip("Tk requires a display")
        raise
    try:
        exercise(window, tmp_path)
    finally:
        window.destroy()
