"""YouTube links, library paths and single-track audio downloads."""

import difflib
import os
import re
import sys
import tempfile
import unicodedata
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import av
import yt_dlp
from yt_dlp.utils import sanitize_filename

from . import diagnostics

# Keep existing folder spellings compatible with the original library.
CATEGORIES = {
    "Δημοτικά": "Δημοτικά",
    "Ζεϊμπέκικα": "Ζεμπεκικα",
    "Λαϊκά": "Λαικα",
    "Νησιώτικα": "Νησιώτικα",
}


class Cancelled(Exception):
    pass


def video_url(text: str) -> str:
    """Only hand a canonical, individual YouTube video to the extractor."""
    text = text.strip()
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
        if parts.scheme not in ("http", "https") or parts.username is not None:
            return ""
        host = parts.hostname
        path = parts.path.strip("/").split("/")
        if host == "youtu.be" and len(path) == 1:
            video_id = path[0]
        elif host in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}:
            if path == ["watch"]:
                video_id = parse_qs(parts.query).get("v", [""])[0]
            elif len(path) == 2 and path[0] in ("shorts", "live", "embed"):
                video_id = path[1]
            else:
                return ""
        else:
            return ""
    except ValueError:
        return ""
    if not re.fullmatch(r"[a-zA-Z0-9_-]{11}", video_id):
        return ""
    return f"https://www.youtube.com/watch?v={video_id}"


def normalized(value: str) -> str:
    letters = unicodedata.normalize("NFD", value.casefold())
    clean = "".join(c if c.isalnum() else " " for c in letters if not unicodedata.combining(c))
    return " ".join(clean.split())


def tracks(root: Path) -> list[Path]:
    result = []
    for path in root.rglob("*.mp3", case_sensitive=False):
        if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root.resolve()):
            result.append(path)
    return sorted(result, key=lambda p: normalized(p.name))


def similar(title: str, paths: list[Path]) -> list[tuple[float, Path]]:
    needle = normalized(title)
    if not needle:
        return []
    matches = []
    for path in paths:
        score = difflib.SequenceMatcher(None, needle, normalized(path.stem)).ratio()
        if score >= 0.5:
            matches.append((score, path))
    return sorted(matches, key=lambda pair: pair[0], reverse=True)[:10]


def check_track(root: Path, path: Path) -> None:
    if (
        path.suffix.casefold() != ".mp3"
        or path.is_symlink()
        or not path.resolve().is_relative_to(root.resolve())
        or not path.is_file()
    ):
        raise ValueError("Το αρχείο δεν βρίσκεται στη βιβλιοθήκη.")


def encode_mp3(source: Path, destination: Path, title: str) -> None:
    # PyAV's wheel provides the FFmpeg libraries and libmp3lame on Windows.
    with av.open(str(source), options={"protocol_whitelist": "file"}) as media:
        with av.open(str(destination), "w", format="mp3") as output:
            output.metadata["title"] = title
            audio = output.add_stream("libmp3lame", rate=44100)
            audio.cctx.bit_rate = 320_000
            audio.cctx.layout = "stereo"
            samples = 0
            for frame in media.decode(audio=0):
                samples += frame.samples
                frame.pts = None
                output.mux(audio.encode(frame))
            output.mux(audio.encode(None))
            if not samples:
                raise ValueError("Δεν βρέθηκε ήχος στο βίντεο.")


def save_copy(source: Path, folder: Path, title: str) -> Path:
    name = sanitize_filename(title, restricted=False)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")[:110].rstrip(" .") or "YouTube"
    if re.match(r"^(CON|PRN|AUX|NUL|COM\d|LPT\d)(\.|$)", name, re.I):
        name = "_" + name
    for i in range(1, 10000):
        target = folder / (f"{name}.mp3" if i == 1 else f"{name} ({i}).mp3")
        try:
            if os.name == "nt":
                # Windows rename is atomic and refuses to replace an existing track.
                source.rename(target)
            else:
                os.link(source, target)
            return target
        except FileExistsError:
            continue
    raise FileExistsError(name)


def download(link: str, root: Path, category: str, confirm, progress) -> Path:
    url = video_url(link)
    if not url or category not in CATEGORIES:
        raise ValueError("Χρειάζεται σύνδεσμος για ένα βίντεο στο YouTube.")
    folder = root / CATEGORIES[category]
    if not folder.resolve().is_relative_to(root.resolve()):
        raise ValueError("Μη έγκυρος φάκελος.")
    folder.mkdir(parents=True, exist_ok=True)

    def report(event):
        if event["status"] == "downloading":
            total = event.get("total_bytes") or event.get("total_bytes_estimate")
            percent = min(100, 100 * event["downloaded_bytes"] / total) if total else None
            progress("Λήψη τραγουδιού", percent)

    with tempfile.TemporaryDirectory(dir=folder, prefix=".yt-") as work:
        progress("Αναζήτηση τίτλου…", None)
        opts = {
            "format": "bestaudio/best",
            # Keep the preferred audio track and source quality, then compare
            # audio bitrates before yt-dlp's codec and container tie-breakers.
            "format_sort": ["lang", "quality", "source", "abr"],
            "noplaylist": True,
            "quiet": True,
            "logger": diagnostics.DownloadLog(),
            "noprogress": True,
            "fixup": "never",
            "socket_timeout": 25,
            "paths": {"home": work},
            "outtmpl": "track.%(ext)s",
            "progress_hooks": [report],
        }
        deno = Path(sys.executable).parent / "Scripts" / "deno.exe"
        if deno.is_file():
            opts["js_runtimes"] = {"deno": {"path": str(deno)}}
        with yt_dlp.YoutubeDL(opts) as ydl:
            try:
                info = ydl.extract_info(url, download=False, process=False)
            except Exception as exc:
                diagnostics.report("extract", exc)
                raise
            if info.get("_type", "video") != "video" or info.get("is_live"):
                raise ValueError("Επιλέξτε ένα βίντεο που δεν είναι σε ζωντανή μετάδοση.")
            title = info["title"]
            matches = similar(title, tracks(root))
            if matches and not confirm(title, matches):
                raise Cancelled
            progress("Λήψη τραγουδιού", 0)
            result = ydl.process_ie_result(info, download=True)
            source = Path(result["requested_downloads"][0]["filepath"])
        progress("Μετατροπή σε MP3…", None)
        encoded = Path(work) / "encoded.tmp"
        try:
            encode_mp3(source, encoded, title)
        except Exception as exc:
            diagnostics.report("convert", exc)
            raise
        try:
            return save_copy(encoded, folder, title)
        except Exception as exc:
            diagnostics.report("save", exc)
            raise
