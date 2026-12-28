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
                (0x41, 0): 14,
                (0x42, 0): 26,
                (0x49, 2): 295,
                (0x4a, 2): 337,
                (0x4b, 2): 379,
                (0x4c, 0): 418,
                (0x4c, 2): 425,
                (0x4c, 4): 432,
                (0x4c, 6): 439,
                (0x4d, 0): 479,
                (0x4d, 2): 486,
                (0x4d, 4): 493,
                (0x4d, 6): 500,
            }[(message[6], message[8] & 6)]
            sound = message[7] >> 5
            shift = (10 + 85 * sound) * 8 + start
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


def test_experimental_controls_require_opt_in_and_target_selected_keyboard_sound(device_service):
    device, service = device_service
    device.raw[10 + 2 * 85] = 1  # Sound 3 uses the incompatible drum layout.
    service.connect(input_name="input", output_name="output")
    values = service.enter_live(approved=True, program_mode=True)["values"]
    assert "Sound 2 Filter Cutoff" not in values
    with pytest.raises(ValueError, match="Unsupported"):
        service.change(name="Sound 2 Filter Cutoff", value=64)
    service.leave_live()

    values = service.enter_live(approved=True, program_mode=True, experimental=True)["values"]
    assert values["Sound 2 Filter Cutoff"] == 0
    assert values["Sound 4 Pitch Decay"] == 0
    assert not any(name.startswith("Sound 3 ") for name in values)
    service.change(name="Sound 2 Filter Cutoff", value=64)
    service.change(name="Sound 4 Pitch Decay", value=100)
    service.change(name="Sound Volume", value=57)
    service.flush()
    edits = [message for message in device.sent if message[5] == 16]
    assert [message[6:10] for message in edits] == [
        bytes((0x44, 0x20, 0, 64)),
        bytes((0x4c, 0x60, 2, 100)),
        bytes((0x41, 0, 0, 57)),
    ]
    values = service.refresh()["values"]
    assert values["Sound 2 Filter Cutoff"] == 64
    assert values["Sound 4 Pitch Decay"] == 100
    assert values["Sound Volume"] == 57
    with pytest.raises(ValueError, match="Unsupported"):
        service.change(name="Sound 3 Filter Cutoff", value=10)
    with pytest.raises(ValueError, match="0 to 99"):
        service.change(name="Sound Volume", value=100)
    service.disconnect()


def test_experimental_invalid_decoded_values_are_not_editable(device_service):
    device, service = device_service
    device.raw[11] = 0xc0
    device.raw[12] = 0x1f  # Sound 1 volume is 127, outside its documented range.
    service.connect(input_name="input", output_name="output")
    values = service.enter_live(approved=True, program_mode=True, experimental=True)["values"]
    assert "Sound Volume" not in values
    with pytest.raises(ValueError, match="Unsupported"):
        service.change(name="Sound Volume", value=10)
    service.disconnect()


@pytest.mark.parametrize("sound", [1, 2, 3, 4])
@pytest.mark.parametrize(("name", "function", "pot", "start"), [
    ("Filter Cutoff", 4, 0, 89),
    ("Amp Attack", 14, 0, 540),
    ("Amp Decay", 14, 1, 547),
    ("Amp Sustain", 14, 2, 554),
    ("Amp Release", 14, 3, 561),
    ("Sound Volume", 1, 0, 14),
    ("Effects Level", 2, 0, 26),
    ("Pitch LFO Speed", 9, 1, 295),
    ("Filter LFO Speed", 10, 1, 337),
    ("Amp LFO Speed", 11, 1, 379),
    ("Pitch Attack", 12, 0, 418),
    ("Pitch Decay", 12, 1, 425),
    ("Pitch Sustain", 12, 2, 432),
    ("Pitch Release", 12, 3, 439),
    ("Filter Attack", 13, 0, 479),
    ("Filter Decay", 13, 1, 486),
    ("Filter Sustain", 13, 2, 493),
    ("Filter Release", 13, 3, 500),
])
def test_experimental_documented_control_targets(device_service, sound, name, function, pot, start):
    device, service = device_service
    service.connect(input_name="input", output_name="output")
    key = name if sound == 1 else f"Sound {sound} {name}"
    service.enter_live(approved=True, program_mode=True, experimental=True)
    original = int.from_bytes(device.raw, "little")
    service.change(name=key, value=64)
    service.flush()
    message = device.sent[-1]
    assert message[5:10] == bytes((0x10, 0x40 | function, (sound - 1) << 5, pot << 1, 64))
    changed = original ^ int.from_bytes(device.raw, "little")
    assert changed & ~(0x7f << ((10 + (sound - 1) * 85) * 8 + start)) == 0
    assert service.refresh()["values"][key] == 64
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
