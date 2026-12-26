import unittest
from threading import Barrier, Event, Thread
from time import monotonic, sleep

from alesis_qs6 import OfflineDump, ProvisionalProgramLiveSession, QS6Connection
from qs6.protocol import pack


IDENTITY = bytes.fromhex("f0 7e 7f 06 02 00 00 0e 0e 00 03 00 30 32 30 30 f7")


class SimulatedQS6:
    def __init__(self):
        self.pending = []
        self.sent = []
        self.raw = bytearray(350)
        self.raw[21] = 76
        self.raw[77:81] = bytes([172, 24, 3, 66])

    def open(self, input_name, output_name):
        pass

    def close(self):
        pass

    def send(self, message):
        self.sent.append(message)
        if message == bytes.fromhex("f0 7e 7f 06 01 f7"):
            self.pending.append(IDENTITY)
        elif message == bytes.fromhex("f0 00 00 0e 0e 03 00 f7"):
            self.pending.append(bytes.fromhex("f0 00 00 0e 0e 02 00")
                                + pack(self.raw) + b"\xf7")
        elif message == bytes.fromhex("f0 00 00 0e 0e 10 44 00 00 40 f7"):
            self.raw[21] = 128
        elif message == bytes.fromhex("f0 00 00 0e 0e 10 44 00 00 14 f7"):
            self.raw[21] = 40
        elif message[5:8] == bytes.fromhex("10 4e 00") and message[-2] == 64:
            recorded = {
                0: [12, 28, 3, 66],
                2: [172, 0, 2, 66],
                4: [172, 24, 3, 67],
                6: [172, 24, 3, 128],
            }
            self.raw[77:81] = bytes(recorded[message[8]])

    def receive(self, timeout):
        return self.pending.pop(0) if self.pending else None


