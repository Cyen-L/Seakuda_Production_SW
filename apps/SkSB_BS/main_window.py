"""Main window for the AT526B battery tester: owns the tabs, the serial reader and the sync timers."""
# Main window for the AT526B Battery Tester application

# Import libraries
from PyQt5.QtWidgets import QMainWindow, QTabWidget
from PyQt5.QtCore import QTimer, pyqtSlot

# Import local modules
from tab_connection import ConnectionTab
from tab_measurement import MeasurementTab
from tab_record import RecordTab
from tab_history import HistoryTab
from tab_log import LogTab
from serial_thread import SerialReaderThread
from offline_store import OfflineStore
from utils import load_db_config

class MainWindow(QMainWindow):
    """
    * Own the application's tabs and route device events to the active views.
    * Individual tabs keep their own UI and state
    * Provides their shared serial connection, distributes incoming measurements, and records application activity in the Log tab.
    """

    # Offline cache refresh and upload-queue retry intervals (milliseconds).
    CACHE_REFRESH_MS = 5 * 60 * 1000
    QUEUE_FLUSH_MS = 60 * 1000

    def __init__(self):
        """Build the tabs, wire their signals and start the cache and upload-queue timers."""

        # Use super() to call the parent class constructor and initialize the QMainWindow
        super().__init__()

        # Set the window title and fixed size for the main application window. The height
        # leaves room for every cell progress bar in the Record tab without scrolling.
        self.setWindowTitle("AT526B Battery Tester V1.3")
        self.setFixedSize(1200, 900)

        # Offline-first data layer, shared by the Record tab and the sync timers.
        self.store = OfflineStore(load_db_config())
        self._db_online = None

        # Prime the local cache/queue files from the database.
        initial_online = self.store.sync_cache()

        # Create a QTabWidget to hold the different tabs of the application
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)

        # Create instances of each tab and add them to the QTabWidget
        self.conn_tab = ConnectionTab()
        self.meas_tab = MeasurementTab()
        self.rec_tab = RecordTab(self.store)
        self.hist_tab = HistoryTab()
        self.log_tab = LogTab()

        # Add the tabs to the QTabWidget with appropriate labels
        self.tabs.addTab(self.conn_tab, "Connection")
        self.tabs.addTab(self.meas_tab, "Measurement")
        self.tabs.addTab(self.rec_tab, "Record")
        self.tabs.addTab(self.hist_tab, "History")
        self.tabs.addTab(self.log_tab, "Log")

        # ConnectionTab requests the serial lifecycle. Its user-facing activity and
        # RecordTab's test events are forwarded to the persistent Log tab.

        # Connect signals from the ConnectionTab to start and stop the serial thread
        self.conn_tab.connect_signal.connect(self.start_serial_thread)
        self.conn_tab.disconnect_signal.connect(self.stop_serial_thread)

        # Connect signals from the ConnectionTab and RecordTab to log events in the LogTab
        self.conn_tab.activity_occurred.connect(lambda event, details: self.log_event("Connection", event, details))
        self.rec_tab.activity_occurred.connect(lambda event, details: self.log_event("Test", event, details))
        self.tabs.currentChanged.connect(self.on_tab_changed)

        # Initialize the serial thread
        self.serial_thread = None

        # Log clicks for buttons that do not already report their own activity.
        self.hist_tab.refresh_btn.clicked.connect(lambda: self.log_event("User action", "Button clicked", "Refresh"))
        self.log_tab.clear_btn.clicked.connect(lambda: self.log_event("User action", "Button clicked", "Clear"))

        # Report the initial database state, then keep the cache and upload queue in sync.
        self._report_db_state(initial_online)
        self.cache_timer = QTimer()
        self.cache_timer.timeout.connect(self.sync_cache)
        self.cache_timer.start(self.CACHE_REFRESH_MS)
        self.queue_timer = QTimer()
        self.queue_timer.timeout.connect(self.flush_queue)
        self.queue_timer.start(self.QUEUE_FLUSH_MS)

        # Log the application start event
        self.log_event("Application", "Started", "AT526B Battery Tester V1.3")

    def log_event(self, category, event, details=""):
        """
        Append a structured event to the Log tab and its CSV-backed history.
        """

        # Add a new event to the Log tab
        self.log_tab.add_entry(category, event, details)

    def sync_cache(self):
        """
        Refresh the offline reference cache (employees / products / work orders) from the database.
        """

        self._report_db_state(self.store.sync_cache())

    def flush_queue(self):
        """
        Upload any locally buffered test results to the database.
        """

        self._report_db_state(self.store.flush_queue())

        # A row the database refuses for a permanent reason stays in the queue and would
        # otherwise keep failing every cycle without anyone noticing.
        for detail in self.store.pop_alerts():
            self.log_event("Database", "Upload rejected", detail)

    def _report_db_state(self, online):
        """
        Log database reachability only when it changes, to avoid flooding the log.
        """

        if online != self._db_online:
            self._db_online = online
            self.log_event(
                "Database",
                "Connected" if online else "Offline",
                "" if online else "Using local cache and upload queue"
            )

    def on_tab_changed(self, index):
        """
        Record user navigation when QTabWidget selects a valid tab index.
        """

        # Only log the event if the index is valid (greater than or equal to 0)
        if index >= 0:
            self.log_event("Navigation", "Tab opened", self.tabs.tabText(index))

    def start_serial_thread(self, params):
        """
        * Create and start a reader using validated connection parameters.
        * Stop any existing reader before starting a new one to avoid conflicts.
        """

        # Check if there is an existing serial thread running
        if self.serial_thread and self.serial_thread.isRunning():

            # Stop the existing serial thread before starting a new one
            self.stop_serial_thread()

        # Log the connection attempt
        self.log_event("Connection", "Opening serial port", f"Port: {params['port']}")

        # Initialize the SerialReaderThread with the provided parameters and connect its signals to the appropriate slots
        self.serial_thread = SerialReaderThread(**params)
        self.serial_thread.data_received.connect(self.on_data_received)
        self.serial_thread.connection_status.connect(self.on_connection_status)
        self.serial_thread.error_occurred.connect(self.on_serial_error)
        self.serial_thread.start()

    def stop_serial_thread(self):
        """
        * Stop the serial reader thread if it is running.
        * Ensures that the thread is properly terminated and resources are released.
        """

        # Check if the serial thread is running
        if self.serial_thread and self.serial_thread.isRunning():

            # Log the disconnection event
            self.log_event("Connection", "Stopping serial reader")

            # Stop the serial thread and wait for it to finish
            self.serial_thread.stop()
            self.serial_thread.wait()
            self.serial_thread = None

    @pyqtSlot(float, float)
    def on_data_received(self, voltage, resistance):
        """
        * Forward the received voltage and resistance data to the appropriate tabs for processing and display.
        * This method is called when the SerialReaderThread emits the data_received signal.
        """

        # Forward the live readings to the views that display them.
        self.meas_tab.update_data(voltage, resistance)
        self.rec_tab.update_data(voltage, resistance)

    @pyqtSlot(bool, str)
    def on_connection_status(self, connected, message):
        """
        * Synchronize connection state and the explanatory device message.
        * Tabs use this notification to reset their displays or stop an in-progress test when the device disconnects.
        """

        # Retrieve the connection status and message
        event = "Connected" if connected else "Disconnected"

        # Log the connection status event in the Log tab
        self.log_event("Connection", event, message)

        # Forward the connection status to ConnectionTab, MeasurementTab, and RecordTab for processing and display
        self.conn_tab.on_connection_status(connected, message)
        self.meas_tab.update_status(connected, message)
        self.rec_tab.update_status(connected, message)

    @pyqtSlot(str)
    def on_serial_error(self, error_message):
        """
        * Log a reader failure before presenting the existing error dialog.
        * The ConnectionTab's error dialog is displayed to the operator, while the Log tab records the event.
        """

        # Log the serial reader error event in the Log tab
        self.log_event("Error", "Serial reader error", error_message)

        # Forward the error message to ConnectionTab for displaying the error dialog
        self.conn_tab.on_error(error_message)

    def closeEvent(self, event):
        """
        * Record shutdown and safely stop the serial thread before exiting.
        * This method is called when the user attempts to close the main window.
        """

        # Log the application closing event in the Log tab
        self.log_event("Application", "Closing")

        # Stop the serial thread if it is running before closing the application
        self.stop_serial_thread()

        # Accept the close event to allow the application to close
        event.accept()