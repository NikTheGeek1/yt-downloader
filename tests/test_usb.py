import errno
from pathlib import Path
from unittest.mock import patch

import pytest

from downloader import usb


def put(path, content=b"audio"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


@pytest.fixture
def folders(tmp_path, monkeypatch):
    local = tmp_path / "τραγούδια"
    remote = tmp_path / "UDISK"
    local.mkdir()
    remote.mkdir()
    drive = usb.Drive(remote, "UDISK (E:)", "volume-1")
    monkeypatch.setattr(usb, "volume_info", lambda root: drive)
    return local, drive


def move(local, drive):
    return usb.move(drive, usb.songs(local), lambda *args: None)


def test_four_genres_progress_and_other_files(folders):
    local, drive = folders
    mapping = {
        "Δημοτικά": "4-Δημοτικά",
        "Ζεμπεκικα": "2-Ζεμπεκικα",
        "Λαικα": "3-Λαικα",
        "Νησιώτικα": "1-Νησιώτικα",
    }
    untouched = [
        put(local / "other.mp3"),
        put(local / "Λαικα/α.txt"),
        put(local / "Λαικα/.yt-test/track.mp3"),
        put(local / "other/α.mp3"),
        put(drive.root / "other.pdf"),
        put(drive.root / "3-Λαικα/old.mp3"),
    ]
    content = b"song" * (usb.CHUNK // 4 + 30)
    for category in mapping:
        put(local / category / "Αθήνα.MP3", content)
    progress = []
    assert usb.move(drive, usb.songs(local), lambda *args: progress.append(args)) == 4
    assert progress[-1] == (4, 100)
    assert progress == sorted(progress, key=lambda p: p[1])
    assert len(progress) > 4
    for category, target in mapping.items():
        assert (drive.root / target / "Αθήνα.MP3").read_bytes() == content
        assert (local / category).is_dir() and not (local / category / "Αθήνα.MP3").exists()
    assert all(path.read_bytes() == b"audio" for path in untouched)
    assert not list(drive.root.rglob("*.part"))
    assert not usb.songs(local)


def test_respects_existing_spelling(folders):
    local, drive = folders
    put(local / "Ζεϊμπέκικα/song.mp3")
    folder = drive.root / "2 - ΖΕΪΜΠΈΚΙΚΑ"
    folder.mkdir()
    assert move(local, drive) == 1
    assert list(drive.root.iterdir()) == [folder]
    assert (folder / "song.mp3").read_bytes() == b"audio"


def test_same_title_different_audio_and_retry(folders):
    local, drive = folders
    original = put(drive.root / "3-Λαικα/song.mp3", b"first")
    src = put(local / "Λαικα/song.mp3", b"other")
    assert move(local, drive) == 1
    assert original.read_bytes() == b"first"
    assert not src.exists()
    for content in (b"other", b"first", b"longer recording"):
        put(src, content)
        assert move(local, drive) == 1
        assert not src.exists()
    assert list(original.parent.iterdir()) == [original]
    assert original.read_bytes() == b"first"


def test_empty_usb_entry_is_not_a_usable_duplicate(folders):
    local, drive = folders
    put(drive.root / "1-Νησιώτικα/song.mp3", b"")
    src = put(local / "Νησιώτικα/song.mp3")
    with pytest.raises(usb.VerificationFailed):
        move(local, drive)
    assert src.read_bytes() == b"audio"


def test_changed_usb_duplicate_preserves_local(folders):
    local, drive = folders
    existing = put(drive.root / "1-Νησιώτικα/song.mp3")
    src = put(local / "Νησιώτικα/song.mp3")
    with patch.object(usb.Drive, "check") as check:
        check.side_effect = lambda: existing.unlink() if check.call_count == 2 else None
        with pytest.raises(FileNotFoundError):
            move(local, drive)
    assert src.exists()


def test_new_tracks_are_not_removed_or_silently_ignored(folders):
    local, drive = folders
    first = put(local / "Λαικα/a.mp3")
    batch = usb.songs(local)
    second = put(local / "Λαικα/b.mp3")
    with pytest.raises(usb.SongsRemaining):
        usb.move(drive, batch, lambda *args: None)
    assert second.exists() and not first.exists()


def test_restore_previous_downloads_without_overwrite(tmp_path):
    old = tmp_path / "Music/τραγούδια"
    desktop = tmp_path / "Desktop/youtube-downloader/τραγούδια"
    untouched = [put(old / "random.mp3"), put(old / "other/track.mp3"), put(old / "Λαικα/log.txt")]
    original = put(desktop / "Δημοτικά/song.mp3", b"original")
    for genre in usb.library.CATEGORIES.values():
        put(old / genre / "song.mp3")
    usb.restore_library(old, desktop)
    assert not usb.songs(old)
    assert all(f.exists() for f in untouched)
    assert original.read_bytes() == b"original"
    assert (desktop / "Δημοτικά/song (2).mp3").read_bytes() == b"audio"
    assert (desktop / "Νησιώτικα/song.mp3").read_bytes() == b"audio"
    assert len(usb.songs(desktop)) == 5
    put(old / "Νησιώτικα/song.mp3")
    usb.restore_library(old, desktop)
    assert not usb.songs(old) and len(usb.songs(desktop)) == 5
    usb.restore_library(desktop, desktop)
    assert len(usb.songs(desktop)) == 5


def test_restore_failed_copy_preserves_source(tmp_path):
    old = tmp_path / "Music/τραγούδια"
    src = put(old / "Νησιώτικα/song.mp3")
    with patch.object(usb, "_equal", return_value=False), pytest.raises(usb.VerificationFailed):
        usb.restore_library(old, tmp_path / "new")
    assert src.exists()
    assert not list((tmp_path / "new").rglob("*.mp3"))


def test_out_of_space_keeps_source_and_cleans_temporary(folders):
    local, drive = folders
    src = put(local / "Δημοτικά/a.mp3")
    with patch.object(usb.os, "fsync", side_effect=OSError(errno.ENOSPC, "disk full")):
        with pytest.raises(OSError):
            move(local, drive)
    assert src.read_bytes() == b"audio"
    assert not list((drive.root / "4-Δημοτικά").iterdir())


def test_detect_corruption_before_publishing(folders):
    local, drive = folders
    src = put(local / "Νησιώτικα/a.mp3")
    compare = usb._equal

    def corrupt(source, temporary):
        temporary.write_bytes(b"noise")
        return compare(source, temporary)

    with patch.object(usb, "_equal", side_effect=corrupt):
        with pytest.raises(usb.VerificationFailed):
            move(local, drive)
    assert src.read_bytes() == b"audio"
    assert not list((drive.root / "1-Νησιώτικα").iterdir())


def test_stop_after_disconnect_and_resume(folders):
    local, drive = folders
    first = put(local / "Λαικα/a.mp3")
    second = put(local / "Λαικα/b.mp3")
    swapped = usb.Drive(drive.root, drive.label, "volume-2")
    with patch.object(usb, "volume_info", side_effect=[drive, drive, drive, swapped]):
        with pytest.raises(usb.DriveChanged):
            move(local, drive)
    assert not first.exists() and second.exists()
    assert (drive.root / "3-Λαικα/a.mp3").read_bytes() == b"audio"
    assert move(local, drive) == 1


def test_disconnect_after_copy_keeps_source_and_retry_deduplicates(folders):
    local, drive = folders
    source = put(local / "Λαικα/a.mp3")
    with patch.object(usb, "volume_info", side_effect=[drive, drive, usb.DriveChanged()]):
        with pytest.raises(usb.DriveChanged):
            move(local, drive)
    assert source.exists()
    assert move(local, drive) == 1
    assert len(list(drive.root.rglob("*.mp3"))) == 1


def test_original_changed_after_confirmation(folders):
    local, drive = folders
    src = put(local / "Λαικα/a.mp3")
    batch = usb.songs(local)
    put(src, b"changed")
    with pytest.raises(usb.VerificationFailed):
        usb.move(drive, batch, lambda *args: None)
    assert src.read_bytes() == b"changed"


def test_original_changed_during_copy(folders):
    local, drive = folders
    src = put(local / "Λαικα/a.mp3")

    def change(*args):
        src.write_bytes(b"other")

    with pytest.raises(usb.VerificationFailed):
        usb.move(drive, usb.songs(local), change)
    assert src.read_bytes() == b"other"


def test_destination_redirect_and_overlap(folders):
    local, drive = folders
    src = put(local / "Λαικα/a.mp3")
    (drive.root / "3-Λαικα").symlink_to(local / "Λαικα", target_is_directory=True)
    with pytest.raises(usb.UnsafePath):
        move(local, drive)
    with pytest.raises(usb.UnsafePath):
        move(local, usb.Drive(local, "USB", drive.volume))
    assert src.exists()


def test_linked_source_or_target(folders):
    local, drive = folders
    src = put(local / "Λαικα/a.mp3")
    outside = put(local.parent / "existing.mp3")
    (local / "Λαικα/b.mp3").symlink_to(outside)
    (drive.root / "3-Λαικα").mkdir()
    (drive.root / "3-Λαικα/a.mp3").symlink_to(outside)
    assert len(usb.songs(local)) == 1
    with pytest.raises(usb.UnsafePath):
        move(local, drive)
    assert outside.exists() and src.exists()


def test_racing_file_cannot_be_overwritten(folders):
    local, drive = folders
    src = put(local / "Λαικα/a.mp3")
    dst = drive.root / "3-Λαικα/a.mp3"

    def insert(*args):
        dst.write_bytes(b"old")

    with pytest.raises(FileExistsError):
        usb.move(drive, usb.songs(local), insert)
    assert dst.read_bytes() == b"old"
    assert src.exists()


def test_locked_source_retry(folders):
    local, drive = folders
    src = put(local / "Λαικα/a.mp3")
    unlink = Path.unlink

    def locked(path, *args, **kwargs):
        if path == src:
            raise PermissionError()
        unlink(path, *args, **kwargs)

    with patch.object(Path, "unlink", locked):
        with pytest.raises(PermissionError):
            move(local, drive)
    assert src.exists()
    assert move(local, drive) == 1
    assert not src.exists()
    assert len(list(drive.root.rglob("*.mp3"))) == 1
