"""How the notch and the agent talk: one JSON object per line, over a connection that stays on this computer.

Each side writes its port and a secret to a file only this user can read. The secret is the first line of every
connection, because any program, and any web page, can reach a port on this computer.
"""

import asyncio
import hmac
import json
import logging
import os
import secrets
import socket
import time
from pathlib import Path

from paths import RUN

APP = RUN / "app.json"
AGENT = RUN / "agent.json"

logger = logging.getLogger("GideonIPC")


def connect(address: Path, timeout: float = 1.0) -> socket.socket:
    """Raises OSError if nothing is listening."""
    try:
        where = json.loads(address.read_text())
        port, token = int(where["port"]), where["token"]
    except (ValueError, KeyError, TypeError) as e:
        raise OSError("the address can't be read") from e
    sock = socket.create_connection(("127.0.0.1", port), timeout)
    try:
        sock.sendall(f"{token}\n".encode())
    except OSError:
        sock.close()
        raise
    return sock


def is_running(address: Path) -> bool:
    try:
        connect(address, 0.5).close()
        return True
    except OSError:
        return False


def send(address: Path, message: dict) -> bool:
    try:
        with connect(address) as sock:
            sock.sendall((json.dumps(message) + "\n").encode())
        return True
    except OSError:
        return False


async def serve(address: Path, handle) -> asyncio.Server:
    """Calls `handle(request)` with each request."""
    token = secrets.token_hex(32)

    async def connected(reader, writer):
        try:
            if not hmac.compare_digest((await reader.readline()).strip(), token.encode()):
                return
            while line := await reader.readline():
                handle(json.loads(line))
        except (ValueError, KeyError, TypeError, AttributeError, OSError) as e:
            logger.warning("Ignored a bad request: %r", e)
        finally:
            writer.close()

    server = await asyncio.start_server(connected, "127.0.0.1", 0)
    address.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    new = address.with_suffix(".new")
    new.unlink(missing_ok=True)
    with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
        json.dump({"port": server.sockets[0].getsockname()[1], "token": token}, file)
    new.replace(address)
    return server


class AppConnection:
    """Keeps one connection to the notch open so events arrive in order; reconnects if it restarts."""

    def __init__(self, address: Path = APP):
        self.address = address
        self.sock = None

    def send_event(self, event_type: str, data: dict | None = None) -> bool:
        payload = {"event": event_type, "timestamp": int(time.time() * 1000), **(data or {})}
        raw = (json.dumps(payload) + "\n").encode("utf-8")
        for _ in range(2):
            try:
                self.sock = self.sock or connect(self.address)
                self.sock.sendall(raw)
                return True
            except OSError as e:
                logger.debug("Couldn't reach the notch: %s", e)
                self.close()
        return False

    def close(self):
        if self.sock:
            self.sock.close()
            self.sock = None
