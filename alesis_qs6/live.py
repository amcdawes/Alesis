"""Explicit Program Edit Buffer editing with provisional read-back decoding."""

from threading import Event, RLock

from qs6.protocol import edit_data, unpack

from .offline import OfflineDump
from .parameters import PARAMETER_CATALOG


_FIELDS = {
    "Filter Cutoff": 11 * 8 + 1,
    "Amp Attack": 67 * 8 + 4,
    "Amp Decay": 68 * 8 + 3,
    "Amp Sustain": 69 * 8 + 2,
    "Amp Release": 70 * 8 + 1,
}

# Legacy QS SysEx document, keyboard-sound offsets. These are hypotheses, not
# additions to the hardware-verified parameter catalog.
_EXPERIMENTAL_FIELDS = {
    "Sound Volume": (1 * 8 + 6, 1, 0, 0, 99),
    "Effects Level": (3 * 8 + 2, 2, 0, 0, 99),
    "Pitch LFO Speed": (36 * 8 + 7, 9, 0, 1, 99),
    "Filter LFO Speed": (42 * 8 + 1, 10, 0, 1, 99),
    "Amp LFO Speed": (47 * 8 + 3, 11, 0, 1, 99),
    "Pitch Attack": (52 * 8 + 2, 12, 0, 0, 99),
    "Pitch Decay": (53 * 8 + 1, 12, 0, 1, 100),
    "Pitch Sustain": (54 * 8, 12, 0, 2, 99),
    "Pitch Release": (54 * 8 + 7, 12, 0, 3, 99),
    "Filter Attack": (59 * 8 + 7, 13, 0, 0, 99),
    "Filter Decay": (60 * 8 + 6, 13, 0, 1, 99),
    "Filter Sustain": (61 * 8 + 5, 13, 0, 2, 99),
    "Filter Release": (62 * 8 + 4, 13, 0, 3, 99),
}


