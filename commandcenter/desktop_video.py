"""Optional Selkies capture worker for the console Desktop tab."""

import os
import signal
import struct
import subprocess
import sys
import threading
from pathlib import Path

MAX_FRAME = 4 << 20
_encoder = threading.BoundedSemaphore(1)


def _runtime():
    from . import config
    return config.VAR / "desktop-video" / "python"


def available():
    return any(_runtime().glob("pixelflux.*.so"))


def bridge(sock, side):
    """Send one H.264 picture per WebSocket frame."""
    from . import browsers, logs

    log = logs.get(__name__)
    if not _encoder.acquire(timeout=3):
        sock.close(1013)
        return
    try:
        display = browsers._ensure_display(browsers.display_of(side))
        env = {name: os.environ[name] for name in ("PATH", "HOME", "XAUTHORITY", "LANG")
               if name in os.environ}
        env.update(DISPLAY=display, PYTHONPATH=str(_runtime().resolve()))
        with subprocess.Popen([sys.executable, str(Path(__file__).resolve())],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              env=env, start_new_session=True) as proc:
            log.info("desktop: H.264 opened on %s", display)

            def stream():
                try:
                    while len(header := proc.stdout.read(4)) == 4:
                        size, = struct.unpack("!I", header)
                        if not 0 < size <= MAX_FRAME:
                            log.warning("desktop: invalid H.264 picture size")
                            break
                        frame = proc.stdout.read(size)
                        if len(frame) != size or not sock.send_bytes(frame):
                            break
                        browsers.touch(side)
                finally:
                    sock.close()

            writer = threading.Thread(target=stream, name="desktop-h264", daemon=True)
            try:
                sock.conn.settimeout(12)
                writer.start()
                # The browser sends a small keepalive while a static screen sends few pictures.
                while sock.recv() is not None:
                    pass
            finally:
                sock.close()
                proc.stdin.close()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait()
                if writer.ident is not None:
                    writer.join()
                log.info("desktop: H.264 closed on %s", display)
    finally:
        _encoder.release()


def _capture():
    from pixelflux import CaptureSettings, ScreenCapture
    from Xlib.display import Display

    display = Display()
    screen = display.screen()
    settings = CaptureSettings()
    settings.capture_width = screen.width_in_pixels
    settings.capture_height = screen.height_in_pixels
    display.close()
    settings.codec = "h264"
    settings.video_fullframe = True
    settings.omit_stripe_headers = True
    settings.target_fps = 24.0
    settings.keyframe_interval_s = 4.0
    settings.video_crf = 20
    settings.use_cpu = True
    settings.cpu_encode_threading = False

    # Keep native library messages out of the binary pipe.
    with os.fdopen(os.dup(1), "wb") as wire:
        os.dup2(2, 1)

        def frame(got):
            payload = bytes(got)
            wire.write(struct.pack("!I", len(payload)) + payload)
            wire.flush()

        capture = ScreenCapture()
        capture.start_capture(frame, settings)
        try:
            sys.stdin.buffer.read()
        finally:
            capture.stop_capture()


if __name__ == "__main__":
    _capture()
