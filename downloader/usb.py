"""Move finished MP3s to a chosen Windows USB volume, one verified file at a time."""

import ctypes
import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import library

# Match the existing numbered folders at the root of the stick.
GENRES = ("Νησιώτικα", "Ζεϊμπέκικα", "Λαϊκά", "Δημοτικά")
CHUNK = 512 * 1024


class DriveChanged(OSError):
    pass


class UnsafePath(OSError):
    pass


class VerificationFailed(OSError):
    pass


class SongsRemaining(OSError):
    pass


@dataclass(frozen=True)
class Drive:
    root: Path
    label: str
    volume: str

    def check(self):
        if volume_info(self.root).volume != self.volume:
            raise DriveChanged()


def volume_info(root: Path) -> Drive:
    """Identify the volume independently of its drive letter or display label."""
    kernel = ctypes.windll.kernel32
    guid = ctypes.create_unicode_buffer(64)
    label = ctypes.create_unicode_buffer(261)
    if not kernel.GetVolumeNameForVolumeMountPointW(str(root), guid, len(guid)):
        raise DriveChanged()
    if not kernel.GetVolumeInformationW(str(root), label, len(label), None, None, None, None, 0):
        raise DriveChanged()
    return Drive(root, f"{label.value or 'USB'} ({root.drive})", guid.value)


def fixed_usb(root: Path) -> bool:
    # Some USB sticks advertise themselves as fixed disks. Query the storage bus
    # without requesting read/write access to the underlying volume.
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32")
    create = kernel.CreateFileW
    create.restype = wintypes.HANDLE
    handle = create(r"\\.\%s" % root.drive, 0, 3, None, 3, 0, None)
    if handle == wintypes.HANDLE(-1).value:
        return False
    handle = wintypes.HANDLE(handle)
    try:
        query = ctypes.create_string_buffer(12)  # StorageDeviceProperty, PropertyStandardQuery
        descriptor = ctypes.create_string_buffer(1024)
        size = wintypes.DWORD()
        ok = kernel.DeviceIoControl(
            handle, 0x2D1400, query, len(query), descriptor, len(descriptor), ctypes.byref(size), None
        )
        return bool(ok and size.value >= 32 and int.from_bytes(descriptor[28:32], "little") == 7)
    finally:
        kernel.CloseHandle(handle)


def drives(unavailable=None) -> list[Drive]:
    if os.name != "nt":
        return []
    kernel = ctypes.windll.kernel32
    result = []
    previous = ctypes.c_uint()
    # Do not let an empty card reader raise a Windows "insert a disk" dialog.
    kernel.SetThreadErrorMode(1, ctypes.byref(previous))
    try:
        system = os.environ.get("SystemDrive", "").casefold()
        for name in os.listdrives():
            root = Path(name)
            if root.drive.casefold() == system:
                continue
            kind = kernel.GetDriveTypeW(name)
            if kind != 2 and not (kind == 3 and fixed_usb(root)):
                continue
            try:
                result.append(volume_info(root))
            except DriveChanged:
                if unavailable is not None:
                    unavailable[root] = ctypes.GetLastError()
                continue  # An empty slot or a drive removed during discovery.
    finally:
        kernel.SetThreadErrorMode(previous.value, None)
    return result


@dataclass(frozen=True)
class Song:
    source: Path
    genre: str
    stamp: tuple

    @property
    def size(self):
        return self.stamp[2]


