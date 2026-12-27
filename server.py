#!/usr/bin/env python3
"""
Local Transcriber - tiny localhost server that runs Whisper on this Mac.

Serves the static UI (index.html / style.css / app.js) and streams
transcription results to the page as NDJSON, chunk by chunk.

Binds to 127.0.0.1 only: nothing is exposed to the network and no audio
ever leaves this machine.

Run with:  .venv/bin/python server.py [--no-browser] [--port N]
"""

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import wave
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    import mlx_whisper
    import numpy as np
except ImportError as exc:
    print(f"[BŁĄD] Brakuje bibliotek ({exc}).")
    print("Kliknij dwukrotnie setup.command, żeby je zainstalować.")
    sys.exit(1)

APP_DIR = Path(__file__).resolve().parent
# Who launched us? If that process dies (e.g. the Automator app is quit),
# the parent watchdog stops the server instead of letting it go orphan.
PARENT_PID = os.getppid()
MODEL_DIR = APP_DIR / "models" / "medium"
DEFAULT_PORT = 8765

# Length of each transcription chunk. Shorter = more frequent progress
# updates and lower memory; longer = slightly faster overall.
CHUNK_SECONDS = 120

STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/cassette.svg": ("cassette.svg", "image/svg+xml"),
    "/pierogi.svg": ("pierogi.svg", "image/svg+xml"),
}

LANGUAGES = {"auto": None, "en": "en", "pl": "pl"}

# Automator / LaunchServices apps launch without the user's shell PATH, so
# Homebrew's ffmpeg is invisible. Locate it explicitly.
FFMPEG_CANDIDATES = (
    "/opt/homebrew/bin/ffmpeg",  # Homebrew (Apple Silicon)
    "/usr/local/bin/ffmpeg",     # Homebrew (Intel)
    "/opt/local/bin/ffmpeg",     # MacPorts
)


def find_ffmpeg():
    """Return the ffmpeg executable path, or None if it can't be found."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    for path in FFMPEG_CANDIDATES:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


FFMPEG = find_ffmpeg()


def model_ready() -> bool:
    return (MODEL_DIR / "config.json").is_file() and any(
        (MODEL_DIR / name).is_file()
        for name in ("weights.safetensors", "model.safetensors", "weights.npz")
    )


def decode_to_wav(src: Path, dst: Path) -> None:
    """Decode any audio file to 16 kHz mono 16-bit WAV using ffmpeg."""
    if not FFMPEG:
        raise RuntimeError(
            "Brak ffmpeg. W Terminalu wpisz: brew install ffmpeg")
    cmd = [
        FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(src),
        "-vn", "-ac", "1", "-ar", "16000",
        "-c:a", "pcm_s16le", "-f", "wav",
        str(dst),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip()[-300:]
        raise RuntimeError(f"ffmpeg nie zdołał odczytać tego pliku. {detail}")


class Job:
    """State for the single transcription job allowed at a time."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.active = False
        self.cancel = False

    def begin(self) -> bool:
        with self.lock:
            if self.active:
                return False
            self.active = True
            self.cancel = False
            return True

    def end(self) -> None:
        with self.lock:
            self.active = False

    def request_cancel(self) -> None:
        with self.lock:
            if self.active:
                self.cancel = True

    def should_cancel(self) -> bool:
        with self.lock:
            return self.cancel


JOB = Job()

# ------------------------------------------------------------------ auto-stop
# The server puts itself to bed after this many minutes with nothing to do,
# so nothing lingers running in the Dock. Clicking the app starts it again.
# (Override for testing: TRANSCRIBER_IDLE_MINUTES=0.2 python server.py)
IDLE_TIMEOUT = float(os.environ.get("TRANSCRIBER_IDLE_MINUTES", "15")) * 60


