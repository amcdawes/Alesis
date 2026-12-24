# Alesis
Code for Alesis QS6 control via SysEx commands from Python using [mido](http://mido.readthedocs.org/en/latest/index.html)

Currently in development with an ipython notebook that demonstrates raw SysEx forming in order to change some envelope parameters. 
Ultimately, control over other parameters will be added.

## Read-only Python library

The `alesis_qs6` package provides explicit MIDI input/output selection and read-only
dump requests for the QS6.

```python
from alesis_qs6 import QS6Connection, list_input_ports, list_output_ports

print(list_input_ports())
print(list_output_ports())

with QS6Connection.open("QS6 MIDI 1", "QS6 MIDI 1") as qs6:
    program = qs6.read_program(0)
    print(program.category, program.revision, program.frame_length)
```

Supported reads are Programs, Effects, Mixes, Global Settings, and the Program Edit
Buffer. The library preserves the exact received SysEx frame and never sends parameter
editing or stored-slot write messages.

## Parameter catalog and offline snapshots

`PARAMETER_CATALOG` is the shared, GUI-independent source of editable control
definitions. It currently contains **no verified controls**: the prototype and
protocol documents are not hardware verification. Program and Effects data are
therefore identified as raw, not as editable controls. Mix and Global Settings
editing are not supported.

```python
from alesis_qs6 import OfflineDump, PARAMETER_CATALOG

snapshot = OfflineDump.from_result(program)  # or OfflineDump(frame_bytes)
print(snapshot.category, snapshot.selector, snapshot.revision)
print(snapshot.raw_frame)                    # exact original SysEx frame
print(PARAMETER_CATALOG.editable_controls(snapshot.category))
```

`OfflineDump` validates and snapshots a single Program, Program Edit Buffer, or
Effects frame without opening a connection, changing a file, or sending MIDI.
The optional revision is provenance, not a compatibility guarantee. The entire
original frame is preserved, including all unknown data. Offline editing, saving,
and applying are not yet implemented.

`VerifiedControl` definitions include function/page/pot, sound scope, raw range,
units, a per-value normalization table, preservation metadata, and verification
evidence. The table allows non-linear observed values; invalid raw values are
rejected. `RawField` entries are never returned as editable controls. Constructing
an independent `ParameterCatalog` or a `VerifiedControl` is a declaration by a
trusted caller, **not** proof of hardware verification; production catalog entries
must only be added after the documented hardware verification. Preservation
locations are descriptive, not an encoder or permission to alter raw bytes.
