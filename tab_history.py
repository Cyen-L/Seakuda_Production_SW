# Import libraries
import psycopg2
from psycopg2.extras import RealDictCursor
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QTableWidget, QTableWidgetItem, QPushButton, QHeaderView)
from PyQt5.QtCore import Qt

# Import local modules
from utils import load_db_config


class HistoryTab(QWidget):
    """
    Display recent battery test results from PostgreSQL as a sortable table.
    """

    def __init__(self):
        super().__init__()

        # Database configuration (loaded from config.ini next to the application)
        self.db_config = load_db_config()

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

        # Create a horizontal layout for the refresh button to reload the test results from the database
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
        Reload test results from PostgreSQL and format them for operator review.
        """

        # Columns mirror the fields the application previously persisted to result.csv.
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

        # Query the battery test results, joining the tables needed to recover part and work order identifiers
        query = """
            SELECT r.produced_time AS produced_time,
                   r.unit_id AS serial_number,
                   r.employee_id AS employee_id,
                   wo.id AS work_order_id,
                   wo.product_id AS part_id,
                   p.voltage_upper_limit AS voltage_upper,
                   p.voltage_lower_limit AS voltage_lower,
                   p.resistance_upper_limit AS resistance_upper,
                   p.resistance_lower_limit AS resistance_lower,
                   r.voltage_range AS voltage_range,
                   r.voltage_sd AS voltage_sd,
                   r.voltage_cv AS voltage_cv,
                   r.resistance_range AS resistance_range,
                   r.resistance_sd AS resistance_sd,
                   r.resistance_cv AS resistance_cv
            FROM bs_result r
            JOIN battery_unit bu ON bu.id = r.unit_id
            JOIN work_order wo ON wo.id = bu.wo_id
            LEFT JOIN product p ON p.id = wo.product_id
            ORDER BY r.produced_time DESC
        """

        data_rows = []

        # Only query the database when a valid configuration is available; otherwise show an empty table.
        if self.db_config:
            try:
                conn = psycopg2.connect(**self.db_config)
                cur = conn.cursor(cursor_factory=RealDictCursor)
                cur.execute(query)
                rows = cur.fetchall()
                cur.close()
                conn.close()
            except Exception:
                rows = []

            for row in rows:
                produced_time = row.get('produced_time')

                # Split the timestamp into date and time columns, supporting both datetime objects and strings.
                if hasattr(produced_time, 'strftime'):
                    date_str = produced_time.strftime("%Y-%m-%d")
                    time_str = produced_time.strftime("%H:%M:%S")
                else:
                    text = str(produced_time or '')
                    date_str, _, time_str = text.partition(' ')

                row_data = [
                    date_str,
                    time_str,
                    row.get('part_id'),
                    row.get('serial_number'),
                    row.get('employee_id'),
                    row.get('work_order_id'),
                    row.get('voltage_upper'),
                    row.get('voltage_lower'),
                    row.get('resistance_upper'),
                    row.get('resistance_lower'),
                    row.get('voltage_range'),
                    row.get('voltage_sd'),
                    row.get('voltage_cv'),
                    row.get('resistance_range'),
                    row.get('resistance_sd'),
                    row.get('resistance_cv'),
                ]

                data_rows.append(row_data)

        # Set the number of rows in the table
        self.table.setRowCount(len(data_rows))

        # Populate the table with the formatted data rows, centering the text in each cell for better readability.
        for i, row_data in enumerate(data_rows):
            for j, value in enumerate(row_data):
                col = columns[j]

                # Round floating-point values to six decimal places if they are from the specified float_columns set
                if col in float_columns and value is not None:
                    try:
                        value = f"{float(value):.6f}"
                    except (ValueError, TypeError):
                        pass

                item = QTableWidgetItem('' if value is None else str(value))
                item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(i, j, item)

        # Resize the columns to fit the contents for better visibility
        self.table.resizeColumnsToContents()
