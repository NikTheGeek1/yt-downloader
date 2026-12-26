"""Signed GitHub release feed. Only complete, verified directories become launchable."""

import hashlib
import json
import logging
import re
import shutil
import ssl
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path, PureWindowsPath
from zipfile import ZipFile

import certifi
from nacl.signing import VerifyKey

from . import diagnostics

RELEASES = "https://github.com/NikTheGeek1/yt-downloader/releases"
FEED = RELEASES + "/latest/download/latest.json"
PRODUCT = "yt-downloader/windows-x64/v1"
KEY = VerifyKey(bytes.fromhex(Path(__file__).with_name("public.key.hex").read_text().strip()))
VERSION = re.compile(r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}")


def version(value):
    if not isinstance(value, str) or not VERSION.fullmatch(value):
        raise ValueError("Invalid version")
    return tuple(map(int, value.split(".")))


def canonical(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()


def verify(data):
    envelope = json.loads(data)
    release = envelope["release"]
    KEY.verify(canonical(release), bytes.fromhex(envelope["signature"]))
    if release["product"] != PRODUCT:
        raise ValueError("Wrong target")
    version(release["version"])
    for part in ("app", "runtime"):
        asset = release[part]
        if not (0 < asset["size"] <= 400_000_000 and re.fullmatch("[0-9a-f]{64}", asset["sha256"])):
            raise ValueError("Invalid package metadata")
    return release


def request(url):
    context = ssl.create_default_context(cafile=certifi.where())
    req = urllib.request.Request(url, headers={"User-Agent": "YT-Downloader-Windows"})
    response = urllib.request.urlopen(req, timeout=30, context=context)
    if not response.url.startswith("https://"):
        response.close()
        raise ValueError("Insecure redirect")
    return response


def fetch(asset, url, target, progress):
    digest = hashlib.sha256()
    size = 0
    with request(url) as response, target.open("xb") as out:
        while chunk := response.read(256 * 1024):
            size += len(chunk)
            if size > asset["size"]:
                raise ValueError("Oversized download")
            digest.update(chunk)
            out.write(chunk)
            progress(round(100 * size / asset["size"]))
    if size != asset["size"] or digest.hexdigest() != asset["sha256"]:
        raise ValueError("Corrupt or incomplete update")


def unpack(archive, target):
    with ZipFile(archive) as package:
        members = package.infolist()
        if sum(item.file_size for item in members) > 1_500_000_000:
            raise ValueError("Unpacked update too large")
        for item in members:
            path = PureWindowsPath(item.filename)
            if path.anchor or ".." in path.parts or ":" in item.filename or "\\" in item.filename:
                raise ValueError("Unsafe update path")
        package.extractall(target)


def runtime(root, release):
    digest = release["runtime"]["sha256"]
    if digest == verify((root / "base/latest.json").read_bytes())["runtime"]["sha256"]:
        return root / "base/python"
    return root / "updates" / f"python-{digest}"


def stage(root, current, progress):
    with request(FEED) as response:
        data = response.read(16385)
    if len(data) > 16384:
        raise ValueError("Oversized manifest")
    release = verify(data)
    new = release["version"]
    if version(new) <= version(current):
        return None
    store = root / "updates"
    store.mkdir(exist_ok=True)
    kit = store / new
    if (kit / "failed").exists():
        raise ValueError("This update previously failed to start")
    if kit.exists():
        if verify((kit / "latest.json").read_bytes()) != release:
            raise ValueError("Release already used")
        return new

    def install(part, work, destination):
        archive = work / (part + ".zip")
        fetch(release[part], f"{RELEASES}/download/v{new}/{part}.zip", archive, progress)
        unpack(archive, destination)
        archive.unlink()

    with tempfile.TemporaryDirectory(dir=store, prefix=".stage-") as tmp:
        work = Path(tmp)
        python = runtime(root, release)
        if not python.exists():
            install("runtime", work, work / "python")
            (work / "python").rename(python)
        candidate = work / "candidate"
        install("app", work, candidate / "app")
        # A candidate must load the expected dependencies, key and version before selection.
        subprocess.run(
            [
                python / "pythonw.exe",
                "-I",
                "-B",
                candidate / "app/run.py",
                "--probe",
                new,
                bytes(KEY).hex(),
            ],
            timeout=90,
            check=True,
            cwd=candidate,
        )
        (candidate / "latest.json").write_bytes(data)
        candidate.rename(kit)
    return new


def candidates(root):
    base = root / "base"
    original = verify((base / "latest.json").read_bytes())
    store = root / "updates"
    kits = []
    if store.is_dir():
        for kit in store.iterdir():
            if not VERSION.fullmatch(kit.name) or (kit / "failed").exists():
                continue
            try:
                release = verify((kit / "latest.json").read_bytes())
                if kit.name == release["version"] and version(kit.name) > version(original["version"]):
                    kits.append((kit, release))
            except Exception as exc:
                diagnostics.report("launcher", exc)
                logging.exception("Ignoring damaged update %s", kit)
    kits.sort(key=lambda pair: version(pair[0].name), reverse=True)
    return [*kits, (base, original)]


def cleanup(root, kits):
    """Retain the installed base and the two most recent usable releases."""
    store = root / "updates"
    if not store.is_dir():
        return
    keep = {runtime(root, release) for _, release in kits[:2]}
    for kit, _ in kits[2:]:
        if kit.parent == store:
            shutil.rmtree(kit, ignore_errors=True)
    for folder in store.iterdir():
        if folder.name.startswith(".stage-") or (
            re.fullmatch("python-[0-9a-f]{64}", folder.name) and folder not in keep
        ):
            shutil.rmtree(folder, ignore_errors=True)


def launch(root):
    """A stable supervisor stays alive until the selected child closes."""
    kits = candidates(root)
    cleanup(root, kits)
    for kit, release in kits:
        marker = root / "started"
        marker.unlink(missing_ok=True)
        try:
            child = subprocess.Popen(
                [
                    runtime(root, release) / "pythonw.exe",
                    "-I",
                    "-B",
                    kit / "app/run.py",
                    "--desktop",
                    root,
                    release["version"],
                ],
                cwd=kit,
            )
            until = time.monotonic() + 90
            while not marker.exists() and child.poll() is None and time.monotonic() < until:
                time.sleep(0.1)
            if not marker.exists() and child.poll() is None:
                child.kill()
            code = child.wait()
            if marker.exists():
                if code == 42:  # explicit restart to activate a staged update
                    return True
                if code == 0:
                    return False
            diagnostics.report(
                "rollback" if kit != root / "base" else "launcher", level="fatal", code=code
            )
            logging.error("Exit %s from %s", code, kit)
        except OSError as exc:
            diagnostics.report("launcher", exc, level="fatal")
            logging.exception("Could not start %s", kit)
        if kit == root / "base":
            raise RuntimeError("The installed application could not start")
        (kit / "failed").touch()
    return False


def supervise(root):
    import msvcrt

    with (root / "running.lock").open("a+b") as lock:
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            from ctypes import windll

            windll.user32.MessageBoxW(None, "Η εφαρμογή είναι ήδη ανοιχτή.", "YT Downloader", 64)
            return
        if diagnostics.ROOT:
            threading.Thread(target=diagnostics.worker, daemon=True).start()
        while launch(root):
            pass
