import tempfile
import unittest
from pathlib import Path

import mido

from qs6.device import QS6
from qs6.protocol import Dump, INQUIRY


class FakeInput:
    def __init__(self):
        self.messages = []
        self.closed = False

    def iter_pending(self):
        messages, self.messages = self.messages, []
        return iter(messages)

    def close(self):
        self.closed = True


class FakeOutput:
    def __init__(self, input_port, responder):
        self.input = input_port
        self.responder = responder
        self.sent = []
        self.closed = False

    def send(self, message):
        self.sent.append(bytes(message.data))
        self.input.messages.extend(self.responder(bytes(message.data)))

    def close(self):
        self.closed = True


def sysex(data):
    return mido.Message("sysex", data=data)


class DeviceTests(unittest.TestCase):
    def make_device(self, responder):
        input_port = FakeInput()
        output_port = FakeOutput(input_port, responder)
        return QS6(input_port, output_port, timeout=0.02, delay=0), input_port, output_port

    def test_identity_filters_unrelated_messages(self):
        identity = bytes.fromhex("7e7f060200000e0e00030030313030")
        synth, _, output = self.make_device(lambda _: [mido.Message("clock"),
                                                       sysex(b"\x01"), sysex(identity)])
        self.assertEqual(synth.identify()["revision"], "0100")
        self.assertEqual(output.sent, [INQUIRY])

    def test_read_matches_opcode_and_slot(self):
        wanted = Dump(0, 4, bytes(400))
        other = Dump(0, 3, bytes(400))
        synth, _, output = self.make_device(lambda _: [sysex(other.data()), sysex(wanted.data())])
        self.assertEqual(synth.read_dump("program", 4), wanted)
        self.assertEqual(output.sent[0], bytes.fromhex("00000e0e0104"))

    def test_timeout_and_close(self):
        synth, input_port, output = self.make_device(lambda _: [mido.Message("active_sensing")])
        with self.assertRaises(TimeoutError):
            synth.identify()
        synth.close()
        self.assertTrue(input_port.closed and output.closed)

    def test_audition_does_not_target_user_memory(self):
        synth, _, output = self.make_device(lambda _: [])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "patch.syx"
            path.write_bytes(Dump(0, 42, bytes(400)).frame())
            synth.restore_patch(path, audition=True)
            self.assertEqual(output.sent[0][4:6], b"\x02\x00")
            path.write_bytes(path.read_bytes() * 2)
            with self.assertRaises(ValueError):
                synth.restore_patch(path, slot=2)
            self.assertEqual(len(output.sent), 1)

    def test_incomplete_backup_does_not_overwrite_existing_file(self):
        synth, _, _ = self.make_device(lambda _: [])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "backup.syx"
            path.write_bytes(b"existing")
            with self.assertRaises(TimeoutError):
                synth.backup("program", path)
            self.assertEqual(path.read_bytes(), b"existing")


if __name__ == "__main__":
    unittest.main()
