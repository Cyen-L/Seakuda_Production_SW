SEAKUDA POLARITY CHECKER V1.0 - README
========================================

PROJECT STRUCTURE (DETAILED)
----------------------------
.
├── activity_log.csv        # CSV log file containing all activity records (auto-generated on first run)
├── config.ini              # Database connection settings (auto-generated with default values; modify as needed)
├── config.py               # Module to load configuration from config.ini
├── database.py             # Handles PostgreSQL connections and queries:
│                           # - get_connection() – creates a DB connection
│                           # - fetch_active_employees() – returns employees with PC_Access=True
│                           # - check_unit_exists(serial) – verifies serial in battery_unit table
│                           # - check_unit_passed(serial) – checks if serial already has a Pass record
│                           # - save_pass_result(emp_id, serial, time) – inserts a Pass record
├── logger.py               # ActivityLogger class for writing entries to activity_log.csv
├── main.py                 # Application entry point:
│                           # - Tests database connectivity on startup
│                           # - Launches the main GUI window
├── main_window.py          # Main window with QTabWidget containing Run and Log tabs
├── tab_run.py              # "Run" tab – the primary operation interface:
│                           # - Serial number input, employee dropdown, timestamp display
│                           # - PASS and FAIL buttons
│                           # - Camera preview placeholder
├── tab_log.py              # "Log" tab – displays the activity log in a table:
│                           # - Auto-refreshes when new entries are added
│                           # - Clear button to erase all logs (CSV truncated)
└── README.md               # This documentation file

USAGE INSTRUCTIONS (UI OPERATION)
---------------------------------
This application is provided as a standalone executable (.exe) file. No installation or Python environment is required – simply double‑click the .exe to launch the program.

The main window contains two tabs: "Run" and "Log".

### RUN TAB (Inspection Interface)
This is the primary screen where operators perform the polarity check.

**UI Elements:**
1. Serial Number – text input field for the battery unit's serial number.
2. Employee – dropdown list populated with employees who have PC_Access = True. Click the dropdown to refresh the list from the database.
3. Timestamp – read‑only field showing the current date and time (updated every second).
4. Camera Preview – a placeholder frame (reserved for future camera integration); currently shows a static label.
5. PASS Button – large green button to record a successful polarity check.
6. FAIL Button – large red button (currently has no function; reserved for future use).

**Complete Workflow (Step‑by‑Step):**

Step 1 – Launch the application
   - Double‑click the .exe file.
   - The program automatically tests the connection to the PostgreSQL database.
   - If the connection fails, an error dialog appears and the program exits. Otherwise, the main window opens.

Step 2 – Select an employee
   - Click the "Employee" dropdown to load the list of authorized employees.
   - The list is retrieved from the database (PC_Access = True) and sorted alphabetically by name.
   - Choose the employee performing the check.

Step 3 – Enter the serial number
   - Type or scan the battery unit's serial number into the "Serial Number" field.
   - Ensure the serial is exactly as stored in the database (case‑sensitive).

Step 4 – Perform the check (PASS)
   - Click the green "PASS" button.
   - The program performs the following validations automatically:
       a) Checks that the serial number is not empty.
       b) Verifies that the serial exists in the "battery_unit" table.
          - If not found, a warning appears and the action is logged as "Unit not found".
       c) Checks whether this serial already has a Pass record in "pc_result".
          - If it has already passed, a message is shown and the action is logged as "Already passed".
   - If all validations pass:
       - The current time is captured.
       - A new record is inserted into "pc_result" with:
           - Employee_ID (from selected employee)
           - Unit_ID (the serial)
           - Check_Time (current timestamp)
           - Result = 'Pass'
           - Image_Path = 'N/A' (fixed placeholder)
       - A success message appears, the serial input field is cleared, and the event is logged as "Pass saved".

Step 5 – Handle failures (FAIL)
   - The red "FAIL" button is intentionally inactive. It does not perform any action or logging. This is by design – only successful PASS checks are recorded.

Step 6 – Review the log
   - Switch to the "Log" tab to view all recorded activities.
   - The table displays the most recent 2000 entries (older entries are truncated).
   - Entries include timestamps, categories (e.g., Application, User action, Pass saved, Error), event descriptions, and details.
   - Use the "Clear" button to delete all log entries (both from the table and the CSV file). The header row remains.

Step 7 – Close the application
   - Click the window's close button (X).
   - An "Application Closing" entry is automatically added to the log before the program exits.

ADDITIONAL NOTES FOR OPERATORS
------------------------------
- The database connection settings are stored in "config.ini" (located in the same folder as the .exe). If connection parameters change, edit this file manually (host, port, dbname, user, password).
- The log file "activity_log.csv" is also saved in the application folder. It can be opened with any text editor or spreadsheet software for external review.
- The employee list is refreshed every time you click the dropdown, so newly added employees with PC_Access become available immediately.
- The "Timestamp" field is for operator reference only; it is not automatically used by the system (the system records its own time when saving a PASS record).

--- End of README ---