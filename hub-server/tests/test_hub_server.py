import pytest
import http.client
import threading
import socket
from unittest.mock import MagicMock
from hub_server import EfergyHTTPServer, FakeEfergyServer

@pytest.fixture
def mock_db():
    db = MagicMock()
    db.get_hub.return_value = None
    return db

@pytest.fixture
def mock_mqtt():
    return MagicMock()

@pytest.fixture
def httpd(mock_db, mock_mqtt):
    """
    Starts the HTTP server in a background thread and ensures clean shutdown.
    """
    server_address = ('127.0.0.1', 0)  # 0 = pick a free port
    httpd = EfergyHTTPServer(server_address, FakeEfergyServer, mock_db, mock_mqtt)
    port = httpd.server_port

    thread = threading.Thread(target=httpd.serve_forever)
    thread.daemon = True
    thread.start()

    # Wait until the server socket is ready
    timeout = 1.0
    while timeout > 0:
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=0.1):
                break
        except ConnectionRefusedError:
            timeout -= 0.1
    else:
        raise RuntimeError("Server failed to start")

    yield httpd

    # Clean shutdown
    httpd.shutdown()
    httpd.server_close()
    thread.join()


@pytest.fixture
def test_server(httpd):
    return ('127.0.0.1', httpd.server_port)


