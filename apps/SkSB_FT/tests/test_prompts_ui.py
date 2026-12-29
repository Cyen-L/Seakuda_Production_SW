"""The Prompter's dialogs: the hint must come down, and the next question must open.

Offscreen Qt, no station. This is the part of the UI the runner blocks on, so a
dialog that never reports itself as finished hangs the run for good - the start
button then does nothing, because the previous run never ended.

    env\\Scripts\\python.exe -m unittest discover -s apps/SkSB_FT/tests
"""
import os
import sys
import tempfile
import threading
import time
import unittest

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_DIR)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt5.QtCore import QEvent, Qt
    from PyQt5.QtGui import QKeyEvent, QMovie
    from PyQt5.QtWidgets import QApplication, QDialog, QLabel, QPushButton

    from ui.prompts import (Prompter, _ButtonCheckDialog, _GifHintDialog,
                            _VisualCheckDialog)
    QT_AVAILABLE = True
except Exception:                                   # pragma: no cover - no Qt here
    QT_AVAILABLE = False

# The smallest valid GIF: one transparent pixel, no animation of its own.
ONE_PIXEL_GIF = (b"GIF89a\x01\x00\x01\x00\x80\x00\x00\xff\xff\xff\x00\x00\x00"
                 b"!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01"
                 b"\x00\x00\x02\x02D\x01\x00;")


def pump_until(predicate, timeout=5.0):
    """Run the event loop until something happens; the dialogs live on this thread."""
    app = QApplication.instance()
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return False


