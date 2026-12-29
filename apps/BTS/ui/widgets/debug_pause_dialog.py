"""Three-way Debug Mode pause dialog."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk


class DebugPauseDialog:
    """Ask the operator how to proceed while Debug Mode is paused after a step.

    After the dialog closes, ``result`` holds one of:

    - ``"next"`` — keep Debug Mode on and run the next step (it pauses again).
    - ``"stop"`` — abort the run.
    - ``"exit"`` — leave Debug Mode and let the run finish without pausing.
    """

    def __init__(self, message: str):
        """Build the dialog and block until the operator picks an action."""
        self.result = "next"

        self.window = tk.Toplevel()
        self.window.title("Debug Pause")
        if self.window.master is not None:
            self.window.transient(self.window.master)
        self.window.resizable(False, False)
        self.window.protocol("WM_DELETE_WINDOW", lambda: self._finish("next"))

        ttk.Label(self.window, text=message, justify=tk.LEFT).pack(padx=12, pady=12)

        buttons = ttk.Frame(self.window)
        buttons.pack(fill=tk.X, padx=12, pady=(0, 12))
        ttk.Button(buttons, text="Next", command=lambda: self._finish("next")).pack(side=tk.LEFT)
        ttk.Button(buttons, text="Exit Debug Mode", command=lambda: self._finish("exit")).pack(side=tk.RIGHT)
        ttk.Button(buttons, text="Stop", command=lambda: self._finish("stop")).pack(side=tk.RIGHT, padx=5)

        self.window.grab_set()
        self.window.wait_window()

    def _finish(self, result: str):
        """Record the chosen action and close the dialog."""
        self.result = result
        self.window.destroy()
