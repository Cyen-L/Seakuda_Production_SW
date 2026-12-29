# tab_log.py
"""The Log tab: shows every message of a run, and can clear or export them."""
import os
from datetime import datetime

from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPlainTextEdit,
                             QPushButton, QFileDialog, QMessageBox)

from config import load_config
from paths import BASE_DIR


class LogTab(QWidget):
    """Append-only run log with a Clear and an Export button."""

    def __init__(self):
        super().__init__()
        self.cfg = load_config()
        self.init_ui()

    def init_ui(self):
        """Build the read-only log view and the Clear/Export buttons."""
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(
            self.cfg.getint('App', 'log_max_lines', fallback=5000)
        )
        mono = QFont('Consolas')
        mono.setStyleHint(QFont.Monospace)
        mono.setPointSize(10)
        self.log_view.setFont(mono)
        self.log_view.setStyleSheet(
            'QPlainTextEdit{background:#1e1e1e;color:#dcdcdc;border:1px solid #333;}'
        )
        root.addWidget(self.log_view)

        row = QHBoxLayout()
        row.addStretch(1)

        btn_clear = QPushButton('Clear Log')
        btn_save = QPushButton('Export Log')
        btn_clear.clicked.connect(self.log_view.clear)
        btn_save.clicked.connect(self.on_save_log)
        row.addWidget(btn_clear)
        row.addWidget(btn_save)
        root.addLayout(row)

    def log(self, level, msg):
        """Append one message, tagged with its time and level."""
        ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        for line in str(msg).splitlines():
            self.log_view.appendPlainText(f'[{ts}] [{level.upper():<7}] {line}')
        # scroll to the bottom
        sb = self.log_view.verticalScrollBar()
        sb.setValue(sb.maximum())

    def on_save_log(self):
        """Ask for a file name and write the visible log text to it."""
        path, _ = QFileDialog.getSaveFileName(
            self, 'Export Log',
            os.path.join(BASE_DIR, f'log_{datetime.now():%Y%m%d_%H%M%S}.txt'),
            'Text (*.txt)'
        )
        if not path:
            return
        try:
            with open(path, 'w', encoding='utf-8') as f:
                f.write(self.log_view.toPlainText())
            self.log('INFO', f'log exported: {path}')
        except OSError as e:
            QMessageBox.critical(self, 'Export failed', str(e))
