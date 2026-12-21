"""A stand-in for `/api/agent` that streams a recorded swarm SLOWLY, in front
of the real backend (2026-09-26).

The swarm column shows a research while it runs, and a probe that wants to
see it running needs a stream that takes its time: Playwright's route
fulfilment hands the page a whole body at once, so a recorded turn would be
over before the first paint. This server sits between Vite and the backend:
`POST /api/agent` answers with the events of one recorded scene
(`js/app/src/lib/stagedStreamRecording.json`, what the page is tested with),
one event every `--pace` seconds, framed as the backend frames them; every
other request is forwarded to the backend untouched, cookies included, so
signing in and the rest of the app work as they do.

    python tests/e2e/swarm_stream_stub.py --port 8191 --backend 8140 --scene swarm_turn

and Vite with `MPA_API_TARGET=http://127.0.0.1:8191`. Query string on the
POST body is not read: which scene plays is a start-up argument, and the
question typed in the composer is what the page shows for it.
"""
from __future__ import annotations

import argparse
import http.client
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
RECORDING = REPO_ROOT / "js" / "app" / "src" / "lib" / "stagedStreamRecording.json"

#: Headers that must not be copied between the two hops.
HOP = {"connection", "keep-alive", "transfer-encoding", "content-length",
       "host", "accept-encoding"}


class Stub(BaseHTTPRequestHandler):
    backend_port = 8140
    scene: list[dict] = []
    pace = 0.8
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # quiet, the probe prints
        pass

    # -- the recorded stream ------------------------------------------------------

    def _stream(self) -> None:
        length = int(self.headers.get("content-length") or 0)
        if length:
            self.rfile.read(length)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            for ev in self.scene:
                self.wfile.write(f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode())
                self.wfile.flush()
                time.sleep(self.pace)
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    # -- everything else ----------------------------------------------------------

    def _forward(self) -> None:
        length = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(length) if length else None
        conn = http.client.HTTPConnection("127.0.0.1", self.backend_port, timeout=60)
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        try:
            conn.request(self.command, self.path, body=body, headers=headers)
            res = conn.getresponse()
            payload = res.read()
        except OSError as exc:
            self.send_response(502)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(str(exc).encode())
            return
        self.send_response(res.status)
        for k, v in res.getheaders():
            if k.lower() in HOP:
                continue
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self) -> None:
        if self.path.split("?")[0] == "/api/agent":
            self._stream()
        else:
            self._forward()

    def do_GET(self) -> None:
        self._forward()

    def do_PUT(self) -> None:
        self._forward()

    def do_PATCH(self) -> None:
        self._forward()

    def do_DELETE(self) -> None:
        self._forward()


def load_scene(name: str) -> list[dict]:
    scenes = json.loads(RECORDING.read_text(encoding="utf-8"))["scenes"]
    if name not in scenes:
        raise SystemExit(f"no scene {name!r}; have {sorted(scenes)}")
    return scenes[name]


def serve(port: int, backend: int, scene: str, pace: float) -> ThreadingHTTPServer:
    Stub.backend_port = backend
    Stub.scene = load_scene(scene)
    Stub.pace = pace
    server = ThreadingHTTPServer(("127.0.0.1", port), Stub)
    thread = threading.Thread(target=server.serve_forever, name="swarm-stub", daemon=True)
    thread.start()
    return server


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8191)
    ap.add_argument("--backend", type=int, default=8140)
    ap.add_argument("--scene", default="swarm_turn")
    ap.add_argument("--pace", type=float, default=0.8)
    args = ap.parse_args()
    server = serve(args.port, args.backend, args.scene, args.pace)
    print(f"swarm stream stub on {args.port}: scene {args.scene!r} at {args.pace}s/event, "
          f"forwarding to {args.backend}", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
