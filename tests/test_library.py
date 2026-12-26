import pytest
import yt_dlp
from audio_smoke import smoke

from downloader import library


@pytest.mark.parametrize(
    "url",
    [
        "https://youtu.be/aBCd_234-56?si=123",
        "www.youtube.com/watch?list=foo&v=aBCd_234-56",
        "https://music.youtube.com/watch?v=aBCd_234-56&list=xyz",
        "https://m.youtube.com/shorts/aBCd_234-56",
        "https://youtube.com/live/aBCd_234-56?list=123",
    ],
)
def test_one_track(url):
    assert library.video_url(url) == "https://www.youtube.com/watch?v=aBCd_234-56"


@pytest.mark.parametrize(
    "url",
    [
        "https://youtube.com/playlist?list=123",
        "https://youtu.be/1234",
        "https://notyoutube.com/watch?v=aBCd_234-56",
        "file://youtube.com/watch?v=aBCd_234-56",
        "https://youtube.com@example.org/watch?v=aBCd_234-56",
        "https://[bad",
        "",
    ],
)
def test_invalid(url):
    assert not library.video_url(url)


def test_audio(tmp_path):
    smoke(tmp_path)


def test_library(tmp_path):
    folder = tmp_path / "τραγούδια"
    folder.mkdir()
    original = folder / "Αχ Ελλάδα.mp3"
    original.write_bytes(b"old")
    downloaded = tmp_path / "new"
    downloaded.write_bytes(b"new")
    assert library.similar("ΑΧ ελλαδα!", library.tracks(folder)) == [(1, original)]
    assert library.save_copy(downloaded, folder, "Αχ Ελλάδα").name == "Αχ Ελλάδα (2).mp3"
    assert original.read_bytes() == b"old"
    outside = tmp_path / "other.mp3"
    outside.touch()
    with pytest.raises(ValueError):
        library.check_track(folder, outside)


def test_duplicate_cancel_before_transfer(monkeypatch, tmp_path):
    (tmp_path / "Ελλάδα.mp3").touch()
    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info", lambda *a, **k: {"title": "Ελλαδα"})
    with pytest.raises(library.Cancelled):
        library.download(
            "https://youtu.be/abcdef12345",
            tmp_path,
            "Δημοτικά",
            lambda *args: False,
            lambda *args: None,
        )
    assert not list((tmp_path / "Δημοτικά").iterdir())
