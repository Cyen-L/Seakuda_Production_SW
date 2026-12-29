# ./app/services/history_service.py
'''Save test result to CSV'''

# Import libraries
import csv
import os

# Import modules
from app.events import EventBus
from domain.test_run import TestRun
from infrastructure.file_io import FileIO

class HistoryService:
    """Persist each finished test run to results/*.csv and append the summary history.csv."""

    SUMMARY_FIELDS = [
        "ProductID",
        "ProductSerial",
        "WorkOrder",
        "EmployeeID",
        "StartingTimestamp",
        "Result",
        "File",
    ]

    def __init__(self, state, event_bus, results_dir):
        """Store the shared state, event bus and results directory path."""
        self.state = state
        self.event_bus = event_bus
        self.results_dir = results_dir

    @staticmethod
    def _summary_result(test_run: TestRun) -> str:
        """Return the summary Result column value.

        A PASS/ABORTED run keeps its plain status; a FAIL run also names the first
        failing step and the reason it failed, for example
        "FAIL (42, Voltage=3.6 (limit 3.0-3.3) FAIL)".
        """
        status = test_run.metadata.get("RunStatus", "PASS" if test_run.overall_result else "FAIL")
        if str(status).upper() != "FAIL":
            return status

        failed = next((sr for sr in test_run.results if str(sr.result).upper() == "FAIL"), None)
        if failed is None:
            return status

        reason = (failed.info or "").strip()
        if not reason:
            return f"FAIL ({failed.step_number})"
        return f"FAIL ({failed.step_number}, {reason})"

    def save(self, test_run: TestRun):
        """Write the per-step detail CSV, then append the one-line summary row to history.csv."""
        # Ensure results directory exists.
        os.makedirs(self.results_dir, exist_ok=True)
        
        # Save detailed step results.
        timestamp = test_run.start_time.strftime('%y%m%d%H%M%S')
        product_id = test_run.metadata.get("ProductID", "") or ""
        filename = f"{timestamp}-{product_id}.csv"
        details_path = os.path.join(self.results_dir, filename)
        
        detail_rows = []
        for sr in test_run.results:
            detail_rows.append({
                "Step": sr.step_number,
                "Timestamp": sr.timestamp,
                "Device": sr.device,
                "Action": sr.action,
                "Command": sr.command,
                "Result": sr.result,
                "MeasurementItems": ";".join(sr.measurement_items),
                "MeasurementValues": ";".join(str(v) for v in sr.measurement_values),
                "MeasurementUnits": ";".join(sr.measurement_units),
                "LowerLimits": ";".join("" if v is None else str(v) for v in sr.lower_limits),
                "UpperLimits": ";".join("" if v is None else str(v) for v in sr.upper_limits),
                "Response": sr.response or "",
                "Info": sr.info,
                "TestItem": sr.test_item,
                "TestDescription": sr.test_description,
            })

        FileIO.write_csv_safe(
            details_path,
            detail_rows,
            [
                "Step", "Timestamp", "Device", "Action", "Command", "Result",
                "MeasurementItems", "MeasurementValues", "MeasurementUnits", "LowerLimits", "UpperLimits",
                "Response", "Info", "TestItem", "TestDescription"
            ]
        )
        
        # Update summary history CSV.
        history_path = os.path.join(self.results_dir, "history.csv")
        write_header = not os.path.exists(history_path)
        legacy_barcode_header = False
        if not write_header:
            with open(history_path, 'r', newline='', encoding='utf-8', errors='replace') as existing_file:
                legacy_barcode_header = next(csv.reader(existing_file), [])[:1] == ["Barcode"]

        summary_values = [
            test_run.metadata.get("ProductID", ""),
            test_run.metadata.get("ProductSerial", ""),
            test_run.metadata.get("WorkOrder", ""),
            test_run.metadata.get("EmployeeID", ""),
            test_run.metadata.get("StartingTimestamp", ""),
            self._summary_result(test_run),
            filename,
        ]
        with open(history_path, 'a', newline='', encoding='utf-8', errors='replace') as f:
            writer = csv.writer(f)
            if write_header:
                writer.writerow(self.SUMMARY_FIELDS)
            writer.writerow(([""] if legacy_barcode_header else []) + summary_values)
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[HistoryService] History saved: details={details_path}, summary={history_path}, steps={len(test_run.results)}", "INFO")
    
    def load_history(self):
        """Read history.csv into a list of row dicts (empty when the file does not exist yet)."""
        history_path = os.path.join(self.results_dir, "history.csv")
        if not os.path.exists(history_path):
            self.event_bus.emit(EventBus.LOG_MESSAGE, "[HistoryService] History file not found; returning empty history", "INFO")
            return []
        with open(history_path, 'r', encoding='utf-8', errors='replace') as f:
            reader = csv.DictReader(f)
            rows = list(reader)
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[HistoryService] History loaded: entries={len(rows)}", "INFO")
            return rows