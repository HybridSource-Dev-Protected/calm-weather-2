#!/usr/bin/env python3
"""
scripts/dev_preview_proxy.py — review a preview UI bundle against LIVE data
without restarting or rebuilding the production containers.

Serves the files in a local design-preview* directory at /preview2 (and
/preview) and proxies every other request (the /api/... data endpoints,
/static/..., radar tiles) to the running stack. The app container mounts the
repo, so Python route changes need a restart to take effect — but the UI
bundle itself is plain files, and this proxy lets you iterate on it (and on the
new blueprint routes) from the working tree, on a throwaway port.

    python scripts/dev_preview_proxy.py                  # v2 bundle, port 8790, upstream https://localhost
    python scripts/dev_preview_proxy.py --dir design-preview --port 8791
    python scripts/dev_preview_proxy.py --upstream https://calmweather.io

Then open http://localhost:8790/preview2 (or /preview, / — all serve the bundle).
"""

import argparse
import http.server
import mimetypes
import os
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path

HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "content-encoding",
}


def make_handler(bundle_dir: Path, upstream: str, insecure: bool):
    index_html = bundle_dir / "index.html"
    js_dir = bundle_dir / "js"
    ssl_ctx = ssl._create_unverified_context() if insecure else None

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # quieter log: method path status
            sys.stderr.write("%s %s\n" % (self.command, fmt % args))

        # ── local bundle ────────────────────────────────────────────────────
        def _serve_file(self, path: Path, ctype: str | None = None):
            data = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype or mimetypes.guess_type(str(path))[0] or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def _try_local(self) -> bool:
            path = self.path.split("?", 1)[0]
            for prefix in ("/preview2", "/preview"):
                if path in (prefix, prefix + "/"):
                    self._serve_file(index_html, "text/html; charset=utf-8")
                    return True
                if path.startswith(prefix + "/js/"):
                    rel = path[len(prefix) + 4:]
                    target = (js_dir / rel).resolve()
                    if str(target).startswith(str(js_dir.resolve())) and target.is_file():
                        self._serve_file(target, "application/javascript; charset=utf-8")
                        return True
            if path == "/":
                self._serve_file(index_html, "text/html; charset=utf-8")
                return True
            return False

        # ── proxy ───────────────────────────────────────────────────────────
        def _proxy(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else None
            req = urllib.request.Request(upstream + self.path, data=body, method=self.command)
            for k, v in self.headers.items():
                if k.lower() in HOP_BY_HOP or k.lower() == "host":
                    continue
                req.add_header(k, v)
            req.add_header("Accept-Encoding", "identity")
            try:
                with urllib.request.urlopen(req, timeout=60, context=ssl_ctx) as r:
                    data = r.read()
                    self.send_response(r.status)
                    for k, v in r.headers.items():
                        if k.lower() in HOP_BY_HOP or k.lower() == "content-length":
                            continue
                        self.send_header(k, v)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    if self.command != "HEAD":
                        self.wfile.write(data)
            except urllib.error.HTTPError as e:
                data = e.read()
                self.send_response(e.code)
                for k, v in e.headers.items():
                    if k.lower() in HOP_BY_HOP or k.lower() == "content-length":
                        continue
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)
            except Exception as e:  # upstream down
                msg = f"upstream error: {e}".encode()
                self.send_response(502)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(msg)))
                self.end_headers()
                self.wfile.write(msg)

        def do_GET(self):
            if not self._try_local():
                self._proxy()

        def do_HEAD(self):
            if not self._try_local():
                self._proxy()

        def do_POST(self):
            self._proxy()

        def do_PUT(self):
            self._proxy()

        def do_DELETE(self):
            self._proxy()

    return Handler


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", default="design-preview-v2", help="bundle directory (default: design-preview-v2)")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--upstream", default="https://localhost", help="running CALM stack to proxy data calls to (nginx redirects :80 → https)")
    ap.add_argument("--insecure", action="store_true", default=True, help="skip TLS verification (self-signed local cert); default on")
    args = ap.parse_args()

    root = Path(__file__).resolve().parent.parent
    bundle = (root / args.dir).resolve()
    if not (bundle / "index.html").exists():
        sys.exit(f"no index.html under {bundle}")
    upstream = args.upstream.rstrip("/")
    print(f"serving {bundle} at http://localhost:{args.port}/preview2  (data -> {upstream})", flush=True)
    server = http.server.ThreadingHTTPServer(("0.0.0.0", args.port), make_handler(bundle, upstream, args.insecure))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
