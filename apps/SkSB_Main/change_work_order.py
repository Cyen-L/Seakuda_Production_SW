# change_work_order.py
"""Change Work Order dialog: move a finished unit to another PROCESSING work order.

The fitted batteries and sub-assemblies travel with the unit in the same transaction
(see database.change_work_order); a component that is still fitted in a unit is refused
and told to move its unit instead.
"""
from PyQt5.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                             QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
                             QVBoxLayout)

import database


class ChangeWorkOrderDialog(QDialog):
    """Show what will change, then ask for the target work order and the operator."""

    def __init__(self, plan, work_orders, parent=None):
        """Build the form from a database.preview_work_order_change plan.

        plan: the unit and the rows that would move. work_orders: the PROCESSING
        work orders it may be moved to; the unit's current one is left out of the
        dropdown because moving a unit to where it already is changes nothing.
        self.summary is filled by accept() once the change has been written.
        """
        super().__init__(parent)
        self.plan = plan
        self.summary = None
        self.setWindowTitle("Change Work Order")
        self.setMinimumWidth(500)
        layout = QVBoxLayout()

        item = plan['item']
        form = QFormLayout()
        form.addRow("Serial:", QLabel(str(item['serial'])))
        form.addRow("Model:", QLabel(f"{item['model_id']}  {item['model_name']}  "
                                      f"({item['kind']})"))
        form.addRow("Current work order:",
                    QLabel(str(item['work_order_id'] or '(none)')))

        self.work_order_combo = QComboBox()
        self.work_order_combo.setPlaceholderText("Select work order...")
        for wo_id, model_id, name, _status in work_orders:
            if wo_id == item['work_order_id']:
                continue
            self.work_order_combo.addItem(f"{wo_id}  {name or model_id}", wo_id)
        self.work_order_combo.setCurrentIndex(-1)
        form.addRow("New work order:", self.work_order_combo)

        from tab_data import default_operator
        self.operator_edit = QLineEdit(default_operator())
        form.addRow("Operator:", self.operator_edit)
        layout.addLayout(form)

        lines = [f"Rows this change will move ({len(plan['targets'])}):"]
        for target in plan['targets']:
            marker = '  (this unit)' if target['id'] == item['id'] else ''
            lines.append(
                f"  {target['serial']}  {target['model_id']} {target['model_name']} "
                f"({target['kind']}){marker}: {target['work_order_id'] or '(none)'}")
        if plan.get('parts_untouched'):
            lines.append(f"Parts ({plan['parts_untouched']}) keep no work order; "
                         f"removed components are not changed.")
        preview = QPlainTextEdit()
        preview.setReadOnly(True)
        preview.setPlainText('\n'.join(lines))
        preview.setMaximumHeight(150)
        layout.addWidget(QLabel("Preview:"))
        layout.addWidget(preview)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.setLayout(layout)

    def accept(self):
        """Validate the form, perform the change and close; the dialog stays open on error.

        The write happens here rather than after exec_() so a refusal from the database
        (closed work order, model mismatch) is shown in the same dialog for correction.
        """
        work_order = self.work_order_combo.currentData()
        if work_order is None:
            QMessageBox.warning(self, "Change Work Order", "Select a new work order.")
            return
        operator = self.operator_edit.text().strip()
        if not operator:
            QMessageBox.warning(self, "Change Work Order", "An operator is required.")
            return
        try:
            self.summary = database.change_work_order(
                self.plan['item']['id'], work_order, operator)
        except Exception as exc:
            QMessageBox.warning(self, "Change Work Order", str(exc))
            return
        super().accept()


def open_change_work_order_dialog(parent, item_id, log_signal):
    """Preview, run the dialog and perform the change; returns the summary or None."""
    try:
        plan = database.preview_work_order_change(item_id)
        work_orders = database.fetch_processing_work_orders()
    except Exception as exc:
        log_signal.emit("Warning", "Change WO rejected", str(exc))
        QMessageBox.warning(parent, "Change Work Order", str(exc))
        return None
    if not work_orders:
        QMessageBox.information(parent, "Change Work Order",
                                "No PROCESSING work order is open.")
        return None
    dialog = ChangeWorkOrderDialog(plan, work_orders, parent)
    if not dialog.exec_() or dialog.summary is None:
        return None
    summary = dialog.summary
    changed_serials = ', '.join(entry['serial'] for entry in summary['changed'])
    log_signal.emit(
        "Update", "Work order changed",
        f"{summary['serial']}: work order {summary['old_work_order'] or '(none)'} -> "
        f"{summary['new_work_order']}; updated {len(summary['changed'])} row(s): "
        f"{changed_serials}; operator {summary['operator']}")
    QMessageBox.information(
        parent, "Change Work Order",
        f"{summary['serial']} moved to work order {summary['new_work_order']}.\n"
        f"{len(summary['changed'])} row(s) updated.")
    return summary
