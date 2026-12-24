"""GUI-independent parameter catalog."""

from dataclasses import dataclass
from math import isfinite


_CATEGORIES = ("Program", "Effects")


def _text(value: str, name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string")


def _integer(value: int, minimum: int, maximum: int, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer from {minimum} to {maximum}")


@dataclass(frozen=True)
class RawFramePreservation:
    """Location is descriptive only; the complete original frame must be retained."""

    location: str

    def __post_init__(self) -> None:
        _text(self.location, "location")

    @property
    def preserve_entire_frame(self) -> bool:
        return True


@dataclass(frozen=True)
class RawField:
    """Unverified or unsupported data, never an editable control.

    An entry may describe an aggregate of unknown fields rather than one decoded
    field. Actual data is retained in OfflineDump.raw_frame, not in this metadata.
    """

    category: str
    name: str
    preservation: RawFramePreservation

    def __post_init__(self) -> None:
        if self.category not in _CATEGORIES:
            raise ValueError("only Program and Effects fields are supported")
        _text(self.name, "name")
        if not isinstance(self.preservation, RawFramePreservation):
            raise ValueError("raw-frame preservation metadata is required")


@dataclass(frozen=True)
class VerifiedControl:
    """A trusted, hardware-verified definition, not an edit or a MIDI operation.

    normalized_values gives the observed value in unit for each consecutive raw
    value starting at minimum. It may describe non-linear normalizations.
    """

    category: str
    name: str
    function: int
    page: int
    pot: int
    sound_scope: str
    minimum: int
    normalized_values: tuple[float, ...]
    unit: str
    preservation: RawFramePreservation
    verification: str
    verified_revision: str | None = None
    verified_dump_category: str | None = None

    def __post_init__(self) -> None:
        if self.category not in _CATEGORIES:
            raise ValueError("only Program and Effects controls are supported")
        for value, name in ((self.name, "name"), (self.sound_scope, "sound_scope"),
                            (self.unit, "unit"), (self.verification, "verification")):
            _text(value, name)
        for value, name in ((self.verified_revision, "verified_revision"),
                            (self.verified_dump_category, "verified_dump_category")):
            if value is not None:
                _text(value, name)
        _integer(self.function, 0, 31, "function")
        _integer(self.page, 0, 31, "page")
        _integer(self.pot, 0, 3, "pot")
        _integer(self.minimum, -128, 255, "minimum")
        values = tuple(self.normalized_values)
        if not values or self.minimum + len(values) - 1 > 255:
            raise ValueError("normalized values must cover a nonempty representable range")
        try:
            invalid_values = any(
                isinstance(v, bool) or not isinstance(v, (int, float)) or not isfinite(v)
                for v in values
            )
        except OverflowError as exc:
            raise ValueError("normalized values must be finite numbers") from exc
        if invalid_values:
            raise ValueError("normalized values must be finite numbers")
        if not isinstance(self.preservation, RawFramePreservation):
            raise ValueError("raw-frame preservation metadata is required")
        object.__setattr__(self, "normalized_values", values)

    @property
    def maximum(self) -> int:
        return self.minimum + len(self.normalized_values) - 1

    def normalize(self, value: int) -> float:
        _integer(value, self.minimum, self.maximum, "value")
        return self.normalized_values[value - self.minimum]


@dataclass(frozen=True)
class ParameterCatalog:
    """Definitions supplied by a trusted hardware-verification process."""

    controls: tuple[VerifiedControl, ...] = ()
    raw_fields: tuple[RawField, ...] = ()

    def __post_init__(self) -> None:
        controls = tuple(self.controls)
        if any(not isinstance(control, VerifiedControl) for control in controls):
            raise ValueError("catalog controls must be verified")
        keys = [(control.category, control.name) for control in controls]
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate control")
        object.__setattr__(self, "controls", controls)
        raw_fields = tuple(self.raw_fields)
        if any(not isinstance(field, RawField) for field in raw_fields):
            raise ValueError("raw fields must be RawField instances")
        keys += [(field.category, field.name) for field in raw_fields]
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate field")
        object.__setattr__(self, "raw_fields", raw_fields)

    def editable_controls(self, category: str) -> tuple[VerifiedControl, ...]:
        return tuple(control for control in self.controls if control.category == category)

    def control(self, category: str, name: str) -> VerifiedControl:
        for control in self.editable_controls(category):
            if control.name == name:
                return control
        raise KeyError((category, name))

    def promote(self, control: VerifiedControl) -> "ParameterCatalog":
        """Return a new catalog after a trusted review of a raw field."""
        if not isinstance(control, VerifiedControl):
            raise ValueError("promotion requires a verified control")
        key = (control.category, control.name)
        remaining = tuple(field for field in self.raw_fields
                          if (field.category, field.name) != key)
        if len(remaining) == len(self.raw_fields):
            raise ValueError("promotion requires a matching raw field")
        return ParameterCatalog(self.controls + (control,), remaining)


PARAMETER_CATALOG = ParameterCatalog(raw_fields=(
    RawField("Program", "unverified Program data", RawFramePreservation("entire original frame")),
    RawField("Effects", "unverified Effects data", RawFramePreservation("entire original frame")),
) + tuple(
    RawField("Program", name, RawFramePreservation("entire original frame"))
    for name in ("Filter Cutoff", "Amp Attack", "Amp Decay", "Amp Sustain", "Amp Release")
))

# Only independently reviewed hardware-verified definitions belong here.
_REVIEWED_CONTROLS: tuple[VerifiedControl, ...] = (
    VerifiedControl(
        category="Program",
        name="Filter Cutoff",
        function=4,
        page=0,
        pot=0,
        sound_scope="Sound 1",
        verified_revision="0200",
        verified_dump_category="Program Edit Buffer",
        minimum=0,
        normalized_values=tuple(float(i) for i in range(100)),
        unit="0-99",
        preservation=RawFramePreservation(
            "legacy packed Program frame; preserve all unedited packed bytes"
        ),
        verification=(
            "QS6 revision 0200; Sound 1 Program Edit Buffer: baseline 38; "
            "edit 64 read back exactly, then restored exactly to baseline 38 and "
            "the full baseline frame. Endpoint tests 0 and 99 both read back "
            "exactly and restored the baseline frame."
        ),
    ),
    VerifiedControl(
        category="Program",
        name="Amp Attack",
        function=14,
        page=0,
        pot=0,
        sound_scope="Sound 1",
        verified_revision="0200",
        verified_dump_category="Program Edit Buffer",
        minimum=0,
        normalized_values=tuple(float(i) for i in range(100)),
        unit="0-99",
        preservation=RawFramePreservation(
            "legacy packed Program frame; preserve all unedited packed bytes"
        ),
        verification=(
            "QS6 revision 0200; Sound 1 Program Edit Buffer: baseline 10; "
            "edit 64 read back exactly, then restored exactly to baseline 10 and "
            "the full baseline frame. Endpoint tests 0 and 99 both read back "
            "exactly and restored the baseline frame."
        ),
    ),
    VerifiedControl(
        category="Program",
        name="Amp Decay",
        function=14,
        page=0,
        pot=1,
        sound_scope="Sound 1",
        verified_revision="0200",
        verified_dump_category="Program Edit Buffer",
        minimum=0,
        normalized_values=tuple(float(i) for i in range(100)),
        unit="0-99",
        preservation=RawFramePreservation(
            "legacy packed Program frame; preserve all unedited packed bytes"
        ),
        verification=(
            "QS6 revision 0200; Sound 1 Program Edit Buffer: baseline 99; "
            "edit 64 read back exactly, then restored exactly to baseline 99 and "
            "the full baseline frame. Endpoint tests 0 and 99 both read back "
            "exactly and restored the baseline frame."
        ),
    ),
    VerifiedControl(
        category="Program",
        name="Amp Sustain",
        function=14,
        page=0,
        pot=2,
        sound_scope="Sound 1",
        verified_revision="0200",
        verified_dump_category="Program Edit Buffer",
        minimum=0,
        normalized_values=tuple(float(i) for i in range(100)),
        unit="0-99",
        preservation=RawFramePreservation(
            "legacy packed Program frame; preserve all unedited packed bytes"
        ),
        verification=(
            "QS6 revision 0200; Sound 1 Program Edit Buffer: baseline 0; "
            "edit 64 read back exactly, then restored exactly to baseline 0 and "
            "the full baseline frame. Endpoint tests 0 and 99 both read back "
            "exactly and restored the baseline frame."
        ),
    ),
    VerifiedControl(
        category="Program",
        name="Amp Release",
        function=14,
        page=0,
        pot=3,
        sound_scope="Sound 1",
        verified_revision="0200",
        verified_dump_category="Program Edit Buffer",
        minimum=0,
        normalized_values=tuple(float(i) for i in range(100)),
        unit="0-99",
        preservation=RawFramePreservation(
            "legacy packed Program frame; preserve all unedited packed bytes"
        ),
        verification=(
            "QS6 revision 0200; Sound 1 Program Edit Buffer: baseline 33; "
            "edit 64 read back exactly, then restored exactly to baseline 33 and "
            "the full baseline frame. Endpoint tests 0 and 99 both read back "
            "exactly and restored the baseline frame."
        ),
    ),
)
for _control in _REVIEWED_CONTROLS:
    PARAMETER_CATALOG = PARAMETER_CATALOG.promote(_control)
