"""
Control API for queuing signed commands to Efergy hubs. Runs on its own port
and requires X-Api-Token on every request.

    GET    /api/hubs             hubs seen, with any pending command
    GET    /api/hubs/<mac>
    GET    /api/command/<mac>
    POST   /api/command          {"mac": "...", "command": "PAIR"}
    DELETE /api/command/<mac>
    PUT    /api/hubs/<mac>/mode  {"mode": "E1"}   (prefix returned by get_key)
"""
import hmac
import json
import re
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from hub_commands import SUPPORTED_COMMANDS, mac_from_host
from command_queue import CommandQueue
from database import Database

_MAC_LEN = 12
_MODE_RE = re.compile(r"^[A-Z0-9]{1,4}$")


class ControlHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, server_address, handler_class, command_queue: CommandQueue,
                 database: Database, token: str):
        self.command_queue = command_queue
        self.token = token
        self.database = database
        super().__init__(server_address, handler_class)


class ControlAPIHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: "ControlHTTPServer"

    def log_message(self, *args):
        return

    def _send(self, code: int, payload: dict):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _authorized(self) -> bool:
        provided = self.headers.get("X-Api-Token", "")
        if not self.server.token or not hmac.compare_digest(provided, self.server.token):
            self._send(401, {"error": "unauthorized"})
            return False
        return True

    @staticmethod
    def _normalize_mac(raw: str) -> str | None:
        if not raw:
            return None
        candidate = raw.strip().upper()
        if len(candidate) == _MAC_LEN and all(c in "0123456789ABCDEF" for c in candidate):
            return candidate
        return mac_from_host(raw)

    def do_GET(self):
        if not self._authorized():
            return
        path = urlparse(self.path).path
        q = self.server.command_queue
        if path == "/api/hubs":
            hubs = [{**hub, **q.status(hub["mac"])} for hub in self.server.database.get_hubs()]
            self._send(200, {"hubs": hubs})
            return
        if path.startswith("/api/hubs/"):
            mac = self._normalize_mac(path[len("/api/hubs/"):])
            if not mac:
                self._send(400, {"error": "invalid mac"})
                return
            hub = self.server.database.get_hub(mac)
            if hub is None:
                self._send(404, {"error": "hub not seen"})
                return
            self._send(200, {**hub, **q.status(mac)})
            return
        if path.startswith("/api/command/"):
            mac = self._normalize_mac(path[len("/api/command/"):])
            if not mac:
                self._send(400, {"error": "invalid mac"})
                return
            self._send(200, {"mac": mac, **q.status(mac)})
            return
        self._send(404, {"error": "not found"})

    def do_DELETE(self):
        if not self._authorized():
            return
        path = urlparse(self.path).path
        if path.startswith("/api/command/"):
            mac = self._normalize_mac(path[len("/api/command/"):])
            if not mac:
                self._send(400, {"error": "invalid mac"})
                return
            cancelled = self.server.command_queue.cancel(mac)
            self._send(200, {"mac": mac, "cancelled": cancelled})
            return
        self._send(404, {"error": "not found"})

    def do_PUT(self):
        if not self._authorized():
            return
        parts = urlparse(self.path).path.strip("/").split("/")
        if len(parts) != 4 or parts[:2] != ["api", "hubs"] or parts[3] != "mode":
            self._send(404, {"error": "not found"})
            return
        mac = self._normalize_mac(parts[2])
        if not mac:
            self._send(400, {"error": "invalid mac"})
            return
        data = self._read_json()
        if data is None:
            return
        mode = str(data.get("mode", "")).strip().upper()
        if not _MODE_RE.match(mode):
            self._send(400, {"error": "invalid 'mode'"})
            return
        self.server.database.set_hub_mode(mac, mode)
        logging.info("Control API set key mode %s for hub %s", mode, mac)
        self._send(200, {"mac": mac, "mode": mode})

    def _read_json(self) -> dict | None:
        try:
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length) if length else b""
            data = json.loads(body or b"{}")
        except ValueError:
            data = None
        if not isinstance(data, dict):
            self._send(400, {"error": "invalid json body"})
            return None
        return data

    def do_POST(self):
        if not self._authorized():
            return
        if urlparse(self.path).path != "/api/command":
            self._send(404, {"error": "not found"})
            return
        data = self._read_json()
        if data is None:
            return

        mac = self._normalize_mac(str(data.get("mac", "")))
        command = str(data.get("command", "")).strip().upper()
        if not mac:
            self._send(400, {"error": "missing or invalid 'mac'"})
            return
        if command not in SUPPORTED_COMMANDS:
            self._send(400, {
                "error": "unsupported 'command'",
                "supported": list(SUPPORTED_COMMANDS),
            })
            return

        self.server.command_queue.enqueue(mac, command)
        logging.info("Control API queued %s for hub %s", command, mac)
        self._send(202, {
            "mac": mac,
            "queued": command,
            "note": "delivered on the hub's next request",
        })


def start_control_api(command_queue: CommandQueue, database: Database, host: str, port: int, token: str):
    """Start the control API in a background thread. Returns None if not started."""
    if not token:
        logging.error("HUB_API_ENABLED is set but HUB_API_TOKEN is empty; not starting the control API.")
        return None
    try:
        server = ControlHTTPServer((host, port), ControlAPIHandler, command_queue, database, token)
    except OSError as e:
        logging.error("Failed to start control API on %s:%s: %s", host, port, e)
        return None

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    logging.info("Control API listening on %s:%s", host, port)
    return server
