# Alesis QS6 MIDI Librarian and Editor Specification

## 1. Product and scope

Build a Python 3.10+ software layer for one local Alesis QS6 connected through a class-compliant USB-to-DIN MIDI interface. The first release is a librarian: a standalone macOS desktop application, a separately runnable CLI, and a reusable Python API. The GUI, CLI, and API share the same operation and safety rules. Validate macOS first; Windows and Linux remain later supported targets.

The librarian handles MIDI and patch data, not audio capture, routing, playback, accounts, or cloud services. Its sources are the connected QS6, saved backups, safety copies, and external SysEx files. Use the terms in [GLOSSARY.md](./GLOSSARY.md): Programs, Effects, and Mixes are distinct; do not assume "patch" identifies a particular combination.

The existing notebook and prototype code are exploratory, not proof of protocol correctness or an approved GUI design. The [legacy QS SysEx document](./qssyx.doc) is the protocol reference when it conflicts with earlier versions of this specification. Hardware behavior and unresolved inconsistencies must still be verified.

### Later milestones

- Work incrementally toward a complete verified editor for Program, Effects, and Mix parameters, including offline editing of copies and live editing. Preserve original backups.
- Support basic MIDI performance messages, including notes and controllers, without becoming a sequencer.
- Consider a local agent interface or MCP after the Python API is stable. Agents may inspect and prepare operations; synth-changing actions require human approval by default.
- Flash-card erase/write operations are out of scope unless explicitly requested later.

## 2. Hardware prerequisite

The current Teensy 3.2 MIDI interface passes short SysEx but corrupted longer loopback messages. Its installed firmware is believed to be stock, but its version and recovery image are unknown. See [hardware_notes.md](./hardware_notes.md) for measurements and sources.

Investigate the firmware and recovery path before flashing. Keep any firmware changes clearly separate from the application, with independent build instructions. A fix must preserve normal MIDI behavior and all three DIN input/output ports. Test long SysEx in both directions and simultaneous multi-port traffic for message corruption, loss, and cross-port mixing. Flash only with explicit approval.

Begin hardware validation with synthetic loopback and read-only QS6 requests. Obtain separate approval before auditions, edit-buffer changes, or stored-slot writes. For first-release acceptance, demonstrate a complete read-only backup and a verified recovery workflow on real hardware; the user must explicitly approve any state-changing test and select its target.

## 3. Architecture and connection

- Use `mido` with the `python-rtmidi` backend for MIDI I/O. Enumerate input and output ports independently, let the user select both explicitly, and optionally remember the last successful selection.
- Verify the selected device with a Universal Device Inquiry before treating it as a QS6. Report an incorrect identity, timeout, malformed response, disconnect, or unavailable port explicitly.
- Use a timeout-safe listener that ignores unrelated messages, including MIDI clock and active sensing, and matches responses by message type and slot. The protocol has no transaction ID; do not treat unrelated or stale data as the requested response.
- Serialize this application's MIDI operations. It cannot prevent changes made on the hardware or by other software; warn about this limitation.
- Keep protocol encoding and MIDI transport distinct from the supported high-level library. Raw transport is an internal building block, not an agent-facing safety interface or a security boundary against arbitrary Python code.
- The high-level API must work independently of the desktop application, including offline inspection. It requires explicit caller approval before changing synth state and enforces the same safety copies, validation, and verification as the GUI. A headless caller is responsible for obtaining the user's approval; an approval must not be silently inferred or defaulted.
- The CLI provides the same librarian capabilities and safeguards. It prompts interactively or requires explicit noninteractive approval of the previewed operation; provide human-readable output and an explicit JSON mode with per-item outcomes.

## 4. Librarian requirements

### 4.1 Connection and browsing

- Display connected-device data separately from backups, safety copies, and external files. Opening a file must not move, change, or automatically copy it into the backup library.
- Do not read the entire synth automatically on connection. Show numbered slots as not loaded until requested, support explicit refresh, and label device data with its last-read time because it may become stale.
- Support browsing and inspecting saved data without a connected instrument. Show verified decoded fields, including Program names and sound enablement when validated; retain the raw data rather than guessing unsupported fields.
- Validate SysEx framing, type, slot, and length. Preserve and identify unsupported or malformed messages. Resolve duplicate type/slot entries explicitly rather than choosing silently.
- A file with invalid or unsupported content cannot be treated as a complete restorable backup. The user may explicitly select individually valid dumps for recovery; the original file remains unchanged.

### 4.2 Full Backup and storage

