"""Run under the installed Windows Python on a clean GitHub Actions runner."""

import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(sys.executable).parents[2]
BASE = ROOT / "base"
sys.path[:0] = [str(BASE / "app"), str(Path(__file__).parent)]
from audio_smoke import smoke  # noqa: E402
from compact_smoke import compact_smoke  # noqa: E402
from nacl.signing import SigningKey  # noqa: E402

from downloader import __version__, updates  # noqa: E402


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
        smoke(root)
        compact_smoke(root / "compact", capture if os.environ.get("GITHUB_ACTIONS") else None)
        print("Tk, Greek search, yt-dlp and MP3 playback data passed")
        simulate(root)
    if "--live" in sys.argv:
        assert updates.stage(ROOT, "0.0.0", lambda pct: None) == __version__
        print("Published update downloaded and probed")


if __name__ == "__main__":
    main()
