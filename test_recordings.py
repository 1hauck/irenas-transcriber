"""Loopback recordings API tests. Run: python3 -B -m unittest -v test_recordings"""

import http.client
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types
import unittest


TEXT = "Synthetic test transcript."


def serve():
    # HOME and cwd are already isolated before importing any backend code.
    whisper = types.ModuleType("mlx_whisper")

    def transcribe(audio, **kwargs):
        if not 15500 <= audio.size <= 16500:
            raise ValueError("Expected one second of decoded mono PCM")
        return {"text": TEXT}

    whisper.transcribe = transcribe
    sys.modules["mlx_whisper"] = whisper
    import server

    server.model_ready = lambda: True
    with server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler) as httpd:
        print(httpd.server_port, flush=True)
        httpd.serve_forever()


class RecordingAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.audio = subprocess.check_output([
            shutil.which("ffmpeg") or "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi",
            "-i", "anullsrc=r=48000:cl=mono", "-t", "1", "-c:a", "libopus",
            "-f", "webm", "pipe:1",
        ], timeout=15)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = self.home / "Documents" / "Irena"
        self.start()

    def start(self):
        numpy_path = Path(importlib.util.find_spec("numpy").origin).parent.parent
        proc = subprocess.Popen(
            [sys.executable, "-B", str(Path(__file__).resolve()), "--serve"],
            cwd=self.home, env={"HOME": str(self.home), "TMPDIR": str(self.home),
                                "PATH": os.environ["PATH"], "PYTHONPATH": str(numpy_path)},
            stdout=subprocess.PIPE, text=True,
        )

        def stop():
            proc.kill()
            proc.wait(timeout=5)
            proc.stdout.close()

        self.stop = stop
        self.addCleanup(stop)
        self.port = int(proc.stdout.readline())

    def request(self, method, path, body=None, *, origin=None, expect=range(200, 300)):
        headers = {"Origin": origin or f"http://127.0.0.1:{self.port}"}
        if isinstance(body, dict):
            headers["Content-Type"] = "application/json"
            body = json.dumps(body).encode()
        elif body is not None:
            headers["Content-Type"] = "audio/webm;codecs=opus"
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body, headers)
            resp = conn.getresponse()
            data = resp.read()
            self.assertIn(resp.status, expect, (method, path, data[:300]))
            return resp.headers.get_content_type(), data
        finally:
            conn.close()

    def pending(self):
        return json.loads(self.request("GET", "/recordings")[1])["pending"]

    def create(self):
        self.id = json.loads(self.request("POST", "/recordings")[1])["id"]
        self.assertRegex(self.id, r"^Irena-\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d-[0-9a-f]{8}$")
        self.path = "/recordings/" + self.id

    def chunk(self, seq, data, **kwargs):
        self.request("POST", f"{self.path}/chunk?seq={seq}", data, **kwargs)

    def test_recovery_playback_and_transcription(self):
        self.assertEqual(self.pending(), [])
        self.create()
        cut = len(self.audio) // 3
        for seq, part in enumerate((self.audio[:cut], self.audio[cut:2*cut], self.audio[2*cut:])):
            self.chunk(seq, part)
        self.stop()  # No finish or graceful server shutdown.
        self.start()
        self.assertIn(self.id, [item["id"] for item in self.pending()])
        draft = self.root / ".drafts" / self.id
        self.assertEqual(b"".join((draft / str(i)).read_bytes() for i in range(3)), self.audio)
        name = json.loads(self.request("POST", self.path + "/finish")[1])["name"]
        self.assertEqual(name, self.id + ".mp3")
        self.stop()
        self.start()
        self.assertEqual([(r["id"], r["name"]) for r in self.pending()],
                         [(self.id, name)])
        mime, playback = self.request("GET", self.path + "/audio")
        self.assertEqual(mime, "audio/mpeg")
        self.assertEqual(playback, (self.root / name).read_bytes())
        mime, stream = self.request("POST", self.path + "/transcribe")
        self.assertEqual(mime, "application/x-ndjson")
        events = [json.loads(line) for line in stream.splitlines()]
        self.assertEqual(events[-1]["type"], "done", events)
        self.assertEqual([e["text"] for e in events if e["type"] == "chunk"], [TEXT])
        transcripts = list(self.home.rglob("*.txt"))
        self.assertEqual(len(transcripts), 1, transcripts)
        self.assertIn(TEXT, transcripts[0].read_text(encoding="utf-8"))
        self.assertEqual(self.pending(), [])

    def test_out_of_order(self):
        self.create()
        self.chunk(1, b"not the first slice", expect=(409,))
        self.chunk(0, self.audio)
        self.assertFalse((self.root / ".drafts" / self.id / "1").exists())
        self.request("POST", self.path + "/finish")

    def test_invalid_id(self):
        for value in ("", "bad/id", "z" * 32, "a" * 33):
            with self.subTest(value=value):
                self.request("POST", f"/recordings/{value}/chunk?seq=0", self.audio, expect=(404,))
        self.assertEqual(self.pending(), [])

    def test_foreign_origin(self):
        denied = {"origin": "https://foreign.invalid", "expect": (403,)}
        self.request("POST", "/recordings", **denied)
        self.create()
        self.chunk(0, b"must not persist", **denied)
        self.chunk(0, self.audio)
        self.request("POST", self.path + "/finish")
        self.request("GET", self.path + "/audio", **denied)
        self.assertTrue(self.request("GET", self.path + "/audio")[1])


if __name__ == "__main__":
    if sys.argv[1:] == ["--serve"]:
        serve()
    else:
        unittest.main()
