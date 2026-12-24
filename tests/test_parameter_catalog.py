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
    def test_offline_controls_require_confirmed_revision_and_edit_buffer(self):
        names = {"Filter Cutoff", "Amp Attack", "Amp Decay", "Amp Sustain", "Amp Release"}
        for opcode, selector, revision, expected in (
            (2, 0, "0200", names),
            (2, 0, None, set()),
            (2, 0, "0100", set()),
            (2, 3, "0200", set()),
            (0, 0, "0200", set()),
            (6, 0, "0200", set()),
        ):
            with self.subTest(opcode=opcode, selector=selector, revision=revision):
                length = 75 if opcode == 6 else 400
                frame = (b"\xf0\x00\x00\x0e\x0e" + bytes((opcode, selector))
                         + bytes(length) + b"\xf7")
                snapshot = OfflineDump(frame, revision)
                self.assertEqual({control.name for control in snapshot.editable_controls},
                                 expected)
                self.assertEqual(snapshot.raw_frame, frame)
                result = DumpResult(snapshot.category, selector, revision, len(frame),
                                    datetime(2026, 1, 1, tzinfo=timezone.utc), frame)
                self.assertEqual(OfflineDump.from_result(result), snapshot)
                self.assertEqual(OfflineDump.from_result(result).editable_controls,
                                 snapshot.editable_controls)
                for control in snapshot.editable_controls:
                    self.assertEqual(control.sound_scope, "Sound 1")
                    self.assertEqual((control.verified_revision, control.verified_dump_category),
                                     ("0200", "Program Edit Buffer"))
                    for invalid in (-1, 100):
                        with self.assertRaises(ValueError):
                            control.normalize(invalid)

    def test_hardware_verified_program_controls_are_published_for_sound_one(self):
        expected = {
            "Filter Cutoff": (4, 0, 0, 38),
            "Amp Attack": (14, 0, 0, 10),
            "Amp Decay": (14, 0, 1, 99),
            "Amp Sustain": (14, 0, 2, 0),
            "Amp Release": (14, 0, 3, 33),
        }
        controls = PARAMETER_CATALOG.editable_controls("Program")
        self.assertEqual({control.name for control in controls}, set(expected))
        for name, (function, page, pot, baseline) in expected.items():
            with self.subTest(name=name):
                control = PARAMETER_CATALOG.control("Program", name)
                self.assertEqual((control.function, control.page, control.pot),
                                 (function, page, pot))
                self.assertEqual(control.sound_scope, "Sound 1")
                self.assertEqual((control.minimum, control.maximum, control.unit),
                                 (0, 99, "0-99"))
                self.assertEqual(control.normalized_values,
                                 tuple(float(value) for value in range(100)))
                self.assertEqual((control.normalize(0), control.normalize(64),
                                  control.normalize(99)), (0.0, 64.0, 99.0))
                self.assertIn("QS6 revision 0200", control.verification)
                self.assertIn(f"baseline {baseline}", control.verification)
                self.assertIn("edit 64 read back exactly", control.verification)
                self.assertIn(f"restored exactly to baseline {baseline}",
                              control.verification)
                self.assertIn("Endpoint tests 0 and 99 both read back exactly",
                              control.verification)
                self.assertIn("legacy packed Program frame",
                              control.preservation.location)
                self.assertTrue(control.preservation.preserve_entire_frame)

    def test_promoted_program_controls_are_removed_from_raw_fields(self):
        promoted_names = {
            "Filter Cutoff", "Amp Attack", "Amp Decay", "Amp Sustain", "Amp Release"
        }
        raw_names = {field.name for field in PARAMETER_CATALOG.raw_fields
                     if field.category == "Program"}
        self.assertTrue(promoted_names.isdisjoint(raw_names))
        self.assertIn("unverified Program data", raw_names)
        self.assertEqual(PARAMETER_CATALOG.editable_controls("Effects"), ())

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
                self.assertEqual({control.name for control in offline.editable_controls},
                                 set())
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
            verified_revision="0200", verified_dump_category="Program Edit Buffer",
        )
        raw = RawField("Program", "Synthetic", RawFramePreservation("entire frame"))
        frame = b"\xf0\x00\x00\x0e\x0e\x02\x00" + bytes(400) + b"\xf7"
        catalog = ParameterCatalog(raw_fields=(raw,)).promote(control)
        with patch("alesis_qs6.offline.PARAMETER_CATALOG", catalog):
            self.assertEqual(OfflineDump(frame, "0200").editable_controls, (control,))
            self.assertEqual(OfflineDump(frame).editable_controls, ())

        unscoped = replace(control, verified_revision=None, verified_dump_category=None)
        with patch("alesis_qs6.offline.PARAMETER_CATALOG", ParameterCatalog((unscoped,))):
            self.assertEqual(OfflineDump(frame, "0200").editable_controls, ())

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