class LiveProgramTests(unittest.TestCase):
    def test_explicit_live_mode_coalesces_and_verifies_final_value(self):
        transport = SimulatedQS6()
        connection = QS6Connection.open("in", "out", transport=transport)
        live = ProvisionalProgramLiveSession(connection)

        self.assertEqual(live.controls, ())
        self.assertEqual(len(transport.sent), 1)
        with self.assertRaises(RuntimeError):
            live.change("Filter Cutoff", 20)
        with self.assertRaises(ValueError):
            live.enter_live(approved=True)
        values = live.enter_live(approved=True, program_mode=True)
        self.assertEqual(values, {"Filter Cutoff": 38, "Amp Attack": 10,
                                  "Amp Decay": 99, "Amp Sustain": 0, "Amp Release": 33})
        self.assertIn("Filter Cutoff", live.controls)
        live.change("Filter Cutoff", 20)
        live.change("Filter Cutoff", 64)
        live.flush()

        self.assertEqual(transport.sent[1:], [
            bytes.fromhex("f0 00 00 0e 0e 03 00 f7"),
            bytes.fromhex("f0 00 00 0e 0e 10 44 00 00 40 f7"),
            bytes.fromhex("f0 00 00 0e 0e 03 00 f7"),
        ])
        self.assertFalse(live.uncertain)

    def test_recorded_midpoint_examples_for_each_program_control(self):
        for name, pot in (("Filter Cutoff", 0), ("Amp Attack", 0), ("Amp Decay", 1),
                          ("Amp Sustain", 2), ("Amp Release", 3)):
            with self.subTest(name=name):
                transport = SimulatedQS6()
                live = ProvisionalProgramLiveSession(
                    QS6Connection.open("in", "out", transport=transport))
                live.enter_live(approved=True, program_mode=True)
                live.change(name, 64)
                live.flush()
                edits = [frame for frame in transport.sent if len(frame) == 11]
                self.assertEqual(len(edits), 1)
                self.assertEqual(edits[0][8], pot * 2)

    def test_live_requires_approval_and_verified_device_scope(self):
        for revision in (b"0100", b"0200"):
            with self.subTest(revision=revision):
                transport = SimulatedQS6()
                transport_identity = IDENTITY.replace(b"0200", revision)
                original_send = transport.send

                def send(frame):
                    original_send(frame)
                    if frame == bytes.fromhex("f0 7e 7f 06 01 f7"):
                        transport.pending[-1] = transport_identity

                transport.send = send
                live = ProvisionalProgramLiveSession(
                    QS6Connection.open("in", "out", transport=transport))
                for approval in (False, None, 1):
                    with self.assertRaises(ValueError):
                        live.enter_live(approved=approval, program_mode=True)
                if revision != b"0200":
                    with self.assertRaises(ValueError):
                        live.enter_live(approved=True, program_mode=True)
                self.assertEqual(live.controls, ())
                self.assertEqual(len(transport.sent), 1)

    def test_bad_readback_and_disconnect_latch_uncertainty_and_stop_queue(self):
        class BadTransport(SimulatedQS6):
            def __init__(self, mode):
                super().__init__()
                self.mode = mode
                self.edited = False

            def send(self, message):
                if message[5] == 16:
                    self.edited = True
                    if self.mode == "disconnect":
                        self.sent.append(message)
                        raise OSError("disconnected")
                    if self.mode == "mismatch":
                        self.sent.append(message)
                        return
                super().send(message)
                if message[5] == 3 and self.edited:
                    if self.mode == "timeout":
                        self.pending.pop()
                    elif self.mode == "short":
                        self.pending[-1] = self.pending[-1][:-4] + b"\xf7"

        for mode in ("mismatch", "timeout", "short", "disconnect"):
            with self.subTest(mode=mode):
                transport = BadTransport(mode)
                connection = QS6Connection.open("in", "out", transport=transport)
                live = ProvisionalProgramLiveSession(connection)
                live.enter_live(approved=True, program_mode=True)
                live.change("Filter Cutoff", 64)
                live.change("Amp Attack", 64)
                with self.assertRaises(Exception) as caught:
                    live.flush()
                if mode == "mismatch":
                    self.assertIn("read-back mismatch", str(caught.exception))
                self.assertTrue(live.uncertain)
                self.assertEqual(live.controls, ())
                self.assertEqual(len([f for f in transport.sent if len(f) == 11]), 1)
                with self.assertRaises(RuntimeError):
                    live.flush()
                with self.assertRaises(RuntimeError):
                    ProvisionalProgramLiveSession(connection).enter_live(
                        approved=True, program_mode=True)

    def test_non_target_bit_corruption_stops_further_edits(self):
        class CorruptTransport(SimulatedQS6):
            def __init__(self, edit, location, mask):
                super().__init__()
                self.edit = edit
                self.location = location
                self.mask = mask

            def send(self, message):
                super().send(message)
                if message == self.edit:
                    self.raw[self.location] ^= self.mask

        cases = (
            ("Filter Cutoff", "Amp Attack", "f0 00 00 0e 0e 10 44 00 00 40 f7", 21, 1),
            ("Filter Cutoff", "Amp Attack", "f0 00 00 0e 0e 10 44 00 00 40 f7", 130, 1),
            ("Amp Attack", "Filter Cutoff", "f0 00 00 0e 0e 10 4e 00 00 40 f7", 77, 1),
            ("Amp Attack", "Filter Cutoff", "f0 00 00 0e 0e 10 4e 00 00 40 f7", 78, 8),
        )
        for name, next_name, edit, location, mask in cases:
            with self.subTest(name=name, location=location):
                transport = CorruptTransport(bytes.fromhex(edit), location, mask)
                live = ProvisionalProgramLiveSession(
                    QS6Connection.open("in", "out", transport=transport))
                live.enter_live(approved=True, program_mode=True)
                live.change(name, 64)
                live.change(next_name, 64)
                with self.assertRaisesRegex(ValueError, "non-target"):
                    live.flush()
                self.assertTrue(live.uncertain)
                self.assertEqual(len([frame for frame in transport.sent if len(frame) == 11]), 1)

    def test_readback_preserves_other_bits_at_value_and_byte_boundaries(self):
        cutoff_bytes = {0: 0, 1: 2, 15: 30, 16: 32, 63: 126, 64: 128, 99: 198}
        attack_bytes = {
            0: (12, 24), 1: (28, 24), 15: (252, 24), 16: (12, 25),
            63: (252, 27), 64: (12, 28), 99: (60, 30),
        }

        class BoundaryTransport(SimulatedQS6):
            def send(self, message):
                if message[5] == 16:
                    self.sent.append(message)
                    if message[6] == 0x44:
                        self.raw[21] = cutoff_bytes[message[-2]]
                    else:
                        self.raw[77:79] = bytes(attack_bytes[message[-2]])
                else:
                    super().send(message)

        for name in ("Filter Cutoff", "Amp Attack"):
            for value in (0, 1, 15, 16, 63, 64, 99):
                with self.subTest(name=name, value=value):
                    transport = BoundaryTransport()
                    live = ProvisionalProgramLiveSession(
                        QS6Connection.open("in", "out", transport=transport))
                    live.enter_live(approved=True, program_mode=True)
                    live.change(name, value)
                    live.flush()
                    self.assertFalse(live.uncertain)
                    self.assertEqual([frame[5] for frame in transport.sent[1:]], [3, 16, 3])

    def test_each_successful_readback_becomes_the_next_comparison_baseline(self):
        transport = SimulatedQS6()
        live = ProvisionalProgramLiveSession(
            QS6Connection.open("in", "out", transport=transport))
        live.enter_live(approved=True, program_mode=True)
        live.change("Filter Cutoff", 64)
        live.change("Amp Attack", 64)
        live.flush()
        self.assertFalse(live.uncertain)
        self.assertEqual([frame[5] for frame in transport.sent[1:]], [3, 16, 3, 16, 3])

    def test_only_one_live_session_owns_the_connection_until_leave(self):
        transport = SimulatedQS6()
        connection = QS6Connection.open("in", "out", transport=transport)
        first = ProvisionalProgramLiveSession(connection)
        second = ProvisionalProgramLiveSession(connection)
        first.enter_live(approved=True, program_mode=True)
        first.change("Filter Cutoff", 64)

        for session in (first, second):
            with self.assertRaisesRegex(RuntimeError, "busy"):
                session.enter_live(approved=True, program_mode=True)
        second.leave_live()
        with self.assertRaisesRegex(RuntimeError, "busy"):
            second.enter_live(approved=True, program_mode=True)
        first.flush()
        first.leave_live()

        self.assertEqual(second.enter_live(approved=True, program_mode=True)["Filter Cutoff"], 64)
        second.change("Amp Attack", 64)
        second.flush()
        self.assertFalse(second.uncertain)
        second.leave_live()

    def test_concurrent_live_entries_have_only_one_owner(self):
        transport = SimulatedQS6()
        connection = QS6Connection.open("in", "out", transport=transport)
        sessions = [ProvisionalProgramLiveSession(connection) for _ in range(2)]
        barrier = Barrier(3)
        results = []

        def enter(session):
            barrier.wait()
            try:
                session.enter_live(approved=True, program_mode=True)
                results.append("entered")
            except RuntimeError:
                results.append("busy")

        threads = [Thread(target=enter, args=(session,)) for session in sessions]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join(2)
            self.assertFalse(thread.is_alive())
        self.assertCountEqual(results, ["entered", "busy"])
        self.assertFalse(connection._verification_uncertain)
        for session in sessions:
            session.leave_live()

    def test_closed_connection_reports_uncertainty_without_an_edit(self):
        transport = SimulatedQS6()
        connection = QS6Connection.open("in", "out", transport=transport)
        live = ProvisionalProgramLiveSession(connection)
        live.enter_live(approved=True, program_mode=True)
        live.change("Filter Cutoff", 64)
        connection.close()
        with self.assertRaises(RuntimeError):
            live.flush()
        self.assertTrue(live.uncertain)
        self.assertFalse(any(len(frame) == 11 for frame in transport.sent))

    def test_leaving_after_disconnect_preserves_uncertainty(self):
        transport = SimulatedQS6()
        connection = QS6Connection.open("in", "out", transport=transport)
        live = ProvisionalProgramLiveSession(connection)
        live.enter_live(approved=True, program_mode=True)
        connection.close()
        live.leave_live()
        self.assertTrue(live.uncertain)

    def test_change_during_inflight_readback_keeps_final_value(self):
        started, release = Event(), Event()

        class BlockingTransport(SimulatedQS6):
            def send(self, message):
                super().send(message)
                if message == bytes.fromhex("f0 00 00 0e 0e 10 44 00 00 40 f7"):
                    started.set()
                    if not release.wait(2):
                        raise TimeoutError("test timed out")

        transport = BlockingTransport()
        live = ProvisionalProgramLiveSession(
            QS6Connection.open("in", "out", transport=transport))
        live.enter_live(approved=True, program_mode=True)
        live.change("Filter Cutoff", 64)
        errors = []

        def flush():
            try:
                live.flush()
            except Exception as exc:
                errors.append(exc)

        thread = Thread(target=flush)
        thread.start()
        try:
            self.assertTrue(started.wait(2))
            live.change("Filter Cutoff", 20)
        finally:
            release.set()
            thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual([frame[5] for frame in transport.sent[1:]], [3, 16, 3, 16, 3])
        self.assertEqual(transport.sent[-2][-2], 20)

    def test_leaving_during_inflight_edit_discards_queued_changes(self):
        started, release, leaving = Event(), Event(), Event()

        class BlockingTransport(SimulatedQS6):
            def send(self, message):
                super().send(message)
                if message == bytes.fromhex("f0 00 00 0e 0e 10 44 00 00 40 f7"):
                    started.set()
                    if not release.wait(5):
                        raise TimeoutError("test timed out")

        transport = BlockingTransport()
        connection = QS6Connection.open("in", "out", transport=transport)
        live = ProvisionalProgramLiveSession(connection)
        live.enter_live(approved=True, program_mode=True)
        live.change("Filter Cutoff", 64)
        live.change("Amp Attack", 64)
        errors = []

        def run_flush():
            try:
                live.flush()
            except Exception as exc:
                errors.append(exc)

        def leave():
            leaving.set()
            live.leave_live()

        flush = Thread(target=run_flush)
        leave_thread = Thread(target=leave)
        flush.start()
        try:
            self.assertTrue(started.wait(2))
            leave_thread.start()
            self.assertTrue(leaving.wait(2))
            deadline = monotonic() + 1
            while live.controls and monotonic() < deadline:
                sleep(0.005)
            self.assertEqual(live.controls, ())
            with self.assertRaises(RuntimeError):
                live.change("Amp Attack", 20)
            self.assertIs(connection._live_owner, live)
        finally:
            release.set()
            flush.join(2)
            if leave_thread.ident is not None:
                leave_thread.join(2)
        self.assertFalse(flush.is_alive())
        self.assertFalse(leave_thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual([frame[5] for frame in transport.sent[1:]], [3, 16, 3])
        self.assertIsNone(connection._live_owner)
        self.assertFalse(live.uncertain)

    def test_leaving_during_failed_readback_preserves_uncertainty(self):
        started, release = Event(), Event()

        class BadReadback(SimulatedQS6):
            def receive(self, timeout):
                if any(frame[5] == 16 for frame in self.sent) and timeout > 0:
                    started.set()
                    if not release.wait(5):
                        raise TimeoutError("test timed out")
                    return None
                return super().receive(timeout)

        transport = BadReadback()
        connection = QS6Connection.open("in", "out", transport=transport)
        live = ProvisionalProgramLiveSession(connection)
        live.enter_live(approved=True, program_mode=True)
        live.change("Filter Cutoff", 64)
        live.change("Amp Attack", 64)
        errors = []

        def flush():
            try:
                live.flush()
            except Exception as exc:
                errors.append(exc)

        thread = Thread(target=flush)
        thread.start()
        leave = Thread(target=live.leave_live)
        try:
            self.assertTrue(started.wait(2))
            leave.start()
            deadline = monotonic() + 1
            while live.controls and monotonic() < deadline:
                sleep(0.005)
            self.assertEqual(live.controls, ())
        finally:
            release.set()
            thread.join(2)
            if leave.ident is not None:
                leave.join(2)
        self.assertFalse(thread.is_alive())
        self.assertFalse(leave.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertTrue(live.uncertain)
        self.assertIsNone(connection._live_owner)
        self.assertEqual([frame[5] for frame in transport.sent[1:]], [3, 16, 3])

    def test_leaving_during_live_entry_cancels_without_uncertainty(self):
        started, release = Event(), Event()

        class BlockingEntry(SimulatedQS6):
            def receive(self, timeout):
                if any(frame[5] == 3 for frame in self.sent) and timeout > 0:
                    started.set()
                    if not release.wait(5):
                        raise TimeoutError("test timed out")
                return super().receive(timeout)

        transport = BlockingEntry()
        connection = QS6Connection.open("in", "out", transport=transport)
        live = ProvisionalProgramLiveSession(connection)
        errors = []

        def enter():
            try:
                live.enter_live(approved=True, program_mode=True)
            except Exception as exc:
                errors.append(exc)

        entry = Thread(target=enter)
        leave = Thread(target=live.leave_live)
        entry.start()
        try:
            self.assertTrue(started.wait(2))
            leave.start()
            deadline = monotonic() + 1
            while not live._stopping.is_set() and monotonic() < deadline:
                sleep(0.005)
            self.assertTrue(live._stopping.is_set())
        finally:
            release.set()
            entry.join(2)
            if leave.ident is not None:
                leave.join(2)
        self.assertFalse(entry.is_alive())
        self.assertFalse(leave.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIn("cancelled", str(errors[0]))
        self.assertFalse(live.uncertain)
        self.assertIsNone(connection._live_owner)
        self.assertFalse(any(frame[5] == 16 for frame in transport.sent))
        live.enter_live(approved=True, program_mode=True)
        live.leave_live()

    def test_unverified_sound_and_out_of_range_baseline_are_hidden(self):
        for mode in ("drum", "invalid value"):
            with self.subTest(mode=mode):
                transport = SimulatedQS6()
                if mode == "drum":
                    transport.raw[10] = 1
                else:
                    transport.raw[21] = 250
                connection = QS6Connection.open("in", "out", transport=transport)
                live = ProvisionalProgramLiveSession(connection)
                with self.assertRaises(ValueError):
                    live.enter_live(approved=True, program_mode=True)
                self.assertEqual(live.controls, ())
                self.assertTrue(live.uncertain)
                self.assertFalse(any(len(frame) == 11 for frame in transport.sent))

    def test_offline_drum_sound_does_not_expose_program_controls(self):
        raw = bytearray(350)
        raw[10] = 1
        frame = bytes.fromhex("f0 00 00 0e 0e 02 00") + pack(raw) + b"\xf7"
        self.assertEqual(OfflineDump(frame, "0200").editable_controls, ())

    def test_invalid_targets_and_leaving_live_do_not_send_edits(self):
        transport = SimulatedQS6()
        live = ProvisionalProgramLiveSession(
            QS6Connection.open("in", "out", transport=transport))
        live.enter_live(approved=True, program_mode=True)
        for name, value in ((0, 64), ("User Slot 0", 64),
                            ("Filter Cutoff", 100), ("Filter Cutoff", True)):
            with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                live.change(name, value)
        live.change("Filter Cutoff", 64)
        live.leave_live()
        self.assertEqual(live.controls, ())
        with self.assertRaises(RuntimeError):
            live.flush()
        self.assertFalse(any(len(frame) == 11 for frame in transport.sent))
