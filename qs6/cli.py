"""Command-line interface to the QS6 librarian."""

import argparse
import json
import sys
from pathlib import Path

import mido

from .device import QS6
from .protocol import inspect_program, parse_frames


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="qs6")
    parser.add_argument("--input", help="MIDI input port name")
    parser.add_argument("--output", help="MIDI output port name")
    parser.add_argument("--timeout", type=float, default=3.0)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("ports", help="list MIDI ports")
    commands.add_parser("identify", help="send a universal device inquiry")
    read = commands.add_parser("read", help="read one dump to a .syx file")
    read.add_argument("kind", choices=("program", "edit", "effects", "mix"))
    read.add_argument("slot", type=int)
    read.add_argument("file", type=Path)
    backup = commands.add_parser("backup", help="back up a complete user bank")
    backup.add_argument("kind", choices=("program", "effects", "mix"))
    backup.add_argument("file", type=Path)
    inspect = commands.add_parser("inspect", help="inspect one program dump as JSON")
    inspect.add_argument("file", type=Path)
    restore = commands.add_parser("restore", help="send a single dump")
    restore.add_argument("file", type=Path)
    target = restore.add_mutually_exclusive_group()
    target.add_argument("--slot", type=int)
    target.add_argument("--audition", action="store_true", help="use program edit buffer 0")
    restore.add_argument("--yes", action="store_true", help="confirm sending to the synth")
    edit = commands.add_parser("edit", help="send one direct parameter edit")
    for field in ("mode", "function", "sound", "page", "channel", "pot", "value"):
        edit.add_argument(f"--{field}", type=int, required=True)
    edit.add_argument("--yes", action="store_true", help="confirm modifying the edit buffer")
    args = parser.parse_args(argv)
    try:
        if args.command == "ports":
            print(json.dumps({"inputs": mido.get_input_names(),
                              "outputs": mido.get_output_names()}, indent=2))
            return 0
        if args.command == "inspect":
            dumps = parse_frames(args.file.read_bytes())
            if len(dumps) != 1:
                raise ValueError("inspect requires exactly one program dump")
            print(json.dumps(inspect_program(dumps[0]), indent=2))
            return 0
        if not args.input or not args.output:
            parser.error("--input and --output are required for MIDI operations")
        if args.command in ("restore", "edit") and not args.yes:
            parser.error("restore and edit require --yes")
        with QS6.open(args.input, args.output, timeout=args.timeout) as synth:
            if args.command == "identify":
                print(json.dumps(synth.identify(), indent=2))
            elif args.command == "read":
                args.file.write_bytes(synth.read_dump(args.kind, args.slot).frame())
            elif args.command == "backup":
                synth.backup(args.kind, args.file,
                             lambda current, total: print(f"{current}/{total}", file=sys.stderr))
            elif args.command == "restore":
                synth.restore_patch(args.file, slot=args.slot, audition=args.audition)
            elif args.command == "edit":
                synth.edit(**{name: getattr(args, name) for name in
                              ("mode", "function", "sound", "page", "channel", "pot", "value")})
        return 0
    except (OSError, ValueError, TimeoutError, RuntimeError) as exc:
        print(f"qs6: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
