import json
from unittest.mock import patch

from downloader import diagnostics as d


def test_private_queue_and_opt_out(tmp_path, monkeypatch):
    monkeypatch.setattr(d, "ROOT", tmp_path)
    monkeypatch.setattr(d, "SEEN", set())
    private = r"C:\Users\Nobody\Music\secret.mp3 https://youtu.be/abcdef12345"
    try:
        raise PermissionError("permission denied " + private)
    except PermissionError as exc:
        d.report("save", exc)
        d.report("save", exc)
    d.DownloadLog().warning("Unknown codec " + private)
    files = sorted(tmp_path.glob("*.json"))
    assert len(files) == 2
    for path in files:
        text = path.read_text()
        assert all(term not in text for term in ("secret", "Nobody", "https", "abcdef12345"))
    assert json.loads(files[0].read_text())["reason"] == "access_denied"
    assert json.loads(files[1].read_text())["reason"] == "unknown_codec"
    d.set_enabled(False)
    d.report("worker", ValueError(private))
    assert not list(tmp_path.glob("*.json"))
    d.set_enabled(True)
    d.report("ui", ValueError(private))
    assert len(list(tmp_path.glob("*.json"))) == 1


def test_sender(monkeypatch, tmp_path):
    monkeypatch.setattr(d, "ROOT", tmp_path)
    with patch.object(d.urllib.request, "urlopen") as opener:
        opener.return_value.__enter__.return_value.status = 204
        slot = d.send(d.event("update", TimeoutError("timed out")))
        req = opener.call_args.args[0]
        assert req.full_url == f"{d.URL}/{slot}.json?print=silent"
        data = json.loads(req.data)
        assert data["reason"] == "timeout"
        assert data["received"] == {".sv": "timestamp"}
        assert data["slot"] == slot


def test_queue_bounds_and_storage_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(d, "ROOT", tmp_path)
    monkeypatch.setattr(d, "SEEN", set())
    for i in range(50):
        d.report("launcher", code=i)
    assert len(list(tmp_path.glob("*.json"))) == 40
    with patch.object(d, "event", side_effect=OSError):
        d.report("launcher", code=500)
