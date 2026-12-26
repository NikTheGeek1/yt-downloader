"""Build the signed x64 desktop update and a per-user Windows installer."""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from nacl.signing import SigningKey

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from downloader import __version__, updates  # noqa: E402

CACHE = ROOT / "build/cache"
BASE = ROOT / "build/base"
DIST = ROOT / "dist"
PYTHON = "https://github.com/astral-sh/python-build-standalone/releases/download/20261211/cpython-3.13.18%2B20261211-x86_64-pc-windows-msvc-install_only.tar.gz"
PYTHON_SHA = "b2beeb6595d743546592a04c476f80b0f840073c04f281993b07499f7c80fa9e"


def sha(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def assemble():
    CACHE.mkdir(parents=True, exist_ok=True)
    if BASE.exists():
        shutil.rmtree(BASE)
    BASE.mkdir()
    runtime = CACHE / "python-win.tar.gz"
    if not runtime.exists() or sha(runtime) != PYTHON_SHA:
        urllib.request.urlretrieve(PYTHON, runtime)
    if sha(runtime) != PYTHON_SHA:
        raise ValueError("Wrong runtime checksum")
    with tarfile.open(runtime) as archive:
        archive.extractall(BASE, filter="data")
    python = BASE / "python"
    packages = python / "Lib/site-packages"
    (pip_info,) = packages.glob("pip-*.dist-info")
    (pip_info / "licenses").rename(python / "pip-licenses")
    for folder in (
        pip_info,
        packages / "pip",
        python / "Lib/ensurepip",
        python / "include",
        python / "libs",
    ):
        shutil.rmtree(folder)
    for symbol in python.rglob("*.pdb"):
        symbol.unlink()

    app = BASE / "app"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "uv",
            "pip",
            "install",
            "--target",
            str(app),
            "--link-mode",
            "copy",
            "--only-binary=:all:",
            "--python-platform",
            "x86_64-pc-windows-msvc",
            "--python-version",
            "3.13",
            "--require-hashes",
            "-r",
            str(ROOT / "packaging/desktop.lock"),
        ],
        check=True,
    )
    (python / "Scripts").mkdir(exist_ok=True)
    (app / "bin/deno.exe").rename(python / "Scripts/deno.exe")
    shutil.rmtree(app / "bin")
    # Console scripts are unused. Their RECORD entries vary with the build host.
    for record in app.glob("*.dist-info/RECORD"):
        rows = record.read_bytes().splitlines(keepends=True)
        record.write_bytes(b"".join(row for row in rows if not row.startswith(b"bin/")))
    (app / ".lock").unlink(missing_ok=True)
    for path in list(app.iterdir()):
        if path.name in ("av", "av.libs", "deno") or path.name.startswith(("av-", "deno-")):
            path.rename(packages / path.name)
    shutil.copyfile(ROOT / "run.py", app / "run.py")
    shutil.copyfile(ROOT / "packaging/ThirdParty.txt", app / "ThirdParty.txt")
    (app / "downloader").mkdir()
    for path in (ROOT / "downloader").iterdir():
        if path.suffix in (".py", ".ico", ".hex"):
            shutil.copyfile(path, app / "downloader" / path.name)


def package(source, target):
    # Stable archive metadata makes identical runtimes reusable between releases.
    with ZipFile(target, "w") as archive:
        paths = sorted(p for p in source.rglob("*") if p.is_file())
        for path in paths:
            info = ZipInfo(path.relative_to(source).as_posix())
            info.create_system = 0
            info.compress_type = ZIP_DEFLATED
            with path.open("rb") as stream, archive.open(info, "w") as out:
                shutil.copyfileobj(stream, out)
    return {"size": target.stat().st_size, "sha256": sha(target)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key", type=Path, default=Path.home() / ".config/yt-downloader/updates.key")
    parser.add_argument("--signed", type=Path, help="Reproduce a locally signed release in CI")
    args = parser.parse_args()
    updates.version(__version__)
    DIST.mkdir(exist_ok=True)
    assemble()
    release = {
        "version": __version__,
        "product": updates.PRODUCT,
        "app": package(BASE / "app", DIST / "app.zip"),
        "runtime": package(BASE / "python", DIST / "runtime.zip"),
    }
    if args.signed:
        data = args.signed.read_bytes()
    else:
        key = SigningKey(args.key.read_bytes())
        if key.verify_key != updates.KEY:
            raise ValueError("Key does not match the installed verification key")
        signature = key.sign(updates.canonical(release)).signature.hex()
        data = json.dumps({"release": release, "signature": signature}, indent=2).encode()
    if updates.verify(data) != release:
        print(release)
        raise ValueError("Rebuilt archives differ from the signed release")
    for folder in (DIST, BASE):
        (folder / "latest.json").write_bytes(data)
    subprocess.run(
        ["makensis", "-V2", f"-DVERSION={__version__}", str(ROOT / "packaging/setup.nsi")], check=True
    )
    names = ("YT-Downloader-Setup.exe", "app.zip", "runtime.zip", "latest.json")
    (DIST / "SHA256SUMS.txt").write_text("".join(f"{sha(DIST / name)}  {name}\n" for name in names))
    print("Release", __version__, "ready in", DIST)


if __name__ == "__main__":
    main()
