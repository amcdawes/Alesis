import io
import json
import queue
import threading

import pytest

from alesis_qs6 import QS6Connection
from alesis_qs6.service import LiveEditorService, serve
from qs6.protocol import pack


IDENTITY = bytes.fromhex("f0 7e 7f 06 02 00 00 0e 0e 00 03 00 30 32 30 30 f7")


class Device:
    def __init__(self):
        self.pending = []
        self.sent = []
        self.raw = bytearray(350)
        self.raw[21] = 76
        self.raw[77:81] = bytes([172, 24, 3, 66])
        self.fail_readback = False

    def open(self, input_name, output_name):
        pass

    def close(self):
        pass

    def send(self, message):
        self.sent.append(message)
        if message == bytes.fromhex("f0 7e 7f 06 01 f7"):
            self.pending.append(IDENTITY)
        elif message[5] == 3:
            if not self.fail_readback:
                self.pending.append(bytes.fromhex("f0 00 00 0e 0e 02 00")
                                    + pack(self.raw) + b"\xf7")
        elif message[5] == 16:
            start = {
                (0x44, 0): 89,
                (0x4e, 0): 540,
                (0x4e, 2): 547,
                (0x4e, 4): 554,
                (0x4e, 6): 561,
            }[(message[6], message[8])]
            shift = 10 * 8 + start
            bits = int.from_bytes(self.raw, "little")
            bits = (bits & ~(0x7f << shift)) | (message[-2] << shift)
            self.raw[:] = bits.to_bytes(len(self.raw), "little")

    def receive(self, timeout):
        return self.pending.pop(0) if self.pending else None


@pytest.fixture
def device_service(monkeypatch):
    device = Device()
    open_connection = QS6Connection.open
    monkeypatch.setattr("alesis_qs6.service.list_input_ports", lambda: ["input"])
    monkeypatch.setattr("alesis_qs6.service.list_output_ports", lambda: ["output"])
    monkeypatch.setattr("alesis_qs6.service.QS6Connection.open",
                        lambda input_name, output_name: open_connection(
                            input_name, output_name, transport=device))
    return device, LiveEditorService()


def test_connect_and_live_edits_use_existing_api(device_service):
    device, service = device_service
    assert service.ports() == {"inputs": ["input"], "outputs": ["output"]}
    assert service.connect(input_name="input", output_name="output")["revision"] == "0200"
    assert [message[5] for message in device.sent] == [0xF7]
    with pytest.raises(ValueError):
        service.enter_live(approved=True, program_mode=False)
    values = service.enter_live(approved=True, program_mode=True)
    assert values["values"]["Filter Cutoff"] == 38
    service.change(name="Filter Cutoff", value=20)
    service.change(name="Filter Cutoff", value=64)
    service.change(name="Amp Attack", value=45)
    service.flush()
    edits = [message for message in device.sent if message[5] == 16]
    assert len(edits) == 2
    assert edits[0][-2] == 64
    assert edits[1][-2] == 45
    assert len([message for message in device.sent if message[5] == 3]) == 1
    result = service.refresh()
    assert result["values"]["Filter Cutoff"] == 64
    assert result["values"]["Amp Attack"] == 45
    assert len([message for message in device.sent if message[5] == 3]) == 2
    service.leave_live()
    service.disconnect()
    assert service.status()["connected"] is False


def test_refresh_failure_is_reported_and_further_edits_blocked(device_service):
    device, service = device_service
    service.connect(input_name="input", output_name="output")
    service.enter_live(approved=True, program_mode=True)
    service.change(name="Filter Cutoff", value=64)
    device.fail_readback = True
    service.flush()
    with pytest.raises(Exception, match="Timed out"):
        service.refresh()
    assert service.status()["uncertain"] is True
    with pytest.raises(RuntimeError):
        service.change(name="Filter Cutoff", value=20)
    service.disconnect()


def test_refresh_requires_pending_edits_to_be_flushed(device_service):
    device, service = device_service
    service.connect(input_name="input", output_name="output")
    service.enter_live(approved=True, program_mode=True)
    service.change(name="Filter Cutoff", value=64)
    with pytest.raises(RuntimeError, match="pending"):
        service.refresh()
    assert len([message for message in device.sent if message[5] == 3]) == 1
    service.flush()
    assert service.refresh()["values"]["Filter Cutoff"] == 64
    service.disconnect()


