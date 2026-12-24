import unittest
from threading import Thread
from time import sleep

from alesis_qs6 import (
    IdentityMismatchError,
    IdentityTimeoutError,
    MalformedFrameError,
    QS6Connection,
    PortUnavailableError,
    RequestTimeoutError,
    SelectorMismatchError,
    TransportDisconnectedError,
    UnexpectedOpcodeError,
    UnexpectedLengthError,
    list_input_ports,
    list_output_ports,
)


class FakeTransport:
    def __init__(self, input_names=(), output_names=(), incoming=()):
        self.input_names = list(input_names)
        self.output_names = list(output_names)
        self.incoming = list(incoming)
        self.opened = None
        self.sent = []
        self.closed = False

    def input_port_names(self):
        return self.input_names

    def output_port_names(self):
        return self.output_names

    def open(self, input_name, output_name):
        self.opened = (input_name, output_name)

    def send(self, frame):
        self.sent.append(frame)

    def receive(self, timeout):
        if self.incoming:
            return self.incoming.pop(0)
        return None

    def close(self):
        self.closed = True


def identity_frame(revision=b"0200", model=(0x03, 0x00), device_id=0x7F):
    return bytes(
        [
            0xF0,
            0x7E,
            device_id,
            0x06,
            0x02,
            0x00,
            0x00,
            0x0E,
            0x0E,
            0x00,
            model[0],
            model[1],
            *revision,
            0xF7,
        ]
    )


class ConnectionTests(unittest.TestCase):
    def test_port_names_are_enumerated_independently(self):
        transport = FakeTransport(
            input_names=["In One", "In Two"],
            output_names=["Out One", "Out Two"],
        )

        self.assertEqual(["In One", "In Two"], list_input_ports(transport))
        self.assertEqual(["Out One", "Out Two"], list_output_ports(transport))

    def test_explicit_ports_are_opened_independently_and_identity_is_returned(self):
        transport = FakeTransport(
            input_names=["QS6 In", "Other In"],
            output_names=["QS6 Out", "Other Out"],
            incoming=[identity_frame()],
        )

        connection = QS6Connection.open(
            input_name="QS6 In",
            output_name="QS6 Out",
            transport=transport,
            timeout=0.1,
        )

        self.assertEqual(("QS6 In", "QS6 Out"), transport.opened)
        self.assertEqual("QS6", connection.identity.model)
        self.assertEqual("0200", connection.identity.revision)
        self.assertEqual(identity_frame(), connection.identity.raw_frame)
        self.assertEqual(
            bytes([0xF0, 0x7E, 0x7F, 0x06, 0x01, 0xF7]),
            transport.sent[0],
        )

    def test_identity_timeout_is_explicit(self):
        transport = FakeTransport(incoming=[None])

        with self.assertRaises(IdentityTimeoutError):
            QS6Connection.open("QS6 In", "QS6 Out", transport=transport, timeout=0.1)

    def test_unavailable_ports_are_explicit(self):
        class UnavailableTransport(FakeTransport):
            def open(self, input_name, output_name):
                raise OSError("port unavailable")

        transport = UnavailableTransport()

        with self.assertRaises(PortUnavailableError):
            QS6Connection.open("Missing In", "Missing Out", transport=transport, timeout=0.1)

    def test_malformed_identity_response_is_explicit(self):
        transport = FakeTransport(incoming=[bytes([0xF0, 0x7E])])

        with self.assertRaises(MalformedFrameError) as raised:
            QS6Connection.open("QS6 In", "QS6 Out", transport=transport, timeout=0.1)
        self.assertEqual(bytes([0xF0, 0x7E]), raised.exception.frame)

    def test_disconnect_while_waiting_for_identity_is_explicit(self):
        class DisconnectTransport(FakeTransport):
            def receive(self, timeout):
                raise OSError("port closed")

        transport = DisconnectTransport(incoming=[identity_frame()])

        with self.assertRaises(TransportDisconnectedError):
            QS6Connection.open("QS6 In", "QS6 Out", transport=transport, timeout=0.1)

    def test_disconnect_while_sending_identity_is_explicit(self):
        class DisconnectTransport(FakeTransport):
            def send(self, frame):
                raise OSError("port closed")

        transport = DisconnectTransport()

        with self.assertRaises(TransportDisconnectedError):
            QS6Connection.open("QS6 In", "QS6 Out", transport=transport, timeout=0.1)

    def test_non_qs6_identity_is_rejected(self):
        transport = FakeTransport(incoming=[identity_frame(model=(0x04, 0x00))])

        with self.assertRaises(IdentityMismatchError):
            QS6Connection.open("QS6 In", "QS6 Out", transport=transport, timeout=0.1)


