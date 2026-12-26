import hashlib
import io
import json
import subprocess
from unittest.mock import Mock
from zipfile import ZipFile

import pytest
from nacl.exceptions import BadSignatureError
from nacl.signing import SigningKey

from downloader import updates


def archive(name, contents=b"hello"):
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as package:
        package.writestr(name, contents)
    return buffer.getvalue()


APP = archive("run.py")
RUNTIME = archive("pythonw.exe")


def asset(data):
    return {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


@pytest.fixture
def signed(monkeypatch, tmp_path):
    key = SigningKey.generate()
    monkeypatch.setattr(updates, "KEY", key.verify_key)

    def manifest(number, product=updates.PRODUCT, runtime=RUNTIME):
        release = {"product": product, "version": number, "app": asset(APP), "runtime": asset(runtime)}
        signature = key.sign(updates.canonical(release)).signature.hex()
        return json.dumps({"release": release, "signature": signature}).encode()

    (tmp_path / "base/python").mkdir(parents=True)
    (tmp_path / "base/latest.json").write_bytes(manifest("1.0.0"))
    return manifest


def serve(monkeypatch, *replies):
    request = Mock(side_effect=[io.BytesIO(reply) for reply in replies])
    monkeypatch.setattr(updates, "request", request)
    return request


def test_forgery_and_target(signed):
    tampered = signed("1.0.1").replace(b"1.0.1", b"2.0.1")
    with pytest.raises(BadSignatureError):
        updates.verify(tampered)
    with pytest.raises(ValueError):
        updates.verify(signed("1.0.1", product="other"))
    with pytest.raises(ValueError):
        updates.verify(signed("../../evil"))


@pytest.mark.parametrize("old", ["1.0.9", "1.0.10"])
def test_ignore_old_and_same(tmp_path, monkeypatch, signed, old):
    request = serve(monkeypatch, signed(old))
    assert updates.stage(tmp_path, "1.0.10", None) is None
    request.assert_called_once_with(updates.FEED)


@pytest.mark.parametrize("corrupt", [APP[:-4], APP + b"extra", b"?" * len(APP)])
def test_wrong_digest_or_length(tmp_path, monkeypatch, signed, corrupt):
    serve(monkeypatch, signed("1.1.0"), corrupt)
    with pytest.raises(ValueError):
        updates.stage(tmp_path, "1.0.0", lambda n: None)
    assert not list((tmp_path / "updates").iterdir())
    assert updates.candidates(tmp_path)[0][0] == tmp_path / "base"


@pytest.mark.parametrize("name", ["../bad", "X:/bad", "dir/../../bad", "\\bad", "/bad", "x:alt"])
def test_unsafe_archive(tmp_path, name):
    with pytest.raises(ValueError):
        updates.unpack(io.BytesIO(archive(name)), tmp_path / "out")


def test_staging_reuse_and_rollback(tmp_path, monkeypatch, signed):
    run = Mock()
    monkeypatch.setattr(updates.subprocess, "run", run)
    for old, new in (("1.0.0", "1.0.9"), ("1.0.9", "1.0.10")):
        req = serve(monkeypatch, signed(new), APP)
        assert updates.stage(tmp_path, old, lambda n: None) == new
        assert req.call_count == 2
        assert req.call_args.args[0].endswith(f"/v{new}/app.zip")
        assert run.call_args.args[0][0] == tmp_path / "base/python/pythonw.exe"
    assert updates.candidates(tmp_path)[0][0].name == "1.0.10"

    def child(command, cwd):
        proc = Mock()
        if cwd.name == "1.0.10":
            proc.wait.return_value = 1
        else:
            assert command[-1] == "1.0.9"
            (tmp_path / "started").touch()
            proc.wait.return_value = 0
        return proc

    monkeypatch.setattr(updates.subprocess, "Popen", child)
    assert not updates.launch(tmp_path)
    assert updates.candidates(tmp_path)[0][0].name == "1.0.9"
    serve(monkeypatch, signed("1.0.10"))
    with pytest.raises(ValueError, match="previously failed"):
        updates.stage(tmp_path, "1.0.9", None)


def test_failed_probe_and_changed_runtime(tmp_path, monkeypatch, signed):
    changed = archive("pythonw.exe", b"changed")
    req = serve(monkeypatch, signed("2.0.0", runtime=changed), changed, APP)
    probe = Mock(side_effect=subprocess.CalledProcessError(1, ["pythonw"]))
    monkeypatch.setattr(updates.subprocess, "run", probe)
    with pytest.raises(subprocess.CalledProcessError):
        updates.stage(tmp_path, "1.0.0", lambda n: None)
    assert req.call_count == 3
    assert probe.call_args.args[0][0].read_bytes() == b"changed"
    assert updates.candidates(tmp_path)[0][0] == tmp_path / "base"
    assert not (tmp_path / "updates/2.0.0").exists()
