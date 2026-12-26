"""Build the bundled Python service and the local Tauri application."""

import argparse
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
TAURI = ROOT / "desktop" / "src-tauri"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sidecar-only", action="store_true")
    args = parser.parse_args()
    triple = subprocess.check_output(["rustc", "--print", "host-tuple"], text=True).strip()
    if not triple:
        raise RuntimeError("rustc did not report a host target")
    binaries = TAURI / "binaries"
    binaries.mkdir(parents=True, exist_ok=True)
    work = ROOT / "build" / "desktop"
    work.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile",
        "--name", f"alesis-qs6-service-{triple}", "--paths", str(ROOT),
        "--hidden-import", "mido.backends.rtmidi",
        "--distpath", str(binaries), "--workpath", str(work / "work"),
        "--specpath", str(work), str(ROOT / "desktop" / "service_entry.py"),
    ], cwd=ROOT, check=True)
    if not args.sidecar_only:
        subprocess.run(["cargo", "tauri", "build", "--bundles", "app"],
                       cwd=TAURI, check=True)


if __name__ == "__main__":
    main()
