"""python -m vocalfix.app  ->  starts VocalFix on http://127.0.0.1:8770 and opens it in your browser."""
import sys
import threading
import time
import urllib.request
import webbrowser

import uvicorn

PORT = 8770
URL = f"http://127.0.0.1:{PORT}/"


def _already_running():
    try:
        urllib.request.urlopen(URL, timeout=0.5)
        return True
    except Exception:  # noqa: BLE001
        return False


def main():
    if _already_running():
        print(f"VocalFix is already running: {URL}")
        webbrowser.open(URL)
        return
    if "--no-browser" not in sys.argv:
        threading.Thread(target=lambda: (time.sleep(1.5), webbrowser.open(URL)), daemon=True).start()
    print(f"VocalFix: {URL}  (close this window or press Ctrl+C to stop)")
    uvicorn.run("vocalfix.app.server:app", host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