class ProvisionalProgramLiveSession:
    """Queue edits and flush them with optional provisional read-back checks."""

    def __init__(self, connection, *, verify_writes=True):
        if not isinstance(verify_writes, bool):
            raise ValueError("verify_writes must be a boolean")
        self.connection = connection
        self._verify_writes = verify_writes
        self._lock = RLock()
        self._stopping = Event()
        self._leave_count = 0
        self._pending = {}
        self._enabled = False
        self._raw = None
        self._experimental = False
        self._active_fields = {}

    @property
    def controls(self):
        if self._stopping.is_set():
            return ()
        with self._lock:
            return (tuple(self._active_fields) if self._enabled and not self._stopping.is_set()
                    and not self.uncertain else ())

    @property
    def uncertain(self):
        if self._enabled and self.connection._closed:
            self.connection._verification_uncertain = True
        return self.connection._verification_uncertain

    def _read(self):
        for _ in range(1024):
            if self.connection.transport.receive(0) is None:
                break
        else:
            raise RuntimeError("MIDI input did not drain")
        result = self.connection.read_program_edit_buffer()
        snapshot = OfflineDump.from_result(result)
        if snapshot.category != "Program Edit Buffer" or snapshot.selector != 0:
            raise ValueError("Unexpected Program Edit Buffer")
        raw = unpack(snapshot.raw_frame[7:-1], 350)
        if not self._experimental and raw[10] & 1:
            raise ValueError("Sound 1 drum interpretation is unsupported")
        bits = int.from_bytes(raw, "little")
        fields = {}
        values = {}
        for sound in range(4 if self._experimental else 1):
            if raw[10 + sound * 85] & 1:
                continue
            definitions = {
                name: (start, control.function, control.page, control.pot, control.maximum)
                for name, start in _FIELDS.items()
                for control in (PARAMETER_CATALOG.control("Program", name),)
            }
            if self._experimental:
                definitions.update(_EXPERIMENTAL_FIELDS)
            for name, (start, function, page, pot, maximum) in definitions.items():
                key = name if sound == 0 else f"Sound {sound + 1} {name}"
                offset = (10 + sound * 85) * 8 + start
                value = (bits >> offset) & 0x7f
                if self._experimental and value > maximum:
                    continue
                fields[key] = (offset, function, page, pot, sound, maximum)
                values[key] = value
        if not fields:
            raise ValueError("No supported keyboard sounds are available")
        with self._lock:
            self._active_fields = fields
        return raw, values

    def _fail(self):
        self.connection._verification_uncertain = True
        with self._lock:
            self._pending.clear()
            self._enabled = False
            self._raw = None

    def enter_live(self, *, approved=False, program_mode=False, experimental=False):
        if approved is not True or program_mode is not True:
            raise ValueError("Explicit approval and Program mode confirmation are required")
        if not isinstance(experimental, bool):
            raise ValueError("experimental must be a boolean")
        connection = self.connection
        with connection._lock:
            if self.uncertain:
                raise RuntimeError("Program Edit Buffer state is uncertain")
            if (connection._closed or connection._verification_active
                    or connection._live_owner is not None):
                raise RuntimeError("Connection is closed or busy")
            if (connection.identity.model != "QS6" or connection.identity.revision != "0200"
                    or connection.identity.raw_frame[5:12]
                    != bytes.fromhex("00 00 0e 0e 00 03 00")):
                raise ValueError("Only QS6 revision 0200 is supported")
            with self._lock:
                if self._leave_count:
                    raise RuntimeError("Live mode is leaving")
                self._stopping.clear()
            connection._verification_active = True
            cancelled = False
            try:
                self._experimental = experimental
                raw, values = self._read()
                if not experimental:
                    for name, value in values.items():
                        PARAMETER_CATALOG.control("Program", name).normalize(value)
                with self._lock:
                    if self._stopping.is_set():
                        cancelled = True
                        raise RuntimeError("Live mode entry was cancelled")
                    self._raw = raw
                    self._enabled = True
                    connection._live_owner = self
                return values
            except BaseException:
                if not cancelled:
                    self._fail()
                raise
            finally:
                connection._verification_active = False

    def change(self, name, value):
        if self._stopping.is_set():
            raise RuntimeError("Live mode is not active or state is uncertain")
        with self._lock:
            if not self._enabled or self._stopping.is_set() or self.uncertain:
                raise RuntimeError("Live mode is not active or state is uncertain")
            if name not in self._active_fields:
                raise ValueError("Unsupported provisional Program control")
            maximum = self._active_fields[name][-1]
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= maximum:
                raise ValueError(f"value must be an integer from 0 to {maximum}")
            self._pending[name] = value

    def flush(self):
        connection = self.connection
        with connection._lock:
            if not self._enabled or self.uncertain:
                raise RuntimeError("Live mode is not active or state is uncertain")
            if connection._verification_active:
                raise RuntimeError("Connection is busy")
            connection._verification_active = True
            try:
                while True:
                    with self._lock:
                        if self._stopping.is_set() or not self._pending:
                            return
                        name = next(iter(self._pending))
                        value = self._pending.pop(name)
                    if self._stopping.is_set():
                        return
                    offset, function, page, pot, sound, _ = self._active_fields[name]
                    connection.transport.send(b"\xf0" + edit_data(
                        2, function, sound, page, 0, pot, value
                    ) + b"\xf7")
                    if not self._verify_writes:
                        self._raw = None
                        continue
                    raw, values = self._read()
                    if values[name] != value:
                        raise ValueError(
                            f"{name} read-back mismatch: expected {value}, received {values[name]}"
                        )
                    changed = int.from_bytes(self._raw, "little") ^ int.from_bytes(raw, "little")
                    target_mask = 0x7f << offset
                    if changed & ~target_mask:
                        raise ValueError(f"{name} read-back changed non-target bits")
                    self._raw = raw
            except BaseException:
                self._fail()
                raise
            finally:
                connection._verification_active = False

    def refresh(self):
        connection = self.connection
        with connection._lock, self._lock:
            if not self._enabled or self._stopping.is_set() or self.uncertain:
                raise RuntimeError("Live mode is not active or state is uncertain")
            if self._pending:
                raise RuntimeError("Flush pending edits before refreshing")
            if connection._verification_active:
                raise RuntimeError("Connection is busy")
            connection._verification_active = True
            try:
                raw, values = self._read()
                if not self._experimental:
                    for name, value in values.items():
                        PARAMETER_CATALOG.control("Program", name).normalize(value)
                self._raw = raw
                return values
            except BaseException:
                self._fail()
                raise
            finally:
                connection._verification_active = False

    def leave_live(self):
        with self._lock:
            self._leave_count += 1
            self._stopping.set()
            if self._enabled and self.connection._closed:
                self.connection._verification_uncertain = True
            self._enabled = False
            self._pending.clear()
        try:
            with self.connection._lock, self._lock:
                self._raw = None
                if self.connection._live_owner is self:
                    self.connection._live_owner = None
        finally:
            with self._lock:
                self._leave_count -= 1
