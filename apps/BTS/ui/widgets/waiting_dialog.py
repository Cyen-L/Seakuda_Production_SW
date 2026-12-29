"""Non-blocking wait dialog with an indeterminate progress bar and updatable message."""

import tkinter as tk
from tkinter import ttk


class WaitingDialog:
    '''A small modal wait dialog that can be updated and closed safely.'''

    def __init__(self, parent, message, title="Please Wait", modal=True):
        """Create the dialog, center it on the parent and start the progress bar."""
        self.parent = parent
        self.modal = modal
        self.window = tk.Toplevel(parent)
        self.window.title(title)
        self.window.transient(parent)
        self.window.resizable(False, False)
        self.window.protocol("WM_DELETE_WINDOW", lambda: None)

        self.message_var = tk.StringVar(value=message)

        frame = ttk.Frame(self.window, padding=16)
        frame.pack(fill=tk.BOTH, expand=True)

        ttk.Label(frame, textvariable=self.message_var, anchor=tk.CENTER, justify=tk.CENTER).pack(padx=8, pady=(0, 12))
        self.progress = ttk.Progressbar(frame, mode="indeterminate", length=240)
        self.progress.pack(fill=tk.X)
        self.progress.start(10)

        self.window.update_idletasks()
        self._center_on_parent()
        if self.modal:
            self.window.grab_set()

    def _center_on_parent(self):
        """Position the dialog at the center of the parent window."""
        self.parent.update_idletasks()
        self.window.update_idletasks()

        parent_x = self.parent.winfo_rootx()
        parent_y = self.parent.winfo_rooty()
        parent_width = self.parent.winfo_width()
        parent_height = self.parent.winfo_height()
        window_width = self.window.winfo_width()
        window_height = self.window.winfo_height()

        x_pos = parent_x + max((parent_width - window_width) // 2, 0)
        y_pos = parent_y + max((parent_height - window_height) // 2, 0)
        self.window.geometry(f"+{x_pos}+{y_pos}")

    def update_message(self, message: str):
        """Replace the displayed message text."""
        self.message_var.set(message)
        self.window.update_idletasks()

    def close(self):
        """Stop the progress bar, release the grab and destroy the dialog."""
        if self.window.winfo_exists():
            self.progress.stop()
            if self.modal:
                self.window.grab_release()
            self.window.destroy()