@pytest.mark.parametrize(("name", "function", "pot"), [
    ("Filter Cutoff", 0x44, 0),
    ("Amp Attack", 0x4e, 0),
    ("Amp Decay", 0x4e, 2),
    ("Amp Sustain", 0x4e, 4),
    ("Amp Release", 0x4e, 6),
])
def test_each_control_sends_without_readback_and_refreshes(device_service, name, function, pot):
    device, service = device_service
    service.connect(input_name="input", output_name="output")
    service.enter_live(approved=True, program_mode=True)
    service.change(name=name, value=64)
    service.flush()
    assert device.sent[-1][5:9] == bytes((0x10, function, 0, pot))
    assert len([message for message in device.sent if message[5] == 3]) == 1
    assert service.refresh()["values"][name] == 64
    service.disconnect()


def test_refresh_reads_external_changes(device_service):
    device, service = device_service
    service.connect(input_name="input", output_name="output")
    service.enter_live(approved=True, program_mode=True)
    device.raw[21] = 100
    assert service.refresh()["values"]["Filter Cutoff"] == 50
    service.disconnect()


def test_protocol_refresh_returns_synth_values(device_service):
    _, service = device_service
    requests = [
        {"id": 1, "method": "connect", "params": {"input_name": "input", "output_name": "output"}},
        {"id": 2, "method": "enter_live", "params": {"approved": True, "program_mode": True}},
        {"id": 3, "method": "refresh"},
    ]
    incoming = io.StringIO("\n".join(json.dumps(request) for request in requests) + "\n")
    outgoing = io.StringIO()
    serve(incoming, outgoing, service)
    responses = [json.loads(line) for line in outgoing.getvalue().splitlines()]
    assert all(response["ok"] for response in responses)
    assert responses[2]["result"]["values"]["Filter Cutoff"] == 38


def test_failed_send_reports_uncertainty(device_service):
    device, service = device_service
    service.connect(input_name="input", output_name="output")
    service.enter_live(approved=True, program_mode=True)
    original_send = device.send

    def failed_send(message):
        if message[5] == 16:
            raise OSError("MIDI send failed")
        original_send(message)

    device.send = failed_send
    service.change(name="Amp Release", value=64)
    with pytest.raises(OSError, match="MIDI send failed"):
        service.flush()
    assert service.status()["uncertain"] is True
    service.disconnect()


def test_protocol_reports_invalid_requests_and_cleans_up(device_service):
    _, service = device_service
    requests = [
        {"id": 1, "method": "ports"},
        {"id": 2, "method": "connect", "params": {"input_name": "input", "output_name": "output"}},
        {"id": 3, "method": "enter_live", "params": {"approved": True, "program_mode": False}},
        {"id": 4, "method": "unknown"},
    ]
    incoming = io.StringIO("\n".join(json.dumps(request) for request in requests) + "\n")
    outgoing = io.StringIO()
    serve(incoming, outgoing, service)
    responses = [json.loads(line) for line in outgoing.getvalue().splitlines()]
    assert [item["id"] for item in responses] == [1, 2, 3, 4]
    assert responses[0]["result"]["inputs"] == ["input"]
    assert responses[1]["result"]["model"] == "QS6"
    assert responses[2]["error"]["type"] == "ValueError"
    assert responses[3]["error"]["type"] == "ValueError"
    assert service.status()["connected"] is False


def test_protocol_rejects_malformed_json_and_invalid_params(device_service):
    _, service = device_service
    incoming = io.StringIO('not json\n{"id":5,"method":"status","params":[]}\n')
    outgoing = io.StringIO()
    serve(incoming, outgoing, service)
    responses = [json.loads(line) for line in outgoing.getvalue().splitlines()]
    assert responses[0]["id"] is None
    assert responses[0]["error"]["type"] == "JSONDecodeError"
    assert responses[1]["id"] == 5
    assert responses[1]["error"]["message"] == "Request params must be an object"


