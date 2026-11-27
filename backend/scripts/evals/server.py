"""为真实评测启动隔离的本地后端。"""

import asyncio
import json
import socket
import sys
from contextlib import suppress
from pathlib import Path

import uvicorn

from app.main import create_app


async def serve(strategy: str, ready: Path, stop: Path) -> None:
    mode = None if strategy == "mem0" else strategy
    app = create_app(eval_history_mode=mode)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, access_log=False))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            while not server.started and not serving.done():
                await asyncio.sleep(0.05)
            if server.started:
                port = listener.getsockname()[1]
                ready.write_text(json.dumps({"port": port}), encoding="utf-8")
            while not stop.exists() and not serving.done():
                await asyncio.sleep(0.1)
        finally:
            server.should_exit = True
            with suppress(asyncio.CancelledError):
                await serving


if __name__ == "__main__":
    asyncio.run(serve(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])))
