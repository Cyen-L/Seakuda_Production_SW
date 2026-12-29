"""The questions a test step asks the operator, asked on the GUI thread.

The step that asks runs on the runner's own thread, and a dialog may only be
opened from the GUI thread. A question therefore goes into a queue that a timer
on the GUI thread drains; the runner thread waits on that question's event until
the dialog has closed.

Two things follow from that, and both matter more than they look:

* show(), not exec_() - the GUI thread keeps its one event loop. A modal exec_()
  loop inside a timer slot is a nested loop on top of a running station, and the
  run has nothing to gain from it;
* the queue is drained by a timer rather than pushed by a signal, so a question
  asked at any moment - including while a dialog is still closing - is picked up
  by the same one path.

No dialog here has a timeout: a step asked for a human answer waits until it gets
one. What the buttons mean is the step's own business - the dialogs only report
what was pressed.
"""
from __future__ import annotations

import queue
import threading

from PyQt5.QtCore import QObject, Qt, QTimer
from PyQt5.QtGui import QMovie, QPixmap
from PyQt5.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QLineEdit,
                             QPushButton, QSizePolicy, QVBoxLayout)

# How often the GUI thread looks for a question the runner is waiting on. Short
# enough to feel instant, long enough that an idle station is doing nothing.
DRAIN_INTERVAL_MS = 50

# What the debug pause reports back to the runner.
PAUSE_NEXT = "next"
PAUSE_CONTINUE = "continue"
PAUSE_STOP = "stop"

# The extra answer codes the pause dialog adds to QDialog's own Accepted/Rejected.
_ANSWER_CONTINUE = 2
_ANSWER_STOP = 3

_BUTTON_HEIGHT = 56
_BUTTON_MIN_WIDTH = 150
_TEXT_POINTS = 13

# A picture is fitted to this share of the screen - the window manager would
# otherwise open a photo larger than the panel it is being looked at on.
IMAGE_SCREEN_SHARE = 0.6

# The two verdicts the operator picks from, and the colour each carries.
PASS_BUTTON_STYLE = "background-color: #d2f0d2; font-weight: bold;"
FAIL_BUTTON_STYLE = "background-color: #f8d2d2; font-weight: bold;"

# What a visual check says. One sentence, always the same: which check it is, the
# operator already knows from the step that stopped the run.
VISUAL_CHECK_PROMPT = "Please check the device."

# The button check says nothing about which button: the blinking picture is the
# whole instruction, and naming the file would only be noise on the line.
BUTTON_CHECK_PROMPT = "Please press the button."

# The GIF hint says nothing about the value being polled: the animation is the
# whole message.
GIF_HINT_PROMPT = "Please wait."

# The verdict buttons are the only way out of that dialog, so they are larger than
# the ones on the other questions and share the full width between them.
_VERDICT_FONT_POINTS = 15

# Requests that are a hint rather than a question: shown, then taken down by the
# runner. Everything else here waits for the operator to answer.
HINT_KINDS = ("button_check", "gif_hint", "hint")


class HintHandle:
    """A dialog the runner put up and will take down - not a question.

    The runner keeps working while it is up: it carries on reading the port and
    closes the hint when the board says it is done. Closing therefore has to be a
    request to the GUI thread, never a widget call from the runner's thread.
    """

    def __init__(self, request_close):
        """`request_close` is called from the runner thread; it only sets the flag."""
        self._request_close = request_close

    def close(self):
        """Ask the GUI thread to take the hint down; returns immediately."""
        self._request_close()


class PromptRequest:
    """One question in flight: the payload, the answer, and the event between them."""

    def __init__(self, kind, payload):
        """`kind` picks the dialog; `payload` is its arguments; answer starts empty."""
        self.kind = kind
        self.payload = payload
        self.answer = None
        # The runner thread waits on this; the GUI thread sets it with the answer.
        self.done = threading.Event()

    def resolve(self, answer):
        """Hand the answer back and wake the runner waiting on this request."""
        self.answer = answer
        self.done.set()


