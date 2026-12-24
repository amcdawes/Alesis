# QS6 Librarian

The QS6 librarian manages the synthesizer's user sounds, effects, and mixes.

## Language

**Program**:
A QS6 sound configuration containing four sound layers.

**Effects**:
QS6 effect settings transferred separately from **Program** settings.

**Mix**:
A QS6 configuration of up to sixteen MIDI channels.

**Global Settings**:
Synth-wide settings separate from individual **Programs**, **Effects**, and **Mixes**.

**User Slot**:
A numbered user-memory location for a **Program**, **Effects**, or **Mix**.

**Program Edit Buffer**:
The QS6's current editable **Program**, separate from stored **User Slots**.

**Audition**:
Temporarily loading a **Program** into the **Program Edit Buffer** without overwriting a **User Slot**.

**Full Backup**:
A copy of all user **Programs**, **Effects**, and **Mixes**, plus the **Global Settings**.

**Safety Copy**:
A recoverable copy of a **User Slot**, **Program Edit Buffer**, or **Global Settings** made before it is replaced.

**Offline Copy**:
A separate editable copy of a **Program** or **Effects** configuration that does not change the source file or the connected synthesizer.

**Live Edit**:
A change made to the **Program Edit Buffer** or a live Effects state without replacing a stored **User Slot**.

**Verified Control**:
A parameter whose name, function, range, pot/page mapping, and read-back normalization have been established against the connected QS6.

**Parameter Editor**:
An interface for viewing and changing verified controls within a **Program** or **Effects** configuration.
