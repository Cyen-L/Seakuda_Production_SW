AT526B BATTERY TESTER V1.3 - README
=====================================

PROJECT STRUCTURE (DETAILED)
----------------------------
.
├── .gitignore               # Git ignore file (excludes env, __pycache__, dist, build)
├── main.py                  # Application entry point: checks config.ini and the data files,
│                            #   then creates QApplication and MainWindow
├── main_window.py           # Main window: owns the QTabWidget and routes events between tabs
│                            # - Owns the shared OfflineStore (cache sync + upload queue timers)
│                            # - Manages the SerialReaderThread lifecycle
│                            # - Forwards readings to the Measurement and Record tabs, and stops
│                            #   a running test when the device disconnects
│                            # - Logs events (tab switches, database state) to the Log tab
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
│                            # - Vertical progress bars for each cell in the battery pack (14 per row)
│                            # - Manages the entire test flow: cell‑by‑cell, holding time, the
│                            #   per‑cell limits, the cross‑cell range gate, battery removal detection
│                            # - Saves results through OfflineStore (item, bs_result)
├── tab_history.py           # "History" tab: displays past test results read from PostgreSQL
│                            # - Table with columns: date, time, part_id, serial_number, employee_id, work_order_id,
│                            #   voltage_range, resistance_range
│                            # - Refresh button re-runs the query
├── tab_log.py               # "Log" tab: shows the activity log (up to 2000 entries)
│                            # - Reads/writes data/activity_log.csv
│                            # - Clear button to erase all entries (keeps header)
├── offline_store.py         # Offline‑first data layer shared by every tab:
│                            # - Reads from PostgreSQL when reachable, from the cached CSVs otherwise
│                            # - save_test writes one transaction online, or buffers the row in the
│                            #   upload queue offline (a timer flushes it once the database is back)
│                            # - Defines the columns of every cached and queued CSV
├── utils.py                 # Utility functions and constants:
│                            # - Serial parameters (BAUDRATES, BYTESIZES, PARITIES, STOPBITS)
│                            # - Measurement timing (MEASURE_INTERVAL, CHART_DURATION, MAX_POINTS)
│                            # - data_dir() – the folder holding every local CSV file
│                            # - load_db_config() – reads the database settings from config.ini
├── config.ini               # Database settings (host, port, database, user, password).
│                            #   Must be present next to the executable.
├── test_session.py          # Cell-by-cell test state machine, free of Qt and of database
│                            #   access: feed() consumes one reading and returns the actions
│                            #   the Record tab has to carry out. Holds the per-cell limits,
│                            #   the hold timer and the cross-cell range gate.
├── test_offline_store.py    # Offline cache / queue / upload tests (run: python test_offline_store.py)
├── test_test_session.py     # State machine tests (run: python test_test_session.py)
├── README.txt               # This file
├── data/                    # Every local CSV file. The first six must exist before startup,
│                            #   because nothing recreates a missing one:
│                            #   employee.csv     – cached employees (the whole table)
│                            #   product.csv      – which battery each product is built from
│                            #                      (id / battery_model_id only - the limits
│                            #                      ship with the software, see below)
│                            #   work_order.csv   – cached work orders (id / product / status)
│                            #   model.csv        – cached model catalogue, used to check a
│                            #                      scanned battery's prefix
│                            #   item.csv         – upload queue: items not yet in the database
│                            #                      (header work_order_id,serial,registered_by)
│                            #   bs_result.csv    – upload queue: results not yet in the database
│                            #   activity_log.csv – activity log written by the Log tab; created
│                            #                      automatically when the Log tab first writes
│                            # The serial shape and the battery limits are NOT cached: they are
│                            # part of the build (shared/serials.py, shared/data/battery_spec.json).
├── backup/data/             # Snapshot of the data folder. Also the only remaining record of the
│                            #   retired SD / COV thresholds – do not delete.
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
This is the main tab for performing actual battery pack tests. The process is cell‑by‑cell and fully integrated with the PostgreSQL database (employee, work_order, model, item, bs_result; the limits ship with the software).

**UI Elements (Top – Test Information):**
- Serial Number: Enter the unique serial number for the battery unit being tested.
- Employee ID: Dropdown of employees with BS_Access=True and Active=True (fetched from the database).
- Work Order ID: Dropdown of work orders that still accept units (status PENDING or PROCESSING, fetched from the database). Each entry reads `<order> (<part> - <name>)`, e.g. `260005 (901050 - UPS)`, so the product the order builds is visible without a separate Part ID field. The first entry is blank until an order is chosen.
- Current Time: Displays the system time (updates every second).

