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
