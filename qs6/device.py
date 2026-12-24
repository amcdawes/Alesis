"""Serialized, timeout-safe MIDI communication with a QS6."""

import threading
import time
from pathlib import Path

import mido

from .protocol import (BANK_TYPES, HEADER, IDENTITY_PREFIX, INQUIRY,
                       Dump, edit_data, parse_frames, request_data)


class QS6:
    """Own a pair of MIDI ports. Operations on a connection are serialized."""

    def __init__(self, input_port, output_port, timeout: float = 3.0, delay: float = 0.075):
        if timeout <= 0 or delay < 0:
            raise ValueError("timeout must be positive and delay must be non-negative")
        self.input = input_port
        self.output = output_port
        self.timeout = timeout
        self.delay = delay
        self._lock = threading.RLock()

    @classmethod
    def open(cls, input_name: str, output_name: str, **kwargs) -> "QS6":
        input_port = mido.open_input(input_name)
        try:
            output_port = mido.open_output(output_name)
            try:
                return cls(input_port, output_port, **kwargs)
            except Exception:
                output_port.close()
                raise
        except Exception:
            input_port.close()
            raise

    def close(self) -> None:
        with self._lock:
            try:
                self.input.close()
            finally:
                self.output.close()

    def __enter__(self) -> "QS6":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def _send(self, data: bytes) -> None:
        self.output.send(mido.Message("sysex", data=data))

    def _exchange(self, request: bytes, match):
        with self._lock:
            # Discard stale input before sending: responses have no transaction ID.
            for _ in self.input.iter_pending():
                pass
            self._send(request)
            deadline = time.monotonic() + self.timeout
            while time.monotonic() < deadline:
                for message in self.input.iter_pending():
                    if message.type == "sysex":
                        result = match(bytes(message.data))
                        if result is not None:
                            return result
                time.sleep(0.005)
            raise TimeoutError("timed out waiting for the QS6; check ports, cables and SysEx settings")

    def identify(self) -> dict:
        def match(data):
            if (len(data) == 15 and data[0] == 0x7E and
                    data[2:11] == IDENTITY_PREFIX):
                return {"device_id": data[1],
                        "revision": bytes(data[11:15]).decode("ascii", errors="replace")}
            return None

        return self._exchange(INQUIRY, match)

    def read_dump(self, kind: str, slot: int) -> Dump:
        if kind == "edit":
            opcode = 2
        elif kind in BANK_TYPES:
            opcode = BANK_TYPES[kind]
        else:
            raise ValueError(f"unknown dump type: {kind}")
        request = request_data(opcode, slot)

        def match(data):
            if len(data) >= 6 and data[:6] == HEADER + bytes((opcode, slot)):
                return Dump.from_data(data)
            return None

        return self._exchange(request, match)

    def backup(self, kind: str, path: str | Path, progress=None) -> None:
        if kind not in BANK_TYPES:
            raise ValueError("bank type must be program, effects, or mix")
        count = 100 if kind == "mix" else 128
        frames = []
        with self._lock:
            for slot in range(count):
                frames.append(self.read_dump(kind, slot).frame())
                if progress is not None:
                    progress(slot + 1, count)
                if slot + 1 < count:
                    time.sleep(self.delay)
        Path(path).write_bytes(b"".join(frames))

    def send_dump(self, dump: Dump) -> None:
        """Send a validated dump. User slots are overwritten without confirmation."""
        with self._lock:
            self._send(dump.data())

    def restore_patch(self, path: str | Path, slot: int | None = None,
                      audition: bool = False) -> None:
        dumps = parse_frames(Path(path).read_bytes())
        if len(dumps) != 1:
            raise ValueError("restore requires a file containing exactly one dump")
        dump = dumps[0]
        if audition:
            if slot is not None:
                raise ValueError("slot cannot be supplied for audition")
            dump = dump.retarget(2, 0)
        elif slot is not None:
            opcode = 0 if dump.opcode == 2 else dump.opcode
            dump = dump.retarget(opcode, slot)
            if opcode == 14 and slot == 100:
                raise ValueError("mix edit buffer is not a user slot")
        elif dump.opcode == 2 or (dump.opcode == 14 and dump.slot == 100):
            raise ValueError("specify a user slot or audition target")
        self.send_dump(dump)

    def edit(self, *, mode: int, function: int, sound: int, page: int,
             channel: int, pot: int, value: int) -> None:
        data = edit_data(mode, function, sound, page, channel, pot, value)
        with self._lock:
            self._send(data)