**UI Elements (Bottom – Test Control):**
- Start button: Begins the test sequence.
- Stop button: Stops an ongoing test.
- Live Readings: Voltage and Resistance displays (same as Measurement tab).
- Big status label: Shows current test phase (e.g., "Cell 1/N - Place battery", "Cell 1 - Holding 2.3s", "Cell 1 - Remove battery"). Afterwards the label settles on "Cell X - Waiting for battery" until a cell is detected.
- Scrollable area with vertical progress bars: One bar per cell in the battery pack. Each bar shows the cell number and its current status (gray = waiting, orange = testing, green = passed).

**Complete Workflow (Step‑by‑Step):**

Step 1 – Ensure the device is connected (green status in Connection tab).

Step 2 – Fill in the test information (top panel):
   - Select an employee from the dropdown.
   - Select an ongoing work order (only orders whose status still accepts units appear). The product the order builds is shown in the dropdown label.
   - Enter the serial number of the battery unit.

Step 3 – Click "Start".
   - The program validates:
       * Device is connected.
       * All fields are filled (serial, employee, work order, part).
       * The serial is **the** battery this work order is built from: digits only, the
         length `shared/serials.py` gives for a battery, leading digits that name a battery
         model, and that model has to be the one the work order's product uses (a UPS
         work order wants the battery inside its BUB, not any battery). The model
         catalogue and which battery each product uses come from `data/model.csv` and
         `data/product.csv`, which the cache refresh keeps current, so this check works
         offline as well. The shape rules are the same code (`shared/serials.py`) the BC
         station scans with, and need no cache at all.
       * The battery model's test parameters can be loaded (the selected work
         order's product holds a battery - directly, or, as with UPS, inside one
         of its sub-assemblies; view model_battery says which - and this build
         carries that battery model in `shared/data/battery_spec.json`).
   - If validation passes, the test begins.

Step 4 – The test proceeds cell by cell:
   - For each cell (total = cell_count from the battery model's spec in shared/data/battery_spec.json):
       a) The status label briefly says "Cell X/Y - Place battery"; the progress bar for that cell starts gray (waiting) and turns orange once a valid reading is being held.
       b) The operator places the battery (or connects the test leads).
       c) The program waits until a valid reading appears (voltage > 0.5 V and resistance > 0.05 Ω, and not the "NO SIGNAL" overflow values).
       d) Once a valid reading is detected, the system starts measuring the hold time. It continuously checks if voltage and resistance stay within the model's limits (from the spec: voltage_upper_limit, voltage_lower_limit, resistance_upper_limit, resistance_lower_limit). On every reading it also checks the spread (max minus min) of the per-cell averages collected so far, counting the cell in progress as one more data point, against voltage_range_threshold and resistance_range_threshold.
       e) The progress bar fills as the hold time approaches the holding_duration (also from the spec).
       f) If the reading remains within limits for the full duration, the cell is marked PASS (green bar). The average voltage and average resistance during that hold period are stored.
       g) If at any point the reading goes out of limits, or the spread exceeds its threshold, the hold timer resets, the samples held so far are discarded, and the bar returns to orange (waiting).
       h) After a cell passes, the status changes to "Cell X - Remove battery". The operator must remove the battery (or disconnect the leads). The program waits until the reading drops to "no battery" (voltage < 0.5 V and resistance < 0.05 Ω or NO SIGNAL) before proceeding to the next cell.
       i) The next cell starts, and steps a–h repeat until all cells have been tested.

