"""Live preview of the TV shell in a browser.

The shell keeps rendering in the main thread; every frame is published into a
:class:`FrameStore`, and a tiny HTTP server streams it as MJPEG. Key presses
from the browser go into a queue that the main loop drains — so the browser
becomes the remote control.
"""

from __future__ import annotations

import io
import queue
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

PAGE = """<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Mercury TV Shell — превью</title>
<style>
  :root { color-scheme: dark; }
  body { margin:0; background:#05070a; color:#e8eef5;
         font-family: ui-sans-serif, system-ui, "DejaVu Sans", sans-serif;
         display:flex; flex-direction:column; align-items:center; justify-content:center;
         min-height:100vh; gap:18px; }
  h1 { font-size:18px; font-weight:600; margin:0; letter-spacing:.08em; text-transform:uppercase;
       color:#8b9bb0; }
  .frame { width:min(96vw, 1280px); aspect-ratio:16/9; background:#000; border-radius:16px;
           overflow:hidden; box-shadow:0 30px 80px rgba(0,0,0,.6), 0 0 0 1px #1d2531; }
  img { width:100%; height:100%; display:block; }
  .hint { font-size:14px; color:#7d8ea3; text-align:center; line-height:1.6; }
  kbd { background:#161d27; border:1px solid #2a3542; border-bottom-width:2px; border-radius:6px;
        padding:2px 7px; font-size:13px; color:#cfd9e6; }
</style>
</head>
<body>
  <h1>Mercury TV Shell · Haier 32 Smart TV S2 Pro</h1>
  <div class="frame"><img src="/stream.mjpg" alt="TV screen"></div>
  <p class="hint">
    Управление: <kbd>←</kbd> <kbd>↑</kbd> <kbd>↓</kbd> <kbd>→</kbd> · <kbd>Enter</kbd> — OK ·
    <kbd>Esc</kbd> — назад · <kbd>H</kbd> — домой
  </p>
<script>
  const KEYS = {
    ArrowUp: 'UP', ArrowDown: 'DOWN', ArrowLeft: 'LEFT', ArrowRight: 'RIGHT',
    Enter: 'OK', Escape: 'BACK', Backspace: 'BACK', h: 'HOME', H: 'HOME', Home: 'HOME'
  };
  let busy = false;
  addEventListener('keydown', async (event) => {
    const action = KEYS[event.key];
    if (!action) return;
    event.preventDefault();
    if (busy) return;
    busy = true;
    try { await fetch('/key/' + action, { cache: 'no-store' }); }
    finally { busy = false; }
  });
</script>
</body>
</html>
"""


class FrameStore:
    """Holds the most recent JPEG frame plus a monotonic sequence number."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._frame = b""
        self._sequence = 0
        self._changed = threading.Condition(self._lock)

    def publish(self, jpeg: bytes) -> None:
        with self._changed:
            self._frame = jpeg
            self._sequence += 1
            self._changed.notify_all()

    def get(self) -> tuple[int, bytes]:
        with self._lock:
            return self._sequence, self._frame

    def wait(self, last_sequence: int, timeout: float = 1.0) -> tuple[int, bytes]:
        with self._changed:
            if self._sequence == last_sequence:
                self._changed.wait(timeout)
            return self._sequence, self._frame


class PreviewServer:
    """Serves the MJPEG stream, the control page and the key endpoint."""

    def __init__(
        self,
        frames: FrameStore,
        actions: "queue.Queue[str]",
        state_provider: Callable[[], dict] | None = None,
        host: str = "0.0.0.0",
        port: int = 8000,
    ) -> None:
        self.frames = frames
        self.actions = actions
        self.state_provider = state_provider
        self.host = host
        self.port = port
        self.httpd = ThreadingHTTPServer((host, port), self._make_handler())
        self.httpd.daemon_threads = True

    # ------------------------------------------------------------------
    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "MercuryTV/0.3"

            def log_message(self, fmt: str, *args: object) -> None:  # silence the log
                pass

            def do_GET(self) -> None:  # noqa: N802 - http.server API
                if self.path.startswith("/key/"):
                    outer.actions.put(self.path.split("/", 2)[2].split("?")[0].upper())
                    self.send_response(204)
                    self.end_headers()
                    return
                if self.path.startswith("/state"):
                    self._json(outer.state_provider() if outer.state_provider else {})
                    return
                if self.path.startswith("/stream.mjpg"):
                    self._stream()
                    return
                if self.path.startswith("/screenshot.jpg"):
                    self._single()
                    return
                body = PAGE.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            # -- helpers -------------------------------------------------
            def _json(self, payload: dict) -> None:
                import json

                body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _single(self) -> None:
                _, frame = outer.frames.get()
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(frame)))
                self.end_headers()
                self.wfile.write(frame)

            def _stream(self) -> None:
                self.send_response(200)
                self.send_header("Age", "0")
                self.send_header("Cache-Control", "no-cache, private")
                self.send_header("Pragma", "no-cache")
                self.send_header(
                    "Content-Type", "multipart/x-mixed-replace; boundary=--frame"
                )
                self.end_headers()
                sequence = -1
                try:
                    while True:
                        sequence, frame = outer.frames.wait(sequence, timeout=2.0)
                        if not frame:
                            continue
                        self.wfile.write(b"--frame\r\n")
                        self.wfile.write(b"Content-Type: image/jpeg\r\n")
                        self.wfile.write(b"Content-Length: %d\r\n\r\n" % len(frame))
                        self.wfile.write(frame)
                        self.wfile.write(b"\r\n")
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return

        return Handler

    # ------------------------------------------------------------------
    def serve_forever(self) -> None:  # pragma: no cover - blocking
        self.httpd.serve_forever()

    def start(self) -> threading.Thread:
        thread = threading.Thread(target=self.serve_forever, name="preview", daemon=True)
        thread.start()
        return thread

    def shutdown(self) -> None:
        self.httpd.shutdown()


def encode_jpeg(surface: object) -> bytes:
    """Encode a pygame surface as JPEG without touching the filesystem."""
    import pygame

    buffer = io.BytesIO()
    pygame.image.save(surface, buffer, ".jpg")  # type: ignore[arg-type]
    return buffer.getvalue()
