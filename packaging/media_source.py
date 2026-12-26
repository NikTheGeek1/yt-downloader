"""Bundle the upstream FFmpeg source, vendor build recipes and codec sources."""

import hashlib
import re
import subprocess
import tarfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "build/cache"
VENDOR = "pyav-ffmpeg-9.1-2"


def download(pair):
    url, digest = pair
    path = CACHE / url.rsplit("/", 1)[1]
    if "basswood-io/bwlame/" in url:
        # The original upstream repository has been retired.
        url = (
            "https://github.com/NikTheGeek1/yt-downloader/releases/download/v1.0.0/bwlame-4.1.0.tar.gz"
        )
    if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        subprocess.run(
            ["curl", "-fsSL", "--max-time", "300", "--retry", "2", url, "-o", path], check=True
        )
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Bad checksum for {path.name}")
    return path


def main():
    CACHE.mkdir(parents=True, exist_ok=True)
    (ROOT / "dist").mkdir(exist_ok=True)
    vendor = download(
        (
            "https://codeload.github.com/PyAV-Org/pyav-ffmpeg/tar.gz/refs/tags/9.1-2",
            "005fb9ca395f61159f79fe8ddb0d6483ba4ddbe3fba0bf9dcc7d1cc4e111cbb1",
        )
    )

    with tarfile.open(vendor) as archive:
        archive.extractall(CACHE, filter="data")
    packages = (CACHE / VENDOR / "scripts/pkg.py").read_text()
    pairs = re.findall(r'source_url="(https://[^"]+)".*?sha256="([a-f0-9]{64})"', packages, re.S)
    # Windows does not use the GnuTLS or ALSA groups.
    sources = [
        pair
        for pair in pairs
        if not any(
            domain in pair[0] for domain in ("ftp.gnu.org", "gnupg.org", "alsa-project.org", "nasm.us")
        )
    ]
    with ThreadPoolExecutor(max_workers=5) as pool:
        paths = list(pool.map(download, sources))
    with ZipFile(ROOT / "dist/media-sources.zip", "w") as archive:
        archive.write(vendor, VENDOR + ".tar.gz")
        for path in paths:
            archive.write(path, path.name)


if __name__ == "__main__":
    main()
