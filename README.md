# Alesis
Code for Alesis QS6 control via SysEx commands from Python using [mido](http://mido.readthedocs.org/en/latest/index.html)

Currently in development with an ipython notebook that demonstrates raw SysEx forming in order to change some envelope parameters. 
Ultimately, control over other parameters will be added.

The first release is focused on a live Program editor GUI. Program and Effects
loading and saving remain planned for later, along with Effects live editing
once verified.

## Desktop live editor

The provisional macOS desktop editor exposes Sound 1 Filter Cutoff and Amp
Attack, Decay, Sustain, and Release on QS6 revision `0200`. Filter Cutoff was
tested through the live editing API at 8 → 64 → 8; the Amp controls and
full-range decoding need further hardware verification. Confirm the synth is in
Program mode before entering Live mode. Changes affect the current Program Edit
Buffer, not a stored User Slot.

The editor assumes each successfully sent edit took effect; it does not read
back after each change. **Refresh from synth** reads the current Program Edit
Buffer and updates the controls. External changes or lost edits can make
displayed values stale until refresh. Inspect the instrument if the application
reports an uncertain state.

An optional **experimental controls** checkbox enables the documented keyboard
sound layout for Sounds 1–4, plus Sound Volume, Effects Level, three LFO speeds,
and Pitch and Filter envelopes. These mappings and displayed values have not
been verified on hardware; an edit could affect a different parameter. Use an
expendable Program Edit Buffer and do not store unwanted changes. Drum sounds
and other parameters are not supported. Controls whose decoded values are out
of range are disabled.

The Amp, Filter, and Pitch envelopes can be edited by dragging their graphs or
entering raw values. Drag the combined decay/sustain point horizontally for
decay and vertically for sustain. The graphs are schematic: exact timing and
curve shape are not yet established.

To build a local unsigned macOS application, install Rust and the Tauri 2 CLI
for your user, then from the repository root run:

```sh
cargo install tauri-cli --version '^2.0' --locked
uv sync --extra desktop
.venv/bin/python desktop/build.py
```

The build requires the macOS command-line developer tools. It packages the
Python service using PyInstaller and creates the application under
`desktop/src-tauri/target/release/bundle/macos/`. The service starts with the
application; no separate Python installation is needed to run the bundled app.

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
does not provide stored-slot writes. The provisional live interface below can
also send Program Edit Buffer edits.

## Parameter catalog and offline snapshots

`PARAMETER_CATALOG` is the shared, GUI-independent source of control definitions.
Its existing entries label Filter Cutoff and Amp Attack, Decay, Sustain, and
Release as verified for revision `0200`, Sound 1, values 0–99 in the Program
Edit Buffer. The evidence supports only the specific observations described
below; the live read-back decoder remains provisional. Physical units, other
sounds, stored Programs, other revisions, and
Effects remain unverified. Mix and Global Settings editing are not supported.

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
frame with selector 0, revision `0200`, and Sound 1's keyboard interpretation.
Generic frames without revision and
other revisions and categories remain raw. Revision is caller-supplied provenance
for direct construction, not an identity check or a compatibility guarantee. The entire
original frame is preserved, including all unknown data. Parameter editing is
limited to the current synth state. The goal for both Programs and Effects is to
load saved data into the synth, edit the current state live, and save that state
to a file. Program live editing and Program loading are provisional; Effects
behavior and controls still require hardware verification.

`VerifiedControl` definitions include function/page/pot, sound scope, raw range,
units, a per-value normalization table, preservation metadata, verified revision
and dump category, and verification
evidence. The inclusive raw range is `minimum` through `maximum`; the table allows
non-linear values, and invalid raw values are rejected. The table is catalog
metadata, not evidence that every value was measured. The catalog's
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
describe their declared scope; they do not prove applicability to every snapshot.
Preservation locations are descriptive, not an encoder or
permission to alter raw bytes.

## Program file operations

`ProgramLoadSession` previews a saved Program before loading it into the Program
Edit Buffer. Loading requires an approval callback and confirmation that the
synth is already in Program mode. It first saves a new safety copy, then sends
the frame and checks an exact read-back. Leave Live mode before loading; the
operation does not load Effects or write a stored User Slot.

```python
from alesis_qs6 import ProgramLoadSession, save_current_program

session = ProgramLoadSession(connection, "source.syx", "safety.syx")
preview = session.preview()  # inspect preview and warnings before approving
session.load(preview, approve=ask_user, program_mode=True)
save_current_program(connection, "current.syx")
```

Saving reads the current Program Edit Buffer and creates a new file without
overwriting an existing one. Pending live edits must be flushed first if they
should be included. Loading and its exact read-back comparison have
simulated tests but have not yet been verified on hardware; normalization or
remapping could cause a mismatch. A failed send or read-back marks the buffer
uncertain and reports the safety-copy path.

## Provisional live Program editing

`ProvisionalProgramLiveSession` is a provisional implementation. Independent
review of recorded frame comparisons does not establish the decoder across its
full range. The catalog does not independently establish the decoder below.
Do not treat a successful provisional comparison as independently verified
hardware read-back. The live interface has been tested with simulated MIDI and
on a QS6 for Filter Cutoff 8 → 64 → 8. The operator confirmed 64 on the panel,
and the restored buffer matched the baseline. The other controls have not been
hardware-tested through this interface; issue #9 remains incomplete.

The scope is QS6 revision `0200`, Program mode, Program Edit Buffer selector 0,
Sound 1 with the keyboard interpretation, and the five catalog controls.
Other revisions, sounds, drum interpretation, Effects, and stored User Slots are
not supported. An operator must confirm Program mode and approve live editing;
the API cannot confirm the physical mode or prevent external changes.

```python
from alesis_qs6 import ProvisionalProgramLiveSession

live = ProvisionalProgramLiveSession(connection)  # sends nothing
values = live.enter_live(approved=True, program_mode=True)  # reads the buffer
live.change("Filter Cutoff", 40)
live.change("Filter Cutoff", 64)  # replaces the pending value
live.flush()                      # sends 64, then reads it back
live.leave_live()                 # discards unsent changes
```

`approved=True` means the operator explicitly approved provisional edits;
`program_mode=True` means the operator confirmed the instrument is in Program
mode. Do not silently supply either confirmation. The caller determines when to
flush. Only one Live session can own a connection at a time; call `leave_live()`
before entering another session. Changes queued while a read-back is in progress
are retained and sent only after that read-back succeeds, unless Live mode is
leaving, in which case unsent changes are discarded. An in-flight edit completes
read-back before ownership is released. By default, each send uses a
direct Program edit, then reads the Program Edit Buffer and compares the target value and non-target bits
before sending the next. There is
no slot argument or stored-slot write. Disconnect, mismatch, malformed data,
or timeout stops the queue, raises an error, and latches uncertainty on the
connection. Inspect the instrument and independently recover its state before
reconnecting; reconnecting does not itself recover the instrument.

For applications that prefer unverified live sends, construct the session with
`verify_writes=False`. Flushing then sends coalesced edits without a dump or
read-back comparison; `refresh()` explicitly reads the current values after
pending edits have been flushed. A successful send does not prove that the synth
applied the edit. The default remains `verify_writes=True`.

The proposed decoder interprets the recorded seven-bit ranges, numbered from
the start of the unpacked Sound 1 block, least-significant bit first:

| Control | Recorded address | Proposed start bit |
| --- | --- | ---: |
| Filter Cutoff | `11:7–11:1` | 89 |
| Amp Attack | `68:2–67:4` | 540 |
| Amp Decay | `69:1–68:3` | 547 |
| Amp Sustain | `70:0–69:2` | 554 |
| Amp Release | `70:7–70:1` | 561 |

The issue #7 records contain baseline and value-64 frames for all five and
report 0/99 endpoint results; eight changed endpoint frames are represented by
hashes only. A later Cutoff probe recorded panel reports of 8 then 64, and
reported restoration to 8 with a frame matching the baseline. The independent
review of recorded frame comparisons does not establish decoding across the full
range; the records do not contain a full-range sweep. The other four controls
lack recorded independent panel observations. These hypotheses require review
before being treated as verified. Evidence includes the
[`issue #7 frame records`](docs/evidence/issue-7-hardware/all-candidates-summary.json),
the [`Cutoff probe result`](docs/evidence/issue-9-read-only-20261225/cutoff-probe-4bb8c28c9eea491f87df9e5397d5469c/outcome.json),
and the [live interface test](docs/evidence/issue-9-live-api-20261225/summary.json).

MIDI responses have no transaction IDs. Draining queued input cannot rule out
late replies, external editors, or changes made on the hardware.

## Opt-in Program verification

`ProgramVerificationSession` is an experimental **probe**, not an automatic
catalog promotion mechanism. The five catalog entries declare only the narrow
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
