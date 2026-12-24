# Use Tauri with a managed Python service

The desktop editor will use a Tauri shell and modern cross-platform web UI, with the existing Python MIDI/API library as a managed local service. This keeps transport, protocol encoding, and synth safety centralized in Python while giving the GUI a modern cross-platform implementation and a clean path to macOS-first release.

Considered Options:
- Rewriting the MIDI and safety core in JavaScript or Rust would duplicate protocol behavior and weaken parity with the CLI/API.
- Continuing with Tkinter would limit the production UI and is retained only as a debugging tool.
