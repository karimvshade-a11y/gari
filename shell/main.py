"""GARI desktop shell — native window via pywebview, browser fallback.

Usage:  python shell/main.py [repo-path]
"""
from __future__ import annotations
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

URL = "http://127.0.0.1:8471"


def start_server(repo: str | None):
    import uvicorn
    from server.app import app, _load_existing
    if repo:
        _load_existing(str(Path(repo).expanduser().resolve()))
    uvicorn.run(app, host="127.0.0.1", port=8471, log_level="warning")


def main():
    repo = sys.argv[1] if len(sys.argv) > 1 else None
    t = threading.Thread(target=start_server, args=(repo,), daemon=True)
    t.start()
    time.sleep(1.0)
    try:
        import webview  # pywebview
        webview.create_window("GARI Mission Control", URL,
                              width=1280, height=840, background_color="#0B1220")
        webview.start()
    except ImportError:
        print("pywebview not installed (pip install pywebview) — opening browser instead.")
        webbrowser.open(URL)
        t.join()


if __name__ == "__main__":
    main()
