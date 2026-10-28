"""The Prompter's dialogs: the hint must come down, and the next question must open.

Offscreen Qt, no station. This is the part of the UI the runner blocks on, so a
dialog that never reports itself as finished hangs the run for good - the start
button then does nothing, because the previous run never ended.

    env\\Scripts\\python.exe -m unittest discover -s apps/SkSB_FT/tests
"""
import os
import sys
import threading
import time
import unittest

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_DIR)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt5.QtCore import QEvent, Qt
    from PyQt5.QtGui import QKeyEvent
    from PyQt5.QtWidgets import QApplication, QDialog, QPushButton

    from ui.prompts import Prompter, _ButtonCheckDialog
    QT_AVAILABLE = True
except Exception:                                   # pragma: no cover - no Qt here
    QT_AVAILABLE = False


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

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        folder = os.path.join(APP_DIR, "test_step", "functional", "902051")
        cls.images = [os.path.join(folder, name + ".png")
                      for name in ("press_button_1", "press_button_2")]

    def setUp(self):
        self.prompter = Prompter(window_getter=QApplication.activeWindow)

    def tearDown(self):
        self.prompter.stop()

    @staticmethod
    def visible(dialog_class=QDialog):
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
