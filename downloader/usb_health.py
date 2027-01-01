"""Read-only, bounded USB observations. Keep device identifiers and raw Windows logs local."""

import ctypes as c
import os
import re
import shutil
import stat
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

from . import diagnostics, eject, usb


class UnsafeVolume(OSError):
    """This app session has observed a volume error. Allow only read-only support."""


# Stable wire values. 0 means an unrecognized filesystem, -1 means unavailable.
FILESYSTEMS = {"FAT": 1, "FAT32": 2, "EXFAT": 3, "NTFS": 4, "REFS": 5, "RAW": 6}
FOLDERS = {
    f"{usb.GENRES.index(genre) + 1} {name}": usb.GENRES.index(genre) + 1
    for name, genre in usb.LOCAL_NAMES.items()
}
FSCTL_IS_VOLUME_DIRTY = 0x90078


def error_code(exc):
    return getattr(exc, "winerror", None) or getattr(exc, "errno", None) or -1


def dirty_state(path):
    # Zero desired access. Never lock, repair, dismount or mark a volume dirty.
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = c.c_void_p
    raw = kernel.CreateFileW(path, 0, 7, None, 3, 0, None)
    if raw == c.c_void_p(-1).value:
        return -1, c.get_last_error()
    handle = c.c_void_p(raw)
    try:
        flags, size = c.c_uint32(), c.c_uint32()
        if not kernel.DeviceIoControl(
            handle, FSCTL_IS_VOLUME_DIRTY, None, 0, c.byref(flags), 4, c.byref(size), None
        ):
            return -1, c.get_last_error()
        return (flags.value & 1, 0) if size.value >= 4 else (-1, -1)
    finally:
        kernel.CloseHandle(handle)


def volume_stats(root):
    result = {"disk": -1, "fs": -1, "readonly": -1, "dirty": -1}
    path = r"\\.\%s" % root.drive
    try:
        result["disk"] = eject.device_number(path)[1]
    except OSError as exc:
        result["number_error"] = error_code(exc)
    kernel = c.WinDLL("kernel32", use_last_error=True)
    filesystem = c.create_unicode_buffer(64)
    flags = c.c_uint32()
    if kernel.GetVolumeInformationW(
        str(root), None, 0, None, None, c.byref(flags), filesystem, len(filesystem)
    ):
        result["fs"] = FILESYSTEMS.get(filesystem.value.upper(), 0)
        result["readonly"] = int(bool(flags.value & 0x80000))
    sectors, size, free, total = (c.c_uint32() for _ in range(4))
    if kernel.GetDiskFreeSpaceW(
        str(root), c.byref(sectors), c.byref(size), c.byref(free), c.byref(total)
    ):
        result["cluster_bytes"] = sectors.value * size.value
    try:
        capacity = shutil.disk_usage(root)
        result.update(total_mb=capacity.total >> 20, free_mb=capacity.free >> 20)
    except OSError as exc:
        result["scan_error"] = error_code(exc)
    result["dirty"], result["dirty_error"] = dirty_state(path)
    return result


def mp3_header(path, length, stats):
    # Read only the ID3 header and first MPEG header. Never decode or collect the tag payload.
    with path.open("rb", buffering=0) as stream:
        header = stream.read(10)
        if len(header) == 10 and header[:3] == b"ID3":
            stats["id3v24"] += int(header[3] == 4)
            offset = 0
            for b in header[6:10]:
                if b >= 128:
                    return False
                offset = offset * 128 + b
            offset += 10 + (10 if header[3] == 4 and header[5] & 16 else 0)
            if offset + 4 > length:
                return False
            stream.seek(offset)
            header = stream.read(4)
    if len(header) < 4 or header[0] != 255 or header[1] & 254 != 250:
        return False  # Only classify MPEG-1 Layer III frames.
    rate, sample = header[2] >> 4, (header[2] >> 2) & 3
    if rate in (0, 15) or sample == 3:
        return False
    stats["kbps320"] += int(rate == 14)
    stats["kbps192"] += int(rate == 11)
    stats["hz44100"] += int(sample == 0)
    return True


