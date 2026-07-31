# history_tab.py
import csv
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QTableWidget, QTableWidgetItem, QPushButton, QHeaderView)
from PyQt5.QtCore import Qt

class HistoryTab(QWidget):
    """
    Display the result.csv fields as a sortable test-result table.
    """

    def __init__(self):
        super().__init__()

        # Initialize the user interface
        self.init_ui()

        # Load the persisted test results into the table
        self.load_data()

    def init_ui(self):
        """
        Create the refresh command and the read-only results table.
        """

        # Initialize the main layout for the tab
        layout = QVBoxLayout()

        # Create a horizontal layout for the refresh button to reload the test results from the CSV file
        btn_layout = QHBoxLayout()
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.load_data)
        btn_layout.addStretch()
        btn_layout.addWidget(self.refresh_btn)
        layout.addLayout(btn_layout)

        # Create the table widget to display the test results
        self.table = QTableWidget()
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(False)

        # Add the table widget to the main layout
        layout.addWidget(self.table)
        self.setLayout(layout)

    def load_data(self):
        """
        Reload persisted test results and format them for operator review.
        """

        # Initialize the columns to display in the table, matching the fields in result.csv
        columns = [
            'date', 'time', 'part_id', 'serial_number', 'employee_id', 'work_order_id',
            'voltage_upper', 'voltage_lower', 'resistance_upper', 'resistance_lower',
            'voltage_range', 'voltage_sd', 'voltage_cv',
            'resistance_range', 'resistance_sd', 'resistance_cv'
        ]

        # Initialize a set of columns that should be treated as floating-point numbers for formatting purposes
        float_columns = {
            'voltage_range', 'voltage_sd', 'voltage_cv',
            'resistance_range', 'resistance_sd', 'resistance_cv'
        }

        def format_header(col):
            """
            Format the column headers to be more readable
            """

            # Replace underscores with spaces and capitalize each word for better readability in the table headers.
            return col.replace('_', ' ').title()

        # Set the number of columns in the table and apply formatted headers
        self.table.setColumnCount(len(columns))
        headers = [format_header(col) for col in columns]
        self.table.setHorizontalHeaderLabels(headers)

        # Initialize a list to hold the rows of data read from the CSV file
        data_rows = []

        try:

            # Read the result.csv file row by row 
            with open('result.csv', 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                for row in reader:
                    row_data = []

                    # Retrieve each column's value
                    for col in columns:
                        val = row.get(col, '')

                        # Round floating-point values to six decimal places if they are from the specified float_columns set
                        if col in float_columns and val:
                            try:
                                num = float(val)
                                val = f"{num:.6f}"
                            except ValueError:
                                pass

                        # Append the formatted value to the row data list
                        row_data.append(val)

                    # Append the fully formatted row data to the data_rows list
                    data_rows.append(row_data)

        # Handle the case where the result.csv file does not exist by simply passing, resulting in an empty table.
        except FileNotFoundError:
            pass

        # Set the number of rows in the table
        self.table.setRowCount(len(data_rows))

        # Populate the table with the formatted data rows, centering the text in each cell for better readability.
        for i, row_data in enumerate(data_rows):
            for j, value in enumerate(row_data):
                item = QTableWidgetItem(str(value))
                item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(i, j, item)

        # Resize the columns to fit the contents for better visibility
        self.table.resizeColumnsToContents()