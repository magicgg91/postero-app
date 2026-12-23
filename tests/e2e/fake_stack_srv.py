"""Fausse pile du parcours e2e : tests/fake_stack.py servi en HTTP, Seerr (5055), Prowlarr (9696) et Transmission
(9091), clé « k ». Radarr reste le faux Emby (fake_emby.py) : ses titres sont ceux de la médiathèque."""
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.fake_stack import Stack  # noqa: E402

S = Stack()
PORTS = {5055: "seerr", 9696: "prowlarr", 9091: "transmission"}


def make(host: str, port: int):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def go(self):
            n = int(self.headers.get("Content-Length") or 0)
            req = httpx.Request(self.command, f"http://{host}:{port}{self.path}", headers=dict(self.headers),
                                content=self.rfile.read(n) if n else b"")
            r = S.handle(req)
            self.send_response(r.status_code)
            for k, v in r.headers.items():
                if k.lower() not in ("content-length", "transfer-encoding"):
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(r.content)))
            self.end_headers()
            self.wfile.write(r.content)

        do_GET = do_POST = do_PUT = do_DELETE = go
    return H


for port, host in PORTS.items():
    srv = ThreadingHTTPServer(("127.0.0.1", port), make(host, port))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
threading.Event().wait()
