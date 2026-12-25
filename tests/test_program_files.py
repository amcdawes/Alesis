import pytest

from alesis_qs6 import (
    ProgramLoadSession, ProvisionalProgramLiveSession, QS6Connection, save_current_program,
)


IDENTITY = bytes.fromhex("f0 7e 7f 06 02 00 00 0e 0e 00 03 00 30 32 30 30 f7")


def frame(value=7, opcode=2, selector=0):
    return b"\xf0\x00\x00\x0e\x0e" + bytes((opcode, selector, value)) + bytes(399) + b"\xf7"


class Device:
    def __init__(self):
        self.pending = []
        self.sent = []
        self.buffer = frame()
        self.mismatch = False

    def open(self, input_name, output_name):
        pass

    def close(self):
        pass

    def send(self, message):
        self.sent.append(message)
        if message == bytes.fromhex("f0 7e 7f 06 01 f7"):
            self.pending.append(IDENTITY)
        elif message[5] == 3:
            self.pending.append(self.buffer)
        elif message[5] == 2:
            self.buffer = frame(99) if self.mismatch else message

    def receive(self, timeout):
        return self.pending.pop(0) if self.pending else None


def setup_load(tmp_path):
    source = tmp_path / "source.syx"
    source.write_bytes(frame(42, opcode=0, selector=3))
    device = Device()
    connection = QS6Connection.open("in", "out", transport=device)
    session = ProgramLoadSession(connection, source, tmp_path / "safety.syx")
    return source, device, connection, session


def test_load_previews_then_saves_safety_copy_and_verifies(tmp_path):
    source, device, _, session = setup_load(tmp_path)
    preview = session.preview()
    assert len(device.sent) == 1
    assert preview.source_path == source
    assert preview.destination == "Program Edit Buffer"
    assert any("unsaved" in warning for warning in preview.warnings)
    result = session.load(preview, approve=lambda shown: shown is preview, program_mode=True)
    assert result.raw_frame == frame(42)
    assert (tmp_path / "safety.syx").read_bytes() == frame()
    assert source.read_bytes() == frame(42, opcode=0, selector=3)
    assert [message[5] for message in device.sent[1:]] == [3, 2, 3]


def test_decline_and_safety_collision_never_send_write(tmp_path):
    _, device, _, session = setup_load(tmp_path)
    preview = session.preview()
    assert session.load(preview, approve=lambda _: False, program_mode=True) is None
    assert len(device.sent) == 1
    (tmp_path / "safety.syx").write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        session.load(session.preview(), approve=lambda _: True, program_mode=True)
    assert (tmp_path / "safety.syx").read_bytes() == b"existing"
    assert [message[5] for message in device.sent[1:]] == [3]


def test_source_and_target_changes_invalidate_approval(tmp_path):
    source, device, connection, session = setup_load(tmp_path)
    preview = session.preview()
    source.write_bytes(frame(11))
    with pytest.raises(ValueError, match="stale|changed"):
        session.load(preview, approve=lambda _: True, program_mode=True)
    source.write_bytes(frame(42, opcode=0, selector=3))
    preview = session.preview()
    original = connection.transport
    connection.transport = Device()
    connection.transport = original
    with pytest.raises((ValueError, RuntimeError), match="stale|changed|verified"):
        session.load(preview, approve=lambda _: True, program_mode=True)
    assert len(device.sent) == 1


def test_preview_is_invalidated_by_source_replacement_with_identical_data(tmp_path):
    source, device, _, session = setup_load(tmp_path)
    preview = session.preview()
    replacement = tmp_path / "replacement.syx"
    replacement.write_bytes(source.read_bytes())
    replacement.replace(source)
    with pytest.raises(ValueError, match="stale|changed"):
        session.load(preview, approve=lambda _: True, program_mode=True)
    assert len(device.sent) == 1


def test_load_session_target_and_paths_cannot_be_reassigned(tmp_path):
    _, _, _, session = setup_load(tmp_path)
    for attribute in ("connection", "source_path", "safety_path", "revision"):
        with pytest.raises(AttributeError):
            setattr(session, attribute, None)


