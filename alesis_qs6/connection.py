from __future__ import annotations

import logging
from datetime import datetime, timezone
from threading import RLock
from time import monotonic

from .errors import (
    IdentityMismatchError,
    IdentityTimeoutError,
    MalformedFrameError,
    PortUnavailableError,
    RequestTimeoutError,
    SelectorMismatchError,
    TransportDisconnectedError,
    UnexpectedLengthError,
    UnexpectedOpcodeError,
)
from .models import DumpResult, Identity
from .transport import MidoTransport


logger = logging.getLogger(__name__)
_MAX_DUMP_ATTEMPTS = 3
UNIVERSAL_DEVICE_INQUIRY = bytes([0xF0, 0x7E, 0x7F, 0x06, 0x01, 0xF7])

KNOWN_RESPONSE_OPCODES = {
    0x00,
    0x01,
    0x02,
    0x03,
    0x06,
    0x07,
    0x0A,
    0x0B,
    0x0E,
    0x0F,
}
EXPECTED_LENGTHS = {
    0x00: 408,
    0x02: 408,
    0x06: 83,
    0x0A: 31,
    0x0E: 166,
}


def list_input_ports(transport=None) -> list[str]:
    midi = transport or MidoTransport()
    return midi.input_port_names()


def list_output_ports(transport=None) -> list[str]:
    midi = transport or MidoTransport()
    return midi.output_port_names()


