from __future__ import annotations


class QS6Error(Exception):
    """Base class for explicit QS6 library failures."""


class PortUnavailableError(QS6Error):
    pass


class IdentityTimeoutError(QS6Error):
    pass


class IdentityMismatchError(QS6Error):
    pass


class MalformedFrameError(QS6Error):
    def __init__(self, message: str, frame: bytes | None = None):
        super().__init__(message)
        self.frame = frame


class UnexpectedOpcodeError(MalformedFrameError):
    pass


class SelectorMismatchError(MalformedFrameError):
    pass


class UnexpectedLengthError(MalformedFrameError):
    pass


class RequestTimeoutError(QS6Error):
    pass


class TransportDisconnectedError(QS6Error):
    pass