def test_readback_mismatch_latches_uncertainty(tmp_path):
    _, device, connection, session = setup_load(tmp_path)
    device.mismatch = True
    with pytest.raises(RuntimeError, match="uncertain.*mismatch.*safety.syx"):
        session.load(session.preview(), approve=lambda _: True, program_mode=True)
    assert connection._verification_uncertain
    with pytest.raises(RuntimeError, match="uncertain"):
        session.preview()
    assert (tmp_path / "safety.syx").read_bytes() == frame()


@pytest.mark.parametrize("failure", ["send", "timeout"])
def test_send_failure_or_readback_timeout_latches_uncertainty(tmp_path, failure):
    _, device, connection, session = setup_load(tmp_path)
    original_send = device.send

    def send(message):
        if message[5] == 2 and failure == "send":
            raise OSError("disconnected")
        if message[5] == 3 and failure == "timeout" and device.buffer == frame(42):
            device.sent.append(message)
            return
        original_send(message)

    device.send = send
    with pytest.raises(RuntimeError, match="uncertain.*safety.syx"):
        session.load(session.preview(), approve=lambda _: True, program_mode=True)
    assert connection._verification_uncertain
    assert (tmp_path / "safety.syx").read_bytes() == frame()


def test_save_reads_current_buffer_and_never_overwrites(tmp_path):
    device = Device()
    connection = QS6Connection.open("in", "out", transport=device)
    target = tmp_path / "current.syx"
    result = save_current_program(connection, target)
    assert target.read_bytes() == result.raw_frame == frame()
    with pytest.raises(FileExistsError):
        save_current_program(connection, target)
    assert target.read_bytes() == frame()


def test_save_reads_synth_state_while_live_mode_is_active(tmp_path):
    device = Device()
    connection = QS6Connection.open("in", "out", transport=device)
    live = ProvisionalProgramLiveSession(connection)
    live.enter_live(approved=True, program_mode=True)
    live.change("Filter Cutoff", 64)
    target = tmp_path / "current.syx"
    save_current_program(connection, target)
    assert target.read_bytes() == frame()
    assert connection._live_owner is live
    live.leave_live()


@pytest.mark.parametrize("source_frame", [frame(opcode=6), frame(selector=1), b"invalid"])
def test_invalid_source_is_rejected_without_midi(tmp_path, source_frame):
    source, device, _, session = setup_load(tmp_path)
    source.write_bytes(source_frame)
    with pytest.raises(ValueError):
        session.preview()
    assert len(device.sent) == 1


def test_load_requires_program_mode_and_rejects_live_owner(tmp_path):
    _, device, connection, session = setup_load(tmp_path)
    with pytest.raises(ValueError, match="Program mode"):
        session.load(session.preview(), approve=lambda _: True)
    connection._live_owner = object()
    with pytest.raises(RuntimeError, match="live|busy"):
        session.preview()
    assert len(device.sent) == 1


def test_source_changed_during_approval_blocks_loading(tmp_path):
    source, device, _, session = setup_load(tmp_path)

    def approve(_):
        source.write_bytes(frame(10))
        return True

    with pytest.raises(ValueError, match="stale|changed"):
        session.load(session.preview(), approve=approve, program_mode=True)
    assert len(device.sent) == 1
    assert not (tmp_path / "safety.syx").exists()


def test_busy_connection_remains_busy_after_rejected_load(tmp_path):
    _, device, connection, session = setup_load(tmp_path)
    preview = session.preview()
    connection._verification_active = True
    with pytest.raises(RuntimeError, match="busy"):
        session.load(preview, approve=lambda _: True, program_mode=True)
    assert connection._verification_active
    assert len(device.sent) == 1


def test_save_failure_and_invalid_buffer_are_explicit(tmp_path):
    device = Device()
    device.buffer = frame(128)
    connection = QS6Connection.open("in", "out", transport=device)
    target = tmp_path / "current.syx"
    with pytest.raises(ValueError):
        save_current_program(connection, target)
    assert not target.exists()
