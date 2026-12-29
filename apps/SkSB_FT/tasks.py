"""Runs one blocking callable in a background thread."""
from PyQt5.QtCore import QThread, pyqtSignal


class BackgroundTask(QThread):
    """
    Runs `call(*args, **kwargs)` off the GUI thread.

    Database calls and instrument I/O can take seconds - a scan opens several
    serial ports - so they must never run on the GUI thread. `succeeded`
    carries the return value and `failed` the exception; both are delivered on
    the thread that created the task, so the slots may touch widgets directly.

    The callable runs on this thread, so it may only use data copied from the
    GUI thread - it must not read or write widgets.
    """

    succeeded = pyqtSignal(object)
    failed = pyqtSignal(object)

    def __init__(self, call, args=(), kwargs=None, parent=None):
        """Remember the callable and its arguments; nothing runs until start()."""
        super().__init__(parent)
        self._call = call
        self._args = args
        self._kwargs = kwargs or {}

    def run(self):
        """QThread entry point: run the callable and report it as a signal."""
        try:
            result = self._call(*self._args, **self._kwargs)
        except Exception as error:
            self.failed.emit(error)
        else:
            self.succeeded.emit(result)


def run_in_background(call, on_success, on_error=None, parent=None):
    """
    Run `call` in the background and report the outcome to the GUI thread.

    `parent` owns the task, which also keeps it alive until it has reported.
    A window closing while a call is still running has to wait for it, which is
    what `wait_for_tasks` is for.
    """
    task = BackgroundTask(call, parent=parent)
    task.succeeded.connect(on_success)
    if on_error is not None:
        task.failed.connect(on_error)
    task.start()
    return task


def wait_for_tasks(owner, timeout=3000):
    """Wait for every background task owned by `owner` to finish."""
    for task in owner.findChildren(BackgroundTask):
        task.wait(timeout)
