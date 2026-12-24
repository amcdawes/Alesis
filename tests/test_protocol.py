import unittest

from qs6.protocol import Dump, edit_data, inspect_program, pack, parse_frames, unpack


class ProtocolTests(unittest.TestCase):
    def test_reference_vector(self):
        raw = bytes([0xFF, 0x80, 0x01, 0xAB, 0xCD, 0xEF, 0x42])
        expected = bytes([0x7F, 0x01, 0x06, 0x58, 0x5A, 0x79, 0x3B, 0x21])
        self.assertEqual(pack(raw), expected)
        self.assertEqual(unpack(expected, 7), raw)

    def test_partial_groups_for_dump_lengths(self):
        for size in (0, 1, 2, 6, 7, 8, 65, 138, 350):
            with self.subTest(size=size):
                raw = bytes((n * 37 + 127) % 256 for n in range(size))
                packed = pack(raw)
                self.assertEqual(len(packed), (size * 8 + 6) // 7)
                self.assertEqual(unpack(packed, size), raw)

    def test_reject_invalid_packing_and_frames(self):
        with self.assertRaises(ValueError):
            unpack(b"\x80", 1)
        with self.assertRaises(ValueError):
            unpack(b"\x00", 1)
        program = Dump(0, 9, bytes(400))
        self.assertEqual(parse_frames(program.frame()), [program])
        for data in (b"", program.frame()[:-1], program.frame() + b"\x00",
                     b"\xf0\x00\xf7", program.frame()[:-2] + b"\x80\xf7"):
            with self.subTest(data=data[:8]), self.assertRaises(ValueError):
                parse_frames(data)

    def test_direct_edit_matches_notebook_and_signed_values(self):
        self.assertEqual(edit_data(2, 14, 0, 0, 0, 1, 50).hex(), "00000e0e104e000232")
        self.assertEqual(edit_data(2, 3, 3, 23, 15, 3, -99).hex(), "00000e0e1043777f1d")
        with self.assertRaises(ValueError):
            edit_data(2, 14, 4, 0, 0, 0, 0)

    def test_program_layout_and_sound_modes(self):
        raw = bytearray(350)
        codes = [1, 17, 33, 2, 4, 7, 31, 63, 94, 95]
        common = sum(code << (8 + 7 * i) for i, code in enumerate(codes))
        raw[:10] = common.to_bytes(10, "little")
        raw[10 + 84] |= 1 << 3
        raw[95] |= 1
        raw[95 + 81] |= 1
        result = inspect_program(Dump(0, 2, pack(raw)))
        self.assertEqual(result["name_codes"], codes)
        self.assertEqual([(s["type"], s["enabled"]) for s in result["sounds"]],
                         [("keyboard", True), ("drum", True),
                          ("keyboard", False), ("keyboard", False)])

    def test_retarget_requires_compatible_dump_type(self):
        dump = Dump(0, 2, bytes(400))
        self.assertEqual(dump.retarget(2, 0).frame()[5:7], b"\x02\x00")
        with self.assertRaises(ValueError):
            dump.retarget(6, 2)


if __name__ == "__main__":
    unittest.main()
