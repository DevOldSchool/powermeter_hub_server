from command_queue import CommandQueue


def test_mark_delivered_is_one_shot():
    q = CommandQueue()
    assert q.pending("AABBCCDDEEFF") is None
    q.enqueue("AABBCCDDEEFF", "pair")  # stored upper-cased
    assert q.pending("AABBCCDDEEFF") == "PAIR"
    assert q.mark_delivered("AABBCCDDEEFF") == "PAIR"
    assert q.pending("AABBCCDDEEFF") is None
    assert q.mark_delivered("AABBCCDDEEFF") is None


def test_enqueue_replaces_undelivered_command():
    q = CommandQueue()
    q.enqueue("MAC", "PAIR")
    q.enqueue("MAC", "REBOOT")
    assert q.pending("MAC") == "REBOOT"


def test_cancel_removes_pending():
    q = CommandQueue()
    q.enqueue("MAC", "PAIR")
    assert q.cancel("MAC") == "PAIR"
    assert q.pending("MAC") is None
    assert q.cancel("MAC") is None


def test_mark_delivered_records_last_delivered():
    q = CommandQueue()
    q.enqueue("MAC", "PAIR")
    q.mark_delivered("MAC")
    status = q.status("MAC")
    assert status["pending"] is None
    assert status["last_delivered"]["command"] == "PAIR"

