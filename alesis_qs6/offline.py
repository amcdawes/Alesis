"""Passive, immutable representations of Program and Effects dumps."""

from dataclasses import dataclass

from qs6.protocol import parse_frames, unpack

from .models import DumpResult
from .parameters import PARAMETER_CATALOG, VerifiedControl


_DUMP_CATEGORIES = {
    0x00: "Program",
    0x02: "Program Edit Buffer",
    0x06: "Effects",
}


@dataclass(frozen=True)
class OfflineDump:
    """Snapshot one complete frame without sending MIDI or decoding unknown data."""

    raw_frame: bytes
    revision: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.raw_frame, (bytes, bytearray, memoryview)):
            raise ValueError("raw_frame must be bytes-like")
        frame = bytes(self.raw_frame)
        dumps = parse_frames(frame)
        if len(dumps) != 1 or dumps[0].opcode not in _DUMP_CATEGORIES:
            raise ValueError("one Program or Effects dump is required")
        if self.revision is not None and not isinstance(self.revision, str):
            raise ValueError("revision must be a string or None")
        object.__setattr__(self, "raw_frame", frame)

    @classmethod
    def from_result(cls, result: DumpResult) -> "OfflineDump":
        if not isinstance(result, DumpResult):
            raise ValueError("a DumpResult is required")
        offline = cls(result.raw_frame, result.revision)
        if (result.category != offline.category or result.selector != offline.selector
                or result.frame_length != len(offline.raw_frame)):
            raise ValueError("dump result metadata does not match its frame")
        return offline

    @property
    def category(self) -> str:
        return _DUMP_CATEGORIES[self.raw_frame[5]]

    @property
    def selector(self) -> int:
        return self.raw_frame[6]

    @property
    def editable_controls(self) -> tuple[VerifiedControl, ...]:
        category = "Program" if self.category == "Program Edit Buffer" else self.category
        if self.category == "Program Edit Buffer" and self.selector != 0:
            return ()
        sound_one_is_drum = (self.category == "Program Edit Buffer"
                             and bool(unpack(self.raw_frame[7:-1], 350)[10] & 1))
        return tuple(
            control for control in PARAMETER_CATALOG.editable_controls(category)
            if control.verified_revision is not None
            and control.verified_revision == self.revision
            and control.verified_dump_category == self.category
            and not (sound_one_is_drum and control.sound_scope == "Sound 1")
        )
