"""Sends events to the Gideon app over its Unix socket, one JSON object per line."""

import json
import logging
import socket
import time

APP_SOCKET = "/tmp/gideon.sock"
AGENT_SOCKET = "/tmp/gideon_agent.sock"

logger = logging.getLogger("GideonIPC")


class AppConnection:
    """Keeps one connection open so events arrive in order; reconnects if the app restarts."""

    def __init__(self, socket_path: str = APP_SOCKET):
        self.socket_path = socket_path
        self.sock = None

    def send_event(self, event_type: str, data: dict | None = None) -> bool:
        payload = {"event": event_type, "timestamp": int(time.time() * 1000), **(data or {})}
        raw = (json.dumps(payload) + "\n").encode("utf-8")
        for _ in range(2):
            try:
                if self.sock is None:
                    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    sock.settimeout(1.0)
                    sock.connect(self.socket_path)
                    self.sock = sock
                self.sock.sendall(raw)
                return True
            except OSError as e:
                logger.debug("Couldn't reach the app at %s: %s", self.socket_path, e)
                self.close()
        return False

    def close(self):
        if self.sock:
            self.sock.close()
            self.sock = None
