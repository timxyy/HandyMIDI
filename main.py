import threading
import time
import tkinter as tk
from tkinter import ttk

import math
import cv2
import mediapipe as mp
import tinysoundfont as tsf
from mediapipe.tasks.python import BaseOptions
from mediapipe.tasks.python import vision
from PIL import Image, ImageTk

from music_controls import DEFAULT_INSTRUMENT, INSTRUMENTS, ScalePicker

# Each hand plays on its own MIDI channel so its volume can be set separately
HAND_CHANNELS = {"Left": 0, "Right": 1}
CHANNEL_NAMES = {ch: name for name, ch in HAND_CHANNELS.items()}
VOLUME_CC = 7  # MIDI controller 7 = channel volume (0-127)
# Hand openness ratio (see hand_openness) that maps to volume 0 and 127.
# Fist is about 0.8, flat open hand about 1.7. Tune with the on-screen readout.
OPEN_MIN = 0.9
OPEN_MAX = 1.7
# Perceived loudness follows decibels, not raw level, so the volume curve steps
# evenly in dB from -VOLUME_DB_RANGE (barely audible) up to 0 dB (full volume).
VOLUME_DB_RANGE = 40
# tinysoundfont's own CC7 response, measured: output level in dB is about
# 60 * log10(cc / 127), so halving CC7 drops the sound by about 18 dB.
SYNTH_CC_DB_SLOPE = 60
# Volume in Hand Sign input. Openness can't set it there because making a sign
# changes how open the hand is. Fixed at full volume until it gets its own control.
SIGN_VOLUME = 127
# finger_raised() above this counts as a raised finger, per finger (thumb ... pinky).
# The thumb is stricter: its base joint barely moves, so even a tucked thumb
# reads fairly straight. 0.75 means its joints may bend at most about 22 degrees
# in total (25% of FULL_CURL_DEG[0]) before it stops counting as raised.
RAISED_THRESHOLD = (0.65, 0.5, 0.5, 0.5, 0.5)
SMOOTHING = 0.7  # 0 = no smoothing, closer to 1 = steadier but slower volume changes
POLL_MS = 5  # How often Tk checks for a new camera frame
CAPTURE_SIZE = (1280, 720)
MAX_DISPLAY_WIDTH = 960 # For resizing
CONTROLS_WIDTH = 360  # Room reserved on screen for the controls panel

HAND_CONNECTIONS = vision.HandLandmarksConnections.HAND_CONNECTIONS

# Which fingers are raised on each hand, keyed by channel. Bit n is 1 when finger n
# is raised (bit 0 = thumb ... bit 4 = pinky), so each value is 0-31.
# A hand that isn't in view reads 0.
raised_fingers: dict[int, int] = {ch: 0 for ch in HAND_CHANNELS.values()}


class CameraReader:
    def __init__(self, index: int = 0):
        self.video = cv2.VideoCapture(index)
        self.video.set(cv2.CAP_PROP_FRAME_WIDTH, CAPTURE_SIZE[0])
        self.video.set(cv2.CAP_PROP_FRAME_HEIGHT, CAPTURE_SIZE[1])
        self.lock = threading.Lock()
        self.frame = None
        self.frame_id = 0  # Increments on each new frame so callers can skip repeats
        self.running = True
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self):
        while self.running:
            ret, frame = self.video.read()
            if ret:
                with self.lock:
                    self.frame = frame
                    self.frame_id += 1

    def latest(self):
        with self.lock:
            return self.frame_id, self.frame

    def release(self):
        self.running = False
        self.thread.join(timeout=1)
        self.video.release()


