"""User-started USB checks and verified music backups. Never open the source for writing."""

import ctypes
import hashlib
import mmap
import os
import shutil
import stat
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import diagnostics, eject, usb
from . import usb_health as health

MAX_ENTRIES = 50000
SPACE_MARGIN = 16 * 1024 * 1024
# CRC, device not ready, hardware and disconnect errors. Don't retry a failing device.
STOP_CODES = {21, 23, 27, 31, 55, 1117, 1167, 1393}
FS_NAMES = {number: name for name, number in health.FILESYSTEMS.items()}


class Stop(Exception):
    """Stop without discarding copies that have already been verified."""


class Cancelled(Stop):
    pass


class TargetError(Stop):
    pass


def _check_cancel(cancel):
    if cancel.is_set():
        raise Cancelled("Η εργασία ακυρώθηκε.")


def backup_parent(drive, choice, library):
    """Resolve first, then reject the source, other USB drives and the app library."""
    parent = choice.resolve(strict=True)
    usb._directory(parent)
    if parent.is_relative_to(drive.root.resolve(strict=True)) or parent.is_relative_to(
        library.resolve()
    ):
        raise TargetError("Επιλέξτε φάκελο στον υπολογιστή, έξω από τη βιβλιοθήκη.")
    if os.name == "nt":
        root = Path(parent.anchor)
        if (
            len(parent.drive) != 2
            or ctypes.windll.kernel32.GetDriveTypeW(str(root)) != 3
            or usb.fixed_usb(root)
        ):
            raise TargetError("Επιλέξτε τον εσωτερικό δίσκο του υπολογιστή.")
        # Different letters can be partitions of the same physical disk.
        if eject.device_number(r"\\.\%s" % root.drive) == eject.device_number(
            r"\\.\%s" % drive.root.drive
        ):
            raise TargetError("Επιλέξτε διαφορετικό δίσκο από το USB.")
    return parent


