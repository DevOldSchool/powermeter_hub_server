import json
import socket
import threading

import http.client
from unittest.mock import MagicMock
import pytest

from command_queue import CommandQueue
from control_api import ControlHTTPServer, ControlAPIHandler, start_control_api

TOKEN = "s3cret-token"
REF_MAC = "5410ECA5A92A"


@pytest.fixture
def control_server():
    q = CommandQueue()
    db = MagicMock()
    httpd = ControlHTTPServer(("127.0.0.1", 0), ControlAPIHandler, q, db, TOKEN)
    port = httpd.server_port
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    for _ in range(20):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                break
        except ConnectionRefusedError:
            pass
    yield ("127.0.0.1", port, q, db)
    httpd.shutdown()
    httpd.server_close()
    thread.join()


def _req(host, port, method, path, body=None, token=TOKEN):
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        headers = {}
        if token is not None:
            headers["X-Api-Token"] = token
        if body is not None:
            body = json.dumps(body)
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        parsed = json.loads(data) if data else None
        return resp.status, parsed
    finally:
        conn.close()


def test_requires_token(control_server):
    host, port, _, _ = control_server
    status, _ = _req(host, port, "GET", "/api/hubs", token=None)
    assert status == 401
    status, _ = _req(host, port, "GET", "/api/hubs", token="wrong")
    assert status == 401


def test_queue_command_and_read_back(control_server):
    host, port, q, _ = control_server
    status, body = _req(host, port, "POST", "/api/command",
                        {"mac": REF_MAC, "command": "PAIR"})
    assert status == 202
    assert body["queued"] == "PAIR"
    assert q.pending(REF_MAC) == "PAIR"

    status, body = _req(host, port, "GET", f"/api/command/{REF_MAC}")
    assert status == 200
    assert body["pending"] == "PAIR"


def test_accepts_host_style_mac(control_server):
    host, port, q, _ = control_server
    status, body = _req(host, port, "POST", "/api/command",
                        {"mac": "2A.A9.A5.5410EC.h3.sensornet.info", "command": "REBOOT"})
    assert status == 202
    assert body["mac"] == REF_MAC
    assert q.pending(REF_MAC) == "REBOOT"


def test_rejects_unsupported_command(control_server):
    host, port, q, _ = control_server
    status, body = _req(host, port, "POST", "/api/command",
                        {"mac": REF_MAC, "command": "HEXFILE"})
    assert status == 400
    assert "supported" in body
    assert q.pending(REF_MAC) is None


def test_rejects_bad_mac(control_server):
    host, port, _, _ = control_server
    status, _ = _req(host, port, "POST", "/api/command",
                     {"mac": "nope", "command": "PAIR"})
    assert status == 400


def test_cancel_pending(control_server):
    host, port, q, _ = control_server
    q.enqueue(REF_MAC, "PAIR")
    status, body = _req(host, port, "DELETE", f"/api/command/{REF_MAC}")
    assert status == 200
    assert body["cancelled"] == "PAIR"
    assert q.pending(REF_MAC) is None


def test_start_control_api_refuses_without_token():
    q = CommandQueue()
    assert start_control_api(q, MagicMock(), "127.0.0.1", 59999, "") is None


def test_set_hub_mode(control_server):
    host, port, _, db = control_server
    status, body = _req(host, port, "PUT", f"/api/hubs/{REF_MAC}/mode", {"mode": "e1"})
    assert status == 200
    assert body == {"mac": REF_MAC, "mode": "E1"}
    db.set_hub_mode.assert_called_once_with(REF_MAC, "E1")


def test_set_hub_mode_rejects_bad_value(control_server):
    host, port, _, db = control_server
    status, _ = _req(host, port, "PUT", f"/api/hubs/{REF_MAC}/mode", {"mode": "E1|x"})
    assert status == 400
    assert not db.set_hub_mode.called


def test_hubs_listing_merges_pending_command(control_server):
    host, port, q, db = control_server
    db.get_hubs.return_value = [{"mac": REF_MAC, "firmware_version": "2.3.7", "mode": "E1"}]
    q.enqueue(REF_MAC, "REBOOT")
    status, body = _req(host, port, "GET", "/api/hubs")
    assert status == 200
    assert body["hubs"] == [{
        "mac": REF_MAC, "firmware_version": "2.3.7", "mode": "E1",
        "pending": "REBOOT", "last_delivered": None,
    }]


def test_single_hub_unknown_returns_404(control_server):
    host, port, _, db = control_server
    db.get_hub.return_value = None
    status, _ = _req(host, port, "GET", f"/api/hubs/{REF_MAC}")
    assert status == 404
