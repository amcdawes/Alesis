"""Small desktop librarian and live editor."""

import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import mido

from .device import QS6
from .protocol import inspect_program, parse_frames


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Alesis QS6")
        self.synth = None
        self.busy = False
        self.results = queue.Queue()
        self.pending_edits = {}
        self.edit_timer = None
        self.input_name = tk.StringVar()
        self.output_name = tk.StringVar()
        self.kind = tk.StringVar(value="program")
        self.slot = tk.IntVar(value=0)
        self.sound = tk.IntVar(value=1)
        self.status = tk.StringVar(value="Select MIDI ports and connect.")
        self._build()
        self.refresh_ports()
        self.after(50, self._poll)
        self.protocol("WM_DELETE_WINDOW", self._close)

    def _build(self):
        frame = ttk.Frame(self, padding=12)
        frame.grid(sticky="nsew")
        frame.columnconfigure(1, weight=1)
        ttk.Label(frame, text="MIDI input").grid(row=0, column=0, sticky="w")
        self.input_box = ttk.Combobox(frame, textvariable=self.input_name, state="readonly", width=42)
        self.input_box.grid(row=0, column=1, sticky="ew")
        ttk.Label(frame, text="MIDI output").grid(row=1, column=0, sticky="w")
        self.output_box = ttk.Combobox(frame, textvariable=self.output_name, state="readonly", width=42)
        self.output_box.grid(row=1, column=1, sticky="ew")
        ttk.Button(frame, text="Refresh ports", command=self.refresh_ports).grid(row=0, column=2)
        self.connect_button = ttk.Button(frame, text="Connect", command=self.connect)
        self.connect_button.grid(row=1, column=2)

        library = ttk.LabelFrame(frame, text="Librarian", padding=8)
        library.grid(row=2, column=0, columnspan=3, sticky="ew", pady=8)
        ttk.Combobox(library, textvariable=self.kind, state="readonly",
                     values=("program", "effects", "mix"), width=10).grid(row=0, column=0)
        ttk.Label(library, text="Slot (0-based)").grid(row=0, column=1)
        ttk.Spinbox(library, from_=0, to=127, textvariable=self.slot, width=5).grid(row=0, column=2)
        self.device_buttons = []
        for column, (label, action) in enumerate((
                ("Read patch", self.read_patch), ("Backup bank", self.backup),
                ("Audition", self.audition), ("Restore", self.restore))):
            button = ttk.Button(library, text=label, command=action)
            button.grid(row=1, column=column, padx=2, pady=4)
            self.device_buttons.append(button)
        ttk.Button(library, text="Inspect .syx", command=self.inspect_file).grid(row=1, column=4)

        editor = ttk.LabelFrame(frame, text="Live program edit (keyboard sounds)", padding=8)
        editor.grid(row=3, column=0, columnspan=3, sticky="ew")
        ttk.Label(editor, text="Sound").grid(row=0, column=0)
        ttk.Spinbox(editor, from_=1, to=4, textvariable=self.sound, width=4).grid(row=0, column=1)
        ttk.Label(editor, text="Sliders do not read current values; moving one edits the synth.").grid(
            row=0, column=2, columnspan=3)
        for row, (label, function, pot) in enumerate((
                ("Filter cutoff", 4, 0), ("Amp attack", 14, 0), ("Amp decay", 14, 1),
                ("Amp sustain", 14, 2), ("Amp release", 14, 3)), start=1):
            ttk.Label(editor, text=label).grid(row=row, column=0, sticky="w")
            scale = tk.Scale(editor, from_=0, to=99, orient="horizontal", length=300,
                             command=lambda value, f=function, p=pot: self._schedule_edit(f, p, value))
            scale.grid(row=row, column=1, columnspan=4, sticky="ew")
            self.device_buttons.append(scale)
        ttk.Label(frame, textvariable=self.status, wraplength=650).grid(
            row=4, column=0, columnspan=3, sticky="w", pady=8)
        self._set_controls()

    def _set_controls(self):
        state = "normal" if self.synth is not None and not self.busy else "disabled"
        for button in self.device_buttons:
            button.configure(state=state)
        self.connect_button.configure(state="disabled" if self.busy else "normal",
                                      text="Disconnect" if self.synth else "Connect")

    def _run(self, action, success):
        if self.busy:
            return
        self.busy = True
        self._set_controls()

        def worker():
            try:
                self.results.put((success, action(), None))
            except Exception as exc:
                self.results.put((success, None, exc))
        threading.Thread(target=worker, daemon=True).start()

    def _poll(self):
        try:
            while True:
                success, result, error = self.results.get_nowait()
                self.busy = False
                if error is not None:
                    self.status.set(str(error))
                    messagebox.showerror("QS6", str(error), parent=self)
                else:
                    success(result)
                self._set_controls()
        except queue.Empty:
            pass
        self.after(50, self._poll)

    def refresh_ports(self):
        try:
            self.input_box["values"] = mido.get_input_names()
            self.output_box["values"] = mido.get_output_names()
        except (OSError, RuntimeError) as exc:
            messagebox.showerror("MIDI ports", str(exc), parent=self)

    def connect(self):
        if self.synth:
            self.pending_edits.clear()
            self.synth.close()
            self.synth = None
            self.status.set("Disconnected.")
            self._set_controls()
            return
        input_name, output_name = self.input_name.get(), self.output_name.get()
        if not input_name or not output_name:
            messagebox.showerror("QS6", "Select both MIDI ports.", parent=self)
            return

        def action():
            synth = QS6.open(input_name, output_name)
            try:
                identity = synth.identify()
            except Exception:
                synth.close()
                raise
            return synth, identity

        def connected(result):
            self.synth, identity = result
            self.status.set(f"Connected. QS6 revision {identity['revision']}.")

        self.status.set("Connecting...")
        self._run(action, connected)

    def _slot(self):
        try:
            return self.slot.get()
        except tk.TclError as exc:
            raise ValueError("Slot must be an integer.") from exc

    def read_patch(self):
        try:
            slot, kind = self._slot(), self.kind.get()
        except ValueError as exc:
            messagebox.showerror("QS6", str(exc), parent=self)
            return
        path = filedialog.asksaveasfilename(defaultextension=".syx", filetypes=[("SysEx", "*.syx")])
        if path:
            self._run(lambda: Path(path).write_bytes(self.synth.read_dump(kind, slot).frame()),
                      lambda _: self.status.set(f"Saved {kind} {slot} to {path}."))

    def backup(self):
        kind = self.kind.get()
        path = filedialog.asksaveasfilename(defaultextension=".syx", filetypes=[("SysEx", "*.syx")])
        if path:
            self.status.set(f"Backing up {kind} bank; this may take a while...")
            self._run(lambda: self.synth.backup(kind, path),
                      lambda _: self.status.set(f"Saved {kind} bank to {path}."))

    def inspect_file(self):
        path = filedialog.askopenfilename(filetypes=[("SysEx", "*.syx"), ("All files", "*")])
        if path:
            try:
                dumps = parse_frames(Path(path).read_bytes())
                if len(dumps) != 1:
                    raise ValueError("Choose a file containing exactly one program dump.")
                info = inspect_program(dumps[0])
                text = f"Name character codes: {info['name_codes']}\n"
                text += "\n".join(f"Sound {s['sound']}: {s['type']}, "
                                  f"{'enabled' if s['enabled'] else 'muted'}" for s in info["sounds"])
                messagebox.showinfo("Program inspection", text, parent=self)
            except (OSError, ValueError) as exc:
                messagebox.showerror("QS6", str(exc), parent=self)

    def audition(self):
        path = filedialog.askopenfilename(filetypes=[("SysEx", "*.syx"), ("All files", "*")])
        if path and messagebox.askyesno("Audition", "Replace the current program edit buffer?",
                                        parent=self):
            self._run(lambda: self.synth.restore_patch(path, audition=True),
                      lambda _: self.status.set("Sent program to the edit buffer."))

    def restore(self):
        try:
            slot = self._slot()
        except ValueError as exc:
            messagebox.showerror("QS6", str(exc), parent=self)
            return
        path = filedialog.askopenfilename(filetypes=[("SysEx", "*.syx"), ("All files", "*")])
        if path and messagebox.askyesno("Restore", f"Overwrite user slot {slot} with this dump?\n"
                                        "The dump's type determines the target bank.", parent=self):
            self._run(lambda: self.synth.restore_patch(path, slot=slot),
                      lambda _: self.status.set(f"Sent dump to user slot {slot}."))

    def _schedule_edit(self, function, pot, value):
        if not self.synth:
            return
        try:
            sound = self.sound.get() - 1
            if not 0 <= sound <= 3:
                raise ValueError("Sound must be from 1 to 4.")
        except (tk.TclError, ValueError) as exc:
            self.status.set(str(exc))
            return
        self.pending_edits[(function, pot, sound)] = int(float(value))
        if self.edit_timer is not None:
            self.after_cancel(self.edit_timer)
        self.edit_timer = self.after(150, self._send_edits)

    def _send_edits(self):
        self.edit_timer = None
        if not self.synth or not self.pending_edits:
            return
        if self.busy:
            self.edit_timer = self.after(150, self._send_edits)
            return
        edits, self.pending_edits = self.pending_edits, {}

        def send():
            for (function, pot, sound), value in edits.items():
                self.synth.edit(mode=2, function=function, sound=sound, page=0,
                                channel=0, pot=pot, value=value)
        self._run(send, lambda _: self.status.set("Live edit sent; synth values are not read back."))

    def _close(self):
        if self.busy:
            messagebox.showwarning("QS6", "Wait for the current MIDI operation to finish.", parent=self)
            return
        if self.synth:
            self.synth.close()
        self.destroy()


def main():
    App().mainloop()


if __name__ == "__main__":
    main()
