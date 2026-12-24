import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
from threading import Event, Thread

from alesis_qs6 import (
    ProgramVerificationSession,
    PARAMETER_CATALOG,
    QS6Connection,
    RawField,
    RawFramePreservation,
    VerificationCandidate,
)


IDENTITY = bytes.fromhex("f0 7e 7f 06 02 00 00 0e 0e 00 03 00 30 32 30 30 f7")


def frame(value):
    return bytes.fromhex("f0 00 00 0e 0e 02 00") + bytes([value]) + bytes(399) + b"\xf7"


class SimulatedTransport:
    def __init__(self):
        self.pending = []
        self.sent = []
        self.value = 7

    def open(self, input_name, output_name):
        pass

    def close(self):
        pass

    def send(self, message):
        self.sent.append(message)
        if message[1:5] == bytes.fromhex("7e 7f 06 01"):
            self.pending.append(IDENTITY)
        elif message[5] == 3:
            self.pending.append(frame(self.value))
        elif message[5] == 16:
            self.value = message[-2]

    def receive(self, timeout):
        return self.pending.pop(0) if self.pending else None


def candidate(value=9):
    return VerificationCandidate(RawField("Program", "Synthetic", RawFramePreservation("entire frame")),
                                 4, 2, 1, 0, value,
                                 lambda result: result.raw_frame[7])


