AT526B BATTERY TESTER V1.0 - README
=====================================

PROJECT STRUCTURE (DETAILED)
----------------------------
.
├── .gitignore               # Git ignore file (excludes env, __pycache__, dist, build)
├── activity_log.csv         # CSV log file for user actions and system events (auto‑generated)
├── main.py                  # Application entry point – creates QApplication and MainWindow
├── main_window.py           # Main window: owns the QTabWidget and routes events between tabs
│                            # - Manages the SerialReaderThread lifecycle
│                            # - Forwards data to Connection, Measurement, and Record tabs
│                            # - Logs events (tab switches, button clicks) to the Log tab
├── serial_thread.py         # QThread that handles all serial communication with the AT526B:
│                            # - Opens the port, sends *IDN? to identify the device
│                            # - Continuously reads FETCh? responses (voltage, resistance)
│                            # - Emits data_received and connection_status signals
├── tab_connection.py        # "Connection" tab: configure and control the serial port
│                            # - Shows current connection status (Port, Baudrate, Device info)
│                            # - Provides dropdowns for Port, Baudrate, Bytesize, Parity, Stopbits
│                            # - Connect / Disconnect buttons
│                            # - Emits connect_signal/disconnect_signal to MainWindow
├── tab_measurement.py       # "Measurement" tab: real‑time live display and trend chart
│                            # - Threshold settings (Voltage Upper/Lower, Resistance Upper/Lower, Hold Time)
│                            # - Live readings: Voltage, Resistance, Hold Time, Result (PASS/HOLDING/FAIL)
│                            # - 1‑minute trend chart (dual‑axis: voltage in blue, resistance in red)
│                            # - Evaluates each reading against thresholds and updates PASS state
├── tab_record.py            # "Record" tab: the main testing interface for production
│                            # - Fields: Serial Number, Employee (dropdown from DB), Work Order (from DB), Part (from DB)
│                            # - Start / Stop buttons
│                            # - Live readings (Voltage, Resistance) and big status label
│                            # - Remaining quantity display (from product_order)
│                            # - Vertical progress bars for each cell in the battery pack
│                            # - Manages the entire test flow: cell‑by‑cell, holding time, battery removal detection
│                            # - Saves results to PostgreSQL (bs_result, battery_unit, product_order)
├── tab_history.py           # "History" tab: displays past test results from result.csv
│                            # - Table with columns: date, time, part_id, serial_number, employee_id, work_order_id,
│                            #   voltage_upper/lower, resistance_upper/lower, voltage_range/sd/cv, resistance_range/sd/cv
│                            # - Refresh button to reload the CSV
├── tab_log.py               # "Log" tab: shows the activity log (up to 2000 entries)
│                            # - Reads/writes activity_log.csv
│                            # - Clear button to erase all entries (keeps header)
├── utils.py                 # Utility functions and constants:
│                            # - Serial parameters (BAUDRATES, BYTESIZES, PARITIES, STOPBITS)
│                            # - File paths: PARTS_CSV, RESULT_CSV, WORK_ORDER_CSV
│                            # - load_part_params(part_id) – reads parts.csv
│                            # - load_work_orders() – reads work_order.csv
│                            # - update_work_order(wo_id, delta) – updates count in work_order.csv
│                            # - get_all_part_ids()
│                            # - save_test_result(...) – appends a row to result.csv
├── parts.csv                # Product/part definitions (CSV):
│                            #   part_id, cell_count, voltage_upper, voltage_lower,
│                            #   resistance_upper, resistance_lower, duration,
│                            #   voltage_range_threshold, voltage_sd_threshold, voltage_cv_threshold,
│                            #   resistance_range_threshold, resistance_sd_threshold, resistance_cv_threshold
├── work_order.csv           # Work order remaining counts (CSV):
│                            #   work_order_id, count
├── result.csv               # Archived test results (CSV):
│                            #   Contains all fields from utils.RESULT_HEADER
├── README.txt               # PyInstaller command (for packaging)
└── main.ipynb               # Jupyter notebook (development/testing – not used in production)

USAGE INSTRUCTIONS (UI OPERATION)
----------------------------------
This application is provided as a standalone executable (.exe) file – double‑click to run. No Python installation is required.

The main window contains five tabs: Connection, Measurement, Record, History, and Log.

### CONNECTION TAB (Serial Setup)
Before any testing, you must establish a connection to the AT526B battery tester.

