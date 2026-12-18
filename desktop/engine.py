"""Run the bundled HTTP engine on an OS-assigned loopback port."""

import socket
import sys
import threading
from pathlib import Path


def main():
    sys.dont_write_bytecode = True
    resources = Path(__file__).resolve().parent
    sys.path.insert(0, str(resources / "workspace"))
    import uvicorn
    from vocalfix.app.server import app

    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=5))

    def stop_when_window_process_exits():
        sys.stdin.buffer.read()
        server.should_exit = True

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        Path(sys.argv[1]).write_text(f"http://127.0.0.1:{port}/", encoding="utf-8")
        threading.Thread(target=stop_when_window_process_exits, daemon=True).start()
        server.run(sockets=[listener])


if __name__ == "__main__":
    main()
