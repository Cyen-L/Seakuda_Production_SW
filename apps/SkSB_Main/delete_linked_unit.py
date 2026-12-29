# delete_linked_unit.py
"""Delete Linked Unit dialog: remove Z, unlink its components and cancel Z's tests.

Shows what will happen before anything is written: the components that become free,
the composition history rows that disappear with the unit, and the test runs per
station that will be deleted (see database.delete_linked_unit).
"""
from PyQt5.QtWidgets import (QDialog, QDialogButtonBox, QFormLayout, QLabel,
                             QLineEdit, QMessageBox, QPlainTextEdit, QVBoxLayout)

import database


class DeleteLinkedUnitDialog(QDialog):
    """Show what will be deleted, then ask for the operator and confirm."""

    def __init__(self, plan, parent=None):
        """Build the confirmation form from a database.preview_delete_linked_unit plan.

        plan: the unit, the components that will be unlinked, the composition history
        rows and the per-station test counts that go with it. self.summary is filled
        by accept() once the delete has been written.
        """
        super().__init__(parent)
        self.plan = plan
        self.summary = None
        self.setWindowTitle("Delete Linked Unit")
        self.setMinimumWidth(500)
        layout = QVBoxLayout()

        item = plan['item']
        form = QFormLayout()
        form.addRow("Serial:", QLabel(str(item['serial'])))
        form.addRow("Model:", QLabel(f"{item['model_id']}  {item['model_name']}  "
                                     f"({item['kind']})"))
        form.addRow("Work order:", QLabel(f"{item['work_order_id'] or '(none)'}  "
                                          f"{item['work_order_status'] or ''}".strip()))
        from tab_data import default_operator
        self.operator_edit = QLineEdit(default_operator())
        form.addRow("Operator:", self.operator_edit)
        layout.addLayout(form)

        lines = [f"Components to unlink ({len(plan['components'])}):"]
        for component in plan['components']:
            lines.append(
                f"  {component['serial']}  {component['model_id']} "
                f"{component['model_name']} ({component['kind']})")
        if plan.get('history_rows'):
            lines.append(
                f"Composition history rows under this unit to delete: "
                f"{plan['history_rows']}")
        tests = [(station, count) for station, count in plan['tests'].items() if count]
        if tests:
            lines.append("Test runs to delete:")
            for station, count in tests:
                lines.append(f"  {station}: {count}")
        else:
            lines.append("Test runs to delete: (none)")
        preview = QPlainTextEdit()
        preview.setReadOnly(True)
        preview.setPlainText('\n'.join(lines))
        preview.setMaximumHeight(180)
        layout.addWidget(QLabel("Preview:"))
        layout.addWidget(preview)
        layout.addWidget(QLabel(
            f"Components stay and can be used again. This deletes {item['serial']}, "
            f"its composition rows and its test runs; it cannot be undone."))

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.setLayout(layout)

    def accept(self):
        """Check the operator, ask for a final yes/no, then delete and close.

        The delete is refused (dialog stays open) when the database rejects it, e.g.
        the unit gained a link since the preview was taken.
        """
        operator = self.operator_edit.text().strip()
        if not operator:
            QMessageBox.warning(self, "Delete Linked Unit", "An operator is required.")
            return
        item = self.plan['item']
        reply = QMessageBox.question(
            self, "Delete Linked Unit",
            f"Delete {item['serial']} and its test results? This cannot be undone.",
            QMessageBox.Yes | QMessageBox.No)
        if reply != QMessageBox.Yes:
            return
        try:
            self.summary = database.delete_linked_unit(item['id'], operator)
        except Exception as exc:
            QMessageBox.warning(self, "Delete Linked Unit", str(exc))
            return
        super().accept()


def open_delete_linked_unit_dialog(parent, item_id, log_signal):
    """Preview, run the dialog and delete the unit; returns the summary or None."""
    try:
        plan = database.preview_delete_linked_unit(item_id)
    except Exception as exc:
        log_signal.emit("Warning", "Delete unit rejected", str(exc))
        QMessageBox.warning(parent, "Delete Linked Unit", str(exc))
        return None
    dialog = DeleteLinkedUnitDialog(plan, parent)
    if not dialog.exec_() or dialog.summary is None:
        return None
    summary = dialog.summary
    total_tests = sum(summary['tests'].values())
    tests_text = ', '.join(f"{station}={count}"
                           for station, count in summary['tests'].items() if count)
    log_signal.emit(
        "Delete", "Linked unit deleted",
        f"{summary['serial']}: unlinked {len(summary['components'])} component(s) "
        f"({', '.join(summary['components'])}); deleted {total_tests} test run(s) "
        f"[{tests_text or 'none'}] and {summary['history_rows']} composition history "
        f"row(s); operator {summary['operator']}")
    QMessageBox.information(
        parent, "Delete Linked Unit",
        f"{summary['serial']} deleted; {len(summary['components'])} component(s) "
        f"unlinked, {total_tests} test run(s) deleted.")
    return summary
