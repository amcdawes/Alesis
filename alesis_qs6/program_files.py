"""Protected Program Edit Buffer loading and saving."""

from dataclasses import dataclass
from pathlib import Path

from qs6.protocol import parse_frames

from .connection import QS6Connection
from .models import DumpResult, Identity
from .offline import OfflineDump


@dataclass(frozen=True)
class ProgramLoadPreview:
    source_path: Path
    source: OfflineDump
    destination: str
    device: Identity
    input_name: str
    output_name: str
    safety_path: Path
    warnings: tuple[str, ...]


def _read_buffer(connection: QS6Connection) -> DumpResult:
    for _ in range(1024):
        if connection.transport.receive(0) is None:
            break
    else:
        raise RuntimeError("MIDI input did not drain")
    result = connection.read_program_edit_buffer()
    snapshot = OfflineDump.from_result(result)
    if snapshot.category != "Program Edit Buffer" or snapshot.selector != 0:
        raise ValueError("Expected the Program mode Edit Buffer")
    return result


def _check_connection(connection: QS6Connection, *, own_operation=False) -> None:
    if connection._closed or connection._verification_uncertain:
        raise RuntimeError("Program Edit Buffer is unavailable or uncertain")
    if connection._verified_generation != connection._target_generation:
        raise RuntimeError("MIDI target changed; open and verify a new connection")
    if connection._verification_active and not own_operation:
        raise RuntimeError("Connection is busy")


def _source_version(path: Path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


class ProgramLoadSession:
    """Preview and explicitly approve one Program Edit Buffer replacement."""

    def __init__(self, connection: QS6Connection, source_path, safety_path, *, revision=None):
        self._connection = connection
        self._source_path = Path(source_path).absolute()
        self._safety_path = Path(safety_path).absolute()
        self._revision = revision
        self._preview = None
        self._binding = None

    @property
    def connection(self):
        return self._connection

    @property
    def source_path(self):
        return self._source_path

    @property
    def safety_path(self):
        return self._safety_path

    @property
    def revision(self):
        return self._revision

    def preview(self) -> ProgramLoadPreview:
        connection = self.connection
        with connection._lock:
            self._preview = self._binding = None
            _check_connection(connection)
            if connection._live_owner is not None:
                raise RuntimeError("Leave live mode before loading a Program")
            version = _source_version(self.source_path)
            source = OfflineDump(self.source_path.read_bytes(), self.revision)
            if version != _source_version(self.source_path):
                raise ValueError("source changed while preparing preview")
            if source.category not in ("Program", "Program Edit Buffer"):
                raise ValueError("a Program dump is required")
            if source.category == "Program Edit Buffer" and source.selector != 0:
                raise ValueError("a Program mode Edit Buffer dump is required")
            warnings = [
                "Replaces unsaved Program Edit Buffer edits; Effects are not loaded.",
                "The synth must already be in Program mode; no mode change is sent.",
                "External hardware or software may change the synth independently.",
                "Late MIDI responses cannot be distinguished reliably from current responses.",
                "Unverified Program content is preserved raw.",
            ]
            if source.revision != connection.identity.revision:
                warnings.append("Source revision is unknown or differs from destination.")
            preview = ProgramLoadPreview(
                self.source_path, source, "Program Edit Buffer", connection.identity,
                connection.input_name, connection.output_name, self.safety_path, tuple(warnings),
            )
            self._binding = (connection, connection._target_generation, self.source_path,
                             self.safety_path, self.revision, version)
            self._preview = preview
            return preview

    def _check_preview(self, preview: ProgramLoadPreview, *, own_operation=False) -> None:
        connection = self.connection
        _check_connection(connection, own_operation=own_operation)
        if (connection._live_owner is not None or preview is not self._preview
                or self._binding != (connection, connection._target_generation, self.source_path,
                                     self.safety_path, self.revision,
                                     _source_version(self.source_path))
                or self.source_path.read_bytes() != preview.source.raw_frame
                or _source_version(self.source_path) != self._binding[-1]):
            raise ValueError("source or target changed; preview is stale")

    def load(self, preview: ProgramLoadPreview, *, approve, program_mode=False) -> DumpResult | None:
        if not callable(approve) or program_mode is not True:
            raise ValueError("An approval callback and Program mode confirmation are required")
        connection = self.connection
        with connection._lock:
            active = False
            try:
                self._check_preview(preview)
                approved = approve(preview) is True
                self._check_preview(preview)
                if not approved:
                    return None
                connection._verification_active = True
                active = True
                baseline = _read_buffer(connection)
                with preview.safety_path.open("xb") as output:
                    output.write(baseline.raw_frame)
                saved = preview.safety_path.read_bytes()
                if saved != baseline.raw_frame:
                    raise ValueError("safety copy validation failed")
                OfflineDump(saved, baseline.revision)
                self._check_preview(preview, own_operation=True)
                target = parse_frames(preview.source.raw_frame)[0].retarget(2, 0).frame()
                try:
                    connection.transport.send(target)
                    readback = _read_buffer(connection)
                    if readback.raw_frame != target:
                        raise ValueError("Program Edit Buffer read-back mismatch")
                except Exception as exc:
                    connection._verification_uncertain = True
                    raise RuntimeError(
                        f"Program Edit Buffer state is uncertain: {exc}; "
                        f"safety copy: {preview.safety_path}"
                    ) from exc
                except BaseException:
                    connection._verification_uncertain = True
                    raise
                return readback
            finally:
                self._preview = self._binding = None
                if active:
                    connection._verification_active = False


def save_current_program(connection: QS6Connection, path) -> DumpResult:
    """Read the current Program Edit Buffer and save its raw frame as a new file."""
    with connection._lock:
        _check_connection(connection)
        connection._verification_active = True
        try:
            result = _read_buffer(connection)
            with Path(path).open("xb") as output:
                output.write(result.raw_frame)
            return result
        finally:
            connection._verification_active = False