class VerificationTests(unittest.TestCase):
    def connect(self, transport):
        return QS6Connection.open("in", "out", transport=transport)

    def test_baseline_is_presented_before_even_unconditional_approval(self):
        transport = SimulatedTransport()
        session = ProgramVerificationSession(self.connect(transport), opt_in=True)
        output = StringIO()

        def approve(preview):
            text = output.getvalue()
            self.assertIn(frame(7).hex(), text)
            self.assertIn("Baseline value: 7", text)
            self.assertIn("Synthetic", text)
            self.assertIn("function=4 page=2 pot=1 sound=0", text)
            self.assertIn("Test value: 9", text)
            return True

        with redirect_stdout(output):
            result = session.verify(candidate(), approve, lambda p, r: True)
        self.assertEqual(result.status, "restored")

    def test_presentation_failure_prevents_approval_and_edits(self):
        class BrokenOutput(StringIO):
            def flush(self):
                raise OSError("display unavailable")

        transport = SimulatedTransport()
        session = ProgramVerificationSession(self.connect(transport), opt_in=True)
        with redirect_stdout(BrokenOutput()):
            result = session.verify(candidate(), lambda p: self.fail("must not approve"),
                                    lambda p, r: True)
        self.assertEqual(result.status, "uncertain")
        self.assertEqual([msg[5] for msg in transport.sent[1:]], [3])

    def test_unchanged_baseline_is_still_presented(self):
        transport = SimulatedTransport()
        session = ProgramVerificationSession(self.connect(transport), opt_in=True)
        output = StringIO()
        with redirect_stdout(output):
            result = session.verify(candidate(7), lambda p: self.fail("same value"),
                                    lambda p, r: True)
        self.assertEqual(result.status, "uncertain")
        self.assertIn(frame(7).hex(), output.getvalue())
        self.assertIn("Baseline value: 7", output.getvalue())

    def test_approved_probe_reads_baseline_edits_reads_and_restores(self):
        transport = SimulatedTransport()
        connection = QS6Connection.open("in", "out", transport=transport)
        session = ProgramVerificationSession(connection, opt_in=True)
        approvals = []

        observations = []
        result = session.verify(candidate(), lambda preview: approvals.append(preview) or True,
                                lambda preview, readback: observations.append(readback) or True)

        self.assertEqual(result.status, "restored")
        self.assertEqual(approvals[0].baseline.raw_frame, frame(7))
        self.assertEqual((approvals[0].baseline_value, approvals[0].test_value), (7, 9))
        self.assertEqual(result.readback.raw_frame, frame(9))
        self.assertEqual(observations[0].raw_frame, frame(9))
        self.assertEqual(result.restored.raw_frame, frame(7))
        self.assertEqual([msg[5] for msg in transport.sent[1:]], [3, 16, 3, 16, 3])
        self.assertEqual(transport.sent[2], bytes.fromhex("f0 00 00 0e 0e 10 44 02 02 09 f7"))
        self.assertEqual(transport.value, 7)

    def test_failed_observation_stops_without_an_unapproved_followup(self):
        transport = SimulatedTransport()
        connection = QS6Connection.open("in", "out", transport=transport)
        session = ProgramVerificationSession(connection, opt_in=True)

        result = session.verify(candidate(), lambda preview: True,
                                lambda preview, readback: False)

        self.assertEqual(result.status, "uncertain")
        self.assertTrue(session.uncertain)
        self.assertEqual([msg[5] for msg in transport.sent[1:]], [3, 16, 3])
        with self.assertRaises(RuntimeError):
            session.verify(candidate(), lambda preview: True, lambda preview, readback: True)

    def test_opt_in_and_per_attempt_approval_are_required(self):
        transport = SimulatedTransport()
        connection = self.connect(transport)
        for value in (False, 1, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ProgramVerificationSession(connection, opt_in=value)
        session = ProgramVerificationSession(connection, opt_in=True)
        previews = []
        for _ in range(2):
            result = session.verify(candidate(), lambda p: previews.append(p) or False,
                                    lambda p, r: self.fail("no edit was approved"))
            self.assertEqual(result.status, "declined")
        self.assertEqual([p.baseline_value for p in previews], [7, 7])
        self.assertEqual([msg[5] for msg in transport.sent[1:]], [3, 3])

    def test_mismatch_and_timeout_stop_sequence_without_restoration(self):
        class BadReadback(SimulatedTransport):
            def __init__(self, timeout):
                super().__init__()
                self.requests = 0
                self.timeout = timeout

            def send(self, message):
                super().send(message)
                if message[5] == 3:
                    self.requests += 1
                    if self.requests == 2:
                        self.pending.pop()
                        if not self.timeout:
                            self.pending.append(frame(8))

        for timeout in (False, True):
            with self.subTest(timeout=timeout):
                transport = BadReadback(timeout)
                session = ProgramVerificationSession(self.connect(transport), opt_in=True)
                result = session.verify(candidate(), lambda p: True,
                                        lambda p, r: self.fail("mismatch must stop"))
                self.assertEqual(result.status, "uncertain")
                self.assertEqual(result.preview.baseline.raw_frame, frame(7))
                self.assertEqual([msg[5] for msg in transport.sent[1:]], [3, 16, 3])
                with self.assertRaises(RuntimeError):
                    session.verify(candidate(), lambda p: True, lambda p, r: True)

    def test_short_readback_stops_without_retrying_or_restoring(self):
        class ShortReadback(SimulatedTransport):
            def __init__(self):
                super().__init__()
                self.requests = 0

            def send(self, message):
                super().send(message)
                if message[5] == 3:
                    self.requests += 1
                    if self.requests == 2:
                        self.pending[-1] = self.pending[-1][:345] + self.pending[-1][348:]

        transport = ShortReadback()
        session = ProgramVerificationSession(self.connect(transport), opt_in=True)
        result = session.verify(candidate(), lambda p: True, lambda p, r: True)

        self.assertEqual(result.status, "uncertain")
        self.assertEqual(len(result.error_frame), 405)
        self.assertEqual([msg[5] for msg in transport.sent[1:]], [3, 16, 3])
        self.assertTrue(session.uncertain)

    def test_restore_mismatch_is_uncertain_and_retains_all_received_frames(self):
        class BadRestore(SimulatedTransport):
            def send(self, message):
                super().send(message)
                if message[5] == 16 and message[-2] == 7:
                    self.value = 6

        transport = BadRestore()
        session = ProgramVerificationSession(self.connect(transport), opt_in=True)
        result = session.verify(candidate(), lambda p: True, lambda p, r: True)
        self.assertEqual(result.status, "uncertain")
        self.assertEqual(result.readback.raw_frame, frame(9))
        self.assertEqual(result.restored.raw_frame, frame(6))

    def test_invalid_dump_is_uncertain_and_preserved_for_diagnosis(self):
        class InvalidDump(SimulatedTransport):
            def send(self, message):
                super().send(message)
                if message[5] == 3:
                    self.pending[-1] = frame(7)[:7] + b"\x80" + frame(7)[8:]

        transport = InvalidDump()
        session = ProgramVerificationSession(self.connect(transport), opt_in=True)
        outcome = session.verify(candidate(), lambda p: True, lambda p, r: True)
        self.assertEqual(outcome.status, "uncertain")
        self.assertEqual(outcome.error_frame[7], 0x80)
        self.assertEqual([msg[5] for msg in transport.sent[1:]], [3])

    def test_send_failure_and_restore_timeout_stop_further_edits(self):
        class FailingTransport(SimulatedTransport):
            def __init__(self, fail_send):
                super().__init__()
                self.fail_send = fail_send
                self.reads = 0

            def send(self, message):
                if message[5] == 16 and self.fail_send:
                    self.sent.append(message)
                    raise OSError("send failed")
                super().send(message)
                if message[5] == 3:
                    self.reads += 1
                    if self.reads == 3:
                        self.pending.pop()

        for fail_send in (True, False):
            with self.subTest(fail_send=fail_send):
                transport = FailingTransport(fail_send)
                session = ProgramVerificationSession(self.connect(transport), opt_in=True)
                outcome = session.verify(candidate(), lambda p: True, lambda p, r: True)
                self.assertEqual(outcome.status, "uncertain")
                self.assertEqual([msg[5] for msg in transport.sent[1:]],
                                 [3, 16] if fail_send else [3, 16, 3, 16, 3])
                with self.assertRaises(RuntimeError):
                    session.verify(candidate(), lambda p: True, lambda p, r: True)

    def test_stale_frames_are_discarded_before_each_read(self):
        class StaleTransport(SimulatedTransport):
            def send(self, message):
                super().send(message)
                if message[5] == 16:
                    self.pending.append(frame(99))

        transport = StaleTransport()
        session = ProgramVerificationSession(self.connect(transport), opt_in=True)
        transport.pending.append(frame(88))
        result = session.verify(candidate(), lambda p: True, lambda p, r: True)
        self.assertEqual(result.status, "restored")
        self.assertEqual(result.preview.baseline.raw_frame, frame(7))
        self.assertEqual(result.readback.raw_frame, frame(9))

    def test_invalid_or_unchanged_baseline_stops_without_edit(self):
        for decoder in (lambda result: True, lambda result: 9, lambda result: 256):
            with self.subTest(decoder=decoder):
                transport = SimulatedTransport()
                session = ProgramVerificationSession(self.connect(transport), opt_in=True)
                proposed = VerificationCandidate(candidate().field, 4, 2, 1, 0, 9, decoder)
                result = session.verify(proposed, lambda p: self.fail("invalid baseline"),
                                        lambda p, r: True)
                self.assertEqual(result.status, "uncertain")
                self.assertEqual(result.baseline.raw_frame, frame(7))
                self.assertEqual([msg[5] for msg in transport.sent[1:]], [3])

    def test_non_integer_restored_value_is_not_accepted_as_matching(self):
        transport = SimulatedTransport()
        transport.value = 1
        session = ProgramVerificationSession(self.connect(transport), opt_in=True)
        calls = iter((1, 9, True))
        proposed = VerificationCandidate(candidate().field, 4, 2, 1, 0, 9,
                                         lambda result: next(calls))
        result = session.verify(proposed, lambda p: True, lambda p, r: True)
        self.assertEqual(result.status, "uncertain")

    def test_uncertainty_cannot_be_bypassed_by_a_new_session_on_same_connection(self):
        transport = SimulatedTransport()
        connection = self.connect(transport)
        first = ProgramVerificationSession(connection, opt_in=True)
        second = ProgramVerificationSession(connection, opt_in=True)
        first.verify(candidate(), lambda p: True, lambda p, r: False)
        with self.assertRaises(RuntimeError):
            second.verify(candidate(), lambda p: True, lambda p, r: True)
        self.assertEqual([msg[5] for msg in transport.sent[1:]], [3, 16, 3])

    def test_only_unverified_program_fields_are_candidates(self):
        for field in ("Synthetic", RawField("Effects", "Synthetic", RawFramePreservation("frame"))):
            with self.subTest(field=field), self.assertRaises(ValueError):
                VerificationCandidate(field, 4, 2, 1, 0, 9, lambda r: 7)

    def test_candidate_rejects_unrepresentable_mapping_scope_and_value(self):
        for changes in ({"function": 32}, {"page": -1}, {"pot": 4},
                        {"sound": 4}, {"sound": True}, {"test_value": 256}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(candidate(), **changes)

    def test_restored_probe_does_not_promote_a_candidate(self):
        raw = next(field for field in PARAMETER_CATALOG.raw_fields
                   if field.name == "unverified Program data")
        proposed = replace(candidate(), field=raw)
        session = ProgramVerificationSession(self.connect(SimulatedTransport()), opt_in=True)
        result = session.verify(proposed, lambda p: True, lambda p, r: True)
        self.assertEqual(result.status, "restored")
        self.assertIn(raw, PARAMETER_CATALOG.raw_fields)
        with self.assertRaises(KeyError):
            PARAMETER_CATALOG.control("Program", raw.name)

    def test_interruption_after_edit_latches_uncertainty(self):
        transport = SimulatedTransport()
        connection = self.connect(transport)
        session = ProgramVerificationSession(connection, opt_in=True)

        def interrupt(preview, readback):
            raise KeyboardInterrupt()

        with self.assertRaises(KeyboardInterrupt):
            session.verify(candidate(), lambda p: True, interrupt)
        self.assertTrue(session.uncertain)
        with self.assertRaises(RuntimeError):
            session.verify(candidate(), lambda p: True, lambda p, r: True)

    def test_approval_callback_cannot_nest_verification(self):
        transport = SimulatedTransport()
        connection = self.connect(transport)
        first = ProgramVerificationSession(connection, opt_in=True)
        second = ProgramVerificationSession(connection, opt_in=True)

        def approve(preview):
            with self.assertRaises(RuntimeError):
                second.verify(candidate(), lambda p: True, lambda p, r: True)
            return True

        self.assertEqual(first.verify(candidate(), approve, lambda p, r: True).status,
                         "restored")
        self.assertEqual([msg[5] for msg in transport.sent[1:]], [3, 16, 3, 16, 3])

    def test_entire_verification_is_serialized_against_other_reads(self):
        class ConcurrentTransport(SimulatedTransport):
            def send(self, message):
                super().send(message)
                if message[5] == 1:
                    self.pending.append(frame(0)[:5] + b"\x00\x04" + bytes(400) + b"\xf7")

        transport = ConcurrentTransport()
        connection = self.connect(transport)
        session = ProgramVerificationSession(connection, opt_in=True)
        waiting, release, read_started, read_done = Event(), Event(), Event(), Event()
        outcomes = []

        def approve(preview):
            waiting.set()
            release.wait(2)
            return True

        def read():
            read_started.set()
            connection.read_program(4)
            read_done.set()

        probe = Thread(target=lambda: outcomes.append(session.verify(candidate(), approve,
                                                                      lambda p, r: True)))
        reader = Thread(target=read)
        probe.start()
        self.assertTrue(waiting.wait(2))
        reader.start()
        self.assertTrue(read_started.wait(2))
        try:
            self.assertFalse(read_done.wait(0.05))
        finally:
            release.set()
            probe.join(2)
            reader.join(2)
        self.assertTrue(read_done.is_set())
        self.assertEqual(outcomes[0].status, "restored")
        self.assertEqual([msg[5] for msg in transport.sent[1:]], [3, 16, 3, 16, 3, 1])


if __name__ == "__main__":
    unittest.main()
