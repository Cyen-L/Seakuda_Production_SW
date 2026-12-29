# app/events.py
'''Provides a simple event bus implementation for decoupled communication between components in the application'''

import threading

class EventBus:
    """Thread-safe publish/subscribe hub used to decouple UI panels from services."""

    # Define event names as class attributes for consistency
    DEVICE_CONNECTED = "device.connected"
    DEVICE_DISCONNECTED = "device.disconnected"
    PORTS_REFRESHED = "ports.refreshed"
    CONFIG_LOADED = "config.loaded"
    TEST_STARTED = "test.started"
    TEST_STEP_COMPLETED = "test.step_completed"
    TEST_COMPLETED = "test.completed"
    WAIT_STATUS = "wait.status"
    LOG_MESSAGE = "log.message"
    SYSTEM_ERROR = "system.error"
    DEVICE_CONNECTION_CHANGED = "device.connection_changed"
    MCP_STATUS_CHANGED = "mcp.status_changed"
    LOGGED_MESSAGE = "log.logged_message"

    def __init__(self):
        """Create an empty handler registry guarded by a re-entrant lock."""

        # Initalize a handler dictionary to store event names and their corresponding handlers
        self._handlers = {}
        self._lock = threading.RLock()

    def subscribe(self, event_name: str, handler: callable):
        '''Register a event handler for a specific event name'''
        
        # Check if event_name already has handlers
        with self._lock:
            if event_name not in self._handlers:
                
                # Create a new list for event name
                self._handlers[event_name] = []
            
            # Append the handler to the list of handlers for the event name
            self._handlers[event_name].append(handler)

    def emit(self, event_name: str, *args, **kwargs):
        '''Emit an event, calling all registered handlers with the provided arguments'''

        # Loop through all handlers registered for the event name and call them with the provided arguments
        with self._lock:
            handlers = list(self._handlers.get(event_name, []))

        for handler in handlers:
            try:
                handler(*args, **kwargs)
            except Exception as e:
                self._report_handler_error(event_name, e)

    def _report_handler_error(self, event_name: str, error: Exception):
        '''Forward handler failures to the log pipeline instead of swallowing them.

        Log-related events are printed directly to avoid infinite recursion when
        the logging handlers themselves are the ones failing.
        '''
        if event_name in (self.LOG_MESSAGE, self.LOGGED_MESSAGE):
            print(f"Error in handler for event '{event_name}': {error}")
            return

        try:
            self.emit(self.LOG_MESSAGE, f"[EventBus] Handler error for '{event_name}': {error}", "ERROR")
        except Exception:
            print(f"Error in handler for event '{event_name}': {error}")