def test_protocol_leave_is_processed_while_flush_waits(device_service):
    device, service = device_service
    inputs, outputs = queue.Queue(), queue.Queue()
    started, release = threading.Event(), threading.Event()
    original_send = device.send

    def blocking_send(message):
        original_send(message)
        if message[5] == 16:
            started.set()
            if not release.wait(5):
                raise TimeoutError("test timed out")

    class Input:
        def __iter__(self):
            return iter(inputs.get, None)

    class Output:
        def write(self, text):
            outputs.put(json.loads(text))

        def flush(self):
            pass

    def request(number, method, params=None):
        inputs.put(json.dumps({"id": number, "method": method, "params": params or {}}))

    device.send = blocking_send
    server = threading.Thread(target=serve, args=(Input(), Output(), service))
    server.start()
    try:
        request(1, "connect", {"input_name": "input", "output_name": "output"})
        assert outputs.get(timeout=2)["ok"]
        request(2, "enter_live", {"approved": True, "program_mode": True})
        assert outputs.get(timeout=2)["ok"]
        request(3, "change", {"name": "Filter Cutoff", "value": 64})
        assert outputs.get(timeout=2)["ok"]
        request(4, "change", {"name": "Amp Attack", "value": 64})
        assert outputs.get(timeout=2)["ok"]
        request(5, "flush")
        assert started.wait(2)
        request(6, "leave_live")
        assert service.live._stopping.wait(2)
    finally:
        release.set()
        inputs.put(None)
        server.join(5)
    assert not server.is_alive()
    responses = [outputs.get(timeout=2), outputs.get(timeout=2)]
    assert {response["id"] for response in responses} == {5, 6}
    assert all(response["ok"] for response in responses)
    assert len([message for message in device.sent if message[5] == 16]) == 1


def test_protocol_eof_discards_pending_edits_before_closing(device_service):
    device, service = device_service
    inputs, outputs = queue.Queue(), queue.Queue()
    started, release, closed = threading.Event(), threading.Event(), threading.Event()
    original_send = device.send

    def blocking_send(message):
        original_send(message)
        if message[5] == 16:
            started.set()
            if not release.wait(5):
                raise TimeoutError("test timed out")

    class Input:
        def __iter__(self):
            return iter(inputs.get, None)

    class Output:
        def write(self, text):
            outputs.put(json.loads(text))

        def flush(self):
            pass

    device.send = blocking_send
    device.close = closed.set
    server = threading.Thread(target=serve, args=(Input(), Output(), service))
    server.start()
    try:
        for number, method, params in [
            (1, "connect", {"input_name": "input", "output_name": "output"}),
            (2, "enter_live", {"approved": True, "program_mode": True}),
            (3, "change", {"name": "Filter Cutoff", "value": 64}),
            (4, "change", {"name": "Amp Attack", "value": 64}),
        ]:
            inputs.put(json.dumps({"id": number, "method": method, "params": params}))
            assert outputs.get(timeout=2)["ok"]
        inputs.put(json.dumps({"id": 5, "method": "flush"}))
        assert started.wait(2)
        inputs.put(None)
        assert service.live._stopping.wait(2)
    finally:
        release.set()
        inputs.put(None)
        server.join(5)
    assert not server.is_alive()
    assert outputs.get(timeout=2)["ok"]
    assert closed.is_set()
    assert len([message for message in device.sent if message[5] == 16]) == 1


def test_leave_can_cancel_queued_edits_while_flush_is_in_flight(device_service):
    device, service = device_service
    started, release = threading.Event(), threading.Event()
    original_send = device.send

    def blocking_send(message):
        original_send(message)
        if message[5] == 16:
            started.set()
            if not release.wait(5):
                raise TimeoutError("test timed out")

    device.send = blocking_send
    service.connect(input_name="input", output_name="output")
    service.enter_live(approved=True, program_mode=True)
    service.change(name="Filter Cutoff", value=64)
    service.change(name="Amp Attack", value=64)
    errors = []

    def flush():
        try:
            service.flush()
        except Exception as exc:
            errors.append(exc)

    worker = threading.Thread(target=flush)
    worker.start()
    leave = threading.Thread(target=service.leave_live)
    try:
        assert started.wait(2)
        leave.start()
        leave_started = service.live._stopping.wait(2)
        assert leave_started
        with pytest.raises(RuntimeError):
            service.change(name="Amp Attack", value=20)
    finally:
        release.set()
        worker.join(2)
        if leave.ident is not None:
            leave.join(2)
    assert not worker.is_alive()
    assert not leave.is_alive()
    assert errors == []
    assert len([message for message in device.sent if message[5] == 16]) == 1
    service.disconnect()
