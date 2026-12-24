from __future__ import annotations

from abc import ABC, abstractmethod
from queue import Empty, Queue


class MidiTransport(ABC):
    @abstractmethod
    def input_port_names(self) -> list[str]:
        raise NotImplementedError

    @abstractmethod
    def output_port_names(self) -> list[str]:
        raise NotImplementedError

    @abstractmethod
    def open(self, input_name: str, output_name: str) -> None:
        raise NotImplementedError

    @abstractmethod
    def send(self, frame: bytes) -> None:
        raise NotImplementedError

    @abstractmethod
    def receive(self, timeout: float) -> bytes | None:
        """Return a frame, or None on timeout; zero must poll without blocking."""
        raise NotImplementedError

    @abstractmethod
    def close(self) -> None:
        raise NotImplementedError


class MidoTransport(MidiTransport):
    def __init__(self):
        try:
            import mido
        except ImportError as exc:
            raise ImportError("Mido and python-rtmidi are required for MIDI transport") from exc
        self._mido = mido
        self._input = None
        self._output = None
        self._messages: Queue[bytes] = Queue()

    def input_port_names(self) -> list[str]:
        return list(self._mido.get_input_names())

    def output_port_names(self) -> list[str]:
        return list(self._mido.get_output_names())

    def open(self, input_name: str, output_name: str) -> None:
        if input_name not in self.input_port_names():
            raise ValueError(f"MIDI input port unavailable: {input_name}")
        if output_name not in self.output_port_names():
            raise ValueError(f"MIDI output port unavailable: {output_name}")

        self._input = self._mido.open_input(
            input_name,
            callback=self._on_message,
        )
        self._output = self._mido.open_output(output_name)

    def _on_message(self, message) -> None:
        if message.type == "sysex":
            self._messages.put(bytes(message.bin()))

    def send(self, frame: bytes) -> None:
        if self._output is None:
            raise RuntimeError("MIDI output port is not open")
        payload = list(frame[1:-1])
        self._output.send(self._mido.Message("sysex", data=payload))

    def receive(self, timeout: float) -> bytes | None:
        try:
            return self._messages.get(timeout=timeout)
        except Empty:
            return None

    def close(self) -> None:
        if self._input is not None:
            self._input.close()
        if self._output is not None:
            self._output.close()
