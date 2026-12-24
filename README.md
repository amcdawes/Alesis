# Alesis
Code for Alesis QS6 control via SysEx commands from Python using [mido](http://mido.readthedocs.org/en/latest/index.html)

Currently in development with an ipython notebook that demonstrates raw SysEx forming in order to change some envelope parameters. 
Ultimately, control over other parameters will be added.

## Python library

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
Buffer. Reads retry a short, correctly addressed dump up to twice, logging each
retry; a persistently short dump raises `UnexpectedLengthError` with the last
received frame. Other errors are not retried. Reads preserve the exact received
SysEx frame. Verification probes do not retry failed reads. The opt-in verification
interface below can send Program Edit Buffer parameter edits; the modern library
does not provide stored-slot writes.

## Parameter catalog and offline snapshots

`PARAMETER_CATALOG` is the shared, GUI-independent source of control definitions.
Filter Cutoff and Amp Attack, Decay, Sustain, and Release are verified only for
QS6 revision `0200`, Sound 1, raw values 0–99, in the Program Edit Buffer.
Physical units, other sounds, stored Programs, other revisions, and Effects remain
unverified. Mix and Global Settings editing are not supported.

```python
from alesis_qs6 import OfflineDump

snapshot = OfflineDump.from_result(program)  # or OfflineDump(frame_bytes)
print(snapshot.category, snapshot.selector, snapshot.revision)
print(snapshot.raw_frame)                    # exact original SysEx frame
print(snapshot.editable_controls)
```

`OfflineDump` validates and snapshots a single Program, Program Edit Buffer, or
Effects frame without opening a connection, changing a file, or sending MIDI.
Its category distinguishes a Program Edit Buffer from a stored Program. The
five controls appear in `snapshot.editable_controls` only for an edit-buffer
frame with selector 0 and revision `0200`. Generic frames without revision and
other revisions and categories remain raw. Revision is caller-supplied provenance
for direct construction, not an identity check or a compatibility guarantee. The entire
original frame is preserved, including all unknown data. Offline parameter editing
is not planned. Loading a saved dump for live editing and saving the edited state
to a new file are not yet implemented.

`VerifiedControl` definitions include function/page/pot, sound scope, raw range,
units, a per-value normalization table, preservation metadata, verified revision
and dump category, and verification
evidence. The inclusive raw range is `minimum` through `maximum`; the table allows
non-linear observed values, and invalid raw values are rejected. The catalog's
`RawField` entries describe aggregate unverified data, not a list of decoded
fields or offsets; the actual bytes for all of that data remain in
`snapshot.raw_frame`. The Program aggregate also covers Program Edit Buffer
frames, including unverified scopes of the five named controls. `RawField`
entries are never returned as editable controls. Constructing
an independent `ParameterCatalog` or a `VerifiedControl` is a declaration by a
trusted caller; the evidence string itself is **not** proof of hardware verification.
`ParameterCatalog.promote(control)` returns a new catalog, replacing the
matching raw field with the supplied `VerifiedControl`; it rejects missing or
already-promoted fields. Promotion is a trusted declaration, not an evidence
checker. For production, a maintainer adds only independently reviewed,
hardware-verified definitions to `_REVIEWED_CONTROLS` in `parameters.py`; the
public catalog is built by explicitly promoting those entries. Catalog definitions
describe their verified scope; they do not imply applicability to every snapshot.
Preservation locations are descriptive, not an encoder or
permission to alter raw bytes.

## Opt-in Program verification

`ProgramVerificationSession` is an experimental **probe**, not an automatic
catalog promotion mechanism. The five published mappings have only the narrow
scope described above. Do not construct a `VerifiedControl` from a successful
probe alone.

Before any future probe, confirm identity and reliable 408-byte Program Edit
Buffer reads; see the historical MIDI path problem in `hardware_notes.md`. Save a separate known-good
backup before changing anything. Use a disposable edit-buffer state, disconnect
other editors, and ensure the operator can observe the QS6 panel. External
hardware or software can still change state independently.

A trusted operator supplies a `VerificationCandidate`: a Program `RawField`,
explicit hypothesized `function`, `page`, `pot`, zero-based `sound`, a distinct
`test_value`, and a provisional `read_value(DumpResult) -> int` decoder. These
are hypotheses, not catalog definitions. Each attempt obtains a fresh baseline.
Before asking for approval, the harness writes and flushes the complete baseline
frame, decoded value, candidate mapping, test value and restoration value to
standard output. If presentation fails, it stops without an edit. The operator
must ensure standard output is visible; the harness cannot prove a person read
it. The approval callback receives the same `VerificationPreview` and must
explicitly approve **both** the test edit and the subsequent restoration. For
example, with an already constructed candidate:

```python
from alesis_qs6 import ProgramVerificationSession

def approve(preview):
    return input("Approve both edit-buffer edits? [y/N] ").strip().lower() == "y"

def observe(preview, readback):
    print("Read-back frame:", readback.raw_frame.hex())
    return input("Did the intended panel control and value change as expected? [y/N] ").strip().lower() == "y"

session = ProgramVerificationSession(connection, opt_in=True)
outcome = session.verify(candidate, approve, observe)
print(outcome.status, outcome.error)
```

Only literal `True` approves or confirms. After the approved edit, the harness
requires a changed, valid edit-buffer dump whose provisional decoded value
matches; then it asks `observe` before sending the approved restoration. It
reads back the restoration and requires the **entire** frame to equal baseline.
The outcome is `declined`, `restored`, or `uncertain`, with available baseline,
read-back and restoration `DumpResult`s and diagnostic `error_frame`. Frames
and identity/revision metadata are not saved automatically; retain them and
the operator's observations as evidence. A restored probe is not proof of
mapping, range, units, or normalization.

Mismatch, timeout, malformed responses, send failure, callback failure, or
interruption stops the sequence; no automatic recovery edit is attempted after
failure. Uncertainty is latched across verification sessions on the same
connection. Inspect the instrument and independently recover its edit state
before reconnecting; reconnecting merely clears the software latch, not the
hardware uncertainty. Reads and probes on one connection are serialized.
Callbacks must not manipulate the connection or MIDI transport themselves.
The harness drains already queued input before each request, but MIDI responses
have no transaction IDs: late replies and outside changes cannot be ruled out.
Its transport must support nonblocking `receive(0)`.

For each candidate, repeat approved probes as needed to establish the exact
function/page/pot and sound scope, all raw values and normalized units,
endpoints, current-value behavior, and preservation location. Record panel
observations and raw frames for the actual model and revision, including failure
cases. Only after independent review of complete hardware evidence may a trusted
maintainer add a corresponding `VerifiedControl` to `_REVIEWED_CONTROLS`; an
uncertain or incomplete candidate stays raw and hidden. Simulated tests are not
hardware evidence. No probe writes a stored User Slot.