Step 5 – Test completion:
   - After all cells pass, the system calculates overall statistics:
       * For voltage: max, min, mean, range.
       * For resistance: same statistics.
   - The final result is PASS only if all cells passed AND the spread of the cell averages is within the battery model's thresholds (from the spec: voltage_range_threshold, resistance_range_threshold). Otherwise, the result is FAIL.
   - Because the spread is gated during the hold (step 4d), a unit whose cell averages drift too far apart can never be completed: the hold timer keeps resetting and no cell will pass. In that case press Stop to discard the unit — nothing is written to the database. Fix the pack (e.g. replace the outlier cell) and start the unit again.
   - The system then:
       * Keeps a local archive copy in `result\` next to the executable: one CSV for this
         test named `<battery_id>-<yyMMddHHmmss>.csv` in the `bs_result` columns, and one
         appended row in `result\summary.csv` (including the PASS/FAIL verdict).
       * Registers the battery as an `item` (serial, model_id, work_order_id).
       * Inserts the test results into `bs_result` (Employee_ID, Battery_ID, Produced_Time, all voltage/resistance statistics).
       * Logs the event.

Step 6 – Manual Stop:
   - Clicking "Stop" (or losing the device connection) at any time discards the test: the current cell's progress is dropped, nothing is written to the database — neither `item` nor `bs_result` — and the unit must be started again from the first cell. The user is notified of the stop.

Step 7 – Repeat for the next unit (enter new serial number and click Start again).

### HISTORY TAB (View Past Results)
This tab displays previously saved test results, queried from the PostgreSQL `bs_result` table.

**UI Elements:**
- Table with columns: date, time, part_id, serial_number, employee_id, work_order_id, threshold values, and computed statistics (voltage_range, resistance_range).
- Refresh button: Re‑runs the query and reloads the table. The query has no row limit, so this tab slows down as `bs_result` grows.

**Workflow:**
Simply open the tab to see the latest results. Use the Refresh button to update the view if new results have been added by other means.

### LOG TAB (Activity Log)
This tab shows a chronological list of all significant events, including application start/stop, connection attempts, button clicks, tab switches, test starts/stops, cell passes, errors, and saves.

**UI Elements:**
- Table with columns: Time, Category, Event, Details.
- Clear button: Deletes all entries from the table and truncates `data/activity_log.csv` (only the header remains).

**Workflow:**
- Events are added automatically. Use this tab for auditing and troubleshooting.
- The log is persisted in `data/activity_log.csv`.

ADDITIONAL NOTES FOR OPERATORS
------------------------------
- Database connection: the settings (host, port, database, user, password) come from `config.ini`,
  which must sit next to the executable. Edit that file if your environment differs – there is no
  need to rebuild the executable. `main.py` refuses to start when `config.ini` is missing or invalid.
- The local CSV files live in the `data` sub‑folder next to the executable: `employee.csv`,
  `product.csv`, `work_order.csv`, `model.csv`, `item.csv`, `bs_result.csv`
  and `activity_log.csv`. The first six are the offline cache and the upload queue; those six
  must already exist before the application starts, because nothing recreates a missing one.
  `activity_log.csv` is created automatically when the Log tab first writes.
- The Record tab uses PostgreSQL for everything: employees, work order status, product parameters,
  battery registration in `item` and the final results in `bs_result`. When the database
  is unreachable the application keeps running: reads fall back to the cached CSVs and every finished
  test is buffered in the upload queue, then uploaded automatically once the connection returns.
- Every finished test is also archived locally in the `result` folder next to the executable,
  whether or not the database takes it: one CSV per test named `<battery_id>-<yyMMddHHmmss>.csv`
  with the `bs_result` columns (the per-cell series packed into one field with `|`), plus
  `result\summary.csv` holding one row per test with `battery_id`, `employee_id`,
  `work_order_id`, `produced_time`, `final_result` (PASS/FAIL), the voltage/resistance
  max/min/mean/range values and `revision_ver`. The archive is never uploaded or deleted.
  If the database took the result but the archive copy could not be written, the operator
  gets an **Archive Failed** warning naming the reason.
- If the database refuses a result for a reason a retry cannot fix (a column that no longer
  exists, a constraint violation, a missing permission), the operator gets a **Save Failed**
  dialog naming the reason, and the Log tab records `Test result save failed`. The result is
  still kept in the upload queue, but it will keep failing until that problem is fixed – unlike
  a network outage, which clears itself.
- Offline queue uploads that fail for a permanent reason are logged once each in the Log tab as
  `Upload rejected`, rather than on every retry.
- Before starting a production run, ensure that the work order exists in the database with status
  PENDING or PROCESSING, and that the employee has `BS_Access=True` and `Active=True`.
- The application does not automatically reload work order or product lists during an active test. Changes to the database after the test starts will not affect the current test.
- If a cell fails (goes out of range repeatedly, or the spread of the cell averages is over its threshold), the operator may need to adjust the battery placement or connections. The test will not progress until the cell passes.
- The "NO SIGNAL" condition (1e20 values) is treated as "no battery" and will cause the system to wait for a valid reading.

--- End of README ---