class Prompter(QObject):
    """Answers the runner's questions; every method blocks until the operator does."""

    def __init__(self, window_getter=None, parent=None):
        """Start the drain timer; `window_getter` supplies the dialog parent."""
        super().__init__(parent)
        self._window_getter = window_getter or QApplication.activeWindow
        self._pending = queue.Queue()
        # One question at a time: while a dialog is up, the timer keeps ticking
        # (show() does not nest an event loop) and must find nothing to do.
        self._busy = False
        self._dialog = None
        # Set from the runner thread when it is done with a hint; the timer below
        # takes the dialog down.
        self._close_requested = threading.Event()

        self._timer = QTimer(self)
        self._timer.setInterval(DRAIN_INTERVAL_MS)
        self._timer.timeout.connect(self._drain)
        self._timer.start()

    # -- asked from the runner thread ------------------------------------

    def confirm(self, message):
        """Ask OK/Cancel and return True for OK; Cancel (or a failure) fails the step."""
        return bool(self._wait("confirm", message=message))

    def input_text(self, prompt):
        """Ask for one line of text; None when the operator cancelled."""
        value = self._wait("input", prompt=prompt)
        return None if value is None else str(value)

    def visual_check(self, image_path, prompt_text=None):
        """Show the picture and return True only when the operator picked Pass."""
        return bool(self._wait("visual_check", image_path=image_path,
                               prompt_text=prompt_text))

    def button_check(self, images, durations):
        """Put the pointer hint up and return its handle; the runner closes it.

        Unlike every other method here this one does not wait for the operator: the
        answer comes from the device, so the runner keeps the dialog for as long as
        it takes and takes it down when the board says it is done.
        """
        request = PromptRequest("button_check",
                                {"images": list(images), "durations": list(durations)})
        self._pending.put(request)
        request.done.wait()
        return request.answer

    def hint(self, message):
        """Put a one-line hint up and return its handle; the runner closes it."""
        request = PromptRequest("hint", {"message": message})
        self._pending.put(request)
        request.done.wait()
        return request.answer

    def gif_hint(self, gif_path):
        """Loop a GIF while the runner polls and return its handle; it closes it."""
        request = PromptRequest("gif_hint", {"gif_path": gif_path})
        self._pending.put(request)
        request.done.wait()
        return request.answer

    def pause_after_step(self, message):
        """Debug pause: answers PAUSE_NEXT / PAUSE_CONTINUE / PAUSE_STOP."""
        return self._wait("pause", message=message) or PAUSE_NEXT

    def _wait(self, kind, **payload):
        """Queue one question and block the calling thread until it is answered."""
        request = PromptRequest(kind, payload)
        self._pending.put(request)
        request.done.wait()
        return request.answer

    def stop(self):
        """Closing down: answer whatever is still being asked, then stop listening.

        A runner blocked on a question would otherwise hold the shutdown until its
        thread is killed, and a timer left ticking could open a dialog over a window
        that is already going away.
        """
        self._timer.stop()
        if self._dialog is not None:
            _take_down(self._dialog)
        while True:
            try:
                request = self._pending.get_nowait()
            except queue.Empty:
                break
            request.resolve(self._no_answer(request.kind))

    # -- run on the GUI thread -------------------------------------------

    def _drain(self):
        """Open whatever the runner is waiting on. Called by the timer, so: GUI thread."""
        # A hint being taken down outranks anything else: the runner has stopped
        # waiting for it and the next question must not be held behind it.
        if self._close_requested.is_set():
            self._close_requested.clear()
            if self._dialog is not None:
                _take_down(self._dialog)
            return

        if self._busy:
            return
        try:
            request = self._pending.get_nowait()
        except queue.Empty:
            return

        self._busy = True
        try:
            dialog, read_answer = self._build(request)
        except Exception:
            # A dialog that cannot be built must not leave the run waiting for an
            # answer that will never come: no answer means "not passed".
            self._busy = False
            request.resolve(self._no_answer(request.kind))
            return

        self._dialog = dialog

        def finished(code):
            """Dialog closed: free the slot, resolve the request, release the widget."""
            self._busy = False
            self._dialog = None
            if not request.done.is_set():
                try:
                    request.resolve(read_answer(code))
                except Exception:
                    request.resolve(self._no_answer(request.kind))
            dialog.deleteLater()

        dialog.finished.connect(finished)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

        if request.kind in HINT_KINDS:
            # Shown is enough: the answer will come from the device, not the dialog.
            request.resolve(HintHandle(self._close_requested.set))

    def _build(self, request):
        """The dialog for a request, plus how to read its answer off the exit code."""
        parent = self._window_getter()
        payload = request.payload

        if request.kind == "confirm":
            dialog = _ConfirmDialog(payload["message"], parent)
            return dialog, lambda code: code == QDialog.Accepted

        if request.kind == "button_check":
            dialog = _ButtonCheckDialog(payload["images"], payload["durations"], parent)
            return dialog, lambda _code: None

        if request.kind == "gif_hint":
            dialog = _GifHintDialog(payload["gif_path"], parent)
            return dialog, lambda _code: None

        if request.kind == "hint":
            dialog = _MessageHintDialog(payload["message"], parent)
            return dialog, lambda _code: None

        if request.kind == "input":
            dialog = _InputDialog(payload["prompt"], parent)
            return dialog, lambda code: dialog.text() if code == QDialog.Accepted else None

        if request.kind == "visual_check":
            dialog = _VisualCheckDialog(payload["image_path"],
                                        payload.get("prompt_text"), parent)
            return dialog, lambda code: code == QDialog.Accepted

        if request.kind == "pause":
            dialog = _PauseDialog(payload["message"], parent)
            return dialog, _read_pause_answer

        raise ValueError(f"Unknown prompt kind: {request.kind}")

    @staticmethod
    def _no_answer(kind):
        """What a question nobody could answer counts as: never a pass."""
        if kind == "pause":
            return PAUSE_STOP
        if kind == "input":
            return None
        return False


