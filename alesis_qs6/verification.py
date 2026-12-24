"""Opt-in, reversible probes of hypotheses, not a source of verified controls."""

from dataclasses import dataclass
from typing import Callable

from qs6.protocol import edit_data

from .errors import MalformedFrameError
from .models import DumpResult
from .offline import OfflineDump
from .parameters import RawField


@dataclass(frozen=True)
class VerificationCandidate:
    """Unverified Program mapping and caller-supplied provisional value decoder."""

    field: RawField
    function: int
    page: int
    pot: int
    sound: int
    test_value: int
    read_value: Callable[[DumpResult], int]

    def __post_init__(self):
        if not isinstance(self.field, RawField) or self.field.category != "Program":
            raise ValueError("candidate must describe an unverified Program field")
        if not callable(self.read_value):
            raise ValueError("a provisional read_value decoder is required")
        self.message(self.test_value)

    def message(self, value: int) -> bytes:
        return b"\xf0" + edit_data(2, self.function, self.sound, self.page,
                                   0, self.pot, value) + b"\xf7"


@dataclass(frozen=True)
class VerificationPreview:
    candidate: VerificationCandidate
    baseline: DumpResult
    baseline_value: int
    test_value: int


@dataclass(frozen=True)
class VerificationOutcome:
    status: str
    preview: VerificationPreview | None = None
    readback: DumpResult | None = None
    restored: DumpResult | None = None
    error: str | None = None
    baseline: DumpResult | None = None
    error_frame: bytes | None = None


class ProgramVerificationSession:
    """Probe only the Program Edit Buffer; an uncertain session cannot continue."""

    def __init__(self, connection, *, opt_in: bool = False):
        if opt_in is not True:
            raise ValueError("explicit opt_in=True is required")
        self.connection = connection

    @property
    def uncertain(self) -> bool:
        return self.connection._verification_uncertain

    def _read(self):
        # Responses have no transaction IDs. Discard already queued traffic before
        # each request; a response arriving late remains inherently ambiguous.
        for _ in range(1024):
            if self.connection.transport.receive(0) is None:
                break
        else:
            raise RuntimeError("MIDI input did not drain")
        result = self.connection.read_program_edit_buffer()
        try:
            OfflineDump.from_result(result)
        except ValueError as exc:
            raise MalformedFrameError("Invalid Program Edit Buffer dump", result.raw_frame) from exc
        return result

    def verify(self, candidate: VerificationCandidate, approve, observe) -> VerificationOutcome:
        if (not isinstance(candidate, VerificationCandidate) or not callable(approve)
                or not callable(observe)):
            raise ValueError("candidate, approval and observation callbacks are required")
        with self.connection._lock:
            if self.uncertain:
                raise RuntimeError("verification stopped: Program Edit Buffer is uncertain")
            if self.connection._verification_active:
                raise RuntimeError("verification is already active")
            self.connection._verification_active = True
            baseline = preview = readback = restored = None
            try:
                baseline = self._read()
                baseline_value = candidate.read_value(baseline)
                print(
                    f"Baseline frame: {baseline.raw_frame.hex()}\n"
                    f"Baseline value: {baseline_value}\n"
                    f"Candidate: {candidate.field.name} "
                    f"function={candidate.function} page={candidate.page} "
                    f"pot={candidate.pot} sound={candidate.sound}\n"
                    f"Test value: {candidate.test_value}; restore: {baseline_value}",
                    flush=True,
                )
                restore_message = candidate.message(baseline_value)
                if baseline_value == candidate.test_value:
                    raise ValueError("test value must differ from baseline")
                preview = VerificationPreview(candidate, baseline, baseline_value,
                                              candidate.test_value)
                if approve(preview) is not True:
                    return VerificationOutcome("declined", preview, baseline=baseline)
                if self.connection._closed:
                    raise RuntimeError("MIDI connection is closed")
                self.connection.transport.send(candidate.message(candidate.test_value))
                readback = self._read()
                observed = candidate.read_value(readback)
                candidate.message(observed)
                if (observed != candidate.test_value
                        or readback.raw_frame == baseline.raw_frame):
                    raise ValueError("test read-back mismatch")
                if observe(preview, readback) is not True:
                    raise ValueError("observation not confirmed")
                self.connection.transport.send(restore_message)
                restored = self._read()
                restored_value = candidate.read_value(restored)
                candidate.message(restored_value)
                if (restored_value != baseline_value
                        or restored.raw_frame != baseline.raw_frame):
                    raise ValueError("restoration read-back mismatch")
                return VerificationOutcome("restored", preview, readback, restored,
                                           baseline=baseline)
            except Exception as exc:
                self.connection._verification_uncertain = True
                return VerificationOutcome("uncertain", preview, readback, restored, str(exc),
                                           baseline, getattr(exc, "frame", None))
            except BaseException:
                self.connection._verification_uncertain = True
                raise
            finally:
                self.connection._verification_active = False
