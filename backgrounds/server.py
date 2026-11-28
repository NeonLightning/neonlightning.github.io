#!/usr/bin/env python3
"""
Static file server for the image gallery.
Install deps:  pip install waitress
Run:           python serve.py
"""

import os, mimetypes, logging
from wsgiref.util import FileWrapper
from waitress import serve
logging.getLogger('waitress.queue').setLevel(logging.ERROR)
HOST = "0.0.0.0"
PORT = 12345
ROOT = os.path.dirname(os.path.abspath(__file__))


def app(environ, start_response):
    path = environ.get("PATH_INFO", "/")

    # Default to index.html for directory roots
    if path.endswith("/"):
        path += "index.html"

    file_path = os.path.normpath(os.path.join(ROOT, path.lstrip("/")))

    # Block path traversal outside ROOT
    if not file_path.startswith(ROOT):
        start_response("403 Forbidden", [("Content-Type", "text/plain")])
        return [b"403 Forbidden"]

    if not os.path.isfile(file_path):
        start_response("404 Not Found", [("Content-Type", "text/plain")])
        return [b"404 Not Found"]

    mime_type, _ = mimetypes.guess_type(file_path)
    mime_type = mime_type or "application/octet-stream"
    file_size = os.path.getsize(file_path)

    start_response("200 OK", [
        ("Content-Type", mime_type),
        ("Content-Length", str(file_size)),
        ("Cache-Control", "no-cache"),
    ])
    return FileWrapper(open(file_path, "rb"))


if __name__ == "__main__":
    print(f"Serving '{ROOT}' at http://{HOST}:{PORT}")
    print("Press Ctrl+C to stop.")
    serve(app, host=HOST, port=PORT)