class HandyMIDI:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("HandyMIDI")
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("q", lambda _e: self.close())

        # Create live video stream (read on a background thread)
        self.camera = CameraReader(0)
        self.last_frame_id = 0
        # Shrink the feed so the video + controls fit on screen
        self.display_width = min(MAX_DISPLAY_WIDTH, root.winfo_screenwidth() - CONTROLS_WIDTH)

        # Initialize hand landmarker (MediaPipe Tasks API)
        options = vision.HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_path="hand_landmarker.task"),
            running_mode=vision.RunningMode.VIDEO,
            num_hands=2,
            min_hand_detection_confidence=0.5,
            min_hand_presence_confidence=0.5,
            min_tracking_confidence=0.5,
        )
        self.landmarker = vision.HandLandmarker.create_from_options(options)

        # Initialize tinysoundfont
        self.synth = tsf.Synth()
        self.sfid = self.synth.sfload("FluidR3_GM.sf2")
        for channel in HAND_CHANNELS.values():
            self.synth.program_select(channel, self.sfid, 0, INSTRUMENTS[DEFAULT_INSTRUMENT])
        self.synth.start()

        # Layout: camera feed on the left, controls on the right
        self.video_label = ttk.Label(root)
        self.video_label.grid(row=0, column=0)
        self.picker = ScalePicker(root, self.synth, self.sfid, channels=HAND_CHANNELS.values())
        self.picker.frame.grid(row=0, column=1, sticky="n")
        ttk.Label(self.picker.frame, text="Press q to quit", foreground="gray").grid(
            row=7, column=0, columnspan=2, sticky="w", pady=(16, 0))

        # MIDI notes (a tuple: one note, or a chord) sounding in each chunk, or None. Storing the notes
        # (not just True/False) means we can release the right note even if the
        # key or scale changes while a finger is held in a chunk.
        # One list per channel, so each hand releases its own notes.
        self.held: dict[int, list[tuple[int, ...] | None]] = {ch: [None] * 8 for ch in HAND_CHANNELS.values()}
        # Smoothed openness per channel (None = hand not currently seen), and the
        # last volume sent, so CC7 is only sent when the value actually changes.
        self.smoothed: dict[int, float | None] = {ch: None for ch in HAND_CHANNELS.values()}
        self.volume: dict[int, int | None] = {ch: None for ch in HAND_CHANNELS.values()}
        self.start_time = time.monotonic()
        self.running = True
        self.root.after(0, self.update)

    def update(self):
        """Process the newest camera frame (if any), then reschedule itself."""
        if not self.running:
            return
        frame_id, frame = self.camera.latest()
        if frame is not None and frame_id != self.last_frame_id:
            self.last_frame_id = frame_id
            self.process(frame)
        self.root.after(POLL_MS, self.update)

    def process(self, frame):
        boxes = {ch: [False] * 8 for ch in HAND_CHANNELS.values()}  # Which chunks each hand is in

        # Resize to display size first so every later step works on fewer pixels.
        # Landmarks are normalized (0-1), so detection on the smaller frame still works.
        h, w = frame.shape[:2]
        if w != self.display_width:
            h = round(h * self.display_width / w)
            w = self.display_width
            frame = cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA)

        # Prepare frame for detection model
        frame = cv2.flip(frame, 1)
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)

        # VIDEO mode requires monotonically increasing timestamps in ms
        timestamp_ms = int((time.monotonic() - self.start_time) * 1000)
        results = self.landmarker.detect_for_video(mp_image, timestamp_ms)

        sign_input = self.picker.current_input == "Hand Sign"
        seen = set()  # Channels claimed by a hand this frame
        labels = []  # (text, (x, y)) readouts, drawn after blending so they stay sharp
        # The three result lists line up: entry n of each describes the same hand.
        # hand_landmarks: normalized screen coords (for chunks and drawing).
        # hand_world_landmarks: 3D meters centered on the hand (for openness).
        for hand_landmarks, world_landmarks, handedness in zip(
                results.hand_landmarks, results.hand_world_landmarks, results.handedness):
            vision.drawing_utils.draw_landmarks(
                frame,
                hand_landmarks,
                HAND_CONNECTIONS,
                vision.drawing_styles.get_default_hand_landmarks_style(),
                vision.drawing_styles.get_default_hand_connections_style(),
            )

            # Pick this hand's channel from its Left/Right label. MediaPipe sometimes
            # labels both hands the same; if so, give the second hand a free channel.
            ch = HAND_CHANNELS.get(handedness[0].category_name, 0)
            if ch in seen:
                free = [c for c in HAND_CHANNELS.values() if c not in seen]
                if not free:
                    continue
                ch = free[0]
            seen.add(ch)

            # Openness is smoothed so landmark jitter doesn't wobble it. It only sets
            # the volume in Position input; Hand Sign input has its own volume.
            openness = hand_openness(world_landmarks)
            prev = self.smoothed[ch]
            smooth = openness if prev is None else SMOOTHING * prev + (1 - SMOOTHING) * openness
            self.smoothed[ch] = smooth
            if sign_input:
                self.set_volume(ch, self.sign_volume(ch))
            else:
                self.set_volume(ch, openness_to_volume(smooth))
            raised_fingers[ch] = fingers_bitmask(world_landmarks)

            # Chunk coordinates (landmark 9 = middle finger base, which stays put
            # when you close your hand, so changing volume doesn't change the note)
            x, y = hand_landmarks[9].x, hand_landmarks[9].y
            i = int(4 * x) + int(2 * y) * 4
            if 0 <= i < 8:
                boxes[ch][i] = True

            wrist = hand_landmarks[0]
            pos = (int(min(max(wrist.x, 0), 1) * w) - 60, min(int(wrist.y * h) + 30, h - 10))
            labels.append((f"{CHANNEL_NAMES[ch][0]} open {smooth:.2f} vol {self.volume[ch]} "
                           f"fingers {raised_fingers[ch]:05b}", pos))

        # A hand that left the frame starts fresh next time instead of from a stale value
        for ch in HAND_CHANNELS.values():
            if ch not in seen:
                self.smoothed[ch] = None
                raised_fingers[ch] = 0

        notes = self.picker.notes()  # Read live from the GUI every frame
        # What each channel should be playing in each chunk slot this frame.
        # Position input: the note of the chunk the hand is in.
        # Hand Sign input: the sign's notes, kept in slot 0 (position doesn't matter).
        targets = {ch: [notes[i] if chunks[i] else None for i in range(8)]
                   for ch, chunks in boxes.items()}
        if sign_input:
            for ch in targets:
                sign = self.picker.sign_notes(raised_fingers[ch])
                if sign is None:
                    # Unmapped sign, usually a moment between two signs: keep playing
                    sign = self.held[ch][0]
                targets[ch] = [sign or None] + [None] * 7

        overlay = frame.copy()
        for i in range(8):
            if not sign_input and any(chunks[i] for chunks in boxes.values()):
                # Draw a translucent rectangle over the chunk a hand is in
                x_chunk = w // 4 * (i % 4)
                y_chunk = h // 2 * (i // 4)
                cv2.rectangle(overlay, (x_chunk, y_chunk),
                              (x_chunk + w // 4, y_chunk + h // 2), (0, 255, 0), -1)

            # Each channel tracks its own notes. Only send MIDI when a chunk's note
            # changes, so notes don't retrigger every frame.
            for ch in targets:
                held = self.held[ch]
                target = targets[ch][i]
                if held[i] != target:
                    for note in held[i] or ():
                        self.synth.noteoff(ch, note)
                    for note in target or ():
                        self.synth.noteon(ch, note, 100)
                    held[i] = target

        # Blend overlay and show it in the Tk window (Tk wants RGB, OpenCV gives BGR)
        blended = cv2.addWeighted(overlay, 0.5, frame, 0.5, 0)
        self.draw_labels(blended, labels)
        photo = ImageTk.PhotoImage(Image.fromarray(cv2.cvtColor(blended, cv2.COLOR_BGR2RGB)))
        self.video_label.configure(image=photo)
        self.video_label.image = photo  # Keep a reference or Tk shows a blank image

    @staticmethod
    def draw_labels(img, labels):
        """Draw white text on a translucent dark box so it reads on any background."""
        font, scale, thickness, pad = cv2.FONT_HERSHEY_SIMPLEX, 0.65, 2, 6
        h, w = img.shape[:2]
        for text, (x, y) in labels:
            (tw, th), baseline = cv2.getTextSize(text, font, scale, thickness)
            # Keep the whole box inside the frame
            x = min(max(x, pad), w - tw - pad)
            y = min(max(y, th + pad), h - baseline - pad)
            x0, y0 = x - pad, y - th - pad
            x1, y1 = x + tw + pad, y + baseline + pad
            roi = img[max(y0, 0):y1, max(x0, 0):x1]
            roi[:] = (roi * 0.35).astype(roi.dtype)  # Darken behind the text
            cv2.putText(img, text, (x, y), font, scale, (255, 255, 255), thickness, cv2.LINE_AA)

    def sign_volume(self, ch: int) -> int:
        """Volume (0-127) for a channel in Hand Sign input. Fixed for now."""
        return SIGN_VOLUME

    def set_volume(self, ch: int, vol: int):
        """Set a channel's volume (0-127) with MIDI CC7, only when it changes."""
        if vol != self.volume[ch]:
            self.synth.control_change(ch, VOLUME_CC, vol)
            self.volume[ch] = vol

    def close(self):
        if not self.running:
            return
        self.running = False
        for ch, held in self.held.items():
            for notes in held:
                for note in notes or ():
                    self.synth.noteoff(ch, note)
        self.landmarker.close()
        self.camera.release()
        self.synth.stop()
        self.root.destroy()


def main():
    root = tk.Tk()
    HandyMIDI(root)
    root.mainloop()

def landmark_dist_3d(a, b):
    """3D distance between two landmarks.

    Use with hand_world_landmarks (meters). On normalized hand_landmarks, x, y and z
    use different scales, so the result would be distorted.
    """
    return math.sqrt((a.x - b.x) ** 2 + (a.y - b.y) ** 2 + (a.z - b.z) ** 2)


FINGERTIPS = (8, 12, 16, 20)  # Index, middle, ring, pinky tips (thumb is too noisy)


def hand_openness(world) -> float:
    """How open a hand is: average wrist-to-fingertip distance / palm length.

    Dividing by palm length (wrist to middle knuckle, landmark 9) cancels out hand
    size. Fist is about 0.8, flat open hand about 1.7.
    """
    palm = landmark_dist_3d(world[0], world[9])
    if palm == 0:
        return OPEN_MIN
    reach = sum(landmark_dist_3d(world[0], world[t]) for t in FINGERTIPS) / len(FINGERTIPS)
    return reach / palm


# Landmark chain for each finger, from its base to its tip
FINGER_CHAINS = (
    (1, 2, 3, 4),         # 0 thumb (CMC, MCP, IP, tip)
    (0, 5, 6, 7, 8),      # 1 index (wrist, MCP, PIP, DIP, tip)
    (0, 9, 10, 11, 12),   # 2 middle
    (0, 13, 14, 15, 16),  # 3 ring
    (0, 17, 18, 19, 20),  # 4 pinky
)
# Total joint bend (degrees) that counts as fully curled, i.e. raised = 0.
# The thumb has fewer joints and bends less. Tune if a fist doesn't reach 0.
FULL_CURL_DEG = (90, 220, 220, 220, 220)


def bend_angle(a, b, c) -> float:
    """How far the path a -> b -> c turns at b, in degrees (0 = straight line)."""
    u = (b.x - a.x, b.y - a.y, b.z - a.z)
    v = (c.x - b.x, c.y - b.y, c.z - b.z)
    nu = math.sqrt(sum(k * k for k in u))
    nv = math.sqrt(sum(k * k for k in v))
    if nu == 0 or nv == 0:
        return 0.0
    cos = sum(p * q for p, q in zip(u, v)) / (nu * nv)
    return math.degrees(math.acos(max(-1.0, min(1.0, cos))))


def finger_raised(world, finger: int) -> float:
    """How raised a finger is: 1.0 = straight, 0.0 = fully curled.

    finger: 0 thumb, 1 index, 2 middle, 3 ring, 4 pinky.
    Adds up the bend at each of the finger's joints, so it measures the finger's
    shape and doesn't change when you rotate your hand. Pass hand_world_landmarks.
    """
    if not 0 <= finger < len(FINGER_CHAINS):
        raise ValueError(f"finger must be 0-4, got {finger}")
    chain = [world[i] for i in FINGER_CHAINS[finger]]
    bend = sum(bend_angle(a, b, c) for a, b, c in zip(chain, chain[1:], chain[2:]))
    return max(0.0, min(1.0, 1 - bend / FULL_CURL_DEG[finger]))


def fingers_bitmask(world) -> int:
    """Bitmask of raised fingers: bit n is 1 if finger n is raised (0 thumb ... 4 pinky)."""
    mask = 0
    for finger in range(len(FINGER_CHAINS)):
        if finger_raised(world, finger) > RAISED_THRESHOLD[finger]:
            mask |= 1 << finger
    return mask


def volume_curve(t: float) -> int:
    """Map a 0-1 control value to MIDI volume 0-127 so loudness changes evenly.

    Ears hear loudness on a log (dB) scale, and tinysoundfont turns CC7 into dB
    steeply: CC 64 is already 18 dB quieter than 127, CC 32 is 35 dB quieter.
    A straight 0-127 mapping therefore spends most of its travel near silence and
    jumps to loud over a small range. Here t moves evenly in dB from
    -VOLUME_DB_RANGE up to full volume, and t = 0 is silent.
    """
    t = max(0.0, min(1.0, t))
    if t == 0:
        return 0
    db = (t - 1) * VOLUME_DB_RANGE  # target level below full volume
    return max(1, round(127 * 10 ** (db / SYNTH_CC_DB_SLOPE)))


def openness_to_volume(openness: float) -> int:
    """Map openness from OPEN_MIN..OPEN_MAX to MIDI volume 0..127 on a dB curve."""
    return volume_curve((openness - OPEN_MIN) / (OPEN_MAX - OPEN_MIN))

if __name__ == "__main__":
    main()