def inventory(drive):
    """Count entries in the four app folders. No recursive walks, writes or link following."""
    start = time.monotonic()
    stats = dict.fromkeys(
        (
            "root_files",
            "folders",
            "folder1",
            "folder2",
            "folder3",
            "folder4",
            "mp3",
            "empty",
            "partial",
            "other",
            "longest",
            "unicode_names",
            "newest_ms",
            "sampled",
            "kbps192",
            "kbps320",
            "hz44100",
            "id3v24",
            "unknown_header",
            "read_errors",
            "limited",
        ),
        0,
    )
    candidates = []
    directories = []
    seen = 0

    def limit():
        if seen >= 12000 or time.monotonic() - start > 4:
            stats["limited"] = 1
            return True
        return False

    def inspect(folder, number):
        nonlocal seen
        drive.check()
        usb._directory(folder)
        with os.scandir(folder) as entries:
            for entry in entries:
                if limit():
                    break
                seen += 1
                info = entry.stat(follow_symlinks=False)
                if usb._redirected(info):
                    continue
                if stat.S_ISDIR(info.st_mode) and not number:
                    stats["folders"] += 1
                    index = FOLDERS.get(usb.library.normalized(entry.name))
                    if index and len(directories) < 8:
                        directories.append((Path(entry.path), index))
                if not stat.S_ISREG(info.st_mode):
                    continue
                name = entry.name.casefold()
                if not number:
                    stats["root_files"] += 1
                elif name.endswith(".part"):
                    stats["partial"] += 1
                elif name.endswith(".mp3"):
                    stats[f"folder{number}"] += 1
                    stats["mp3"] += 1
                    stats["empty"] += int(not info.st_size)
                    stats["longest"] = max(stats["longest"], len(entry.name))
                    stats["unicode_names"] += int(not entry.name.isascii())
                    stats["newest_ms"] = max(stats["newest_ms"], info.st_mtime_ns // 1000000)
                    if info.st_size:
                        candidates.append((info.st_mtime_ns, Path(entry.path), info.st_size))
                else:
                    stats["other"] += 1

    try:
        inspect(drive.root, 0)
        for folder, number in directories:
            if limit():
                break
            inspect(folder, number)
        for _, path, length in sorted(candidates, reverse=True)[:24]:
            if limit():
                break
            drive.check()
            usb._directory(path.parent)
            usb._stamp(path)
            stats["sampled"] += 1
            stats["unknown_header"] += int(not mp3_header(path, length, stats))
        drive.check()
    except OSError as exc:
        # A failing stick may only contain one copy of the music. Stop on the first I/O error.
        stats.update(read_errors=1, scan_error=error_code(exc), limited=1)
    stats["scan_ms"] = int((time.monotonic() - start) * 1000)
    return stats


def parse_history(xml, disk):
    """Only numeric matches to this disk number. Windows can reuse numbers between mounts."""
    stats = dict.fromkeys(
        (
            "surprise",
            "last_surprise_ms",
            "io_errors",
            "last_io_ms",
            "retries",
            "last_retry_ms",
            "unmapped",
        ),
        0,
    )
    for event in ET.fromstring(xml).findall("{*}Event"):
        system = event.find("{*}System")
        code = system.findtext("{*}EventID")
        fields = event.findall("{*}EventData/{*}Data")
        number = None
        for field in fields:
            value = (field.text or "").strip()
            match = re.search(r"\\Harddisk(\d+)\\", value, re.I)
            if match:
                number = int(match[1])
                break
            if value.isdecimal() and (
                field.get("Name") == "DiskNumber" or (code == "157" and len(fields) == 1)
            ):
                number = int(value)
        if number is None:
            stats["unmapped"] += 1
            continue
        if number != disk:
            continue
        stamp = system.find("{*}TimeCreated").get("SystemTime")
        ms = int(datetime.fromisoformat(stamp).timestamp() * 1000)
        if code == "157":
            count, last = "surprise", "last_surprise_ms"
        elif code == "153":
            count, last = "retries", "last_retry_ms"
        else:
            count, last = "io_errors", "last_io_ms"
        stats[count] += 1
        stats[last] = max(stats[last], ms)
    return dict(stats, history_ok=1)


def history(disk):
    # Limit the query at the Windows event service. Neither XML nor messages leave the process.
    query = (
        "*[System[Provider[@Name='disk'] and "
        "(EventID=157 or EventID=153 or EventID=7 or EventID=11 or EventID=51) "
        "and TimeCreated[timediff(@SystemTime) <= 604800000]]]"
    )
    tool = Path(os.environ["SystemRoot"]) / "System32" / "wevtutil.exe"
    raw = subprocess.check_output(
        [
            str(tool),
            "qe",
            "System",
            "/q:" + query,
            "/rd:true",
            "/c:128",
            "/f:xml",
            "/e:Events",
            "/uni:true",
        ],
        creationflags=subprocess.CREATE_NO_WINDOW,
        stderr=subprocess.DEVNULL,
        timeout=8,
    )
    if not raw:
        return parse_history("<Events/>", disk)
    encoding = "utf-16-le" if b"\x00" in raw[:32] else "utf-8"
    return parse_history(raw.decode(encoding).lstrip("\ufeff"), disk)


def collect_history(mount, disk, delay=0):
    if disk < 0:
        return

    def work():
        if delay:
            time.sleep(delay)
        try:
            if not diagnostics.enabled():
                return
            result = history(disk)
        except Exception:
            result = {"history_ok": 0}
        diagnostics.activity("usb", "disk_history", mount=mount, disk=disk, **result)

    threading.Thread(target=work, daemon=True).start()


def elapsed(start):
    return int(1000 * (time.monotonic() - start))


class Monitor:
    """One visit per observed mount. A disappearance alone does not establish a physical unplug."""

    def __init__(self):
        self.connected = {}
        self.blocked = set()
        self.unavailable = set()
        self.sequence = 0
        self.lock = threading.Lock()
        self.attempt = 0

    def discover(self, have_songs):
        with self.lock:
            if not diagnostics.enabled():
                self.connected.clear()
                self.unavailable.clear()
                return usb.drives() if have_songs else []
            unavailable = {}
            drives = usb.drives(unavailable)
            try:
                self.observe(drives, unavailable)
            except Exception as exc:
                diagnostics.report("usb", exc, level="warning")
            return drives

    def observe(self, drives, unavailable):
        present = {d.volume for d in drives}
        for volume in self.connected.keys() - present:
            mount, disk = self.connected.pop(volume)
            diagnostics.activity("usb", "no_longer_visible", mount=mount, disk=disk)
            collect_history(mount, disk, delay=4)
        for root in unavailable.keys() - self.unavailable:
            # Empty card readers and unreadable volumes can look the same.
            diagnostics.activity("usb", "slot_unavailable", scan_error=unavailable[root])
        self.unavailable = set(unavailable)
        for drive in drives:
            if drive.volume in self.connected:
                continue
            self.sequence += 1
            mount = self.sequence
            self.connected[drive.volume] = mount, -1
            diagnostics.activity("usb", "detected", mount=mount)
            try:
                drive.check()
                stats = volume_stats(drive.root)
                self.protect(drive, stats)
                disk = stats["disk"]
                self.connected[drive.volume] = mount, disk
                diagnostics.activity("usb", "volume", mount=mount, **stats)
                collect_history(mount, disk)
                if (
                    diagnostics.enabled()
                    and "scan_error" not in stats
                    and drive.volume not in self.blocked
                ):
                    summary = inventory(drive)
                    self.protect(drive, summary)
                    diagnostics.activity("usb", "inventory", mount=mount, **summary)
            except Exception as exc:
                diagnostics.activity("usb", "scan_failed", mount=mount, exc=exc)

    def protect(self, drive, stats):
        if (
            stats.get("dirty") == 1
            or stats.get("read_errors")
            or stats.get("corrupt")
            or stats.get("scan_error") in (23, 1117, 1392, 1393)
        ):
            self.blocked.add(drive.volume)

    def writable(self, drives):
        return [d for d in drives if d.volume not in self.blocked]

    def transfer(self, drive, batch, progress):
        # Wait for an in-flight read-only inspection to close all handles.
        with self.lock:
            if drive.volume in self.blocked:
                raise UnsafeVolume()
            mount, _ = self.connected.get(drive.volume, (-1, -1))
            self.attempt = 0
            start = time.monotonic()
            stats = dict(copied=0, skipped=0, verified_bytes=0)
            diagnostics.activity(
                "usb",
                "transfer_started",
                mount=mount,
                batch=len(batch),
                bytes=sum(song.size for song in batch),
            )
            try:
                count = usb.move(drive, batch, progress, stats=stats)
            except Exception as exc:
                self.protect(drive, {"scan_error": error_code(exc)})
                missing = -1
                try:
                    missing = int(str(drive.root) not in os.listdrives())
                except (AttributeError, OSError):
                    pass
                diagnostics.activity(
                    "usb",
                    "transfer_failed",
                    mount=mount,
                    exc=exc,
                    elapsed_ms=elapsed(start),
                    missing=missing,
                    **stats,
                )
                raise
            diagnostics.activity(
                "usb", "transfer_complete", mount=mount, elapsed_ms=elapsed(start), remaining=0, **stats
            )
            return count

    def remove(self, drive):
        with self.lock:
            self.attempt += 1
            mount, disk = self.connected.get(drive.volume, (-1, -1))
            start = time.monotonic()
            fields = dict(mount=mount, disk=disk, attempt=self.attempt)
            diagnostics.activity("usb", "eject_started", **fields)
            try:
                eject.safely_remove(drive)
            except Exception as exc:
                reason = "eject_failed"
                if isinstance(exc, usb.DriveChanged):
                    reason = "changed_before_eject"
                elif isinstance(exc, eject.EjectTimeout):
                    reason = "eject_timeout"
                elif isinstance(exc, eject.EjectFailed) and exc.errno:
                    reason = "eject_declined"
                diagnostics.activity("usb", reason, exc=exc, elapsed_ms=elapsed(start), **fields)
                raise
            self.connected.pop(drive.volume, None)
            diagnostics.activity("usb", "eject_confirmed", elapsed_ms=elapsed(start), **fields)
