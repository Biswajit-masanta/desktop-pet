"""Playback only: which frame is showing, and when to advance it.

An Animator knows nothing about files, scaling or the desktop window. It
receives Clip objects (anything with .frames, .fps, .loop and .name).
"""


class Animator:
    def __init__(self):
        self.clip = None
        self.still = False       # True = hold frame 0, don't advance
        self.frame_index = 0
        self.elapsed_ms = 0.0
        self.finished = False    # True once a one-shot reached its last frame
        self._dirty = True       # something changed since the last update()

    def play(self, clip, still=False, restart=False):
        """Switch animation. Asking for the one already playing does nothing,
        so calling this every tick is safe."""
        if self.clip is clip and self.still == still and not restart:
            return

        self.clip = clip
        self.still = still
        self.frame_index = 0
        self.elapsed_ms = 0.0
        self.finished = (
            not still and not clip.loop and len(clip.frames) == 1
        )
        self._dirty = True

    def update(self, elapsed_ms):
        """Advance by elapsed_ms. Returns True if a repaint is needed."""
        needs_repaint = self._dirty
        self._dirty = False

        clip = self.clip
        if clip is None or self.still or self.finished:
            return needs_repaint
        if len(clip.frames) <= 1 or clip.fps <= 0:
            return needs_repaint

        frame_ms = 1000.0 / clip.fps
        self.elapsed_ms += elapsed_ms

        while self.elapsed_ms >= frame_ms:
            self.elapsed_ms -= frame_ms
            if self.frame_index + 1 < len(clip.frames):
                self.frame_index += 1
                needs_repaint = True
            elif clip.loop:
                self.frame_index = 0
                needs_repaint = True
            else:
                # One-shot: stay on the last frame until play() is called
                self.finished = True
                self.elapsed_ms = 0.0
                break

        return needs_repaint

    def current_frame(self):
        return self.clip.frames[self.frame_index]
