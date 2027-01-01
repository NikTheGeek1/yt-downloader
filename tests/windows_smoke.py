"""Run under the installed Windows Python on a clean GitHub Actions runner."""

import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(sys.executable).parents[2]
BASE = ROOT / "base"
sys.path[:0] = [str(BASE / "app"), str(Path(__file__).parent)]
from audio_smoke import smoke  # noqa: E402
from compact_smoke import compact_smoke  # noqa: E402
from nacl.signing import SigningKey  # noqa: E402

from downloader import __version__, eject, gui, recovery, updates, usb, usb_health  # noqa: E402


def signed(data, key):
    sig = key.sign(updates.canonical(data)).signature.hex()
    return json.dumps({"release": data, "signature": sig}).encode()


def simulate(root):
    # Use an ephemeral test identity for the synthetic future versions.
    key = SigningKey.generate()
    original = updates.verify((BASE / "latest.json").read_bytes())
    original["version"] = "0.1.0"
    (root / "base").mkdir()
    (root / "base/latest.json").write_bytes(signed(original, key))
    subprocess.run(["cmd", "/c", "mklink", "/J", root / "base/python", BASE / "python"], check=True)

    def kit(number):
        buf = io.BytesIO()
        with ZipFile(buf, "w") as archive:
            for path in (BASE / "app").rglob("*"):
                if not path.is_file():
                    continue
                name = path.relative_to(BASE / "app").as_posix()
                if name == "downloader/public.key.hex":
                    archive.writestr(name, bytes(key.verify_key).hex())
                elif name == "downloader/__init__.py":
                    archive.writestr(name, f'__version__ = "{number}"')
                else:
                    archive.write(path, name)
        blob = buf.getvalue()
        asset = {"sha256": hashlib.sha256(blob).hexdigest(), "size": len(blob)}
        manifest = signed(dict(original, version=number, app=asset), key)
        responses = [io.BytesIO(manifest), io.BytesIO(blob)]
        with patch.object(updates, "request", side_effect=responses):
            assert updates.stage(root, "0.1.0", lambda n: None) == number
        return root / "updates" / number

    with patch.object(updates, "KEY", key.verify_key):
        working = kit("0.2.0")
        broken = kit("0.3.0")
        assert updates.candidates(root)[0][0] == broken
        # Simulate a crash after a successful probe. The previous app confirms its launch.
        (broken / "app/run.py").write_text("raise SystemExit(1)")
        (working / "app/run.py").write_text(
            "import sys, pathlib\n(pathlib.Path(sys.argv[2]) / 'started').touch()\n"
        )
        assert not updates.launch(root)
        assert (broken / "failed").exists()
        assert updates.candidates(root)[0][0] == working
    print("Signed upgrade, bundled probe, activation and failed startup recovery passed")


def capture(window, name):
    script = Path(__file__).with_name("capture-window.ps1")
    subprocess.run(
        ["pwsh", "-NoProfile", "-File", script, "-WindowHandle", str(window.winfo_id()), "-Name", name],
        check=True,
        timeout=30,
    )