**UI Elements:**
- Status panel: Shows the current connection parameters (Port, Baudrate, Bytesize, Parity, Stopbits, Timeout) and the device identification string.
- Connection Settings:
  - Port: Dropdown of available COM ports (auto‑refreshed). You may also type a port manually.
  - Baudrate: Choose from 4800, 9600, 19200, 38400, 115200 (default 9600).
  - Bytesize: 5–8 (default 8).
  - Parity: NONE, EVEN, ODD, MARK, SPACE (default NONE).
  - Stopbits: 1, 1.5, 2 (default 1).
  - Timeout (s): Timeout for serial reads (default 0.2 s).
- Connect button: Attempts to open the port and identify the device.
- Disconnect button: Closes the port.

**Workflow:**
1. Select the correct COM port (the AT526B usually appears as a virtual COM port).
2. Adjust other parameters if needed (the default values are typical for this instrument).
3. Click "Connect".
   - The program sends `*IDN?\n` and expects a response starting with "Applent Instruments,AT526B".
   - If successful, the Status panel updates with the device info, and the Connect button becomes disabled.
   - If unsuccessful, an error dialog appears, and the event is logged.
4. The connection remains active until you click "Disconnect" or close the application.

### MEASUREMENT TAB (Live Monitoring)
This tab displays real‑time voltage and resistance readings from the connected device, along with a trend chart and pass/fail evaluation based on user‑defined thresholds.

**UI Elements:**
- Threshold Settings (left panel):
  - Voltage Upper (V): Maximum allowed voltage.
  - Voltage Lower (V): Minimum allowed voltage.
  - Resistance Upper (Ω): Maximum allowed resistance.
  - Resistance Lower (Ω): Minimum allowed resistance.
  - Hold Time (s): How long the reading must stay within limits to be considered PASS.
- Live Readings (right panel):
  - Voltage: current reading (V).
  - Resistance: current reading (Ω).
  - Hold Time: accumulated time the reading has been within thresholds.
  - Result: FAIL (red), HOLDING (orange), or PASS (green).
- 1‑Minute Trend Chart:
  - Displays the last 60 seconds of voltage (blue) and resistance (red) measurements.
  - Automatically scales both axes.

**Workflow:**
1. Ensure the device is connected (green status in Connection tab).
2. Set the desired thresholds and hold time in the left panel.
3. Observe live readings – they update every 0.5 seconds.
4. The Result indicator automatically changes:
   - If either voltage or resistance is outside the thresholds, Result = FAIL and hold time resets.
   - If both are within limits, hold time starts counting. When hold time ≥ the set duration, Result becomes PASS (green).
   - If readings drift out of range during hold, the timer resets.
5. The chart updates in real time. Use this tab to verify the device's stability and set appropriate thresholds before starting production tests.

### RECORD TAB (Production Testing)
This is the main tab for performing actual battery pack tests. The process is cell‑by‑cell and fully integrated with the PostgreSQL database (employee, work_order, product, product_order, battery_unit, bs_result).

**UI Elements (Top – Test Information):**
- Serial Number: Enter the unique serial number for the battery unit being tested.
- Employee ID: Dropdown of employees with BS_Access=True (fetched from the database).
- Work Order ID: Dropdown of work orders with Status='On‑going' (fetched from the database).
- Part ID: Dropdown of products that are associated with the selected work order and have Remaining > 0.
- Current Time: Displays the system time (updates every second).

**UI Elements (Bottom – Test Control):**
- Start button: Begins the test sequence.
- Stop button: Stops an ongoing test.
- Live Readings: Voltage and Resistance displays (same as Measurement tab).
- Big status label: Shows current test phase (e.g., "Cell 1/4 - Place battery", "Holding 2.3s", "Cell 1 PASS").
- Remaining label: Shows the remaining count for the selected part in the work order.
- Scrollable area with vertical progress bars: One bar per cell in the battery pack. Each bar shows the cell number and its current status (gray = waiting, orange = testing, green = passed).

**Complete Workflow (Step‑by‑Step):**

Step 1 – Ensure the device is connected (green status in Connection tab).

Step 2 – Fill in the test information (top panel):
   - Select an employee from the dropdown.
   - Select an ongoing work order (only "On‑going" orders appear).
   - After selecting a work order, the Part ID dropdown automatically loads all products from that work order that still have remaining units > 0. Choose the product you are testing.
   - Enter the serial number of the battery unit.

Step 3 – Click "Start".
   - The program validates:
       * Device is connected.
       * All fields are filled (serial, employee, work order, part).
       * The work order is still On‑going.
       * The product has Remaining > 0.
       * The product exists in the `product` table (its parameters are loaded).
   - If validation passes, the test begins.

