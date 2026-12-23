"""QS-series SysEx framing and data formats."""

from dataclasses import dataclass

HEADER = bytes((0, 0, 14, 14))
INQUIRY = bytes((0x7E, 0x7F, 0x06, 0x01))
IDENTITY_PREFIX = bytes((0x06, 0x02, 0, 0, 14, 14, 0, 3, 0))

# opcode: (packed length, maximum slot, request opcode)
DUMP_TYPES = {
    0x00: (400, 127, 0x01),
    0x02: (400, 16, 0x03),
    0x06: (75, 127, 0x07),
    0x0E: (158, 100, 0x0F),
}
BANK_TYPES = {"program": 0x00, "effects": 0x06, "mix": 0x0E}


def _bounded(value: int, maximum: int, name: str) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= maximum:
        raise ValueError(f"{name} must be an integer from 0 to {maximum}")


def pack(raw: bytes) -> bytes:
    """Pack an arbitrary number of 8-bit bytes into 7-bit MIDI bytes."""
    accumulator = bits = 0
    result = bytearray()
    for byte in raw:
        accumulator |= byte << bits
        bits += 8
        while bits >= 7:
            result.append(accumulator & 0x7F)
            accumulator >>= 7
            bits -= 7
    if bits:
        result.append(accumulator)
    return bytes(result)


def unpack(data: bytes, raw_length: int) -> bytes:
    """Unpack MIDI bytes, including a partial final group."""
    if raw_length < 0 or len(data) != (raw_length * 8 + 6) // 7:
        raise ValueError("packed data length does not match the expected raw length")
    accumulator = bits = 0
    result = bytearray()
    for byte in data:
        if byte > 0x7F:
            raise ValueError("SysEx data must contain only 7-bit bytes")
        accumulator |= byte << bits
        bits += 7
        while bits >= 8 and len(result) < raw_length:
            result.append(accumulator & 0xFF)
            accumulator >>= 8
            bits -= 8
    if len(result) != raw_length:
        raise ValueError("incomplete packed data")
    return bytes(result)


@dataclass(frozen=True)
class Dump:
    opcode: int
    slot: int
    payload: bytes

    def __post_init__(self) -> None:
        if self.opcode not in DUMP_TYPES:
            raise ValueError(f"unsupported dump opcode: {self.opcode:#x}")
        length, maximum, _ = DUMP_TYPES[self.opcode]
        _bounded(self.slot, maximum, "slot")
        if len(self.payload) != length or any(b > 127 for b in self.payload):
            raise ValueError(f"dump payload must be {length} 7-bit bytes")

    def data(self) -> bytes:
        return HEADER + bytes((self.opcode, self.slot)) + self.payload

    def frame(self) -> bytes:
        return b"\xF0" + self.data() + b"\xF7"

    @classmethod
    def from_data(cls, data: bytes) -> "Dump":
        if len(data) < 6 or not data.startswith(HEADER):
            raise ValueError("not a QS-family dump")
        return cls(data[4], data[5], data[6:])

    def retarget(self, opcode: int, slot: int) -> "Dump":
        if (self.opcode, opcode) not in ((0, 0), (0, 2), (2, 0), (2, 2), (6, 6), (14, 14)):
            raise ValueError("incompatible dump and target types")
        return Dump(opcode, slot, self.payload)


def parse_frames(blob: bytes) -> list[Dump]:
    """Parse concatenated complete QS dump frames; reject all stray bytes."""
    if not blob:
        raise ValueError("empty SysEx file")
    frames = []
    position = 0
    while position < len(blob):
        if blob[position] != 0xF0:
            raise ValueError(f"expected SysEx start at byte {position}")
        end = blob.find(b"\xF7", position + 1)
        if end == -1:
            raise ValueError("unterminated SysEx frame")
        frames.append(Dump.from_data(blob[position + 1:end]))
        position = end + 1
    return frames


def request_data(opcode: int, slot: int) -> bytes:
    if opcode not in DUMP_TYPES:
        raise ValueError("unsupported dump type")
    _, maximum, request = DUMP_TYPES[opcode]
    _bounded(slot, maximum, "slot")
    return HEADER + bytes((request, slot))


def edit_data(mode: int, function: int, sound: int, page: int,
              channel: int, pot: int, value: int) -> bytes:
    for v, maximum, name in ((mode, 3, "mode"), (function, 31, "function"),
                             (sound, 3, "sound"), (page, 31, "page"),
                             (channel, 15, "channel"), (pot, 3, "pot")):
        _bounded(v, maximum, name)
    if not isinstance(value, int) or isinstance(value, bool) or not -128 <= value <= 255:
        raise ValueError("value must be an integer from -128 to 255")
    value &= 0xFF
    return HEADER + bytes((0x10, mode << 5 | function, sound << 5 | page,
                           channel << 3 | pot << 1 | value >> 7, value & 0x7F))


def inspect_program(dump: Dump) -> dict:
    if dump.opcode not in (0, 2):
        raise ValueError("a program dump is required")
    raw = unpack(dump.payload, 350)
    common = int.from_bytes(raw[:10], "little")
    codes = [(common >> (8 + 7 * i)) & 0x7F for i in range(10)]
    sounds = []
    for i in range(4):
        offset = 10 + i * 85
        drum = bool(raw[offset] & 1)
        enabled_byte = 81 if drum else 84
        enabled_bit = 0 if drum else 3
        sounds.append({"sound": i + 1, "type": "drum" if drum else "keyboard",
                       "enabled": bool(raw[offset + enabled_byte] & (1 << enabled_bit))})
    return {"slot": dump.slot, "name_codes": codes, "sounds": sounds}