def fat32(root, volume):
    drive = usb.volume_info(volume)
    assert drive.label == f"UDISK ({volume.drive})"
    assert drive not in usb.drives()  # A virtual fixed disk must never be auto-selected.
    # Simulate the reported drive type only. Use the actual volume API and filesystem.
    real_type = usb.ctypes.windll.kernel32.GetDriveTypeW
    with patch.object(
        usb.ctypes.windll.kernel32,
        "GetDriveTypeW",
        side_effect=lambda path: 2 if Path(path) == volume else real_type(path),
    ):
        assert drive in usb.drives()
    track = root / "Λαικα/Δοκιμή.mp3"
    audio = track.read_bytes()
    for folder in ("Νησιώτικα", "Ζεμπεκικα", "Δημοτικά"):
        (root / folder).mkdir()
        (root / folder / track.name).write_bytes(audio)
    assert usb.move(drive, usb.songs(root), lambda *_: None) == 4
    assert not usb.songs(root)
    for folder in ("1-Νησιώτικα", "2-Ζεμπεκικα", "3-Λαικα", "4-Δημοτικά"):
        assert (volume / folder / track.name).read_bytes() == audio
    track.write_bytes(b"same filename but different content")
    assert usb.move(drive, usb.songs(root), lambda *_: None) == 1
    assert not track.exists()
    assert len(list((volume / "3-Λαικα").iterdir())) == 1
    assert (volume / "3-Λαικα" / track.name).read_bytes() == audio
    stats = usb_health.volume_stats(volume)
    assert stats["fs"] == 2 and stats["free_mb"] > 0 and stats["cluster_bytes"] > 0, stats
    assert stats["disk"] == int(os.environ["TEST_DISK"]), stats
    # Exercise the actual read-only System query and header parser on Windows.
    assert usb_health.history(stats["disk"])["history_ok"] == 1
    counts = usb_health.inventory(drive)
    assert counts["mp3"] == counts["hz44100"] == counts["kbps320"] == 4, counts
    assert not counts["read_errors"], counts
    print("Read-only volume, recent disk events and MP3 measurements passed")
    print("FAT32 move, all four local folders cleared and USB version retained on name match")

    partial = volume / "3-Λαικα/.yt-test.part"
    partial.write_bytes(audio)
    dest = root / "backup"
    dest.mkdir()
    with patch.object(
        usb.ctypes.windll.kernel32,
        "GetDriveTypeW",
        side_effect=lambda path: 2 if Path(path) == volume else real_type(path),
    ):
        backup = recovery.run(drive, root / "music", dest, threading.Event(), lambda *_: None)
    assert backup.status == "complete", backup.text()
    assert backup.stats["copied"] == 5 and backup.stats["frame_ok"] == 4, backup.stats
    assert backup.stats["part_frames"] == backup.stats["app_parts"] == 1, backup.stats
    assert (backup.folder / "3-Λαικα" / partial.name).read_bytes() == partial.read_bytes() == audio
    assert (backup.folder / "Αναφορά.txt").is_file()
    print("Verified local backup and MPEG frame checks from FAT32 passed")

    # Identify the actual disk using the installed Win32 code. Substitute the
    # VHD dismount only for the PnP operations which require a physical USB.
    assert eject.device_number(r"\\.\%s" % volume.drive)[1] == int(os.environ["TEST_DISK"])
    node = eject.disk_node(volume)
    assert node != eject.disk_node(Path(root.anchor))
    try:
        eject.storage_parent(node)
    except eject.EjectFailed:
        pass
    else:
        raise AssertionError("A virtual drive must not be identified as USB hardware")

    def dismount(instance):
        assert instance == node
        subprocess.run(
            [
                "pwsh",
                "-NoProfile",
                "-Command",
                "$ErrorActionPreference='Stop'; Dismount-DiskImage -ImagePath $env:TEST_IMAGE",
            ],
            check=True,
            timeout=30,
        )

    with (
        patch.object(eject, "storage_parent", side_effect=lambda n: n),
        patch.object(eject, "request_removal", side_effect=dismount),
    ):
        eject.safely_remove(drive)
    assert not volume.exists()
    print("Windows device lookup, non-USB rejection and virtual disk removal confirmation passed")


def main():
    release = updates.verify((BASE / "latest.json").read_bytes())
    assert release["version"] == __version__
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            BASE / "app/run.py",
            "--probe",
            __version__,
            bytes(updates.KEY).hex(),
        ],
        check=True,
    )
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        assert gui.default_folder() == gui.known_folder(16, "Desktop") / "youtube-downloader/τραγούδια"
        smoke(root)
        if os.environ.get("TEST_USB"):
            fat32(root, Path(os.environ["TEST_USB"]))
        compact_smoke(root / "compact", capture if os.environ.get("GITHUB_ACTIONS") else None)
        print("Tk, Greek search, yt-dlp and MP3 playback data passed")
        simulate(root)
    if "--live" in sys.argv:
        assert updates.stage(ROOT, "0.0.0", lambda pct: None) == __version__
        print("Published update downloaded and probed")


if __name__ == "__main__":
    main()
