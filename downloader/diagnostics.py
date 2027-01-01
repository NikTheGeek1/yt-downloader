"""Bounded support events. Never upload exception text, paths or media titles."""

import json
import os
import re
import secrets
import sys
import threading
import time
import traceback
import urllib.request
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from . import __version__

URL = "https://yt-downloader-diagnostics.europe-west1.firebasedatabase.app/events"
SESSION = secrets.token_hex(6)
ROOT = None
SEEN = set()
LOCK = threading.RLock()
METRICS = frozenset(
    """
    mount disk fs total_mb free_mb readonly dirty dirty_error cluster_bytes
    root_files folders folder1 folder2 folder3 folder4 mp3 empty partial other
    longest unicode_names newest_ms sampled kbps192 kbps320 hz44100 id3v24
    unknown_header read_errors limited scan_ms history_ok surprise last_surprise_ms
    io_errors last_io_ms retries last_retry_ms unmapped
    batch bytes copied skipped verified_bytes elapsed_ms remaining attempt
    number_error scan_error missing
    app_parts part_empty part_audio part_bytes part_errors part_frames corrupt
    bad_folder1 bad_folder2 bad_folder3 bad_folder4 frame_ok frame_issues processed write_errors
""".split()
)
REASONS = (
    ("sign in to confirm", "verification_required"),
    ("age-restricted", "age_restricted"),
    ("private video", "private_video"),
    ("not available in your country", "region_restricted"),
    ("video is unavailable", "unavailable"),
    ("video unavailable", "unavailable"),
    ("http error 403", "http_403"),
    ("http error 429", "rate_limit"),
    ("http error 404", "http_404"),
    ("certificate", "tls_certificate"),
    ("timed out", "timeout"),
    ("getaddrinfo", "dns"),
    ("connection", "connection"),
    ("permission denied", "access_denied"),
    ("disk space", "disk_full"),
    ("no space left", "disk_full"),
    ("no supported javascript", "missing_js"),
    ("challenge", "js_challenge"),
    ("unknown codec", "unknown_codec"),
    ("format is not available", "no_format"),
    ("no video formats", "no_format"),
    ("signature", "signature"),
    ("corrupt", "corrupt_package"),
    ("previously failed", "failed_release"),
    ("unsafe update", "invalid_archive"),
    ("skipped", "skipped_format"),
    ("retrying", "retry"),
    ("deprecated", "deprecated"),
)


def enabled():
    return ROOT is not None and not (ROOT / "disabled").exists()


def set_enabled(value):
    with LOCK:
        _set_enabled(value)


def _set_enabled(value):
    flag = ROOT / "disabled"
    if value:
        flag.unlink(missing_ok=True)
    else:
        flag.touch()
        for path in ROOT.glob("*.json"):
            path.unlink(missing_ok=True)


def device():
    path = ROOT / "id"
    if not path.exists():
        path.write_text(secrets.token_hex(6), encoding="ascii")
    return path.read_text("ascii").strip()


def event(stage, exc=None, *, level="error", text="", code=0):
    try:
        engine = version("yt-dlp")
    except PackageNotFoundError:
        engine = "0"
    windows = sys.getwindowsversion() if os.name == "nt" else None
    system = f"{windows.major}.{windows.minor}.{windows.build}" if windows else "0"
    message = str(exc or text).casefold()
    reason = next((name for pattern, name in REASONS if pattern in message), "other")
    frames = []
    if exc:
        for frame in traceback.extract_tb(exc.__traceback__):
            name = Path(frame.filename).stem
            if re.fullmatch(r"[a-zA-Z0-9_]{1,24}", name):
                frames.append(f"{name}.{frame.lineno}")
        code = (
            code
            or getattr(exc, "winerror", None)
            or getattr(exc, "errno", None)
            or getattr(exc, "code", 0)
        )
    return {
        "time": int(time.time() * 1000),
        "device": device(),
        "session": SESSION,
        "version": __version__,
        "system": system,
        "engine": engine,
        "stage": stage,
        "level": level,
        "reason": reason,
        "error": type(exc).__name__ if exc else "Notice",
        "code": code if isinstance(code, int) else 0,
        "trace": ",".join(frames[-6:]) or "-",
    }


def _queue(entry):
    # Keep the original launcher's queue format across automatic upgrades.
    pending = sorted(ROOT.glob("*.json"))
    for old in pending[:-39]:
        old.unlink(missing_ok=True)
    path = ROOT / f"{time.time_ns()}-{secrets.token_hex(3)}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(entry), encoding="ascii")
    tmp.replace(path)


def activity(stage, reason, *, exc=None, **metrics):
    """Keep repeated connections and transfers separate. Only accept numeric measurements."""
    try:
        with LOCK:
            if not enabled() or not re.fullmatch(r"[a-z0-9_]{1,40}", reason):
                return
            entry = event(stage, exc, level="warning" if exc else "info")
            entry["reason"] = reason
            values = {
                key: value
                for key, value in metrics.items()
                if key in METRICS and type(value) is int and -1 <= value < 2**53
            }
            if values:
                entry["metrics"] = values
            _queue(entry)
    except Exception:
        pass


def report(stage, exc=None, **options):
    try:
        with LOCK:
            if not enabled():
                return
            entry = event(stage, exc, **options)
            identity = tuple(entry[k] for k in ("stage", "reason", "error", "trace", "code"))
            if identity in SEEN:
                return
            SEEN.add(identity)
            _queue(entry)
    except Exception:
        # Diagnostics must never disrupt the operation being diagnosed.
        pass


def send(entry):
    slot = int(time.time() // 5) * 5000
    data = json.dumps(dict(entry, slot=slot, received={".sv": "timestamp"})).encode()
    request = urllib.request.Request(
        f"{URL}/{slot}.json?print=silent",
        data=data,
        method="PUT",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        if response.status != 204:
            raise OSError("Diagnostics not accepted")
    return slot


def worker():
    # The original launcher is the only sender. All processes can enqueue.
    delay = 1
    while True:
        time.sleep(delay)
        try:
            if not enabled():
                delay = 3
                continue
            path = next(iter(sorted(ROOT.glob("*.json"))), None)
            if path is None:
                delay = 2
                continue
            try:
                entry = json.loads(path.read_text("ascii"))
            except (ValueError, UnicodeError):
                path.unlink(missing_ok=True)
                continue
            if enabled():
                send(entry)
                path.unlink(missing_ok=True)
            delay = 6
        except Exception:
            delay = min(300, max(10, delay * 2))


def configure(install):
    global ROOT
    path = install / "diagnostics"
    try:
        path.mkdir(exist_ok=True)
        ROOT = path
        device()
    except OSError:
        ROOT = None
        return
    threading.excepthook = lambda args: report("worker", args.exc_value, level="fatal")


class DownloadLog:
    def debug(self, message):
        pass

    def warning(self, message):
        report("extract", level="warning", text=message)

    def error(self, message):
        report("extract", text=message)
