"""Local JSON-lines service for the provisional live Program editor."""

import json
import logging
import sys
from threading import Lock, Thread, current_thread

from .connection import QS6Connection, list_input_ports, list_output_ports
from .live import ProvisionalProgramLiveSession


class LiveEditorService:
    def __init__(self):
        self.connection = None
        self.live = None

    def ports(self):
        return {"inputs": list_input_ports(), "outputs": list_output_ports()}

    def connect(self, *, input_name, output_name):
        if self.connection is not None:
            raise RuntimeError("Disconnect before opening another connection")
        if not isinstance(input_name, str) or not input_name:
            raise ValueError("Select a MIDI input")
        if not isinstance(output_name, str) or not output_name:
            raise ValueError("Select a MIDI output")
        connection = QS6Connection.open(input_name, output_name)
        self.connection = connection
        self.live = ProvisionalProgramLiveSession(connection, verify_writes=False)
        return {"model": connection.identity.model, "revision": connection.identity.revision}

    def _session(self):
        if self.live is None:
            raise RuntimeError("Connect to the QS6 first")
        return self.live

    def status(self):
        live = self.live
        return {"connected": self.connection is not None,
                "live": bool(live and live.controls),
                "uncertain": bool(live and live.uncertain)}

    def enter_live(self, *, approved=False, program_mode=False, experimental=False):
        live = self._session()
        values = live.enter_live(
            approved=approved, program_mode=program_mode, experimental=experimental
        )
        return {"values": values, "controls": list(live.controls), "provisional": True}

    def change(self, *, name, value):
        self._session().change(name, value)
        return self.status()

    def flush(self):
        self._session().flush()
        return self.status()

    def refresh(self):
        return {"values": self._session().refresh()}

    def leave_live(self):
        self._session().leave_live()
        return self.status()

    def disconnect(self):
        connection = self.connection
        if connection is None:
            raise RuntimeError("No QS6 is connected")
        self._session().leave_live()
        connection.close()
        self.connection = None
        self.live = None
        return self.status()

    def close(self):
        if self.connection is not None:
            self.disconnect()


_METHODS = frozenset(("ports", "connect", "status", "enter_live", "change",
                      "flush", "refresh", "leave_live", "disconnect"))


def serve(source, destination, service=None):
    """Serve one JSON request per line; flushes may complete out of order."""
    service = service or LiveEditorService()
    output_lock = Lock()
    workers = set()
    worker_lock = Lock()

    def respond(request):
        request_id = None
        try:
            if not isinstance(request, dict):
                raise ValueError("Request must be an object")
            request_id = request.get("id")
            if (not isinstance(request_id, (int, str)) or isinstance(request_id, bool)):
                raise ValueError("Request id must be an integer or string")
            method = request.get("method")
            if not isinstance(method, str) or method not in _METHODS:
                raise ValueError("Unknown service method")
            params = request.get("params", {})
            if not isinstance(params, dict):
                raise ValueError("Request params must be an object")
            result = getattr(service, method)(**params)
            response = {"id": request_id, "ok": True, "result": result}
        except Exception as exc:
            response = {"id": request_id, "ok": False,
                        "error": {"type": type(exc).__name__, "message": str(exc),
                                  "uncertain": service.status()["uncertain"]}}
        with output_lock:
            destination.write(json.dumps(response, separators=(",", ":")) + "\n")
            destination.flush()

    def flush_worker(request):
        try:
            respond(request)
        finally:
            with worker_lock:
                workers.discard(current_thread())

    try:
        for line in source:
            try:
                request = json.loads(line)
            except json.JSONDecodeError as exc:
                with output_lock:
                    destination.write(json.dumps({
                        "id": None, "ok": False,
                        "error": {"type": type(exc).__name__, "message": str(exc),
                                  "uncertain": service.status()["uncertain"]},
                    }) + "\n")
                    destination.flush()
                continue
            if isinstance(request, dict) and request.get("method") == "flush":
                worker = Thread(target=flush_worker, args=(request,), daemon=True)
                with worker_lock:
                    workers.add(worker)
                worker.start()
            else:
                respond(request)
    finally:
        try:
            service.close()
        finally:
            with worker_lock:
                pending = tuple(workers)
            for worker in pending:
                worker.join()


def main():
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    serve(sys.stdin, sys.stdout)


if __name__ == "__main__":
    main()