class Activity:
    """Thread-safe 'last time anything happened' tracker."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.last = time.time()

    def ping(self) -> None:
        with self.lock:
            self.last = time.time()

    def seconds_idle(self) -> float:
        with self.lock:
            return time.time() - self.last


ACTIVITY = Activity()


class Handler(BaseHTTPRequestHandler):
    # HTTP/1.0: a response without Content-Length is delimited by closing
    # the connection, which is what lets us stream NDJSON lines live.
    protocol_version = "HTTP/1.0"

    # -------------------------------------------------- helpers
    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    def _send_bytes(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, code: int, obj: dict) -> None:
        self._send_bytes(code, (json.dumps(obj) + "\n").encode(),
                         "application/json; charset=utf-8")

    def _send_static(self, fname: str, ctype: str) -> None:
        try:
            body = (APP_DIR / fname).read_bytes()
        except FileNotFoundError:
            self._send_json(404, {"error": "Nie znaleziono pliku."})
            return
        self._send_bytes(200, body, ctype)

    # -------------------------------------------------- GET
    def do_GET(self) -> None:
        ACTIVITY.ping()
        path = urllib.parse.urlparse(self.path).path
        if path in STATIC_FILES:
            fname, ctype = STATIC_FILES[path]
            self._send_static(fname, ctype)
        elif path == "/status":
            self._send_json(200, {
                "ready": model_ready() and FFMPEG is not None,
                "model": "whisper-medium",
                "ffmpeg": FFMPEG is not None,
                "busy": JOB.active,
            })
        else:
            self._send_json(404, {"error": "Nie ma takiego adresu."})

    # -------------------------------------------------- POST
    def do_POST(self) -> None:
        ACTIVITY.ping()
        path = urllib.parse.urlparse(self.path).path
        if path == "/cancel":
            JOB.request_cancel()
            self._send_json(200, {"cancelled": True})
            return
        if path == "/transcribe":
            if not JOB.begin():
                self._send_json(
                    409, {"error": "Po kolei! Już spisuję jedno nagranie. "
                                   "Najpierw anuluj trwającą transkrypcję i spróbuj ponownie."})
                return
            try:
                self._handle_transcribe()
            except (BrokenPipeError, ConnectionResetError):
                # The browser went away (cancel / closed tab): stop the job.
                JOB.request_cancel()
            finally:
                JOB.end()
            return
        self._send_json(404, {"error": "Nie ma takiego adresu."})

    # -------------------------------------------------- streaming transcription
    def _emit(self, obj: dict) -> None:
        self.wfile.write((json.dumps(obj) + "\n").encode())
        self.wfile.flush()

    def _handle_transcribe(self) -> None:
        lang_hdr = self.headers.get("X-Language", "auto") or "auto"
        if lang_hdr not in LANGUAGES:
            self._send_json(400, {"error": f"Nieobsługiwany język: {lang_hdr}"})
            return
        language = LANGUAGES[lang_hdr]

        if not model_ready():
            self._send_json(
                503, {"error": "Brakuje modelu. Kliknij dwukrotnie setup.command, "
                               "a instalator zajmie się resztą."})
            return
        if not FFMPEG:
            self._send_json(
                503, {"error": "Brak ffmpeg. W Terminalu wpisz: "
                               "brew install ffmpeg"})
            return

        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            self._send_json(400, {"error": "Przesłany plik jest pusty."})
            return

        # 200 OK - NDJSON stream, delimited by connection close.
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

        started = time.time()
        try:
            with tempfile.TemporaryDirectory(prefix="transcriber-") as td:
                td = Path(td)
                src = td / "input.bin"

                # Save the uploaded audio.
                remaining = length
                with open(src, "wb") as f:
                    while remaining > 0:
                        block = self.rfile.read(min(1 << 20, remaining))
                        if not block:
                            raise RuntimeError("Przerwano przesyłanie pliku.")
                        f.write(block)
                        remaining -= len(block)

                self._emit({"type": "status", "message": "Rozplątuję dźwięki…"})

                wav = td / "audio.wav"
                decode_to_wav(src, wav)

                with wave.open(str(wav), "rb") as wf:
                    rate, n_frames = wf.getframerate(), wf.getnframes()
                    duration = n_frames / rate
                    if duration < 0.05:
                        raise RuntimeError("W tym pliku nie ma nagrania.")

                    total = max(1, math.ceil(duration / CHUNK_SECONDS))
                    self._emit({"type": "start",
                                "duration": duration,
                                "total": total})

                    chunk_frames = CHUNK_SECONDS * rate
                    chunk_times = []
                    for i in range(total):
                        ACTIVITY.ping()
                        if JOB.should_cancel():
                            self._emit({"type": "cancelled"})
                            return
                        if i == 0:
                            self._emit({"type": "status",
                                        "message": "Budzę Whisper… Ma mocny sen."})
                        t0 = time.time()

                        wf.setpos(i * chunk_frames)
                        n = min(chunk_frames, n_frames - i * chunk_frames)
                        raw = wf.readframes(n)
                        audio = (np.frombuffer(raw, dtype="<i2")
                                 .astype(np.float32) / 32768.0)

                        result = mlx_whisper.transcribe(
                            audio,
                            path_or_hf_repo=str(MODEL_DIR),
                            language=language,
                            condition_on_previous_text=False,
                        )
                        text = result.get("text", "").strip()
                        chunk_times.append(time.time() - t0)

                        self._emit({"type": "chunk", "index": i,
                                    "start": i * CHUNK_SECONDS, "text": text})

                        # ETA from chunks after the first (the first one
                        # includes one-time model loading).
                        recent = (chunk_times[1:] if len(chunk_times) > 1
                                  else chunk_times)
                        left = total - i - 1
                        eta = (sum(recent) / len(recent)) * left if left > 0 else 0
                        self._emit({"type": "progress", "done": i + 1,
                                    "total": total,
                                    "elapsed": time.time() - started,
                                    "eta": eta})

                self._emit({"type": "done",
                            "elapsed": time.time() - started,
                            "duration": duration})
        except (BrokenPipeError, ConnectionResetError):
            raise
        except Exception as exc:  # turn any failure into a UI error
            try:
                self._emit({"type": "error", "message": str(exc)})
            except Exception:
                pass


def idle_watchdog(httpd: ThreadingHTTPServer) -> None:
    """Stop the server when it has been idle long enough."""
    check_every = min(30, max(5, IDLE_TIMEOUT / 4))
    while True:
        time.sleep(check_every)
        if JOB.active:
            continue  # a transcription is running - stay awake
        if ACTIVITY.seconds_idle() >= IDLE_TIMEOUT:
            print(f"Od {IDLE_TIMEOUT / 60:.0f} min cisza, więc pora na drzemkę. "
                  "Kliknij ikonę aplikacji, żeby mnie obudzić.")
            httpd.shutdown()
            return


def try_self_update() -> bool:
    """Pull the latest code from git, if possible. Never fatal, never slow.

    Runs before the server starts, so edits pushed to GitHub arrive here
    automatically on the next launch. Offline or not a git checkout?
    Silently keeps the current version.

    Returns True if new code was pulled (caller should restart itself).
    """
    if not (APP_DIR / ".git").is_dir():
        return False  # not a git checkout - nothing to do
    try:
        proc = subprocess.run(
            ["git", "pull", "--ff-only"],
            cwd=str(APP_DIR), capture_output=True, text=True, timeout=15,
        )
    except FileNotFoundError:
        return False  # git not installed
    except subprocess.TimeoutExpired:
        print("Aktualizacja: minął czas oczekiwania. Zostaję przy obecnej wersji.")
        return False
    if proc.returncode != 0:
        print("Aktualizacja: pobieranie się nie udało. Zostaję przy obecnej wersji.")
        return False
    return "Already up to date" not in (proc.stdout or "")


def parent_watchdog(httpd: ThreadingHTTPServer) -> None:
    """Stop the server when its launching process goes away.

    Automator apps orphan their child processes on quit: without this,
    quitting the Dock app leaves the server running forever - a zombie
    holding the port and serving stale code.
    """
    if PARENT_PID == 1:
        return  # already detached at startup (daemon-style) - nothing to watch
    while True:
        time.sleep(2)
        if os.getppid() != PARENT_PID:
            print("Zamknieto aplikacje - zatrzymuje serwer.")
            httpd.shutdown()
            return


def main() -> None:
    # Make startup messages land in server.log immediately (stdout is
    # block-buffered when redirected to a file).
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass

    port = DEFAULT_PORT
    no_browser = "--no-browser" in sys.argv
    if "--port" in sys.argv:
        try:
            port = int(sys.argv[sys.argv.index("--port") + 1])
        except (IndexError, ValueError):
            pass

    if "--no-update" not in sys.argv and try_self_update():
        # New code just landed: restart so THIS launch runs the new version
        # (the running process still holds the old code in memory).
        print("Aktualizacja pobrana. Uruchamiam nową wersję…")
        os.execv(sys.executable,
                 [sys.executable, os.path.abspath(__file__)]
                 + sys.argv[1:] + ["--no-update"])

    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError:
        print(f"Port {port} jest już zajęty.")
        print("Program pewnie już działa. Sprawdź karty przeglądarki")
        print("albo najpierw zamknij poprzednie okno Terminala.")
        sys.exit(1)

    url = f"http://127.0.0.1:{port}"
    print("Transkrypcje Ireny")
    print(f"  adres:        {url}")
    print(f"  model:        {'whisper-medium (gotowy)' if model_ready() else 'brak; uruchom setup.command'}")
    print(f"  ffmpeg:       {FFMPEG or 'brak; wpisz: brew install ffmpeg'}")
    print("  ciekawostka:  Martin to najlepszy syn")
    print(f"  drzemka:      po {IDLE_TIMEOUT / 60:.0f} min bezczynności")
    print("  Aby zakończyć, naciśnij Ctrl+C albo zamknij to okno.")
    print()

    if not no_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    watchdog = threading.Thread(target=idle_watchdog, args=(httpd,),
                                 daemon=True)
    watchdog.start()
    threading.Thread(target=parent_watchdog, args=(httpd,),
                     daemon=True).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        print("Koniec pracy. Kliknij ikonę aplikacji, kiedy zechcesz wrócić.")


if __name__ == "__main__":
    main()
