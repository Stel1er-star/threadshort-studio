from __future__ import annotations

import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def _find_free_port(start_port: int) -> int:
    for port in range(start_port, start_port + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return start_port


def _is_studio_running(port: int) -> bool:
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/presets", timeout=1.2) as r:
            return r.status == 200
    except Exception:
        return False


if __name__ == "__main__":
    base_port = int(os.getenv("PORT", "8787"))
    want_open = os.getenv("OPEN_BROWSER", "0") == "1" or "--open" in sys.argv
    if _is_studio_running(base_port):
        url = f"http://127.0.0.1:{base_port}"
        print(f"ThreadShort Studio is already running at {url}", flush=True)
        if want_open:
            webbrowser.open(url)
        sys.exit(0)
    chosen_port = _find_free_port(base_port)
    url = f"http://127.0.0.1:{chosen_port}"
    print(f"ThreadShort Studio running at {url}", flush=True)
    if want_open:
        threading.Thread(
            target=lambda: (time.sleep(1.5), webbrowser.open(url)),
            daemon=True,
        ).start()
    uvicorn.run("app.main:app", host="127.0.0.1", port=chosen_port, reload=False)
