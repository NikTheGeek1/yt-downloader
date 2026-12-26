"""Generate audio locally and exercise the real format selector, downloader and MP3 encoder."""

import functools
import math
import struct
import threading
import wave
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import av
import yt_dlp

from downloader import library


def stereo_source(root, url, codec, kbps):
    """Offer one second of different tones in the left and right channels."""
    is_aac = codec == "aac"
    rate = 44100 if is_aac else 48000
    ext = "m4a" if is_aac else "webm"
    name = f"{kbps}.{ext}"
    frame = av.AudioFrame(format="s16", layout="stereo", samples=rate)
    frame.sample_rate = rate
    frame.planes[0].update(
        b"".join(
            struct.pack("<hh", int(12000 * math.sin(i / 17)), int(10000 * math.sin(i / 11)))
            for i in range(rate)
        )
    )
    with av.open(str(root / name), "w") as container:
        audio = container.add_stream(codec, rate=rate)
        audio.cctx.layout = "stereo"
        audio.cctx.bit_rate = kbps * 1000
        container.mux(audio.encode(frame))
        container.mux(audio.encode(None))
    return {
        "format_id": name,
        "url": f"{url}/{name}",
        "ext": ext,
        "vcodec": "none",
        "acodec": "mp4a.40.2" if is_aac else "opus",
        "quality": 2,
        "abr": kbps,
        "asr": rate,
        "audio_channels": 2,
    }


def check_download(root, formats, expected):
    info = {
        "title": "Δοκιμή",
        "id": "abcdefghijk",
        "formats": formats,
        "extractor": "generic",
        "extractor_key": "Generic",
    }
    events = []
    # Only the external YouTube page is substituted.
    with (
        patch.object(yt_dlp.YoutubeDL, "extract_info", return_value=info) as extract,
        patch.object(library, "encode_mp3", wraps=library.encode_mp3) as encode,
    ):
        saved = library.download(
            "https://youtu.be/abcdefghijk?list=something",
            root,
            "Λαϊκά",
            None,
            lambda *event: events.append(event),
        )
    extract.assert_called_once_with(
        "https://www.youtube.com/watch?v=abcdefghijk", download=False, process=False
    )
    encode.assert_called_once()
    assert encode.call_args.args[0].suffix == f".{expected}"
    assert saved == root / "Λαικα/Δοκιμή.mp3"
    assert any(pct == 100 for _, pct in events)
    with av.open(str(saved)) as media:
        audio = media.streams.audio[0].cctx
        assert audio.bit_rate == 320_000 and audio.sample_rate == 44100
        assert audio.layout.name == "stereo"
        frames = list(media.decode(audio=0))
        assert 43000 <= sum(frame.samples for frame in frames) < 47000
        if expected != "wav":
            # Make sure a stereo input hasn't been collapsed to dual mono.
            frame = frames[len(frames) // 2]
            assert frame.format.is_planar
            assert bytes(frame.planes[0])[:512] != bytes(frame.planes[1])[:512]
    assert list(saved.parent.iterdir()) == [saved]


def smoke(root: Path):
    with wave.open(str(root / "tone.wav"), "wb") as stream:
        stream.setparams((1, 2, 48000, 0, "NONE", "NONE"))
        stream.writeframes(
            b"".join(struct.pack("<h", int(14000 * math.sin(i / 17))) for i in range(48000))
        )
    handler = functools.partial(SimpleHTTPRequestHandler, directory=root)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        low = stereo_source(root, url, "aac", 128)
        opus = stereo_source(root, url, "libopus", 160)
        high = stereo_source(root, url, "aac", 256)
        check_download(root, [low, opus], "webm")
        check_download(root / "aac", [high, opus], "m4a")
        mono = {"url": f"{url}/tone.wav", "ext": "wav", "vcodec": "none"}
        check_download(root / "mono", [mono], "wav")
        print("AAC and Opus selection, mono input and 320 kbps 44.1 kHz stereo MP3 passed")
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