def _read_pause_answer(code):
    """Map the pause dialog's exit code onto the PAUSE_* answer the step expects."""
    if code == _ANSWER_CONTINUE:
        return PAUSE_CONTINUE
    if code == _ANSWER_STOP:
        return PAUSE_STOP
    return PAUSE_NEXT


def _take_down(dialog):
    """Close a dialog from the runner's side, even one that refuses to be closed."""
    dismiss = getattr(dialog, "dismiss", None)
    if callable(dismiss):
        dismiss()
    else:
        dialog.reject()


# ----------------------------------------------------------------------
# The dialogs
# ----------------------------------------------------------------------

class _QuestionDialog(QDialog):
    """Shared look: a message, a picture if the step has one, and a button row."""

    def __init__(self, title, parent=None):
        """An application-modal dialog with one vertical layout to add rows to."""
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowModality(Qt.ApplicationModal)
        self.setMinimumWidth(560)
        self._layout = QVBoxLayout(self)
        self._layout.setSpacing(14)

    def add_message(self, text):
        """Add the main sentence of the question, first in the dialog."""
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        font = label.font()
        font.setPointSize(_TEXT_POINTS)
        label.setFont(font)
        self._layout.addWidget(label)
        return label

    def add_notice(self, text):
        """A small grey line: which file is shown, or what a button will do."""
        label = QLabel(text)
        label.setWordWrap(True)
        label.setStyleSheet("color: #666666;")
        self._layout.addWidget(label)
        return label

    def add_buttons(self, *buttons, fill=False, font_points=None):
        """A button row. `fill` spreads the buttons across the whole width."""
        row = QHBoxLayout()
        row.setSpacing(12)
        if not fill:
            row.addStretch(1)
        for text, style, handler in buttons:
            button = QPushButton(text)
            button.setMinimumHeight(_BUTTON_HEIGHT)
            if fill:
                button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            else:
                button.setMinimumWidth(_BUTTON_MIN_WIDTH)
            if style:
                button.setStyleSheet(style)
            if font_points:
                font = button.font()
                font.setPointSize(font_points)
                button.setFont(font)
            button.clicked.connect(handler)
            row.addWidget(button)
        self._layout.addLayout(row)


class _ConfirmDialog(_QuestionDialog):
    """OK passes the step; Cancel (and Esc) fails it."""

    def __init__(self, message, parent=None):
        """Show `message` with the two verdict buttons."""
        super().__init__("Test step - confirm", parent)
        self.add_message(message)
        self.add_buttons(
            ("Cancel (Fail)", "", self.reject),
            ("OK (Pass)", PASS_BUTTON_STYLE, self.accept),
        )


class _InputDialog(_QuestionDialog):
    """A single line of text; Cancel (and Esc) means the operator gave no value."""

    def __init__(self, prompt, parent=None):
        """Show `prompt` above an empty line edit; Enter accepts like OK."""
        super().__init__("Test step - input", parent)
        self.add_message(prompt)

        self._edit = QLineEdit()
        self._edit.setMinimumHeight(_BUTTON_HEIGHT)
        self._edit.returnPressed.connect(self.accept)
        self._layout.addWidget(self._edit)

        self.add_buttons(
            ("Cancel", "", self.reject),
            ("OK", PASS_BUTTON_STYLE, self.accept),
        )

    def text(self):
        """The value the operator typed, read once the dialog has accepted."""
        return self._edit.text()


