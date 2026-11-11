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

from music_controls import ScalePicker

CHANNEL = 0
POLL_MS = 5  # How often Tk checks for a new camera frame
CAPTURE_SIZE = (1280, 720)
MAX_DISPLAY_WIDTH = 960 # For resizing
CONTROLS_WIDTH = 360  # Room reserved on screen for the controls panel

HAND_CONNECTIONS = vision.HandLandmarksConnections.HAND_CONNECTIONS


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
        self.synth.program_select(CHANNEL, self.sfid, 0, 48)
        self.synth.start()

        # Layout: camera feed on the left, controls on the right
        self.video_label = ttk.Label(root)
        self.video_label.grid(row=0, column=0)
        self.picker = ScalePicker(root, self.synth, self.sfid)
        self.picker.frame.grid(row=0, column=1, sticky="n")
        ttk.Label(self.picker.frame, text="Press q to quit", foreground="gray").grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(16, 0))

        # MIDI note currently sounding in each chunk, or None. Storing the note
        # (not just True/False) means we can release the right note even if the
        # key or scale changes while a finger is held in a chunk.
        self.held: list[int | None] = [None] * 8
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
        boxes = [False] * 8  # Which chunks an index finger is in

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

        for hand_landmarks in results.hand_landmarks:
            vision.drawing_utils.draw_landmarks(
                frame,
                hand_landmarks,
                HAND_CONNECTIONS,
                vision.drawing_styles.get_default_hand_landmarks_style(),
                vision.drawing_styles.get_default_hand_connections_style(),
            )

            # Chunk coordinates (landmark 8 = index finger tip)
            x, y = hand_landmarks[8].x, hand_landmarks[8].y
            i = int(4 * x) + int(2 * y) * 4
            if 0 <= i < 8:
                boxes[i] = True

        notes = self.picker.notes()  # Read live from the GUI every frame
        overlay = frame.copy()
        for i in range(8):
            if boxes[i]:
                # Draw a translucent rectangle over the chunk the finger is in
                x_chunk = w // 4 * (i % 4)
                y_chunk = h // 2 * (i // 4)
                cv2.rectangle(overlay, (x_chunk, y_chunk),
                              (x_chunk + w // 4, y_chunk + h // 2), (0, 255, 0), -1)

            # Only send MIDI when a chunk's note changes, so notes don't retrigger
            target = notes[i] if boxes[i] else None
            if self.held[i] != target:
                if self.held[i] is not None:
                    self.synth.noteoff(CHANNEL, self.held[i])
                if target is not None:
                    self.synth.noteon(CHANNEL, target, 100)
                self.held[i] = target

        # Blend overlay and show it in the Tk window (Tk wants RGB, OpenCV gives BGR)
        blended = cv2.addWeighted(overlay, 0.5, frame, 0.5, 0)
        photo = ImageTk.PhotoImage(Image.fromarray(cv2.cvtColor(blended, cv2.COLOR_BGR2RGB)))
        self.video_label.configure(image=photo)
        self.video_label.image = photo  # Keep a reference or Tk shows a blank image

    def close(self):
        if not self.running:
            return
        self.running = False
        for note in self.held:
            if note is not None:
                self.synth.noteoff(CHANNEL, note)
        self.landmarker.close()
        self.camera.release()
        self.synth.stop()
        self.root.destroy()


def main():
    root = tk.Tk()
    HandyMIDI(root)
    root.mainloop()

def landmark_dist_3d(landmark1, landmark2):    # Return the Euclidean distance between two MediaPipe landmarks.
    if landmark1 is None or landmark2 is None: return float('inf')
    return math.sqrt(((landmark1.x - landmark2.x) ** 2 + (landmark1.y - landmark2.y) ** 2))

if __name__ == "__main__":
    main()