Step 4 – The test proceeds cell by cell:
   - For each cell (total = cell_count from product table):
       a) The status label says "Cell X/Y - Place battery" and the progress bar for that cell turns orange.
       b) The operator places the battery (or connects the test leads).
       c) The program waits until a valid reading appears (voltage > 0.5 V and resistance > 0.05 Ω, and not the "NO SIGNAL" overflow values).
       d) Once a valid reading is detected, the system starts measuring the hold time. It continuously checks if voltage and resistance stay within the product's limits (from the `product` table: Voltage_Upper_Limit, Voltage_Lower_Limit, Resistance_Upper_Limit, Resistance_Lower_Limit).
       e) The progress bar fills as the hold time approaches the Holding_Duration (also from `product`).
       f) If the reading remains within limits for the full duration, the cell is marked PASS (green bar). The average voltage and average resistance during that hold period are stored.
       g) If at any point the reading goes out of limits, the hold timer resets and the bar returns to orange (waiting).
       h) After a cell passes, the status changes to "Cell X - Remove battery". The operator must remove the battery (or disconnect the leads). The program waits until the reading drops to "no battery" (voltage < 0.5 V and resistance < 0.05 Ω or NO SIGNAL) before proceeding to the next cell.
       i) The next cell starts, and steps a–h repeat until all cells have been tested.

Step 5 – Test completion:
   - After all cells pass, the system calculates overall statistics:
       * For voltage: max, min, mean, range, standard deviation, coefficient of variation.
       * For resistance: same statistics.
   - The final result is PASS only if all cells passed AND all variability metrics (range, SD, CV) are within the product's thresholds (from `product` table: Voltage_Range_Threshold, Voltage_SD_Threshold, Voltage_COV_Threshold, Resistance_Range_Threshold, Resistance_SD_Threshold, Resistance_COV_Threshold). Otherwise, the result is FAIL.
   - The system then:
       * Creates a new record in `battery_unit` with the serial number and links it to the product order (PO_ID).
       * Inserts the test results into `bs_result` (Employee_ID, Unit_ID, Produced_Time, all voltage/resistance statistics).
       * Decrements the Remaining count in `product_order` by 1.
       * Logs the event.
   - The "Remaining" label updates. If Remaining reaches 0, a message informs that the product is completed.

Step 6 – Manual Stop:
   - Clicking "Stop" at any time interrupts the test. The current cell's progress is discarded. The system will try to save whatever data has been collected (but the result will be FAIL). The user is notified of the stop.

Step 7 – Repeat for the next unit (enter new serial number and click Start again).

### HISTORY TAB (View Past Results)
This tab displays all previously saved test results from `result.csv`.

**UI Elements:**
- Table with columns: date, time, part_id, serial_number, employee_id, work_order_id, threshold values, and computed statistics (voltage_range, voltage_sd, voltage_cv, resistance_range, resistance_sd, resistance_cv).
- Refresh button: Reloads the CSV file.

**Workflow:**
Simply open the tab to see the latest results. Use the Refresh button to update the view if new results have been added by other means.

### LOG TAB (Activity Log)
This tab shows a chronological list of all significant events, including application start/stop, connection attempts, button clicks, tab switches, test starts/stops, cell passes, errors, and saves.

**UI Elements:**
- Table with columns: Time, Category, Event, Details.
- Clear button: Deletes all entries from the table and truncates `activity_log.csv` (only the header remains).

**Workflow:**
- Events are added automatically. Use this tab for auditing and troubleshooting.
- The log is persisted in `activity_log.csv` in the application folder.

ADDITIONAL NOTES FOR OPERATORS
------------------------------
- Database connection: The program uses hard‑coded credentials (host=192.168.100.2, port=5432, database=production_db, user=postgres, password=SkSB1660). If your environment differs, you must modify the `db_config` dictionary in `tab_record.py` and rebuild the executable.
- CSV files (`parts.csv`, `work_order.csv`, `result.csv`) are stored in the same folder as the executable. They are used for offline part definitions, work order counts, and historical result storage (for the History tab). The PostgreSQL database is used for employee lists, work order status, product parameters, product orders, battery unit registration, and final test results (`bs_result`).
- The Record tab relies on PostgreSQL for all live production data; the CSV files are only for fallback or legacy support (parts.csv and work_order.csv are still read for the Measurement tab's threshold presets and for the History tab's display).
- Before starting a production run, ensure that the work order exists in the database with Status='On‑going' and that it has at least one product order with Remaining > 0. Also ensure that the employee has `BS_Access=True`.
- The application does not automatically reload work order or product lists during an active test. Changes to the database after the test starts will not affect the current test.
- If a cell fails (goes out of range repeatedly), the operator may need to adjust the battery placement or connections. The test will not progress until the cell passes.
- The "NO SIGNAL" condition (1e20 values) is treated as "no battery" and will cause the system to wait for a valid reading.

--- End of README ---