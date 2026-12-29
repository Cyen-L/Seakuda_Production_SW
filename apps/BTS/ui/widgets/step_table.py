# ./ui/widgets/step_table.py
"""Reusable Treeview table for showing test steps and color-coded results."""

# Import libraries
import tkinter as tk
from tkinter import ttk
from typing import List, Tuple, Optional


class StepTable:
    '''Reusable widget for displaying test steps and results in a table format with color-coded PASS/FAIL/SKIP rows'''

    def __init__( self, parent: ttk.Frame, columns: Optional[List[str]] = None, col_widths: Optional[dict] = None, height: int = 12):
        """Build the table, falling back to the default step/result columns when none are given."""
        # Default columns and widths if not provided
        if columns is None:
            columns = [
                "Timestamp", "Step", "Test Item", "Description",
                "Lower Limit", "Higher Limit", "Measurement", "Result"
            ]
        if col_widths is None:
            col_widths = {
                "Timestamp": 120, "Step": 40, "Test Item": 120,
                "Description": 150, "Lower Limit": 80, "Higher Limit": 80,
                "Measurement": 80, "Result": 60
            }
        self.columns = columns
        self.col_widths = col_widths

        # Create a frame to hold the Treeview and scrollbar
        self.frame = ttk.Frame(parent)
        self.frame.pack(fill=tk.BOTH, expand=True)

        # Create the Treeview widget with the specified columns and height
        self.tree = ttk.Treeview(self.frame, columns=self.columns, show="headings", height=height)

        # Configure column headings and widths
        for col in self.columns:
            self.tree.heading(col, text=col)
            width = self.col_widths.get(col, 100)
            anchor = tk.CENTER if col in ("Result", "Step") else tk.W
            self.tree.column(col, width=width, anchor=anchor)

        # Configure vertical scrollbar for the Treeview
        vsb = ttk.Scrollbar(self.frame, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)

        # Construct the layout of the Treeview and scrollbar within the frame
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        # Configure tags for color-coding rows based on test results
        self.tree.tag_configure("PASS", background="#c8e6c9")   # Light green
        self.tree.tag_configure("FAIL", background="#ffcdd2")   # Light red
        self.tree.tag_configure("N/A", background="#fff9c4")   # Light yellow

    def add_row(self, values: Tuple):
        '''Add a new row to the table with optional color-coding based on the result (PASS/FAIL/SKIP)'''

        # Insert a new row into the Treeview with the provided values
        row_id = self.tree.insert("", tk.END, values=values)
        
        if values:
            last_val = values[-1] if values else ""
            if last_val in ("PASS", "FAIL", "N/A"):
                self.tree.item(row_id, tags=(last_val,))
        self.tree.yview_moveto(1)

    def clear(self):
        '''Clear all rows from the table'''
        for row in self.tree.get_children():
            self.tree.delete(row)

    def pack(self, **kwargs):
        """Expose the pack method to allow the parent container to control the layout"""
        self.frame.pack(**kwargs)

    def pack_forget(self):
        """Expose the pack_forget method to allow the parent container to hide the widget"""
        self.frame.pack_forget()