def _fit_to_screen(pixmap):
    """A picture no larger than its share of the screen, keeping its proportions."""
    area = QApplication.primaryScreen().availableGeometry()
    limit = area.size() * IMAGE_SCREEN_SHARE
    if pixmap.width() > limit.width() or pixmap.height() > limit.height():
        return pixmap.scaled(limit, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return pixmap


def _open_gif_movie(gif_path):
    """A QMovie sized to its share of the screen; invalid when the GIF cannot open."""
    movie = QMovie(str(gif_path))
    if not movie.isValid():
        return movie
    # The frame size is only known once the first frame is read; setting a
    # scaled size before that invalidates the movie.
    movie.jumpToFrame(0)
    area = QApplication.primaryScreen().availableGeometry()
    limit = area.size() * IMAGE_SCREEN_SHARE
    size = movie.frameRect().size()
    if size.isValid():
        if size.width() > limit.width() or size.height() > limit.height():
            size = size.scaled(limit, Qt.KeepAspectRatio)
        movie.setScaledSize(size)
    return movie


class _VisualCheckDialog(_QuestionDialog):
    """The picture and the operator's verdict - Pass or Fail, nothing else.

    No caption and no file path: the sentence is the standard one unless the step
    gave its own, and the picture is the whole message. A GIF loops while the
    operator decides. The two verdicts are the only way out, and they fill the
    dialog's width so neither is easier to hit by accident than the other.
    """

    def __init__(self, image_path, prompt_text=None, parent=None):
        """Show the picture (or loop the GIF) plus the Pass / Fail buttons."""
        super().__init__("Visual check", parent)
        prompt = self.add_message(prompt_text or VISUAL_CHECK_PROMPT)
        prompt.setAlignment(Qt.AlignCenter)

        self._movie = None
        self._looping = False
        picture = QLabel()
        picture.setAlignment(Qt.AlignCenter)
        if str(image_path).lower().endswith(".gif"):
            self._movie = _open_gif_movie(image_path)
            if not self._movie.isValid():
                self.add_message("The picture could not be opened.")
            else:
                self._looping = True
                self._movie.finished.connect(self._restart_movie)
                picture.setMovie(self._movie)
                self._layout.addWidget(picture)
                self._movie.start()
                self.finished.connect(self._stop_movie)
        else:
            pixmap = QPixmap(str(image_path))
            if pixmap.isNull():
                self.add_message("The picture could not be opened.")
            else:
                picture.setPixmap(_fit_to_screen(pixmap))
                self._layout.addWidget(picture)

        self.add_buttons(
            ("Fail", FAIL_BUTTON_STYLE, self.reject),
            ("Pass", PASS_BUTTON_STYLE, self.accept),
            fill=True,
            font_points=_VERDICT_FONT_POINTS,
        )

    def _restart_movie(self):
        """A GIF with no loop count of its own would end at its last frame."""
        if self._looping and self._movie.isValid():
            self._movie.start()

    def _stop_movie(self):
        """The dialog is closing: stop the loop before the movie goes away."""
        self._looping = False
        if self._movie is not None and self._movie.isValid():
            self._movie.stop()


class _HintDialog(_QuestionDialog):
    """A hint the runner puts up and takes down; the operator cannot close it.

    Not modal, so the station stays reachable while it is up, and not closable by
    hand - a hint that disappears while the run still waits is worse than no hint,
    because the operator then has nothing telling them what the run is waiting for.
    """

    def __init__(self, title, parent=None):
        """Build a non-modal, always-on-top hint window without a close button."""
        super().__init__(title, parent)
        self.setWindowModality(Qt.NonModal)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        # No title-bar close button: dismiss() is the only way out.
        self.setWindowFlag(Qt.WindowCloseButtonHint, False)
        self._may_close = False

    def _stop_animation(self):
        """Hook for a hint that animates; nothing to stop by default."""

    def dismiss(self):
        """The run is done with the hint - the one way it comes down.

        reject(), not close(): it always ends the dialog and emits finished, which is
        what puts the prompter back to idle. A close() that only hides the window
        would leave the next question queued for ever.
        """
        self._may_close = True
        self._stop_animation()
        self.reject()

    def closeEvent(self, event):
        """Ignore Esc, Alt+F4 and the window's X; only dismiss() gets through."""
        if not self._may_close:
            event.ignore()
            return
        # QDialog emits finished from its own closeEvent - skipping it would hide the
        # window and never report the dialog as done.
        self._stop_animation()
        super().closeEvent(event)

    def keyPressEvent(self, event):
        """Swallow Esc as well; a hint only comes down through dismiss()."""
        if event.key() == Qt.Key_Escape:
            event.ignore()
            return
        super().keyPressEvent(event)


class _MessageHintDialog(_HintDialog):
    """One sentence while the run waits for something - no buttons, no picture."""

    def __init__(self, message, parent=None):
        """Show `message` centred while the run waits on something."""
        super().__init__("Please wait", parent)
        label = self.add_message(message)
        label.setAlignment(Qt.AlignCenter)


class _GifHintDialog(_HintDialog):
    """A looping GIF while a step polls a value - no buttons, no answer."""

    def __init__(self, gif_path, parent=None):
        """Start the GIF loop, or say so in the dialog when it cannot be opened."""
        super().__init__("Please wait", parent)

        prompt = self.add_message(GIF_HINT_PROMPT)
        prompt.setAlignment(Qt.AlignCenter)

        self._picture = QLabel()
        self._picture.setAlignment(Qt.AlignCenter)
        self._movie = _open_gif_movie(gif_path)
        self._looping = False
        if not self._movie.isValid():
            self._picture.setText("The picture could not be opened.")
            self._layout.addWidget(self._picture)
            return

        self._looping = True
        self._movie.finished.connect(self._restart_movie)
        self._picture.setMovie(self._movie)
        self._layout.addWidget(self._picture)
        self._movie.start()

    def _restart_movie(self):
        """A GIF with no loop count of its own would end at its last frame."""
        if self._looping and self._movie.isValid():
            self._movie.start()

    def _stop_animation(self):
        """Stop the GIF when the run is done polling."""
        self._looping = False
        if self._movie.isValid():
            self._movie.stop()


class _ButtonCheckDialog(_HintDialog):
    """A blinking pointer at the button the operator has to press.

    Nothing to answer here: the run is waiting for the board to say the button was
    pressed, and the runner takes this down by itself.
    """

    def __init__(self, images, durations, parent=None):
        """Load the frames and their per-frame durations (seconds) for the blink."""
        super().__init__("Press the button", parent)

        prompt = self.add_message(BUTTON_CHECK_PROMPT)
        prompt.setAlignment(Qt.AlignCenter)

        self._picture = QLabel()
        self._picture.setAlignment(Qt.AlignCenter)
        self._layout.addWidget(self._picture)

        self._images = [QPixmap(str(image)) for image in images]
        self._durations = [float(value) for value in durations]
        self._index = 0

        self._blink = QTimer(self)
        self._blink.timeout.connect(self._next_frame)
        self._show_frame()

    def _stop_animation(self):
        """Stop the blink timer; the timer must not fire after the dialog is gone."""
        self._blink.stop()

    def _show_frame(self):
        """Paint the current frame and, with more than one, schedule the next one."""
        pixmap = self._images[self._index] if self._images else QPixmap()
        if pixmap.isNull():
            self._picture.setText("The picture could not be opened.")
            return
        self._picture.setPixmap(_fit_to_screen(pixmap))
        if len(self._images) > 1:
            seconds = self._durations[self._index % len(self._durations)]
            self._blink.start(max(50, int(seconds * 1000)))

    def _next_frame(self):
        """Advance to the next frame, wrapping round to the first picture."""
        if not self._images:
            return
        self._index = (self._index + 1) % len(self._images)
        self._show_frame()


class _PauseDialog(_QuestionDialog):
    """Debug step-through: the run is holding after a step until this is answered."""

    def __init__(self, message, parent=None):
        """Show `message` with Next (accept), Stop and Exit Debug Mode buttons."""
        super().__init__("Debug Pause", parent)
        self.add_message(message)
        row = QHBoxLayout()
        row.setSpacing(8)
        next_btn = QPushButton("Next")
        next_btn.clicked.connect(self.accept)
        row.addWidget(next_btn)
        row.addStretch(1)
        stop_btn = QPushButton("Stop")
        stop_btn.clicked.connect(lambda: self.done(_ANSWER_STOP))
        row.addWidget(stop_btn)
        exit_btn = QPushButton("Exit Debug Mode")
        exit_btn.clicked.connect(lambda: self.done(_ANSWER_CONTINUE))
        row.addWidget(exit_btn)
        self._layout.addLayout(row)