def dump_frame(opcode, selector=None, payload_length=None, payload=None):
    if payload is None:
        payload = bytes([0x20]) * payload_length
    frame = [0xF0, 0x00, 0x00, 0x0E, 0x0E, opcode]
    if selector is not None:
        frame.append(selector)
    frame.extend(payload)
    frame.append(0xF7)
    return bytes(frame)


class ReadTests(unittest.TestCase):
    def open_with_dumps(self, dumps):
        transport = FakeTransport(incoming=[identity_frame(), *dumps])
        connection = QS6Connection.open(
            "QS6 In",
            "QS6 Out",
            transport=transport,
            timeout=0.1,
        )
        return connection, transport

    def test_read_mix_rejects_slot_100(self):
        connection, _ = self.open_with_dumps([])

        with self.assertRaises(ValueError):
            connection.read_mix(100)

    def test_request_matrix_returns_exact_frames_and_metadata(self):
        cases = [
            ("read_program", (12,), 0x00, 12, 400),
            ("read_effects", (7,), 0x06, 7, 75),
            ("read_mix", (99,), 0x0E, 99, 158),
            ("read_global", (), 0x0A, 0, 23),
            ("read_program_edit_buffer", (), 0x02, 0, 400),
        ]
        for method_name, args, opcode, selector, payload_length in cases:
            with self.subTest(method_name=method_name):
                frame = dump_frame(opcode, selector, payload_length)
                connection, transport = self.open_with_dumps([frame])

                result = getattr(connection, method_name)(*args)

                self.assertEqual(result.raw_frame, frame)
                self.assertEqual(result.frame_length, len(frame))
                self.assertEqual(result.selector, selector)
                self.assertEqual(result.revision, "0200")
                self.assertIsNotNone(result.read_time)
                connection.close()

        self.assertEqual(
            transport.sent[-1],
            bytes([0xF0, 0x00, 0x00, 0x0E, 0x0E, 0x03, 0x00, 0xF7]),
        )

    def test_read_operations_send_only_read_requests(self):
        cases = [
            ("read_program", (0,), dump_frame(0x00, 0, 400)),
            ("read_effects", (0,), dump_frame(0x06, 0, 75)),
            ("read_mix", (0,), dump_frame(0x0E, 0, 158)),
            ("read_global", (), dump_frame(0x0A, 0, 23)),
            ("read_program_edit_buffer", (), dump_frame(0x02, 0, 400)),
        ]
        for method_name, args, frame in cases:
            with self.subTest(method_name=method_name):
                connection, transport = self.open_with_dumps([frame])
                getattr(connection, method_name)(*args)
                request = transport.sent[-1]
                self.assertEqual(0xF0, request[0])
                self.assertEqual(0xF7, request[-1])
                self.assertNotEqual(0x10, request[5])
                connection.close()

    def test_unrelated_clock_and_sysex_are_ignored(self):
        unrelated = dump_frame(0x01, 3, 400)
        expected = dump_frame(0x00, 4, 400)
        connection, transport = self.open_with_dumps([bytes([0xF8]), unrelated, expected])

        result = connection.read_program(4)

        self.assertEqual(expected, result.raw_frame)

    def test_timeout_has_explicit_failure(self):
        connection, _ = self.open_with_dumps([None])

        with self.assertRaises(RequestTimeoutError):
            connection.read_program(0)

    def test_wrong_selector_is_explicit(self):
        frame = dump_frame(0x00, 4, 400)
        connection, _ = self.open_with_dumps([frame])

        with self.assertRaises(SelectorMismatchError):
            connection.read_program(3)

    def test_unexpected_length_preserves_received_frame(self):
        frame = dump_frame(0x00, 3, 399)
        connection, transport = self.open_with_dumps([frame, frame, frame])

        with self.assertLogs("alesis_qs6.connection", level="WARNING"):
            with self.assertRaises(UnexpectedLengthError) as raised:
                connection.read_program(3)
        self.assertEqual(frame, raised.exception.frame)
        self.assertEqual(len(transport.sent), 4)

    def test_short_dump_is_retried_with_a_new_read_request(self):
        complete = dump_frame(0x02, 0, 400)
        short = complete[:345] + complete[348:]
        connection, transport = self.open_with_dumps([short, complete])

        with self.assertLogs("alesis_qs6.connection", level="WARNING") as logs:
            result = connection.read_program_edit_buffer()

        self.assertEqual(result.raw_frame, complete)
        self.assertEqual(transport.sent[1], transport.sent[2])
        self.assertEqual(len(transport.sent), 3)
        self.assertIn("405", logs.output[0])

    def test_oversized_dump_is_not_retried(self):
        frame = dump_frame(0x02, 0, 401)
        connection, transport = self.open_with_dumps([frame])

        with self.assertRaises(UnexpectedLengthError) as raised:
            connection.read_program_edit_buffer()
        self.assertEqual(frame, raised.exception.frame)
        self.assertEqual(len(transport.sent), 2)

    def test_malformed_framing_preserves_received_frame(self):
        frame = bytes([0xF0, 0x00, 0x00, 0x0E, 0x0E, 0x00, 0x03])
        connection, _ = self.open_with_dumps([frame])

        with self.assertRaises(MalformedFrameError) as raised:
            connection.read_program(3)
        self.assertEqual(frame, raised.exception.frame)

    def test_unexpected_opcode_is_explicit(self):
        frame = bytes([0xF0, 0x00, 0x00, 0x0E, 0x0E, 0xFF, 0x00, 0xF7])
        connection, _ = self.open_with_dumps([frame])

        with self.assertRaises(UnexpectedOpcodeError) as raised:
            connection.read_program(0)
        self.assertEqual(frame, raised.exception.frame)

    def test_concurrent_reads_are_serialized(self):
        class SerializedTransport(FakeTransport):
            def __init__(self):
                super().__init__(incoming=[identity_frame()])
                self.overlap = 0
                self.concurrent_overlap = False

            def receive(self, timeout):
                if self.sent[-1] == bytes([0xF0, 0x7E, 0x7F, 0x06, 0x01, 0xF7]):
                    return self.incoming.pop(0)
                self.overlap += 1
                if self.overlap > 1:
                    self.concurrent_overlap = True
                sleep(0.02)
                try:
                    request = self.sent[-1]
                    if request[5] == 0x01:
                        return dump_frame(0x00, request[6], 400)
                    if request[5] == 0x07:
                        return dump_frame(0x06, request[6], 75)
                    if self.incoming:
                        return self.incoming.pop(0)
                    return None
                finally:
                    self.overlap -= 1

        transport = SerializedTransport()
        connection = QS6Connection.open(
            "QS6 In",
            "QS6 Out",
            transport=transport,
            timeout=0.5,
        )
        outcomes = {}

        def read_program():
            outcomes["program"] = connection.read_program(3)

        def read_effects():
            outcomes["effects"] = connection.read_effects(4)

        threads = [Thread(target=read_program), Thread(target=read_effects)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual("Program", outcomes["program"].category)
        self.assertEqual("Effects", outcomes["effects"].category)
        self.assertFalse(transport.concurrent_overlap)

    def test_disconnect_is_explicit(self):
        class DisconnectTransport(FakeTransport):
            def receive(self, timeout):
                if self.sent and self.sent[-1] == bytes([0xF0, 0x7E, 0x7F, 0x06, 0x01, 0xF7]):
                    if self.incoming:
                        return self.incoming.pop(0)
                raise OSError("port closed")

        transport = DisconnectTransport(incoming=[identity_frame()])
        connection = QS6Connection.open(
            "QS6 In",
            "QS6 Out",
            transport=transport,
            timeout=0.1,
        )

        with self.assertRaises(TransportDisconnectedError):
            connection.read_program(0)


if __name__ == "__main__":
    unittest.main()