def _stamp(path: Path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or _redirected(info):
        raise UnsafePath()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _redirected(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _directory(folder: Path):
    info = folder.lstat()
    if not stat.S_ISDIR(info.st_mode) or _redirected(info):
        raise UnsafePath()


LOCAL_NAMES = {
    library.normalized(name): genre for genre in GENRES for name in (genre, library.CATEGORIES[genre])
}


def songs(root: Path) -> list[Song]:
    """Snapshot only the four local genre folders, independent of the UI filter."""
    result = []
    for folder in root.iterdir():
        genre = LOCAL_NAMES.get(library.normalized(folder.name))
        if not genre or not folder.is_dir():
            continue
        _directory(folder)
        for path in folder.iterdir():
            if path.suffix.casefold() == ".mp3" and path.is_file() and not path.is_symlink():
                result.append(Song(path, genre, _stamp(path)))
    return sorted(result, key=lambda song: (GENRES.index(song.genre), song.source.name))


def _destination(root: Path, genre: str) -> Path:
    number = GENRES.index(genre) + 1
    default = root / f"{number}-{library.CATEGORIES[genre]}"
    names = {f"{number} {name}" for name, category in LOCAL_NAMES.items() if category == genre}
    matches = [p for p in root.iterdir() if library.normalized(p.name) in names]
    if len(matches) > 1:
        raise UnsafePath()
    folder = matches[0] if matches else default
    folder.mkdir(exist_ok=True)
    _directory(folder)
    return folder


def _equal(left, right):
    with left.open("rb") as a, right.open("rb") as b:
        while True:
            block = a.read(CHUNK)
            if block != b.read(CHUNK):
                return False
            if not block:
                return True


def _copy(song, folder, drive, progress):
    """Keep the USB's file on a name match. Local recovery preserves different recordings."""
    source = song.source
    for i in range(1, 10000):
        target = folder / (source.name if i == 1 else f"{source.stem} ({i}){source.suffix}")
        try:
            stamp = _stamp(target)
        except FileNotFoundError:
            break
        if drive is not None:
            if not stamp[2] and song.size:
                raise VerificationFailed()
            # A matching name is enough, but never discard the local track for an
            # unreadable USB entry. Recheck this exact file before removing the source.
            with target.open("rb") as existing:
                if stamp[2] and not existing.read(1):
                    raise VerificationFailed()
            return target, stamp, False
        if stamp[2] == song.size and _equal(source, target):
            return target, stamp, False
    else:
        raise FileExistsError()

    with tempfile.NamedTemporaryFile(
        dir=folder, prefix=".yt-", suffix=".part", delete_on_close=False
    ) as out:
        temporary = Path(out.name)
        with source.open("rb") as stream:
            while block := stream.read(CHUNK):
                out.write(block)
                progress(out.tell())
        out.flush()
        os.fsync(out.fileno())
        out.close()
        before = _stamp(temporary)
        if before[2] != song.size or not _equal(source, temporary):
            raise VerificationFailed()
        if drive is not None:
            drive.check()
        _directory(folder)
        if before != _stamp(temporary) or _stamp(source) != song.stamp:
            raise VerificationFailed()
        if os.name == "nt":
            temporary.rename(target)  # Refuses to replace an existing file on Windows.
        else:
            os.link(temporary, target)
        published = _stamp(target)
        if published[2] != song.size:
            raise VerificationFailed()
        return target, published, True


def _move_one(song, folder, drive, progress):
    source = song.source
    _directory(source.parent)
    if _stamp(source) != song.stamp:
        raise VerificationFailed()
    target, verified, copied = _copy(song, folder, drive, progress)
    if drive is not None:
        drive.check()
    _directory(folder)
    _directory(source.parent)
    if _stamp(source) != song.stamp or _stamp(target) != verified:
        raise VerificationFailed()
    source.unlink()
    return copied


def restore_library(music: Path, desktop: Path):
    """Recover the previous install's categorized downloads without overwriting local files."""
    if not music.is_dir():
        return
    old, new = music.resolve(), desktop.resolve()
    if old == new:
        return
    if new.is_relative_to(old) or old.is_relative_to(new):
        raise UnsafePath()
    _directory(music)
    for song in songs(music):
        folder = desktop / library.CATEGORIES[song.genre]
        folder.mkdir(parents=True, exist_ok=True)
        _directory(desktop)
        _directory(folder)
        if folder.samefile(song.source.parent):
            raise UnsafePath()
        _move_one(song, folder, None, lambda _: None)


def move(drive: Drive, batch: list[Song], progress, *, stats=None) -> int:
    """Stop at the first error. Completed songs remain on USB and a retry is safe."""
    total = sum(song.size for song in batch)
    done = 0
    for index, song in enumerate(batch):
        source = song.source
        drive.check()
        local = source.parent.parent.resolve(strict=True)
        remote = drive.root.resolve(strict=True)
        if local.is_relative_to(remote) or remote.is_relative_to(local):
            raise UnsafePath()
        folder = _destination(drive.root, song.genre)

        def copying(count):
            progress(index, min(99, int(100 * (done + count) / max(total, 1))))

        copied = _move_one(song, folder, drive, copying)
        if stats is not None:
            if copied:
                stats["copied"] += 1
                stats["verified_bytes"] += song.size
            else:
                stats["skipped"] += 1
        done += song.size
        progress(index + 1, int(100 * done / total) if total else 100)
    if batch and songs(batch[0].source.parent.parent):
        # A file added after the initial scan belongs to the next transfer.
        raise SongsRemaining()
    return len(batch)