One Full Backup captures all 128 user Programs, 128 user Effects, 100 user Mixes, and Global Settings. Store the result in a user-selected persistent backup folder as a portable dated directory containing separate standard `.syx` files plus a JSON manifest. The manifest identifies the contents, source details, completion state, and integrity information; it must not require an application database.

Preserve original SysEx frames. Validate manifest-backed files before restore; an integrity mismatch blocks restoration from that backup and is explained. Standalone `.syx` imports do not require a manifest.

Never automatically delete or overwrite existing backups or safety copies, including on naming collisions. If a Full Backup is interrupted or fails, retain recovered data labeled incomplete. Never present it as complete or allow it to satisfy a prerequisite for full restore, but permit explicit recovery of individually valid items.

Show progress and allow cancellation between slots. Warn the user not to change the synth during backup: because the instrument can change independently, a Full Backup is not guaranteed to be an atomic snapshot.

### 4.3 Restore and audition

- Support restoring one item to a chosen compatible user slot and restoring a complete backup to its original slots. Global Settings restoration is a separate, explicitly confirmed action; warn that changing them may affect MIDI connectivity.
- Before approval, preview the source, complete destination list, overwrite scope, safety-copy location, compatibility warnings, and unsupported content. Warn and require explicit confirmation if the source revision differs or is unknown.
- If the source files or target device/port selection change after preview, invalidate the approval and require a new preview.
- Before overwriting any destination, capture its current contents in a new safety copy, save it in the chosen folder, and validate that the saved copy is readable and complete. If a safety copy cannot be read, saved, or validated, block the corresponding change; there is no bypass.
- Before a full restore, capture and validate safety copies for **all** destinations before sending any writes. Then restore sequentially; stop on the first failure or cancellation and report per-slot outcomes. A partially applied restore is not atomic and must not be represented as automatically reversed.
- After each write, read back and verify the destination before reporting success. Define comparisons only after investigating device normalization and ROM remapping. If send succeeds but read-back times out or mismatches, report the destination state as uncertain, stop subsequent writes, and identify the relevant safety copy.
- Auditioning a Program replaces the Program edit buffer, not a stored user slot; it does not automatically load Effects. Explain this and the risk to unsaved edits. Capture and validate a safety copy of the current edit buffer before audition, require approval, and verify the resulting buffer by reading it back. Never change synth modes silently; explain and obtain approval if a mode change is needed.
- Safety copies, including those from individual operations and full-restore preparation, must be visible and available for explicit recovery. Restoring a safety copy is itself a protected change.

## 5. Desktop experience

The first GUI is a practical desktop utility, not a recreation of the physical panel. Before implementation, review the actual screen flows and a low-fidelity wireframe. The agreed starting direction is:

```text
QS6 Librarian
MIDI In [select]  MIDI Out [select]  [Connect]   Status: disconnected

Sources               Items                         Details / actions
- Connected QS6       [Programs] [Effects] [Mixes]  Selected item
- Backups             [Global]    [Search] [Refresh] Name / slot / last read
- Safety copies                                     Verified fields / raw data
- Open SysEx file     Slot    Name       Status      [Inspect] [Audition...]
                      000     -          Not loaded  [Restore...]

[Full Backup...]                Progress / result               [Cancel]
```

Actions vary by source and must be unavailable when unsafe. Restore and audition have explicit previews and confirmation, with warnings and safety-copy information. Expose errors and partial outcomes rather than presenting them as success. Include keyboard navigation, scalable readable text, and accessible control labels. Defer tags, favorites, and setlists.

Do not select a GUI toolkit until the workflows, visual design, and macOS packaging needs have been reviewed. The initial local macOS release must not require a paid Apple developer account; signing and notarization for wider distribution are deferred.

## 6. QS6 SysEx protocol reference

This section records the legacy documentation and observed behavior, not a claim that every behavior has been hardware-verified.

### 6.1 Framing and identity

QS-family SysEx frames use:

```text
F0 00 00 0E 0E <opcode> [data...] F7
```

`00 00 0E` is the Alesis manufacturer ID; `0E` is the QS family ID. Mido exposes SysEx data without the `F0` and `F7` boundaries.

The universal identity inquiry is `F0 7E 7F 06 01 F7`. The reply has the form:

```text
F0 7E <device-id> 06 02 00 00 0E 0E 00 03 00 <revision: 4 ASCII bytes> F7
```

`03 00` identifies the QS6. The connected instrument returned revision bytes `30 32 30 30` (`0200`, corresponding to 2.00). Do not assume the reply's device ID must always be `7F`.

