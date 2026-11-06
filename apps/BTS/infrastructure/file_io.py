# ./infrastructure/file_io.py
'''Utility functions for reading and writing JSON and CSV files with error handling.'''

# Import libraries
import json
import csv
import os

class FileIO:
    @staticmethod
    def read_json(path: str) -> dict:
        if not os.path.isfile(path):
            raise FileNotFoundError(f"File not found: {path}")
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            return json.load(f)

    @staticmethod
    def write_json(path: str, data: dict):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8', errors='replace') as f:
            json.dump(data, f, indent=2)

    @staticmethod
    def read_csv_safe(path: str) -> list[dict]:
        if not os.path.isfile(path):
            return []
        with open(path, 'r', newline='', encoding='utf-8', errors='replace') as f:
            reader = csv.DictReader(f)
            return list(reader)

    @staticmethod
    def write_csv_safe(path: str, rows: list[dict], fieldnames: list[str]):
        if dirname := os.path.dirname(path):
            os.makedirs(dirname, exist_ok=True)
        with open(path, mode='w', encoding='utf-8', newline='') as csvfile:
            writer = csv.DictWriter(csvfile, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)