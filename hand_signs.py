"""Hand signs: which raised-finger pattern plays what.

A hand sign is the raised-finger bitmask from main.fingers_bitmask:
bit 0 thumb (1), bit 1 index (2), bit 2 middle (4), bit 3 ring (8), bit 4 pinky (16).
For example index + middle = 2 + 4 = 6.

Each sign maps to a SignAction. To customize, edit DEFAULT_SIGNS, or build a
different dict and pass it to ScalePicker(signs=...). SignAction has room for
more than a degree, so a sign can also set the chord quality; more fields
(octave, inversion, ...) can be added the same way without touching main.py.
"""
from dataclasses import dataclass

THUMB, INDEX, MIDDLE, RING, PINKY = 1, 2, 4, 8, 16


@dataclass(frozen=True)
class SignAction:
    """What a hand sign plays.

    degree: scale degree 1-8 (8 = the scale's 8th note, an octave up in a 7-note
        scale), or None for silence.
    quality: chord quality name from CHORD_INTERVALS (e.g. "m7") to override the
        scale's diatonic chord. None = use the diatonic chord. Only used in Chords mode.
    """
    degree: int | None
    quality: str | None = None


SILENCE = SignAction(None)

# Semitones above the chord root for each quality a sign can ask for
CHORD_INTERVALS = {
    "maj": (0, 4, 7),
    "m": (0, 3, 7),
    "dim": (0, 3, 6),
    "aug": (0, 4, 8),
    "sus2": (0, 2, 7),
    "sus4": (0, 5, 7),
    "7": (0, 4, 7, 10),
    "maj7": (0, 4, 7, 11),
    "m7": (0, 3, 7, 10),
}

# Counting hand signs -> scale degree. Several signs can share a degree so
# different ways of showing a number all work.
DEFAULT_SIGNS: dict[int, SignAction] = {
    0: SILENCE,                                         # fist
    INDEX: SignAction(1),                               # 2: one finger
    INDEX | MIDDLE: SignAction(2),                      # 6: two
    INDEX | MIDDLE | RING: SignAction(3),               # 14: three
    INDEX | RING | PINKY: SignAction(3),                # 26: three (other style)
    INDEX | MIDDLE | RING | PINKY: SignAction(4),       # 30: four fingers
    THUMB | INDEX | MIDDLE | RING | PINKY: SignAction(5),  # 31: five fingers
    THUMB | PINKY: SignAction(6),                       # 17: "six"
    THUMB | INDEX | MIDDLE: SignAction(7),              # 7: "seven"
    THUMB | INDEX: SignAction(8),                       # 3: "eight"
}


def describe(mask: int) -> str:
    """Readable finger list for a bitmask, e.g. 6 -> 'index+middle'."""
    names = ("thumb", "index", "middle", "ring", "pinky")
    raised = [n for bit, n in enumerate(names) if mask & (1 << bit)]
    return "+".join(raised) or "fist"
