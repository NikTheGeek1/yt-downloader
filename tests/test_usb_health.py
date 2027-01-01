import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from downloader import diagnostics as d
from downloader import eject, usb
from downloader import usb_health as health


@pytest.fixture
def setup(tmp_path, monkeypatch):
    logs = tmp_path / "logs"
    logs.mkdir()
    drive = usb.Drive(tmp_path / "stick", "PrivateLabel", "secret-guid")
    drive.root.mkdir()
    monkeypatch.setattr(d, "ROOT", logs)
    monkeypatch.setattr(usb, "volume_info", lambda p: drive)
    monkeypatch.setattr(health, "volume_stats", lambda p: dict(disk=3, fs=2))
    monkeypatch.setattr(health, "collect_history", Mock())

    def records():
        return [json.loads(p.read_bytes()) for p in sorted(logs.glob("*.json"))]

    return drive, health.Monitor(), records


def test_discovery_even_without_local_songs_and_no_repeats(setup):
    drive, monitor, records = setup
    with patch.object(usb, "drives", side_effect=[[drive], [drive], [], [], [drive]]):
        for _ in range(5):
            monitor.discover(False)
    assert [row["reason"] for row in records()] == [
        "detected",
        "volume",
        "inventory",
        "no_longer_visible",
        "detected",
        "volume",
        "inventory",
    ]
    assert records()[0]["metrics"]["mount"] == 1
    assert records()[-1]["metrics"]["mount"] == 2
    assert "secret-guid" not in str(records()) and "PrivateLabel" not in str(records())
    health.collect_history.assert_any_call(1, 3, delay=4)


def test_transfer_and_retry_have_counts_and_no_unexpected_removal(setup, tmp_path):
    drive, monitor, records = setup
    folder = drive.root / "3-Λαικα"
    local = tmp_path / "songs/Λαικα"
    folder.mkdir()
    local.mkdir(parents=True)
    (folder / "old.mp3").write_bytes(b"old")
    (local / "old.mp3").write_bytes(b"different")
    (local / "new.mp3").write_bytes(b"fresh")
    monitor.observe([drive], {})
    assert monitor.transfer(drive, usb.songs(local.parent), lambda *_: None) == 2
    with patch.object(eject, "safely_remove", side_effect=[eject.EjectFailed(5, "declined"), None]):
        with pytest.raises(eject.EjectFailed):
            monitor.remove(drive)
        monitor.remove(drive)
    monitor.observe([], {})
    logs = records()
    assert [r["reason"] for r in logs[-6:]] == [
        "transfer_started",
        "transfer_complete",
        "eject_started",
        "eject_declined",
        "eject_started",
        "eject_confirmed",
    ]
    assert logs[-5]["metrics"]["copied"] == logs[-5]["metrics"]["skipped"] == 1
    assert logs[-5]["metrics"]["verified_bytes"] == 5
    assert logs[-1]["metrics"]["attempt"] == 2
    assert logs[-1]["metrics"]["mount"] == logs[0]["metrics"]["mount"]


def test_failure_never_claims_a_safe_ejection(setup):
    drive, monitor, records = setup
    monitor.observe([drive], {})
    with (
        patch.object(usb, "move", side_effect=usb.DriveChanged()),
        patch.object(usb.os, "listdrives", return_value=[], create=True),
        pytest.raises(usb.DriveChanged),
    ):
        monitor.transfer(drive, [], lambda *_: None)
    assert records()[-1]["metrics"]["missing"] == 1
    assert records()[-1]["reason"] == "transfer_failed"
    with (
        patch.object(eject, "safely_remove", side_effect=eject.EjectTimeout()),
        pytest.raises(eject.EjectTimeout),
    ):
        monitor.remove(drive)
    assert records()[-1]["reason"] == "eject_timeout"
    assert "eject_confirmed" not in str(records())