def _frame_info(data, pos):
    """Return MPEG Layer III frame length, kbps, sample rate or None."""
    if pos + 4 > len(data) or data[pos] != 0xFF or data[pos + 1] & 0xE6 != 0xE2:
        return None
    version = (data[pos + 1] >> 3) & 3
    rate = data[pos + 2] >> 4
    sample = (data[pos + 2] >> 2) & 3
    if version == 1 or rate in (0, 15) or sample == 3:
        return None
    if version == 3:
        kbps = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)[rate]
    else:
        kbps = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)[rate]
    hz = (44100, 48000, 32000)[sample] // (1 if version == 3 else 2 if version == 2 else 4)
    size = ((144000 if version == 3 else 72000) * kbps // hz) + ((data[pos + 2] >> 1) & 1)
    return size, kbps, hz


def frame_check(data, cancel):
    """Check frame boundaries in a verified local copy. No media playback or external codecs."""
    pos = 0
    if data[:3] == b"ID3":
        if len(data) < 10 or any(b > 127 for b in data[6:10]):
            return False
        for b in data[6:10]:
            pos = pos * 128 + b
        pos += 10 + (10 if data[3] == 4 and data[5] & 16 else 0)
    frames = expected = 0
    while pos < len(data):
        if not frames % 2048:
            _check_cancel(cancel)
        info = _frame_info(data, pos)
        if not info:
            if len(data) - pos == 128 and data[pos : pos + 3] == b"TAG":
                break
            if len(data) - pos <= 4096 and not any(data[pos:]):
                break
            return False
        size, _, _ = info
        if pos + size > len(data):
            return False
        if frames == 0:
            mono = data[pos + 3] >> 6 == 3
            side = (17 if mono else 32) if data[pos + 1] & 24 == 24 else (9 if mono else 17)
            tag = pos + 4 + side
            if (
                data[tag : tag + 4] in (b"Info", b"Xing")
                and tag + 12 <= pos + size
                and data[tag + 7] & 1
            ):
                expected = int.from_bytes(data[tag + 8 : tag + 12], "big")
        pos += size
        frames += 1
    # A Xing/Info header is a separate frame, excluded from its advertised frame count.
    return frames >= 2 and (not expected or frames == expected + 1)


@dataclass
class Result:
    backup: bool
    folder: Path | None = None
    status: str = "complete"
    message: str = ""
    notes: list[str] = field(default_factory=list)
    stats: dict = field(
        default_factory=lambda: dict.fromkeys(
            (
                "mp3",
                "partial",
                "app_parts",
                "part_empty",
                "part_audio",
                "part_bytes",
                "part_errors",
                "part_frames",
                "empty",
                "copied",
                "verified_bytes",
                "bytes",
                "read_errors",
                "corrupt",
                "bad_folder1",
                "bad_folder2",
                "bad_folder3",
                "bad_folder4",
                "folder1",
                "folder2",
                "folder3",
                "folder4",
                "kbps192",
                "kbps320",
                "id3v24",
                "hz44100",
                "sampled",
                "unknown_header",
                "frame_ok",
                "frame_issues",
                "skipped",
                "processed",
                "limited",
                "write_errors",
            ),
            0,
        )
    )

    def text(self):
        s = self.stats
        lines = []
        if self.message:
            lines.append(self.message)
        if s["corrupt"]:
            lines.append("Τα Windows εντόπισαν κατεστραμμένα αρχεία ή φακέλους.")
        if self.folder:
            lines.append(f"Αντίγραφο στον υπολογιστή\n{self.folder}")
        if self.backup:
            lines.append(f"Επαληθευμένα αντίγραφα   {s['copied']} / {s['mp3'] + s['partial']}")
        lines.extend(
            [
                f"MP3   {s['mp3']}   ·   Κενά   {s['empty']}   ·   Σφάλματα ανάγνωσης   {s['read_errors']}",
                f"Αρχεία .part   {s['partial']}   ·   Με κεφαλίδα MP3   {s['part_audio']}",
                f"192 kbps   {s['kbps192']}   ·   320 kbps   {s['kbps320']}",
            ]
        )
        if self.backup:
            lines.append(
                f"Δομή MP3 σε αντίγραφα   {s['frame_ok']} εντάξει   ·   {s['frame_issues']} για έλεγχο"
            )
            lines.append(f"Αρχεία .part με συνεχή δεδομένα MP3   {s['part_frames']}")
        if s.get("total_mb"):
            lines.append(
                f"{FS_NAMES.get(s.get('fs'), 'USB')}   ·   Ελεύθερα {s['free_mb']} από {s['total_mb']} MiB"
            )
        lines.append(
            "Ένδειξη σφάλματος τόμου   " + {1: "Ναι", 0: "Όχι"}.get(s.get("dirty"), "Μη διαθέσιμη")
        )
        if s.get("history_ok"):
            lines.append(
                f"Windows · 7 ημέρες   Αποσυνδέσεις {s['surprise']}   ·   Σφάλματα {s['io_errors']}   ·   Επαναλήψεις {s['retries']}"
            )
            for key, title in (
                ("last_surprise_ms", "Αποσύνδεση"),
                ("last_io_ms", "Σφάλμα"),
                ("last_retry_ms", "Επανάληψη"),
            ):
                if s[key]:
                    lines.append(f"{title}   {datetime.fromtimestamp(s[key] / 1000):%d/%m/%Y %H:%M:%S}")
            lines.append("Οι ενδείξεις αφορούν αριθμό δίσκου που μπορεί να έχει χρησιμοποιηθεί ξανά.")
        else:
            lines.append("Το ιστορικό των Windows δεν είναι διαθέσιμο.")
        if self.notes:
            lines.extend(["", "Λεπτομέρειες", *self.notes])
        return "\n".join(lines)

    def problem(self, drive, path, exc, number):
        code = health.error_code(exc)
        s = self.stats
        s["read_errors"] += 1
        s.setdefault("scan_error", code)
        if number:
            s[f"bad_folder{number}"] += 1
        if path.name.lower().endswith(".part"):
            s["part_errors"] += 1
        if code in (1392, 1393):
            s["corrupt"] += 1
        self.notes.append(f"Σφάλμα {code}   {path.relative_to(drive.root)}")
        if isinstance(exc, usb.DriveChanged):
            raise exc
        if code in STOP_CODES:
            raise Stop(f"Διακοπή ανάγνωσης USB · σφάλμα {code}") from exc
        drive.check()


def _list_music(drive, result, cancel):
    """List only top-level music and the four managed folders. Skip links, junctions and devices."""
    files = []
    directories = [(drive.root, 0)]
    visited = 0
    s = result.stats
    for folder, number in directories:
        drive.check()
        try:
            usb._directory(folder)
            with os.scandir(folder) as entries:
                for item in entries:
                    _check_cancel(cancel)
                    visited += 1
                    if visited > MAX_ENTRIES:
                        raise Stop("Πάρα πολλά αρχεία για ασφαλή έλεγχο.")
                    name = item.name
                    path = Path(item.path)
                    genre = health.FOLDERS.get(usb.library.normalized(name)) if not number else None
                    part = name.lower().endswith(".part")
                    if not (genre or part or name.lower().endswith(".mp3")):
                        continue
                    if (
                        ":" in name
                        or name.endswith((" ", "."))
                        or (os.name == "nt" and os.path.isreserved(name))
                    ):
                        s["skipped"] += 1
                        result.notes.append(f"Παράλειψη ονόματος   {path.relative_to(drive.root)}")
                        continue
                    try:
                        info = item.stat(follow_symlinks=False)
                    except OSError as exc:
                        result.problem(drive, path, exc, number)
                        continue
                    if usb._redirected(info):
                        s["skipped"] += 1
                        result.notes.append(f"Παράλειψη συνδέσμου   {path.relative_to(drive.root)}")
                    elif genre and stat.S_ISDIR(info.st_mode):
                        directories.append((path, genre))
                    elif stat.S_ISREG(info.st_mode) and not genre:
                        key = "partial" if part else "mp3"
                        s[key] += 1
                        s["bytes"] += info.st_size
                        if part:
                            s["app_parts"] += int(name.lower().startswith(".yt-"))
                            s["part_bytes"] += info.st_size
                            s["part_empty"] += int(not info.st_size)
                        else:
                            s["empty"] += int(not info.st_size)
                            if number:
                                s[f"folder{number}"] += 1
                        files.append((path, number, info.st_size))
        except OSError as exc:
            result.problem(drive, folder, exc, number)
    return files


class SourceError(Exception):
    pass


def _copy(path, dest, length, cancel):
    """One sequential source pass, followed by verification on the local disk only."""
    temp = dest.with_name(dest.name + ".incomplete")
    digest = hashlib.sha256()
    remaining = length
    with path.open("rb") as source:
        try:
            dest.parent.mkdir(exist_ok=True)
            usb._directory(dest.parent)
            with temp.open("xb") as out:
                while remaining:
                    _check_cancel(cancel)
                    try:
                        block = source.read(min(usb.CHUNK, remaining))
                        if not block:
                            raise OSError("Short source read")
                    except OSError as exc:
                        raise SourceError from exc
                    out.write(block)
                    digest.update(block)
                    remaining -= len(block)
                out.flush()
                os.fsync(out.fileno())
        except SourceError as exc:
            raise exc.__cause__
        except OSError as exc:
            raise TargetError("Αποτυχία εγγραφής στον υπολογιστή.") from exc
    return temp, digest.digest()


def _verify(temp, dest, digest, cancel):
    try:
        verify = hashlib.sha256()
        with temp.open("rb") as local:
            while block := local.read(usb.CHUNK):
                _check_cancel(cancel)
                verify.update(block)
        if verify.digest() != digest or dest.exists():
            raise TargetError("Το αντίγραφο δεν επαληθεύτηκε.")
        temp.rename(dest)
    except OSError as exc:
        raise TargetError("Αποτυχία επαλήθευσης του αντιγράφου.") from exc


def _inspect(path, relative, part, length, result, cancel):
    s = result.stats
    if length:
        header = health.mp3_header(path, length, s)
        s["sampled"] += 1
        if not header:
            s["unknown_header"] += 1
        elif part:
            s["part_audio"] += 1
    else:
        header = False
    if result.backup and length:
        with path.open("rb") as local, mmap.mmap(local.fileno(), 0, access=mmap.ACCESS_READ) as audio:
            valid = frame_check(audio, cancel)
        if part:
            s["part_frames"] += int(valid)
        else:
            s["frame_ok" if valid else "frame_issues"] += 1
    else:
        valid = header
    if part or not valid:
        if not length:
            finding = "Κενό αρχείο"
        elif not valid:
            finding = "Χρειάζεται έλεγχο"
        elif result.backup:
            finding = "Συνεχή δεδομένα MP3"
        else:
            finding = "Κεφαλίδα MP3"
        result.notes.append(f"{finding}   {relative}   ({length} bytes)")


def _prepare(drive, choice, library, required):
    try:
        parent = backup_parent(drive, choice, library)
        if shutil.disk_usage(parent).free < required + SPACE_MARGIN:
            raise TargetError(f"Χρειάζονται τουλάχιστον {required // 1048576 + 17} MiB ελεύθερα.")
        drive.check()
        return Path(tempfile.mkdtemp(prefix=time.strftime("YT-USB-%Y%m%d-%H%M%S-"), dir=parent))
    except usb.DriveChanged:
        raise
    except OSError as exc:
        raise TargetError("Ελέγξτε τον φάκελο προορισμού και τον ελεύθερο χώρο.") from exc


def _read_files(drive, files, result, cancel, progress):
    s = result.stats
    count, errors = len(files), 0
    local_files = []
    step = "Αντιγραφή" if result.backup else "Έλεγχος κεφαλίδων"
    for i, (path, number, length) in enumerate(files):
        _check_cancel(cancel)
        progress(f"{step}   {i + 1} / {count}", i * (85 if result.backup else 99) // count)
        relative = path.relative_to(drive.root)
        drive.check()
        try:
            usb._directory(path.parent)
            stamp = usb._stamp(path)
            if stamp[2] != length:
                raise usb.DriveChanged()
            if result.backup:
                dest = result.folder / relative
                temp, digest = _copy(path, dest, length, cancel)
                drive.check()
                if stamp != usb._stamp(path):
                    raise usb.DriveChanged()
                _verify(temp, dest, digest, cancel)
                s["copied"] += 1
                s["verified_bytes"] += length
                local_files.append((dest, relative, length))
            else:
                _inspect(path, relative, path.suffix.lower() == ".part", length, result, cancel)
            errors = 0
        except OSError as exc:
            result.problem(drive, path, exc, number)
            # A cluster of corrupt directory entries can precede healthy tracks.
            # Skip these once, without retrying. Hardware errors stop immediately.
            errors = 0 if health.error_code(exc) == 1392 else errors + 1
            if errors >= 3:
                raise Stop("Διακοπή μετά από τρία συνεχόμενα σφάλματα ανάγνωσης.")
        s["processed"] += 1
    drive.check()
    # Do the more expensive frame validation only after all available music is safe on the PC.
    for i, (dest, relative, length) in enumerate(local_files):
        _check_cancel(cancel)
        progress(f"Έλεγχος αντιγράφων   {i + 1} / {len(local_files)}", 85 + i * 14 // len(local_files))
        try:
            _inspect(dest, relative, dest.suffix.lower() == ".part", length, result, cancel)
        except (ValueError, OSError) as exc:
            raise TargetError("Δεν ήταν δυνατός ο έλεγχος του τοπικού αντιγράφου.") from exc


def run(drive, library, destination, cancel, progress, *, mount=-1, share=False):
    """Run a local operation. A missing destination means read headers only, with no file writes."""
    result = Result(destination is not None)
    stats = result.stats
    start = time.monotonic()
    action = "backup" if result.backup else "check"
    if share:
        diagnostics.activity("usb", action + "_started", mount=mount)
    try:
        _check_cancel(cancel)
        drive.check()
        progress("Έλεγχος δίσκου…", 0)
        if os.name == "nt":
            stats.update(health.volume_stats(drive.root))
            if stats["disk"] >= 0:
                try:
                    stats.update(health.history(stats["disk"]))
                except Exception:
                    stats["history_ok"] = 0
        _check_cancel(cancel)
        progress("Καταμέτρηση αρχείων…", 0)
        files = _list_music(drive, result, cancel)
        if files:
            _check_cancel(cancel)
            if result.backup:
                result.folder = _prepare(drive, destination, library, stats["bytes"])
            _read_files(drive, files, result, cancel, progress)
        if stats["read_errors"] or stats["skipped"]:
            result.status = "partial"
            result.message = "Ορισμένα αρχεία δεν διαβάστηκαν. Δείτε τις λεπτομέρειες."
        elif not files:
            result.message = "Δεν βρέθηκαν αρχεία MP3 ή .part."
        elif result.backup:
            result.message = "Τα αντίγραφα επαληθεύτηκαν."
        else:
            result.message = "Ο έλεγχος κεφαλίδων ολοκληρώθηκε."
    except Cancelled as exc:
        result.status = "cancelled"
        result.message = str(exc)
    except usb.DriveChanged:
        result.status = "failed"
        result.message = "Το USB άλλαξε ή αποσυνδέθηκε."
        stats["missing"] = 1
    except Stop as exc:
        result.status = "failed"
        result.message = str(exc)
        if isinstance(exc, TargetError):
            stats["write_errors"] += 1
    except Exception as exc:
        result.status = "failed"
        stats["scan_error"] = health.error_code(exc)
        result.message = f"Ο έλεγχος διακόπηκε. Κωδικός {stats['scan_error']}."
    if result.folder:
        try:
            with (result.folder / "Αναφορά.txt").open(
                "x", encoding="utf-8-sig", errors="replace"
            ) as report:
                report.write(result.text())
        except OSError:
            stats["write_errors"] += 1
            result.message += " Δεν αποθηκεύτηκε η αναφορά."
            if result.status == "complete":
                result.status = "partial"
    stats.update(limited=int(result.status != "complete"), elapsed_ms=health.elapsed(start))
    if share:
        diagnostics.activity("usb", action + "_" + result.status, mount=mount, **stats)
    return result
