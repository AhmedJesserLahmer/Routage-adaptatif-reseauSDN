#!/usr/bin/env python3
"""Reçoit les images du screencast Chrome (CDP) envoyées par les segments Playwright et les écrit
dans video/work/<segment>/fNNNNN_<horodatage ms>.jpg (format attendu par make_video.sh).

Le bac à sable de l'outil Playwright MCP n'a pas accès au système de fichiers : chaque image
(JPEG en base64) est envoyée par POST http://127.0.0.1:8099/frame?seg=<nom>&i=<n>&t=<ms>.
Usage : python3 video/frame_server.py   (écoute 127.0.0.1:8099)
"""
import base64
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

WORK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "work")


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        q = parse_qs(urlparse(self.path).query)
        seg = q.get("seg", [""])[0]
        if not re.fullmatch(r"[0-9A-Za-z_]+", seg):
            self.send_response(400)
            self.end_headers()
            return
        i, t = int(q["i"][0]), int(q["t"][0])
        data = base64.b64decode(self.rfile.read(int(self.headers["Content-Length"])))
        d = os.path.join(WORK, seg)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "f%05d_%d.jpg" % (i, t)), "wb") as fh:
            fh.write(data)
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 8099), Handler).serve_forever()
