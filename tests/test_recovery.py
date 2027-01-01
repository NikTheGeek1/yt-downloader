import json
import threading
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from downloader import diagnostics, library, recovery, usb


@pytest.fixture
def job(tmp_path, monkeypatch):
    folder = tmp_path / "stick" / "3-Λαικα"
    local = tmp_path / "local"
    backup = tmp_path / "dest"
    reports = tmp_path / "diagnostics"
    for path in (folder, local, backup, reports):
        path.mkdir(parents=True)
    drive = usb.Drive(folder.parent, "private label", "private-id")
    monkeypatch.setattr(usb, "volume_info", lambda p: drive)
    monkeypatch.setattr(diagnostics, "ROOT", reports)
    src = tmp_path / "test.wav"
    with wave.open(str(src), "wb") as w:
        w.setparams((2, 2, 44100, 0, "NONE", "NONE"))
        w.writeframes(bytes(44100 * 4))
    library.encode_mp3(src, folder / "private.mp3", "private name")
    stop = threading.Event()
    updates = []

    def run(dest=backup, share=True):
        return recovery.run(
            drive, local, dest, stop, lambda *a: updates.append(a), share=share, mount=2
        )

    return SimpleNamespace(
        folder=folder,
        local=local,
        backup=backup,
        reports=reports,
        drive=drive,
        stop=stop,
        updates=updates,
        run=run,
        audio=(folder / "private.mp3").read_bytes(),
    )


def test_complete_copy_preserves_music_and_recognizes_partial_audio(job):
    (job.folder / ".yt-test.part").write_bytes(job.audio)
    (job.folder / "short.part").write_bytes(job.audio[:-42])
    (job.folder / "broken.mp3").write_bytes(b"not audio")
    (job.folder / "zero.part").touch()
    (job.folder / "else.pdf").write_bytes(b"private")
    (job.drive.root / "root.mp3").write_bytes(job.audio)
    before = {p: p.read_bytes() for p in job.drive.root.rglob("*") if p.is_file()}
    r = job.run()
    assert r.status == "complete", r.text()
    assert r.stats["mp3"] == r.stats["partial"] == 3
    assert r.stats["app_parts"] == r.stats["part_frames"] == r.stats["part_empty"] == 1
    assert r.stats["copied"] == 6 and r.stats["part_audio"] == 2
    assert r.stats["frame_ok"] == 2 and r.stats["frame_issues"] == 1
    assert r.stats["verified_bytes"] == r.stats["bytes"]
    for p, data in before.items():
        dest = r.folder / p.relative_to(job.drive.root)
        if p.suffix == ".pdf":
            assert not dest.exists()
        else:
            assert dest.read_bytes() == p.read_bytes() == data
    assert r.text() == (r.folder / "Αναφορά.txt").read_text("utf-8-sig")
    assert ".yt-test.part" in r.text() and "broken.mp3" in r.text()
    assert job.run().folder != r.folder
    data = [json.loads(p.read_bytes()) for p in sorted(job.reports.glob("*.json"))]
    assert data[-1]["reason"] == "backup_complete"
    assert data[-1]["metrics"]["part_frames"] == 1
    assert all(
        v not in str(data)
        for v in ("private", "short.part", "test.part", "else.pdf", "broken.mp3", str(job.folder))
    )


def test_quick_check_and_consent(job):
    (job.folder / ".yt-hidden.part").write_bytes(job.audio)
    with patch.object(recovery, "frame_check", side_effect=AssertionError):
        r = job.run(None, False)
    assert r.status == "complete" and not r.folder
    assert r.stats["part_audio"] == 1 and r.stats["kbps320"] == 2
    assert not list(job.reports.glob("*.json"))
    assert not list(job.backup.iterdir())
    diagnostics.set_enabled(False)
    assert job.run().status == "complete"
    assert not list(job.reports.glob("*.json"))


