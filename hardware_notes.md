# QS6 MIDI hardware notes

## Setup

- Alesis QS6 connected through a [Deftaudio Teensy 3.2 MIDI breakout](https://www.tindie.com/products/deftaudio/teensy-32-midi-breakout-board-3in-3out-usb/).
- macOS exposed the interface as `MIDI 3x3 Port 1` for both input and output.
- Tests used Mido 1.3.3 and python-rtmidi 1.5.8 (RtMidi 5.0.0). The USB interface presented four MIDI ports; the test used port 1 only.
- The exact firmware and library versions currently installed on the Teensy are unknown. The vendor publishes example firmware, but we have not established that the device is running that exact version.

## Observations: 2026-12-22

With the QS6 connected, read-only tests produced these results:

| Test | Result |
| --- | --- |
| Universal identity inquiry | QS6 response received; revision bytes were ASCII `0200`. |
| User effects 0 request | Complete 83-byte frame received, including 75 data bytes. The data unpacked to 65 bytes and repacked identically. |
| User program 0 request | No complete SysEx message received; expected frame length is 408 bytes. |
| Program edit buffer 0 request | No complete SysEx message received. |
| User mix 0 request | No complete SysEx message received; expected frame length is 166 bytes. |

Inspecting the same input directly at the CoreMIDI packet layer showed incomplete data for program and mix requests, before Mido's message parser. The effects response arrived intact. This does not by itself identify which component lost or corrupted the longer messages.

The QS6 was then disconnected and the interface's MIDI Out 1 was connected directly to MIDI In 1. Synthetic SysEx messages using the non-commercial manufacturer ID `0x7D` were sent through the loopback:

| Frame size | CoreMIDI result |
| --- | --- |
| 16 bytes | Exact match |
| 83 bytes | Exact match |
| 128 bytes | Exact match |
| 166 bytes | 11 bytes received; not a match |
| 256 bytes | 9 bytes received; not a match |
| 408 bytes | No bytes received during the observation period |

The loopback failure demonstrates a problem in the interface, cable, or host MIDI path independently of the QS6. It does not isolate the USB-to-DIN direction from the DIN-to-USB direction, prove the exact buffer responsible, or establish that a firmware change alone will fix everything. No synth settings were changed.

## Firmware evidence and hypothesis

The vendor's [3x3 interface example](https://github.com/Deftaudio/Midi-boards/blob/master/MIDITeensy3.2/Firmware/Interface_3x3/Interface_3x3.ino) uses the Arduino MIDI library's default instances for the three DIN inputs and forwards complete SysEx messages between those instances and `usbMIDI`. Its installed version is not known.

- The current [Arduino MIDI library defaults](https://github.com/FortySevenEffects/arduino_midi_library/blob/master/src/midi_Settings.h) set `SysExMaxSize` to 128 bytes and document custom settings for increasing it. The [parser source](https://github.com/FortySevenEffects/arduino_midi_library/blob/master/src/MIDI.hpp) also handles messages larger than its buffer in pieces. Behavior may differ in the version used to build the device's firmware.
- The current [Teensy 3 USB MIDI header](https://github.com/PaulStoffregen/cores/blob/master/teensy3/usb_midi.h) sets a separate receive buffer to 290 bytes for the Teensy 3.2 processor. The [USB implementation](https://github.com/PaulStoffregen/cores/blob/master/teensy3/usb_midi.c) handles a full buffer differently depending on whether a partial-message handler is installed. PJRC documents [handling large SysEx messages in chunks](https://www.pjrc.com/teensy/td_midi.html).
- A 128-byte DIN buffer is consistent with the loopback boundary, while a 290-byte USB buffer would also be insufficient for a complete 408-byte program frame. These are hypotheses about the device's firmware, not measurements of its installed buffer sizes.
- The [Teensy 3.2 specifications](https://www.pjrc.com/teensy/techspecs.html) list 64 KB of RAM. This suggests larger buffers are feasible, but actual memory usage and firmware behavior must be checked.

Changing the desktop application's timeout or delay between requests cannot recover bytes already lost inside the MIDI path. Longer messages could also expose other problems, including queueing, pacing, or forwarding errors.

## Next steps

1. Identify the sketch, Teensyduino/core version, and Arduino MIDI library version used to build the installed firmware. Preserve the existing source and a known-good firmware image if available before considering a reflash.
2. Inspect both directions. For the vendor's example, investigate increasing the three DIN input SysEx buffers and the USB receive buffer to at least 408 bytes, such as 512 bytes, or implementing correct streaming. Buffer changes must be applied to the versions actually used to build the firmware. If streaming, preserve one continuous SysEx message and its boundaries; do not turn chunks into separate messages.
3. Build and assess memory usage. Reflash only after the user approves and a recovery path is understood.
4. With the QS6 disconnected, repeat byte-for-byte loopback tests at 16, 83, 128, 166, 290, 408, and 512 bytes, including boundary lengths and repeated messages. Test ports 1-3 and simultaneous traffic if they will be used. A loopback checks the combined path; use a second known-good MIDI interface or monitor to isolate each direction if failures remain.
5. Reconnect QS6 MIDI Out to interface In 1, and interface Out 1 to QS6 MIDI In. Repeat identity and read-only effects, program, edit-buffer, and mix requests. Compare received frame lengths and inspect a known program against the instrument before assuming its name and parameter decoding are correct.
6. Only after read-only tests succeed, plan a separate, explicitly approved restore/audition test. Keep a verified backup before testing operations that could overwrite user data.

## Project protocol references

- [Project MIDI specification](./alesis-qs6-midi-spec.md): agreed workflows and protocol reference, revised to reflect the legacy document. Hardware verification remains necessary.
- [Legacy QS-series SysEx document](./qssyx.doc): program, mix, effects, and identity formats; it describes the live-edit `dd` field as the data-entry pot.
- [Legacy MIDI notebook](./Midi%20hacking.ipynb): earlier direct-edit experiments using the data-entry pot interpretation.
- [Vendor board and firmware repository](https://github.com/Deftaudio/Midi-boards/tree/master/MIDITeensy3.2): board documentation and the example firmware variants.

## Program-control verification status

The catalog lists Filter Cutoff and Amp Attack, Decay, Sustain, and Release for
QS6 revision `0200`, Sound 1, raw values 0–99 in the Program Edit Buffer. The
[issue 7 hardware evidence](./docs/evidence/issue-7-hardware/) records baseline
and midpoint frames and reports endpoint results, but does not establish a
full-range decoder. A later Filter Cutoff probe recorded panel values 8 and 64.
Other sounds, stored Programs, other revisions, Effects, and physical units
remain unverified. Simulated tests do not establish hardware mappings.
The 2026-12-22 MIDI path failure above is historical and does not invalidate the
later evidence, but any future hardware session must independently confirm
reliable full-length reads.
