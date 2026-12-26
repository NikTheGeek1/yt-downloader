"""Generate our own audio, then use the real yt-dlp downloader and MP3 encoder."""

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
    info = {
        "title": "Δοκιμή",
        "id": "abcdefghijk",
        "ext": "wav",
        "url": f"http://127.0.0.1:{server.server_port}/tone.wav",
        "vcodec": "none",
        "extractor": "generic",
        "extractor_key": "Generic",
    }
    events = []
    try:
        # Only the external YouTube page is substituted.
        with patch.object(yt_dlp.YoutubeDL, "extract_info", return_value=info):
            saved = library.download(
                "https://youtu.be/abcdefghijk?list=something",
                root,
                "Λαϊκά",
                None,
                lambda *event: events.append(event),
            )
        assert saved == root / "Λαικα/Δοκιμή.mp3"
        assert any(pct == 100 for _, pct in events)
        with av.open(str(saved)) as media:
            assert media.streams.audio[0].cctx.bit_rate == 192000
            assert 43000 <= sum(frame.samples for frame in media.decode(audio=0)) < 47000
        assert list(saved.parent.iterdir()) == [saved]
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