@pytest.mark.parametrize("backup", [True, False])
def test_corrupt_file_does_not_hide_other_songs(job, backup):
    bad = job.folder / ".yt-unreadable.part"
    bad.write_bytes(b"bad")
    original = Path.open

    def open_test(path, *args, **kwargs):
        if path == bad:
            raise OSError(1392, "private message")
        return original(path, *args, **kwargs)

    with patch.object(Path, "open", open_test):
        r = job.run(job.backup if backup else None)
    assert r.status == "partial"
    assert (
        r.stats["corrupt"]
        == r.stats["read_errors"]
        == r.stats["bad_folder3"]
        == r.stats["part_errors"]
        == 1
    )
    assert r.stats["scan_error"] == 1392 and r.stats["sampled"] == 1
    assert "1392" in r.text() and "private message" not in r.text()
    if backup:
        assert (r.folder / "3-Λαικα/private.mp3").read_bytes() == job.audio
    assert bad.read_bytes() == b"bad"


def test_mid_read_error_keeps_only_incomplete_copy(job):
    real = Path.open

    class Faulty:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self, n):
            if getattr(self, "done", False):
                raise OSError(1392, "test")
            self.done = True
            return b"partial"

    def opener(p, *args, **kwargs):
        return Faulty() if p == job.folder / "private.mp3" else real(p, *args, **kwargs)

    with patch.object(Path, "open", opener):
        r = job.run()
    assert r.status == "partial" and r.stats["corrupt"] == 1 and not r.stats["copied"]
    assert not list(r.folder.rglob("*.mp3"))
    assert next(r.folder.rglob("*.incomplete")).read_bytes() == b"partial"


def test_hardware_error_stops(job):
    (job.folder / "extra.mp3").write_bytes(job.audio)
    with patch.object(recovery, "_copy", side_effect=OSError(1117, "disk")) as copy:
        r = job.run()
    copy.assert_called_once()
    assert r.status == "failed" and r.stats["read_errors"] == 1 and r.stats["limited"]


def test_cannot_write_to_source_library_or_redirected_folder(job):
    alias = job.local.parent / "alias"
    alias.symlink_to(job.folder, target_is_directory=True)
    for dest in (job.drive.root, job.folder, job.local, alias):
        assert job.run(dest).status == "failed"
    assert len(list(job.folder.iterdir())) == 1
    assert not list(job.local.iterdir())
    (job.folder / "link.mp3").symlink_to(job.folder / "private.mp3")
    result = job.run()
    assert result.status == "partial" and result.stats["skipped"] == 1
    assert len(list(result.folder.rglob("*.mp3"))) == 1


def test_space_preflight_and_cancel(job):
    with patch.object(recovery.shutil, "disk_usage", return_value=SimpleNamespace(free=0)):
        result = job.run()
    assert result.status == "failed" and not result.folder
    job.stop.set()
    assert job.run().status == "cancelled"
    assert not list(job.backup.iterdir())


def test_swap_or_cancel_during_backup_never_publishes_unverified_file(job):
    original = recovery._copy

    def interrupted(*args):
        data = original(*args)
        job.stop.set()
        return data

    with patch.object(recovery, "_copy", side_effect=interrupted):
        r = job.run()
    assert r.status == "cancelled" and not list(r.folder.rglob("*.mp3"))
    job.stop.clear()
    with patch.object(usb.Drive, "check", side_effect=usb.DriveChanged()):
        result = job.run()
    assert result.status == "failed" and result.stats["missing"] == 1


def test_bit_flip_detected_before_publishing(job):
    original = recovery._copy

    def changed(*args):
        temp, digest = original(*args)
        temp.write_bytes(b"changed")
        return temp, digest

    with patch.object(recovery, "_copy", side_effect=changed):
        r = job.run()
    assert r.status == "failed" and not r.stats["copied"] and r.stats["write_errors"] == 1
    assert (job.folder / "private.mp3").read_bytes() == job.audio


def test_audio_boundaries(job):
    assert recovery.frame_check(job.audio, job.stop)
    assert not recovery.frame_check(job.audio[:-4], job.stop)
    assert not recovery.frame_check(b"ID3\x04\x00\x00\x7f\x7f\x7f\x7f", job.stop)
    assert not recovery.frame_check(b"\xff\xfb\xe0\x00", job.stop)