### 6.2 Documented dump messages

Lengths below are MIDI payload bytes, excluding the common header, opcode, selector, and `F7`. A complete dump frame is eight bytes longer than its payload.

| Dump | Request | Selector | Payload | Notes |
| --- | --- | --- | ---: | --- |
| `00` User Program | `01` | `0..127` | 400 | 350 unpacked bytes |
| `02` Program Edit Buffer | `03` | `0..16` | 400 | `0`: Program mode; `1..16`: Mix program edits |
| `06` User Effects | `07` | `0..127` | 75 | Legacy dump description says 65 unpacked bytes |
| `0A` Global Settings | `0B` | dump selector `00`; request has no selector | 23 | Legacy dump description says 20 unpacked bytes; earlier firmware may differ |
| `0E` New User Mix | `0F` | `0..100` | 158 | 138 unpacked bytes; `0..99`: user slots; `100`: Mix edit buffer |

The legacy document's Effects data section says 64 bytes despite its 65-byte dump description; its Global section says 19 bytes despite the 20-byte dump description. Preserve raw frames and investigate these discrepancies on hardware before treating decoded layouts as authoritative. The documented New Mix format applies to software versions 2.00 and later; define handling for other versions only after verification.

For iterative backup requests, allow a 50-100 ms delay between requests as an initial conservative setting, and verify timing on hardware. Never rely on a timeout or inter-request delay to repair corrupted SysEx.

### 6.3 Seven-bit data packing

The legacy document transmits seven 8-bit data bytes as eight 7-bit MIDI bytes, least-significant bits first. An incomplete final group is transmitted using only the number of MIDI bytes needed for its bits: 65 raw bytes require 75 MIDI bytes, and 138 raw bytes require 158 MIDI bytes. Do not discard the final partial group or pad it to eight transmitted bytes. Validate 7-bit input and expected lengths; preserve original frames so uncertain or unused padding bits are not silently changed.

Test packing and unpacking against documented bit mappings, full and partial groups, invalid bytes, and actual hardware dumps. A round trip alone does not establish that the bit mapping matches the synth.

### 6.4 Program data

The documented 350-byte unpacked Program consists of 10 common bytes followed by four 85-byte sound blocks beginning at offsets `10`, `95`, `180`, and `265`. The first bit of each sound block selects keyboard or drum interpretation.

The name is **bit-packed**, not ten plain ASCII bytes: the common block contains ten consecutive 7-bit name values starting at byte 1, bit 0. Verify the character mapping against a known displayed Program before presenting decoded names as authoritative. The legacy document defines keyboard-sound enable at sound-block byte `84`, bit `3`, and drum-sound enable at byte `81`, bit `0`; verify on the instrument before relying on these fields.

### 6.5 Direct parameter editing

The legacy document specifies:

```text
F0 00 00 0E 0E 10 <0mmfffff> <0ssppppp> <0ccccddv> <0vvvvvvv> F7
```

- `mm`: Global, Mix, Program, or Effects mode (`0..3`).
- `fffff`: function number; legal values depend on mode.
- `ss`: sound layer in Program mode or effect bus in Effects mode.
- `ppppp`: page; legal values depend on mode and function.
- `cccc`: Mix channel where applicable.
- `dd`: data-entry pot number (`0..3`), **not** sign or offset bits.
- `v` plus `vvvvvvv`: the 8-bit value; signed values use two's complement.

Before exposing a control, verify its function, page, pot, range, and actual current value. Opening a screen or changing selection must not send an edit. Coalesce rapid live changes as needed without losing the final selected value, and surface send or verification failures.

## 7. Validation and open questions

Automated tests use simulated MIDI devices by default and cover framing, packing, timeouts, malformed and unsupported input, incomplete backups, safety-copy failures, cancellation, source changes after approval, read-back mismatch, and per-slot results. Hardware tests are opt-in and follow the approval boundaries above.

First-release acceptance includes all 357 backup items, offline inspection, individual and full restore safeguards, Global Settings backup and separate restore, accessible desktop workflows, CLI/API parity, and a real-hardware recovery test approved by the user. Long SysEx and multi-port interface tests must pass before relying on this interface.

Still to investigate: the installed Teensy firmware and recovery options; exact hardware behavior and name encoding; Global and Effects layout discrepancies; read-back normalization; final GUI toolkit, visual design, and packaging; detailed later editor and MCP behavior; and Windows/Linux validation and distribution.