class QS6Connection:
    def __init__(self, transport, identity: Identity, timeout: float):
        self._lock = RLock()
        self._target_generation = 0
        self._verified_generation = None
        self.transport = transport
        self.identity = identity
        self.timeout = timeout
        self._closed = False
        self._verification_uncertain = False
        self._verification_active = False
        self._live_owner = None
        self._input_name = None
        self._output_name = None

    def _set_target(self, name, value):
        with self._lock:
            if not hasattr(self, name) or getattr(self, name) is not value:
                setattr(self, name, value)
                self._target_generation += 1

    @property
    def transport(self):
        return self._transport

    @transport.setter
    def transport(self, value):
        self._set_target("_transport", value)

    @property
    def identity(self):
        return self._identity

    @identity.setter
    def identity(self, value):
        self._set_target("_identity", value)

    @property
    def input_name(self):
        return self._input_name

    @property
    def output_name(self):
        return self._output_name

    @classmethod
    def open(
        cls,
        input_name: str,
        output_name: str,
        transport=None,
        timeout: float = 1.0,
    ):
        midi = transport or MidoTransport()
        try:
            midi.open(input_name, output_name)
        except Exception as exc:
            raise PortUnavailableError(
                f"Could not open MIDI input '{input_name}' and output '{output_name}': {exc}"
            ) from exc

        connection = cls(midi, None, timeout)
        connection._input_name = input_name
        connection._output_name = output_name
        try:
            identity = connection._verify_identity(timeout)
            connection.identity = identity
            connection._verified_generation = connection._target_generation
            return connection
        except Exception:
            midi.close()
            raise

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self.transport.close()
                self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    def _receive_one(self, timeout: float) -> bytes | None:
        if timeout <= 0:
            return None
        try:
            return self.transport.receive(timeout)
        except (BrokenPipeError, ConnectionError, OSError, RuntimeError) as exc:
            raise TransportDisconnectedError(
                "MIDI transport disconnected while waiting for identity"
            ) from exc

    def _verify_identity(self, timeout: float) -> Identity:
        with self._lock:
            try:
                self.transport.send(UNIVERSAL_DEVICE_INQUIRY)
            except (BrokenPipeError, ConnectionError, OSError, RuntimeError) as exc:
                raise TransportDisconnectedError(
                    "MIDI transport disconnected while sending identity request"
                ) from exc
            reply = self._receive_until_identity(timeout)
            if reply is None:
                raise IdentityTimeoutError(
                    "Universal Device Inquiry timed out; no identity reply was received"
                )
            identity = self._parse_identity(reply)
            if identity.model != "QS6":
                raise IdentityMismatchError(
                    f"Connected device is not a QS6 (reported model: {identity.model})",
                )
            return identity

    def _receive_until_identity(self, timeout: float) -> bytes | None:
        deadline = monotonic() + timeout
        while True:
            remaining = deadline - monotonic()
            if remaining <= 0:
                return None
            frame = self._receive_one(remaining)
            if frame is None:
                return None
            if isinstance(frame, (bytes, bytearray)) and len(frame) >= 1 and frame[0] == 0xF0:
                return bytes(frame)

    def _parse_identity(self, frame: bytes) -> Identity:
        if len(frame) != 17 or frame[0] != 0xF0 or frame[-1] != 0xF7:
            raise MalformedFrameError("Malformed Universal Device Inquiry response", frame)
        if frame[1] != 0x7E or frame[3:5] != bytes([0x06, 0x02]):
            raise MalformedFrameError("Unexpected Universal Device Inquiry response format", frame)
        if frame[7:9] != bytes([0x0E, 0x0E]):
            raise MalformedFrameError("Identity response has wrong manufacturer or family", frame)
        if frame[10:12] == bytes([0x03, 0x00]):
            model = "QS6"
        else:
            model = f"Unknown-{frame[10]:02X}{frame[11]:02X}"
        try:
            revision = bytes(frame[12:16]).decode("ascii")
        except UnicodeDecodeError as exc:
            raise MalformedFrameError("Identity revision is not ASCII", frame) from exc
        return Identity(model=model, revision=revision, device_id=frame[2], raw_frame=frame)

    def read_program(self, slot: int) -> DumpResult:
        self._validate_slot("Program", slot, 0, 127)
        return self._read_dump("Program", 0x01, 0x00, slot, 408)

    def read_effects(self, slot: int) -> DumpResult:
        self._validate_slot("Effects", slot, 0, 127)
        return self._read_dump("Effects", 0x07, 0x06, slot, 83)

    def read_mix(self, slot: int) -> DumpResult:
        self._validate_slot("Mix", slot, 0, 99)
        return self._read_dump("Mix", 0x0F, 0x0E, slot, 166)

    def read_global(self) -> DumpResult:
        return self._read_dump("Global Settings", 0x0B, 0x0A, None, 31)

    def read_program_edit_buffer(self) -> DumpResult:
        return self._read_dump("Program Edit Buffer", 0x03, 0x02, 0, 408)

    @staticmethod
    def _validate_slot(category: str, slot: int, minimum: int, maximum: int) -> None:
        if not isinstance(slot, int) or isinstance(slot, bool):
            raise ValueError(f"{category} slot must be an integer")
        if not minimum <= slot <= maximum:
            raise ValueError(f"{category} slot must be between {minimum} and {maximum}")

    def _read_dump(
        self,
        category: str,
        request_opcode: int,
        response_opcode: int,
        selector: int | None,
        expected_length: int,
    ) -> DumpResult:
        with self._lock:
            if self._closed:
                raise TransportDisconnectedError("The MIDI connection is closed")

            request = [
                0xF0,
                0x00,
                0x00,
                0x0E,
                0x0E,
                request_opcode,
            ]
            if selector is not None:
                if category == "Global Settings":
                    pass
                else:
                    request.append(selector)
            request.append(0xF7)
            self.transport.send(bytes(request))

            attempts = 1
            deadline = monotonic() + self.timeout
            while True:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise RequestTimeoutError(
                        f"Timed out waiting for {category} dump"
                        + (f" at selector {selector}" if selector is not None else "")
                    )
                try:
                    frame = self.transport.receive(remaining)
                except (BrokenPipeError, ConnectionError, OSError, RuntimeError) as exc:
                    raise TransportDisconnectedError(
                        "MIDI transport disconnected while waiting for a dump"
                    ) from exc
                if frame is None:
                    raise RequestTimeoutError(
                        f"Timed out waiting for {category} dump"
                        + (f" at selector {selector}" if selector is not None else "")
                    )

                frame = bytes(frame)
                if len(frame) < 2 or frame[0] != 0xF0:
                    continue

                if len(frame) < 6 or frame[-1] != 0xF7:
                    raise MalformedFrameError("Malformed QS6 SysEx framing", frame)
                if frame[1:5] != bytes([0x00, 0x00, 0x0E, 0x0E]):
                    raise MalformedFrameError("SysEx frame has wrong manufacturer or family", frame)

                opcode = frame[5]
                if opcode not in KNOWN_RESPONSE_OPCODES:
                    raise UnexpectedOpcodeError(
                        f"Unexpected QS6 response opcode 0x{opcode:02X}",
                        frame,
                    )
                if opcode != response_opcode:
                    if opcode in KNOWN_RESPONSE_OPCODES:
                        continue

                if category == "Global Settings":
                    if len(frame) < 7:
                        raise MalformedFrameError("Global Settings response lacks required selector", frame)
                    frame_selector = frame[6]
                    if frame_selector != 0:
                        raise SelectorMismatchError(
                            "Expected Global Settings selector 0",
                            frame,
                        )
                else:
                    if len(frame) < 7:
                        raise MalformedFrameError("Response lacks required selector", frame)
                    frame_selector = frame[6]
                    if frame_selector != selector:
                        raise SelectorMismatchError(
                            f"Expected {category} selector {selector}, received {frame_selector}",
                            frame,
                        )

                if len(frame) != expected_length:
                    if (len(frame) < expected_length and not self._verification_active
                            and attempts < _MAX_DUMP_ATTEMPTS):
                        logger.warning(
                            "Short %s dump: received %d bytes, expected %d; retrying read (%d/%d)",
                            category, len(frame), expected_length, attempts + 1, _MAX_DUMP_ATTEMPTS,
                        )
                        self.transport.send(bytes(request))
                        attempts += 1
                        deadline = monotonic() + self.timeout
                        continue
                    raise UnexpectedLengthError(
                        f"Expected {category} frame length {expected_length}, received {len(frame)}",
                        frame,
                    )

                return DumpResult(
                    category=category,
                    selector=frame_selector,
                    revision=self.identity.revision,
                    frame_length=len(frame),
                    read_time=datetime.now(timezone.utc),
                    raw_frame=frame,
                )
