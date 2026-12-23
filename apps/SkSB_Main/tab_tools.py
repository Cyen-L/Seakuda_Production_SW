# tab_tools.py
"""File actions: the supplier's PCBA logs in, and FT results out.

They sit apart from the Create page because neither one creates a single guided
record: an import writes many rows from a folder of CSVs and an export only reads.
Other file actions (a table export, a log export) belong on this page too.
"""
from PyQt5.QtCore import QDate, pyqtSignal
from PyQt5.QtWidgets import (QCheckBox, QComboBox, QDateEdit, QDialog,
                             QDialogButtonBox, QFileDialog, QFormLayout,
                             QInputDialog, QLabel, QMessageBox, QPushButton,
                             QVBoxLayout, QWidget)

from database import fetch_ft_models, fetch_ft_test_types, fetch_work_orders
from paths import APP_DIR
from tab_data import default_operator
import ft_export
import pcba_import


class FTExportDialog(QDialog):
    """Which runs to export, narrowed one level at a time.

    The filters are a chain: work order, then the models that work order actually holds,
    then the test types those runs recorded. A level is only usable once the level above
    it names something - "(all ...)" counts as naming something, an empty box does not -
    so the lists never offer a combination the database has no rows for. The work order
    box therefore starts unselected: opening the dialog narrows nothing, and clicking OK
    with it untouched exports everything. The date range is off by default for the same
    reason, one CSV per test.
    """

    def __init__(self, work_orders, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Export FT results")
        self.setMinimumWidth(440)
        layout = QVBoxLayout()

        form = QFormLayout()
        self.work_order_combo = QComboBox()
        self.work_order_combo.setPlaceholderText("Select work order")
        self.work_order_combo.addItem("(all work orders)", None)
        for order_id, _, product_name, status in work_orders:
            self.work_order_combo.addItem(
                f"{order_id}  {product_name or ''}  [{status}]", order_id)
        self.work_order_combo.setCurrentIndex(-1)
        self.work_order_combo.currentIndexChanged.connect(self._work_order_changed)

        # Parts are offered beside products: a board's PCBA run is an ft_result too, and
        # it is the only way to export just those. It is filled once a work order is
        # chosen, because every option in it comes from that order's own runs.
        self.product_combo = QComboBox()
        self.product_combo.setPlaceholderText("Select product")
        self.product_combo.setEnabled(False)
        self.product_combo.currentIndexChanged.connect(self._product_changed)

        self.test_type_combo = QComboBox()
        self.test_type_combo.setPlaceholderText("Select test type")
        self.test_type_combo.setEnabled(False)

        today = QDate.currentDate()
        self.start_edit = QDateEdit(today)
        self.end_edit = QDateEdit(today)
        for edit in (self.start_edit, self.end_edit):
            edit.setCalendarPopup(True)
            edit.setDisplayFormat('yyyy-MM-dd')
            edit.setEnabled(False)
        self.date_tick = QCheckBox()
        self.date_tick.setToolTip("Leave clear to export every production date")
        self.date_tick.toggled.connect(self._sync_dates)

        form.addRow("Work order:", self.work_order_combo)
        form.addRow("Product:", self.product_combo)
        form.addRow("Test type:", self.test_type_combo)
        form.addRow("Limit by production date", self.date_tick)
        form.addRow("Produced from:", self.start_edit)
        form.addRow("Produced to:", self.end_edit)
        layout.addLayout(form)
        layout.addWidget(QLabel("One CSV per test, named <serial>_<tested at>.csv, in a "
                                "new export_<date>_<time> folder."))

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.setLayout(layout)

    @staticmethod
    def _fill(combo, all_label, rows, label):
        """Replace a combo's choices with "(all ...)" first, without firing its signal.

        `rows` None leaves the combo empty: the level above has not named anything yet.
        """
        previous = combo.blockSignals(True)
        try:
            combo.clear()
            if rows is None:
                return
            combo.addItem(all_label, None)
            for row in rows:
                text, value = label(row)
                combo.addItem(text, value)
        finally:
            combo.blockSignals(previous)

    def _work_order_changed(self, _index=None):
        """The products on offer are the ones this work order holds FT runs for."""
        chosen = self.work_order_combo.currentIndex() >= 0
        work_order_id = self.work_order_combo.currentData()
        models = []
        if chosen:
            try:
                models = fetch_ft_models(work_order_id)
            except Exception as exc:
                QMessageBox.critical(self, "Error", str(exc))
        self._fill(self.product_combo, "(all products)", models if chosen else None,
                   lambda model: (f"{model[0]}  {model[1]}  [{model[2]}]", model[0]))
        self.product_combo.setCurrentIndex(0 if chosen else -1)
        self.product_combo.setEnabled(chosen)
        self._product_changed()

    def _product_changed(self, _index=None):
        """The test types on offer are the ones recorded for that model in that order."""
        chosen = self.product_combo.currentIndex() >= 0
        work_order_id = (self.work_order_combo.currentData()
                         if self.work_order_combo.currentIndex() >= 0 else None)
        model_id = self.product_combo.currentData() if chosen else None
        test_types = []
        if chosen:
            try:
                test_types = fetch_ft_test_types(work_order_id, model_id)
            except Exception as exc:
                QMessageBox.critical(self, "Error", str(exc))
        self._fill(self.test_type_combo, "(all test types)",
                   test_types if chosen else None,
                   lambda test_type: (test_type, test_type))
        if chosen:
            self.test_type_combo.setCurrentIndex(0)
        self.test_type_combo.setEnabled(chosen)

    def _sync_dates(self, ticked):
        """The dates only mean something while the range is switched on."""
        self.start_edit.setEnabled(ticked)
        self.end_edit.setEnabled(ticked)

    def collect(self):
        """(start, end, work order id, model id, test type); None means no limit."""
        start = end = None
        if self.date_tick.isChecked():
            start = self.start_edit.date().toPyDate()
            end = self.end_edit.date().toPyDate()
            ft_export.check_range(start, end)
        return (start, end, self.work_order_combo.currentData(),
                self.product_combo.currentData(), self.test_type_combo.currentData())

    def accept(self):
        """Keep the dialog open while the date range is impossible."""
        try:
            self.collect()
        except ValueError as e:
            QMessageBox.warning(self, "Export FT results", str(e))
            return
        super().accept()


class ToolsTab(QWidget):
    """The import and export actions that work on files rather than on one row."""

    log_signal = pyqtSignal(str, str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout()
        layout.addWidget(QLabel("File actions. An import writes many records from a "
                                "folder of files; an export only reads."))
        import_btn = QPushButton("Import PCBA results...")
        import_btn.clicked.connect(self.import_pcba_results)
        layout.addWidget(import_btn)
        export_btn = QPushButton("Export FT results...")
        export_btn.clicked.connect(self.export_ft_results)
        layout.addWidget(export_btn)
        layout.addStretch()
        self.setLayout(layout)

    def import_pcba_results(self):
        """Import the step logs the supplier sends back with the boards."""
        folder = QFileDialog.getExistingDirectory(
            self, "Choose the folder holding the supplier's PCBA CSVs")
        if not folder:
            return
        operator, accepted = QInputDialog.getText(
            self, "Import PCBA results",
            "Operator (written to item.registered_by and ft_result.employee_id):",
            text=default_operator())
        if not accepted:
            return

        try:
            summary = pcba_import.import_runs(folder, operator)
        except Exception as exc:
            self.log_signal.emit("Error", "PCBA import failed", str(exc))
            QMessageBox.critical(self, "Import failed", str(exc))
            return

        for name, why in summary['failed']:
            self.log_signal.emit("PCBA import", "Refused", f"{name}: {why}")
        counts = f"{len(summary['imported'])} run(s), {summary['details']} step row(s)"
        self.log_signal.emit(
            "PCBA import", "Finished",
            f"{counts}; skipped {len(summary['skipped'])}, refused "
            f"{len(summary['failed'])}, operator {operator}, folder {folder}")

        message = f"Imported {counts} from {folder}."
        if summary['skipped']:
            message += f"\n\nAlready in the database, skipped: {len(summary['skipped'])}"
        if summary['failed']:
            message += f"\n\nRefused: {len(summary['failed'])}"
            for name, why in summary['failed'][:10]:
                message += f"\n{name}: {why}"
            if len(summary['failed']) > 10:
                message += f"\n... and {len(summary['failed']) - 10} more (see the Log page)"
        QMessageBox.information(self, "PCBA import", message)

    def export_ft_results(self):
        """Every matching FT test as its own CSV, in a new dated folder."""
        try:
            work_orders = fetch_work_orders()
        except Exception as exc:
            QMessageBox.critical(self, "Error", str(exc))
            return

        dialog = FTExportDialog(work_orders, self)
        if not dialog.exec_():
            return
        start, end, work_order_id, model_id, test_type = dialog.collect()

        try:
            summary = ft_export.export(APP_DIR, start, end, work_order_id, model_id,
                                       test_type)
        except Exception as exc:
            self.log_signal.emit("Error", "FT export failed", str(exc))
            QMessageBox.critical(self, "Export failed", str(exc))
            return

        self.log_signal.emit(
            "FT export", "Finished",
            f"{summary['runs']} run(s), {summary['steps']} step row(s), "
            f"work order {work_order_id or 'any'}, product {model_id or 'any'}, "
            f"test type {test_type or 'any'}, folder {summary['folder']}")
        QMessageBox.information(
            self, "FT export",
            f"Exported {summary['runs']} run(s) and {summary['steps']} step row(s),\n"
            f"one CSV per test, to:\n{summary['folder']}")