def test_inventory_read_only_headers_and_no_links(setup, tmp_path):
    drive, monitor, records = setup
    outside = tmp_path / "third_party"
    outside.mkdir()
    (outside / "untouched.mp3").write_bytes(b"unrelated")
    (drive.root / "4-Δημοτικά").symlink_to(outside, target_is_directory=True)
    folder = drive.root / "3-Λαικα"
    folder.mkdir()
    (folder / "secret.mp3").symlink_to(outside / "untouched.mp3")
    songs = {
        "Δοκιμή.mp3": b"ID3\x04\0\0\0\0\0\x06SECRET\xff\xfb\xe0\0",
        "test.MP3": b"\xff\xfb\xb0\0",
        "broken.mp3": b"ID3\x04\0\0\x7f\x7f\x7f\x7f",
        "empty.mp3": b"",
        ".yt-abcd.part": b"partial",
        "other.txt": b"unrelated",
    }
    for name, data in songs.items():
        (folder / name).write_bytes(data)
    monitor.observe([drive], {})
    stats = records()[-1]["metrics"]
    assert stats["folder3"] == stats["mp3"] == 4 and stats["folder4"] == 0
    assert stats["sampled"] == 3 and stats["hz44100"] == 2
    assert stats["partial"] == stats["empty"] == stats["unknown_header"] == 1
    assert stats["kbps320"] == stats["kbps192"] == 1
    assert all((folder / name).read_bytes() == data for name, data in songs.items())
    assert all(text not in str(records()) for text in ("SECRET", "secret", "Δοκιμή", ".mp3"))
    assert not (drive.root / "1-Νησιώτικα").exists()


def test_io_error_stops_inspection(setup):
    drive, _, _ = setup
    folder = drive.root / "1-Νησιώτικα"
    folder.mkdir()
    for i in range(30):
        (folder / f"{i}.mp3").write_bytes(b"header")
    assert health.inventory(drive)["sampled"] == 24
    with patch.object(health, "mp3_header", side_effect=OSError(5, "private")) as read:
        result = health.inventory(drive)
    read.assert_called_once()
    assert result["limited"] == result["read_errors"] == 1
    assert result["scan_error"] == 5


def test_windows_disk_history_is_scoped_by_disk_number():
    def event(code, data):
        return f"""<Event xmlns="urn:event"><System><EventID>{code}</EventID>
        <TimeCreated SystemTime="2026-01-01T00:00:00.1234567Z"/></System>
        <EventData><Data>{data}</Data></EventData></Event>"""

    xml = (
        "<Events>"
        + "".join(
            [
                event(157, r"\Device\Harddisk3\DR8"),
                event(157, r"\Device\Harddisk31\DR3"),
                event(153, r"\Device\Harddisk3\DR4"),
                event(7, r"\Device\Harddisk3\DR4"),
                event(157, "not-a-number"),
            ]
        )
        + "</Events>"
    )
    data = health.parse_history(xml, 3)
    assert data["surprise"] == data["io_errors"] == data["retries"] == data["unmapped"] == 1
    assert data["last_surprise_ms"] == 1767225600123
    assert health.parse_history("<Events/>", 3)["surprise"] == 0


def test_numeric_only_and_disabled_prevents_inspection(setup):
    drive, monitor, records = setup
    d.activity("usb", "inventory", mount=2, label="private", mp3="private", disk=1.5)
    assert records()[0]["metrics"] == {"mount": 2}
    d.set_enabled(False)
    with patch.object(usb, "drives", return_value=[drive]) as discover:
        assert monitor.discover(False) == []
        discover.assert_not_called()
        assert monitor.discover(True) == [drive]
        health.collect_history.assert_not_called()
    d.activity("app", "opened")
    assert not records()


def test_schema_matches_measurements():
    rules = json.loads((Path(__file__).parents[1] / "firebase/database.rules.json").read_bytes())
    rule = rules["rules"]["events"]["$slot"]["metrics"]["$name"][".validate"]
    assert set(rule.split("^(")[1].split(")$")[0].split("|")) == d.METRICS


def test_read_error_interlocks_transfer_for_session(setup):
    drive, monitor, _ = setup
    with patch.object(health, "inventory", return_value=dict(read_errors=1, scan_error=1392)):
        monitor.observe([drive], {})
    assert not monitor.writable([drive])
    with patch.object(usb, "move") as move, pytest.raises(health.UnsafeVolume):
        monitor.transfer(drive, [], lambda *_: None)
    move.assert_not_called()
    monitor.observe([], {})
    assert not monitor.writable([drive])
    assert monitor.writable([usb.Drive(drive.root, "other", "different")])
