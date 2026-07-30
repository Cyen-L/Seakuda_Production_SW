# history_tab.py
import csv
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QTableWidget,
                             QTableWidgetItem, QPushButton, QHeaderView)
from PyQt5.QtCore import Qt


class HistoryTab(QWidget):
    def __init__(self):
        super().__init__()
        self.init_ui()
        self.load_data()

    def init_ui(self):
        layout = QVBoxLayout()

        btn_layout = QHBoxLayout()
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.load_data)
        btn_layout.addStretch()
        btn_layout.addWidget(self.refresh_btn)
        layout.addLayout(btn_layout)

        self.table = QTableWidget()
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(False)

        layout.addWidget(self.table)
        self.setLayout(layout)

    def load_data(self):
        # 需要显示的列（顺序固定）
        columns = [
            'date', 'time', 'part_id', 'serial_number', 'employee_id', 'work_order_id',
            'voltage_upper', 'voltage_lower', 'resistance_upper', 'resistance_lower',
            'voltage_range', 'voltage_sd', 'voltage_cv',
            'resistance_range', 'resistance_sd', 'resistance_cv'
        ]

        # 需要四舍五入到6位小数的列
        float_columns = {
            'voltage_range', 'voltage_sd', 'voltage_cv',
            'resistance_range', 'resistance_sd', 'resistance_cv'
        }

        # 格式化列标题：下划线变空格，每个单词首字母大写
        def format_header(col):
            # 将下划线替换为空格，然后使用 title() 将每个单词首字母大写
            return col.replace('_', ' ').title()

        self.table.setColumnCount(len(columns))
        headers = [format_header(col) for col in columns]
        self.table.setHorizontalHeaderLabels(headers)

        data_rows = []
        try:
            with open('result.csv', 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                for row in reader:
                    row_data = []
                    for col in columns:
                        val = row.get(col, '')
                        # 如果该列需要舍入，且值为数字字符串，进行舍入
                        if col in float_columns and val:
                            try:
                                num = float(val)
                                val = f"{num:.6f}"
                            except ValueError:
                                pass  # 保持原样
                        row_data.append(val)
                    data_rows.append(row_data)
        except FileNotFoundError:
            pass

        self.table.setRowCount(len(data_rows))
        for i, row_data in enumerate(data_rows):
            for j, value in enumerate(row_data):
                item = QTableWidgetItem(str(value))
                item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(i, j, item)

        self.table.resizeColumnsToContents()