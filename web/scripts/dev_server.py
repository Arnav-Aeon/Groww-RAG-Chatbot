"""Local dev server for the Vercel app: static files + /api/* on one origin.

    .\\.venv\\Scripts\\python.exe web\\scripts\\dev_server.py

Serves ``web/public`` at http://127.0.0.1:8600 and routes ``/api/*`` to the same
WSGI app Vercel runs. Loads the project ``.env`` so ``GROQ_API_KEY`` works
locally; the deployed function reads Vercel environment variables instead.
"""

from __future__ import annotations

import mimetypes
import sys
from pathlib import Path
from socketserver import ThreadingMixIn
from urllib.parse import unquote
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "web" / "api"))

load_dotenv(PROJECT_ROOT / ".env", override=False)

import index as api  # noqa: E402

PUBLIC = (PROJECT_ROOT / "web" / "public").resolve()
PORT = 8600


def _static(path: str):
    relative = unquote(path).lstrip("/")
    target = (PUBLIC / ("index.html" if relative in ("", ".") else relative)).resolve()
    if target != PUBLIC and PUBLIC not in target.parents:
        return None
    if not target.is_file():
        return None
    return target


def app(environ, start_response):
    path = str(environ.get("PATH_INFO") or "/")

    if path == "/api" or path.startswith("/api/"):
        return api.app(environ, start_response)

    target = _static(path)
    if target is None:
        start_response("404 Not Found", [("Content-Type", "text/plain; charset=utf-8")])
        return [b"not found"]

    data = target.read_bytes()
    content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
    if content_type.startswith("text/") or content_type in {"application/javascript"}:
        content_type += "; charset=utf-8"
    start_response(
        "200 OK",
        [("Content-Type", content_type), ("Content-Length", str(len(data)))],
    )
    return [data]


class QuietHandler(WSGIRequestHandler):
    def log_message(self, format, *args):  # noqa: A002 - stdlib signature
        if "/api/" in self.path:
            super().log_message(format, *args)


class ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


def main() -> int:
    httpd = make_server(
        "127.0.0.1",
        PORT,
        app,
        server_class=ThreadingWSGIServer,
        handler_class=QuietHandler,
    )
    print(f"serving http://127.0.0.1:{PORT}  (api + static)", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
