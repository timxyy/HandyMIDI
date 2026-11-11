import tkinter as tk
from tkinter import ttk
import tinysoundfont as tsf

# Semitone offsets for the 8 screen chunks
SCALES = {
    "Major": (0, 2, 4, 5, 7, 9, 11, 12),
    "Harmonic Minor": (0, 2, 3, 5, 7, 8, 11, 12),
    "Major Pentatonic": (0, 2, 4, 7, 9, 12, 14, 16),
}

# Available keys and their enharmonic equivalents for displaying sharp keys
KEYS = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")
SHARP_NOTES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
BASE_NOTE = 60  # Middle C

# Map between instrument names and tinysoundfont instrument codes
INSTRUMENTS = {
    "Grand Piano": 0,
    "Electric Piano": 4,
    "Vibraphone": 11,
    "Church Organ": 19,
    "Nylon Guitar": 24,
    "Steel Guitar": 25,
    "Violin": 40,
    "Strings": 48,
    "Choir": 52,
    "Trumpet": 56,
    "Oboe": 69,
    "Flute": 73,
    "Square Lead": 80,
    "Saw Lead": 81,
    "Warm Pad": 89,
    "Sitar": 104,
}
DEFAULT_INSTRUMENT = "Strings"


class ScalePicker:
    def __init__(self, parent: tk.Misc, synth: tsf.Synth | None = None, sfid: int | None = None):
        self.parent = parent
        self.synth = synth
        self.sfid = sfid
        self.frame = frame = ttk.Frame(parent, padding=16)
        frame.columnconfigure(1, weight=1)

        # Key selector
        ttk.Label(frame, text="Key:").grid(row=0, column=0, sticky="w", pady=4)
        self.key_var = tk.StringVar(value=KEYS[0])
        key_box = ttk.Combobox(frame, textvariable=self.key_var, values=KEYS, state="readonly")
        key_box.grid(row=0, column=1, sticky="ew", pady=4)

        # Scale selector
        ttk.Label(frame, text="Scale:").grid(row=1, column=0, sticky="w", pady=4)
        self.scale_var = tk.StringVar(value="Major")
        scale_box = ttk.Combobox(frame, textvariable=self.scale_var, values=list(SCALES), state="readonly")
        scale_box.grid(row=1, column=1, sticky="ew", pady=4)

        # Instrument selector
        ttk.Label(frame, text="Instrument:").grid(row=2, column=0, sticky="w", pady=4)
        self.instrument_var = tk.StringVar(value=DEFAULT_INSTRUMENT)
        instrument_box = ttk.Combobox(frame, textvariable=self.instrument_var, values=list(INSTRUMENTS), state="readonly")
        instrument_box.grid(row=2, column=1, sticky="ew", pady=4)
        instrument_box.bind("<<ComboboxSelected>>", lambda _e: self.set_instrument())

        # Shows the MIDI notes the 8 chunks will play
        self.notes_label = ttk.Label(frame, text="", foreground="gray")
        self.notes_label.grid(row=3, column=0, columnspan=2, sticky="w", pady=(8, 4))

        # Define behaviour when field changes
        self.key_var.trace_add("write", lambda *_: self.on_change())
        self.scale_var.trace_add("write", lambda *_: self.on_change())
        self.on_change()

    def notes(self) -> list[int]:
        # MIDI notes for chunks 0-7 in the current key/scale.
        return [BASE_NOTE + self.current_key + step for step in SCALES[self.current_scale]]

    def set_instrument(self):
        if self.synth is not None and self.sfid is not None:
            self.synth.program_select(0, self.sfid, 0, INSTRUMENTS[self.current_instrument])

    def on_change(self):
        self.current_key = KEYS.index(self.key_var.get())
        self.current_scale = self.scale_var.get()
        self.current_instrument = self.instrument_var.get()
        if self.current_key in {2, 4, 9, 11}:
            self.notes_label.config(text=f"Notes: {[SHARP_NOTES[(note - 60) % 12] for note in self.notes()]}")
        else:
            self.notes_label.config(text=f"Notes: {[KEYS[(note - 60) % 12] for note in self.notes()]}")

