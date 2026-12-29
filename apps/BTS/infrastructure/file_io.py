# ./infrastructure/file_io.py
'''Utility functions for reading and writing JSON and CSV files with error handling.'''

# Import libraries
import json
import csv
import os

class FileIO:
    """Static helpers for tolerant JSON/CSV reads and directory-creating writes."""
    @staticmethod
    def read_json(path: str) -> dict:
        """Load a JSON file as a dict; raises FileNotFoundError when it does not exist."""
        if not os.path.isfile(path):
            raise FileNotFoundError(f"File not found: {path}")
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            return json.load(f)

    @staticmethod
    def write_json(path: str, data: dict):
        """Write a dict as indented JSON, creating the parent directory if needed."""
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8', errors='replace') as f:
            json.dump(data, f, indent=2)

    @staticmethod
    def read_csv_safe(path: str) -> list[dict]:
        """Read a CSV into row dicts; a missing file yields an empty list."""
        if not os.path.isfile(path):
            return []
        with open(path, 'r', newline='', encoding='utf-8', errors='replace') as f:
            reader = csv.DictReader(f)
            return list(reader)

    @staticmethod
    def write_csv_safe(path: str, rows: list[dict], fieldnames: list[str]):
        """Write rows to a CSV with a header row, creating the parent directory if needed."""
        if dirname := os.path.dirname(path):
            os.makedirs(dirname, exist_ok=True)
        with open(path, mode='w', encoding='utf-8', newline='') as csvfile:
            writer = csv.DictWriter(csvfile, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)