@unittest.skipUnless(QT_AVAILABLE, "PyQt5 is not available")
class PrompterDialogTests(unittest.TestCase):
    """The dialogs the runner blocks on: hints come down, the next question opens."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        # The shipped 902051 program's two pictures are the blink sequence.
        folder = os.path.join(APP_DIR, "test_step", "functional", "902051")
        cls.images = [os.path.join(folder, name + ".png")
                      for name in ("press_button_1", "press_button_2")]

    def setUp(self):
        # One prompter per test; tearDown's stop() answers anything still queued.
        self.prompter = Prompter(window_getter=QApplication.activeWindow)

    def tearDown(self):
        self.prompter.stop()

    @staticmethod
    def visible(dialog_class=QDialog):
        """Every visible top-level dialog of this class - how a test sees what is on screen."""
        return [widget for widget in QApplication.topLevelWidgets()
                if isinstance(widget, dialog_class) and widget.isVisible()]

    def start_hint(self):
        """Ask for a hint on a worker thread, as the runner does."""
        state = {}
        threading.Thread(
            target=lambda: state.update(
                handle=self.prompter.button_check(self.images, [0.2, 0.1])),
            daemon=True).start()
        self.assertTrue(pump_until(lambda: state.get("handle") is not None),
                        "the hint never came up")
        return state["handle"]

    def test_the_hint_cannot_be_closed_by_hand(self):
        """Esc and close() are ignored; only dismiss() takes the hint off the screen."""
        dialog = _ButtonCheckDialog(self.images, [0.2, 0.1])
        dialog.show()
        self.app.processEvents()

        self.app.sendEvent(dialog, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape,
                                             Qt.NoModifier))
        self.app.processEvents()
        self.assertTrue(dialog.isVisible(), "Esc closed the hint")

        dialog.close()
        self.app.processEvents()
        self.assertTrue(dialog.isVisible(), "close() closed the hint")

        dialog.dismiss()
        self.app.processEvents()
        self.assertFalse(dialog.isVisible(), "dismiss() did not close the hint")

    def test_the_prompter_is_idle_again_after_a_hint(self):
        handle = self.start_hint()
        handle.close()

        self.assertTrue(pump_until(lambda: not self.prompter._busy),
                        "the prompter stayed busy after the hint")
        self.assertIsNone(self.prompter._dialog)

    def test_a_second_hint_opens_after_the_first(self):
        """The bug: a hint that came down without reporting finished queued the next."""
        first = self.start_hint()
        first.close()
        self.assertTrue(pump_until(lambda: not self.prompter._busy))

        second = self.start_hint()
        second.close()
        self.assertTrue(pump_until(lambda: not self.prompter._busy))

    def test_a_gif_hint_loops_and_only_dismiss_closes_it(self):
        folder = tempfile.mkdtemp(prefix="sksb_ft_gif_")
        gif_path = os.path.join(folder, "wait.gif")
        with open(gif_path, "wb") as handle:
            handle.write(ONE_PIXEL_GIF)

        dialog = _GifHintDialog(gif_path)
        dialog.show()
        self.app.processEvents()
        self.assertTrue(dialog._movie.isValid(), "the GIF did not open")
        self.assertEqual(dialog._movie.state(), QMovie.Running)
        dialog._movie.stop()
        dialog._movie.finished.emit()
        self.app.processEvents()
        self.assertEqual(dialog._movie.state(), QMovie.Running,
                         "a GIF that ends must start over")

        dialog.close()
        self.app.processEvents()
        self.assertTrue(dialog.isVisible(), "close() closed the GIF hint")

        dialog.dismiss()
        self.app.processEvents()
        self.assertFalse(dialog.isVisible(), "dismiss() did not close the GIF hint")

    def test_a_gif_visual_check_loops_and_takes_a_custom_prompt(self):
        folder = tempfile.mkdtemp(prefix="sksb_ft_visual_")
        gif_path = os.path.join(folder, "plug_in.gif")
        with open(gif_path, "wb") as handle:
            handle.write(ONE_PIXEL_GIF)

        dialog = _VisualCheckDialog(gif_path, "Please plug in the charger.")
        dialog.show()
        self.app.processEvents()
        texts = [label.text() for label in dialog.findChildren(QLabel)]
        self.assertIn("Please plug in the charger.", texts)
        self.assertTrue(dialog._movie.isValid(), "the GIF did not open")
        self.assertEqual(dialog._movie.state(), QMovie.Running)
        dialog._movie.stop()
        dialog._movie.finished.emit()
        self.app.processEvents()
        self.assertEqual(dialog._movie.state(), QMovie.Running,
                         "a GIF that ends must start over")

        buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
        self.assertEqual(set(buttons), {"Pass", "Fail"})
        buttons["Pass"].click()
        self.app.processEvents()
        self.assertEqual(dialog.result(), QDialog.Accepted)

    def test_a_visual_check_without_prompt_text_keeps_the_standard_sentence(self):
        folder = os.path.join(APP_DIR, "test_step", "functional", "902051")
        dialog = _VisualCheckDialog(os.path.join(folder, "red.png"))
        texts = [label.text() for label in dialog.findChildren(QLabel)]
        self.assertIn("Please check the device.", texts)

    def test_the_prompter_is_idle_again_after_a_gif_hint(self):
        folder = tempfile.mkdtemp(prefix="sksb_ft_gif_")
        gif_path = os.path.join(folder, "wait.gif")
        with open(gif_path, "wb") as handle:
            handle.write(ONE_PIXEL_GIF)
        state = {}
        threading.Thread(
            target=lambda: state.update(handle=self.prompter.gif_hint(gif_path)),
            daemon=True).start()
        self.assertTrue(pump_until(lambda: state.get("handle") is not None),
                        "the GIF hint never came up")
        self.assertTrue(pump_until(lambda: bool(self.visible(_GifHintDialog))),
                        "no GIF dialog on screen")

        state["handle"].close()
        self.assertTrue(pump_until(lambda: not self.prompter._busy),
                        "the prompter stayed busy after the GIF hint")
        self.assertIsNone(self.prompter._dialog)

    def test_a_question_still_opens_after_a_hint(self):
        handle = self.start_hint()
        handle.close()
        self.assertTrue(pump_until(lambda: not self.prompter._busy))

        answer = {}
        threading.Thread(
            target=lambda: answer.update(value=self.prompter.confirm("proceed?")),
            daemon=True).start()
        self.assertTrue(pump_until(lambda: bool(self.visible())),
                        "no question opened after the hint")

        for button in self.visible()[0].findChildren(QPushButton):
            if button.text() == "OK (Pass)":
                button.click()
                break
        self.assertTrue(pump_until(lambda: answer.get("value") is True),
                        "the question never returned an answer")


if __name__ == "__main__":
    unittest.main()