def http_request(host, port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, data
    finally:
        conn.close()


def test_get_key(test_server):
    host, port = test_server
    status, data = http_request(host, port, "GET", "/get_key.html")
    assert status == 200
    assert data == b"TT|a1bCDEFGHa1zZ\n"


def test_get_key_returns_hubs_own_mode(test_server, mock_db):
    mock_db.get_hub.return_value = {"mac": "001EC0A40D39", "mode": "E1"}
    host, port = test_server
    status, data = http_request(host, port, "GET", "/get_key.html",
                                headers={"Host": "39.0d.a4.001ec0.keys.sensornet.info"})
    assert status == 200
    assert data == b"E1|a1bCDEFGHa1zZ\n"
    mock_db.get_hub.assert_called_with("001EC0A40D39")


def test_check_key(test_server):
    host, port = test_server
    status, data = http_request(host, port, "GET", "/check_key.html")
    assert status == 200
    assert data == b"success"


def test_404(test_server):
    host, port = test_server
    status, data = http_request(host, port, "GET", "/unknown")
    assert status == 404


def test_post_h2(test_server, mock_db, mock_mqtt):
    host, port = test_server
    payload = b"741459|1|EFCT|P1,2479.98"
    headers = {"Content-Type": "text/plain", "Content-Length": str(len(payload))}

    status, data = http_request(host, port, "POST", "/h2", body=payload, headers=headers)
    assert status == 200
    assert data == b"success"

    assert mock_db.log_data.called
    assert mock_mqtt.publish_power.called


def test_post_h3_rejects_invalid_power_readings(test_server, mock_db, mock_mqtt):
    host, port = test_server
    payload = b"\r\n".join([
        b"782792|1|EFCT|P1,12761.72|-61",
        b"782792|1|EFCT|P1,2147483647.2147483647|-61",
        b"782792|1|EFCT|P1,2147483647|-61",
        b"782792|1|EFCT|P1,nan|-61",
        b"782792|1|EFCT|P1,inf|-61",
        b"782792|1|EFCT|P1,12285.65|-61",
    ])
    headers = {
        "Content-Type": "application/eh-data",
        "Content-Length": str(len(payload)),
        "X-Version": "3.7.1",
    }

    status, data = http_request(host, port, "POST", "/h3", body=payload, headers=headers)

    assert status == 200
    assert data == b"success"
    assert mock_db.log_data.call_count == 2
    assert [call.args[1] for call in mock_db.log_data.call_args_list] == [12761.72, 12285.65]
    assert mock_mqtt.publish_power.call_count == 2
    assert [call.args[4] for call in mock_mqtt.publish_power.call_args_list] == [12761.72, 12285.65]


def test_post_h3bulk(test_server, mock_db, mock_mqtt):
    host, port = test_server
    payload = bytes.fromhex(
        """
        C7 B3 76 69 2C 16 0D 59 12 0D 7A 16 0D 27 12 0D
        00 00 00 24 00 00 DD F3 36 44 6E 26 00 00 A6 81
        02 45 94 20 00 3B B3 6D 01 45 C1 22 00 3B AC 2E
        36 45 B2 24 00 3B AC EA 34 44 6D 26 00 3B B0 95
        FD 44 E7 20 00 77 6B 1C 02 45 65 22 00 77 60 FF
        """.replace("\n", " ").strip()
    )
    headers = {
        "Content-Type": "application/eh-datalog",
        "Content-Length": str(len(payload)),
        "X-Version": "3.7.1",
    }

    status, data = http_request(host, port, "POST", "/h3bulk", body=payload, headers=headers)
    assert status == 200
    assert data == b"success"

    assert mock_db.log_data.call_count == 7
    first_call = mock_db.log_data.call_args_list[0]
    assert first_call.args[0] == "efergy_h3_857644"
    assert first_call.args[1] == pytest.approx(7286.0)
    assert first_call.args[2] == "3.7.1"
    assert first_call.kwargs["timestamp"] == 1769386951

    assert mock_mqtt.publish_power.call_count == 7


def test_post_recjson_h1(test_server, mock_db, mock_mqtt):
    host, port = test_server
    payload = b'json=AABBCCDDDDDD|694851F9|v1.0.1|{"data":[[610965,"mA","E1",33314,0,0,65535]]}|39ef0bdc14b52df375b79555f059b52f'
    headers = {"Content-Type": "application/x-www-form-urlencoded", "Content-Length": str(len(payload))}

    status, data = http_request(host, port, "POST", "/recjson", body=payload, headers=headers)
    assert status == 200
    assert data == b"success"

    assert mock_db.log_data.called
    assert mock_mqtt.publish_power.called


def test_post_ping(test_server):
    host, port = test_server
    payload = b"123456|789012"
    headers = {"Content-Type": "application/eh-ping", "Content-Length": str(len(payload))}

    status, data = http_request(host, port, "POST", "/any", body=payload, headers=headers)
    assert status == 200
    assert data == b"success"


# --- Signed hub commands (issue #33) ---

REF_HOST = "2A.A9.A5.5410EC.h3.sensornet.info"
REF_MAC = "5410ECA5A92A"
H3_BODY = b"815751|1|EFCT|P1,391.86|-66"


def _h3_headers(body=H3_BODY):
    return {
        "Content-Type": "application/eh-data",
        "Host": REF_HOST,
        "X-TS": "69244940:46",
        "X-Version": "3.7.1",
        "Content-Length": str(len(body)),
    }


def test_no_command_queued_sends_success(test_server):
    host, port = test_server
    status, data = http_request(host, port, "POST", "/h3", body=H3_BODY, headers=_h3_headers())
    assert status == 200
    assert data == b"success"


def test_queued_command_delivered_once(httpd, test_server):
    host, port = test_server
    httpd.command_queue.enqueue(REF_MAC, "PAIR")

    status, data = http_request(host, port, "POST", "/h3", body=H3_BODY, headers=_h3_headers())
    assert status == 200
    assert data.endswith(b"PAIR")
    assert len(data) == 32 + len(b"PAIR")
    assert httpd.command_queue.pending(REF_MAC) is None

    status, data = http_request(host, port, "POST", "/h3", body=H3_BODY, headers=_h3_headers())
    assert data == b"success"


def test_unsupported_queued_command_dropped(httpd, test_server):
    host, port = test_server
    httpd.command_queue.enqueue(REF_MAC, "DESTROY")
    status, data = http_request(host, port, "POST", "/h3", body=H3_BODY, headers=_h3_headers())
    assert status == 200
    assert data == b"success"
    assert httpd.command_queue.pending(REF_MAC) is None


def test_queued_command_not_sent_on_other_paths(httpd, test_server):
    host, port = test_server
    httpd.command_queue.enqueue(REF_MAC, "PAIR")
    status, data = http_request(host, port, "POST", "/recjson", body=b"json=x", headers={
        "Content-Type": "application/x-www-form-urlencoded", "Content-Length": "6", "Host": REF_HOST,
    })
    assert status == 200
    assert data == b"success"
    assert httpd.command_queue.pending(REF_MAC) == "PAIR"


def test_queued_command_delivered_to_h2_ping(httpd, test_server):
    host, port = test_server
    httpd.command_queue.enqueue("001EC0A40D39", "PAIR")
    body = b"741459"
    headers = {
        "Content-Type": "application/eh-ping",
        "Host": "39.0d.a4.001ec0.h2.sensornet.info",
        "X-TS": "6B1695B0",
        "X-Version": "2.3.7",
        "Content-Length": str(len(body)),
    }
    status, data = http_request(host, port, "POST", "/h2", body=body, headers=headers)
    assert status == 200
    assert data.endswith(b"PAIR")
    assert len(data) == 32 + len(b"PAIR")
    assert httpd.command_queue.pending("001EC0A40D39") is None


def test_unpaired_h2_get_ping_returns_success(test_server, mock_db):
    host, port = test_server
    status, data = http_request(host, port, "GET", "/h2", headers={
        "Host": "39.0d.a4.001ec0.h2.sensornet.info",
        "Content-Type": "application/eh-ping",
        "X-Pair": "U",
    })
    assert status == 200
    assert data == b"success"
    assert mock_db.record_hub.call_args.kwargs["pair_state"] == "U"


def test_queued_command_delivered_on_unpaired_get_ping(httpd, test_server):
    host, port = test_server
    httpd.command_queue.enqueue("001EC0A40D39", "REBOOT")
    status, data = http_request(host, port, "GET", "/h2", headers={
        "Host": "39.0d.a4.001ec0.h2.sensornet.info",
        "Content-Type": "application/eh-ping",
        "X-TS": "6B169772",
        "X-Version": "2.3.7",
        "X-Pair": "U",
    })
    assert status == 200
    assert data.endswith(b"REBOOT")
    assert httpd.command_queue.pending("001EC0A40D39") is None


def test_hub_recorded_from_ping(test_server, mock_db):
    host, port = test_server
    http_request(host, port, "GET", "/h2", headers={
        "Host": "39.0d.a4.001ec0.h2.sensornet.info",
        "Content-Type": "application/eh-ping",
        "X-Version": "2.3.7",
        "X-Mode": "E1",
        "X-Pair": "U",
    })
    mock_db.record_hub.assert_called_with(
        "001EC0A40D39", hub_type="h2", firmware_version="2.3.7", mode="E1", pair_state="U",
    )


def test_invalid_mode_not_recorded(test_server, mock_db):
    host, port = test_server
    http_request(host, port, "GET", "/h3", headers={
        "Host": REF_HOST,
        "X-Mode": "E1|bad",
    })
    assert mock_db.record_hub.call_args.kwargs["mode"] is None
    assert mock_db.record_hub.call_args.kwargs["hub_type"] == "h3"
