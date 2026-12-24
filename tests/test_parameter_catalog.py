import unittest
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timezone
from unittest.mock import patch

from alesis_qs6 import (
    DumpResult,
    PARAMETER_CATALOG,
    OfflineDump,
    ParameterCatalog,
    RawField,
    RawFramePreservation,
    VerifiedControl,
)


class ParameterCatalogTests(unittest.TestCase):
    def test_unverified_program_and_effects_fields_are_not_editable(self):
        for category in ("Program", "Effects"):
            with self.subTest(category=category):
                self.assertEqual(PARAMETER_CATALOG.editable_controls(category), ())
                with self.assertRaises(KeyError):
                    PARAMETER_CATALOG.control(category, "unknown")

    def test_program_candidates_remain_raw_and_hidden(self):
        names = {"Filter Cutoff", "Amp Attack", "Amp Decay", "Amp Sustain", "Amp Release"}
        raw_names = {field.name for field in PARAMETER_CATALOG.raw_fields
                     if field.category == "Program"}
        self.assertTrue(names <= raw_names)
        for name in names:
            with self.subTest(name=name), self.assertRaises(KeyError):
                PARAMETER_CATALOG.control("Program", name)

    def test_verified_control_exposes_mapping_and_normalized_values(self):
        control = VerifiedControl(
            category="Program",
            name="Synthetic",
            function=14,
            page=2,
            pot=1,
            sound_scope="sound",
            minimum=-1,
            normalized_values=(-10.0, 0.0, 20.0),
            unit="dB",
            preservation=RawFramePreservation("synthetic bits in packed payload"),
            verification="synthetic test evidence, not hardware evidence",
        )
        catalog = ParameterCatalog((control,))
        self.assertEqual(catalog.editable_controls("Program"), (control,))
        self.assertIs(catalog.control("Program", "Synthetic"), control)
        self.assertEqual((control.minimum, control.maximum, control.unit), (-1, 1, "dB"))
        self.assertEqual((control.function, control.page, control.pot), (14, 2, 1))
        self.assertEqual([control.normalize(n) for n in (-1, 0, 1)], [-10.0, 0.0, 20.0])
        self.assertTrue(control.preservation.preserve_entire_frame)

    def test_raw_fields_are_inspectable_but_never_editable(self):
        unknown = RawField("Effects", "unverified effects data",
                           RawFramePreservation("entire original frame"))
        catalog = ParameterCatalog(raw_fields=(unknown,))
        self.assertEqual(catalog.raw_fields, (unknown,))
        self.assertEqual(catalog.editable_controls("Effects"), ())
        with self.assertRaises(KeyError):
            catalog.control("Effects", unknown.name)
        with self.assertRaises(ValueError):
            ParameterCatalog(controls=(unknown,))

    def test_explicit_promotion_moves_only_reviewed_field_to_editable_controls(self):
        reviewed = RawField("Program", "Synthetic", RawFramePreservation("entire frame"))
        uncertain = RawField("Program", "Uncertain", RawFramePreservation("entire frame"))
        control = VerifiedControl(
            "Program", "Synthetic", 1, 2, 3, "sound", 0, (0.0, 1.0), "%",
            RawFramePreservation("synthetic"), "synthetic evidence for test only",
        )
        original = ParameterCatalog(raw_fields=(reviewed, uncertain))
        promoted = original.promote(control)
        self.assertEqual(original.editable_controls("Program"), ())
        self.assertEqual(promoted.editable_controls("Program"), (control,))
        self.assertEqual(promoted.raw_fields, (uncertain,))
        with self.assertRaises(KeyError):
            promoted.control("Program", "Uncertain")

    def test_promotion_rejects_unmatched_or_unverified_definitions(self):
        raw = RawField("Program", "Synthetic", RawFramePreservation("entire frame"))
        control = VerifiedControl(
            "Program", "Synthetic", 1, 2, 3, "sound", 0, (0.0,), "%",
            RawFramePreservation("synthetic"), "synthetic evidence for test only",
        )
        catalog = ParameterCatalog(raw_fields=(raw,))
        for invalid in (raw, replace(control, name="Other"),
                        replace(control, category="Effects")):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                catalog.promote(invalid)
        with self.assertRaises(ValueError):
            catalog.promote(control).promote(control)

    def test_program_and_effects_are_preserved_offline_without_mutating_sources(self):
        for opcode, category, length in ((0, "Program", 400), (2, "Program Edit Buffer", 400),
                                         (6, "Effects", 75)):
            with self.subTest(category=category, opcode=opcode):
                source = bytearray(b"\xf0\x00\x00\x0e\x0e" + bytes((opcode, 3))
                                   + bytes(i % 128 for i in range(length)) + b"\xf7")
                original = bytes(source)
                offline = OfflineDump(source, revision="0200")
                source[7] ^= 1
                self.assertEqual(offline.raw_frame, original)
                self.assertEqual((offline.category, offline.selector, offline.revision),
                                 (category, 3, "0200"))
                self.assertEqual(offline.editable_controls, ())
                result = DumpResult(category, 3, "0200", len(original),
                                    datetime(2026, 1, 1, tzinfo=timezone.utc), original)
                self.assertEqual(OfflineDump.from_result(result), offline)

    def test_existing_read_result_retains_its_revision_and_frame(self):
        frame = b"\xf0\x00\x00\x0e\x0e\x06\x05" + bytes(75) + b"\xf7"
        result = DumpResult("Effects", 5, "0200", len(frame),
                            datetime(2026, 1, 1, tzinfo=timezone.utc), frame)
        offline = OfflineDump.from_result(result)
        self.assertEqual((offline.raw_frame, offline.revision), (frame, "0200"))

    def test_program_edit_buffer_uses_program_control_definitions(self):
        control = VerifiedControl(
            "Program", "Synthetic", 1, 2, 3, "sound", 0, (0.0,), "%",
            RawFramePreservation("synthetic"), "synthetic test",
        )
        raw = RawField("Program", "Synthetic", RawFramePreservation("entire frame"))
        frame = b"\xf0\x00\x00\x0e\x0e\x02\x00" + bytes(400) + b"\xf7"
        catalog = ParameterCatalog(raw_fields=(raw,)).promote(control)
        with patch("alesis_qs6.offline.PARAMETER_CATALOG", catalog):
            self.assertEqual(OfflineDump(frame).editable_controls, (control,))

    def test_invalid_values_and_invalid_definitions_are_rejected(self):
        control = VerifiedControl(
            "Effects", "Synthetic", 1, 2, 3, "global", 0, (0.0, 0.5, 1.0), "%",
            RawFramePreservation("synthetic"), "synthetic test",
        )
        for value in (-1, 3, True, 1.0, "1"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                control.normalize(value)
        for changes in ({"function": 32}, {"page": -1}, {"pot": True},
                        {"category": "Mix"}, {"verification": ""},
                        {"normalized_values": ()}, {"normalized_values": (float("nan"),)},
                        {"normalized_values": (float("inf"),)}, {"minimum": 255,
                        "normalized_values": (0, 1)}, {"normalized_values": (10**1000,)},
                        {"preservation": None}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(control, **changes)
        with self.assertRaises(ValueError):
            ParameterCatalog((control, control))

    def test_rejects_malformed_unsupported_or_multiple_frames_and_bad_metadata(self):
        frame = b"\xf0\x00\x00\x0e\x0e\x06\x05" + bytes(75) + b"\xf7"
        mix = b"\xf0\x00\x00\x0e\x0e\x0e\x05" + bytes(158) + b"\xf7"
        for invalid in (b"", frame[:-1], frame[:-2] + b"\x80\xf7", mix,
                        frame + frame, frame + b"\x00"):
            with self.subTest(invalid=invalid[:8]), self.assertRaises(ValueError):
                OfflineDump(invalid)
        result = DumpResult("Effects", 5, "0200", len(frame),
                            datetime(2026, 1, 1, tzinfo=timezone.utc), frame)
        for changes in ({"category": "Program"}, {"selector": 4}, {"frame_length": 1}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                OfflineDump.from_result(replace(result, **changes))
        with self.assertRaises(FrozenInstanceError):
            OfflineDump(frame).raw_frame = b""


if __name__ == "__main__":
    unittest.main()
