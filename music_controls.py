import tkinter as tk
from tkinter import ttk
import tinysoundfont as tsf

from hand_signs import CHORD_INTERVALS, DEFAULT_SIGNS, SignAction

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

# "Notes" plays one scale note per chunk. "Chords" plays the triad built on that
# scale degree by stacking every other note of the scale (diatonic chords).
MODES = ("Notes", "Chords")
# Scales whose chords come from a parent scale. Pentatonic scales skip notes, so
# stacking their own notes wouldn't give triads; use the parent scale's triad on each note.
PARENT_SCALES = {"Major Pentatonic": "Major"}
# What picks the note: the screen chunk the hand is in, or the hand sign it makes
INPUTS = ("Position", "Hand Sign")
CHORD_QUALITIES = {(4, 7): "", (3, 7): "m", (3, 6): "dim", (4, 8): "aug"}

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
    def __init__(self, parent: tk.Misc, synth: tsf.Synth | None = None, sfid: int | None = None,
                 channels=(0,), signs: dict[int, SignAction] | None = None):
        self.parent = parent
        self.synth = synth
        self.sfid = sfid
        self.channels = tuple(channels)  # MIDI channels that play the selected instrument
        # Finger bitmask -> SignAction. Replace (or edit at runtime) to customize signs.
        self.signs = dict(DEFAULT_SIGNS if signs is None else signs)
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

        # Mode selector: single notes or diatonic chords
        ttk.Label(frame, text="Mode:").grid(row=3, column=0, sticky="w", pady=4)
        self.mode_var = tk.StringVar(value=MODES[0])
        mode_box = ttk.Combobox(frame, textvariable=self.mode_var, values=MODES, state="readonly")
        mode_box.grid(row=3, column=1, sticky="ew", pady=4)

        # Input selector: screen position or hand sign picks the scale degree
        ttk.Label(frame, text="Input:").grid(row=4, column=0, sticky="w", pady=4)
        self.input_var = tk.StringVar(value=INPUTS[0])
        input_box = ttk.Combobox(frame, textvariable=self.input_var, values=INPUTS, state="readonly")
        input_box.grid(row=4, column=1, sticky="ew", pady=4)

        # Shows the notes or chords the 8 chunks will play
        self.notes_label = ttk.Label(frame, text="", foreground="gray")
        self.notes_label.grid(row=5, column=0, columnspan=2, sticky="w", pady=(8, 4))
        # In Hand Sign input, lists which finger mask plays which degree
        self.signs_label = ttk.Label(frame, text="", foreground="gray", wraplength=300)
        self.signs_label.grid(row=6, column=0, columnspan=2, sticky="w")

        # Define behaviour when field changes
        self.key_var.trace_add("write", lambda *_: self.on_change())
        self.scale_var.trace_add("write", lambda *_: self.on_change())
        self.mode_var.trace_add("write", lambda *_: self.on_change())
        self.input_var.trace_add("write", lambda *_: self.on_change())
        self.on_change()

    def notes(self) -> list[tuple[int, ...]]:
        """MIDI notes for chunks 0-7: one note each, or a diatonic triad each in chord mode."""
        root = BASE_NOTE + self.current_key
        steps = SCALES[self.current_scale]
        if self.current_mode != "Chords":
            return [(root + step,) for step in steps]
        # One octave of the scale the chords are built from, e.g. (0, 2, 4, 5, 7, 9, 11)
        parent = [s for s in SCALES[PARENT_SCALES.get(self.current_scale, self.current_scale)] if s < 12]

        def degree(d: int) -> int:  # Semitones for parent degree d, wrapping up octaves
            return parent[d % len(parent)] + 12 * (d // len(parent))

        chords = []
        for step in steps:
            d = parent.index(step % 12) + len(parent) * (step // 12)
            chords.append(tuple(root + degree(d + k) for k in (0, 2, 4)))  # Root, 3rd, 5th
        return chords

    def sign_notes(self, mask: int) -> tuple[int, ...] | None:
        """Notes for a raised-finger bitmask, () for silence, or None if the sign isn't mapped."""
        action = self.signs.get(mask)
        if action is None:
            return None
        if action.degree is None:
            return ()
        played = self.notes()[action.degree - 1]  # Degrees 1-8 line up with chunks 0-7
        if action.quality is not None and self.current_mode == "Chords":
            return tuple(played[0] + step for step in CHORD_INTERVALS[action.quality])
        return played

    def note_name(self, note: int) -> str:
        # Sharp keys spell notes with sharps, the rest with flats
        names = SHARP_NOTES if self.current_key in {2, 4, 9, 11} else KEYS
        return names[note % 12]

    def chord_name(self, chord: tuple[int, ...]) -> str:
        root = self.note_name(chord[0])
        if len(chord) == 1:
            return root
        intervals = tuple(n - chord[0] for n in chord)
        if intervals[1:3] in CHORD_QUALITIES and len(chord) == 3:
            return root + CHORD_QUALITIES[intervals[1:3]]
        quality = next((q for q, iv in CHORD_INTERVALS.items() if iv == intervals), "?")
        return root + ("" if quality == "maj" else quality)

    def set_instrument(self):
        if self.synth is not None and self.sfid is not None:
            # Read the combobox directly: current_instrument only refreshes on key/scale changes
            preset = INSTRUMENTS[self.instrument_var.get()]
            for channel in self.channels:
                self.synth.program_select(channel, self.sfid, 0, preset)

    def on_change(self):
        self.current_key = KEYS.index(self.key_var.get())
        self.current_scale = self.scale_var.get()
        self.current_instrument = self.instrument_var.get()
        self.current_mode = self.mode_var.get()
        self.current_input = self.input_var.get()
        label = "Chords" if self.current_mode == "Chords" else "Notes"
        self.notes_label.config(text=f"{label}: {' '.join(self.chord_name(c) for c in self.notes())}")
        if self.current_input == "Hand Sign":
            parts = []
            for mask, action in self.signs.items():
                if action.degree is not None:
                    played = self.sign_notes(mask)
                    parts.append(f"{mask}→{action.degree} ({self.chord_name(played)})")
            self.signs_label.config(text="Signs (fingers → degree): " + ", ".join(parts))
        else:
            self.signs_label.config(text="")
