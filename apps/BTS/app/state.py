# app/state.py
'''Centralized state management for the application, sharing connection status, configuration, and test run information across components'''

# Import libraries
from dataclasses import dataclass, field
import threading
from typing import Dict, List, Optional

# Import domain models
from domain.test_step import TestStep
from domain.test_run import TestRun
from domain.limit import Limit


@dataclass
class ConnectionState:
    '''Manage port connections, including available ports and connected devices'''
    
    # Store available serial ports and connected devices
    available_ports: Dict[str, dict] = field(default_factory=dict)
    connected_devices: Dict[str, dict] = field(default_factory=dict)

@dataclass
class ConfigState:
    '''Manage test configurations, including test steps and limits'''
    
    # Store test steps and limits for each configuration, and track the currently active configuration
    test_steps: List[TestStep] = field(default_factory=list)
    limits: Dict[str, Limit] = field(default_factory=dict)
    current_config_name: Optional[str] = None

@dataclass
class RunState:
    '''Manage the state of test runs, including active status, current test run information, progress, and abort flag'''
    
    # Store the active status of a test run, current test run information, progress percentage, and an abort flag to signal stopping the test run
    active: bool = False
    current_run: Optional[TestRun] = None
    progress: int = 0
    abort_flag: bool = False
    debug: bool = False
    debug_start_step: int = 1

@dataclass
class AppState:
    '''Centralized application state, combining connection, configuration, and run states'''
    
    # Store the connection state, configuration state, and run state in a single AppState for easy access across the application
    connection: ConnectionState = field(default_factory=ConnectionState)
    config: ConfigState = field(default_factory=ConfigState)
    run: RunState = field(default_factory=RunState)
    _lock: threading.RLock = field(default_factory=threading.RLock, init=False, repr=False)

    def locked(self):
        '''Return the shared re-entrant lock guarding application state.'''
        return self._lock

    def start_run(self, test_run: Optional[TestRun] = None):
        """Mark a test run as active, attach the run object and reset progress/abort state."""
        with self._lock:
            self.run.active = True
            self.run.current_run = test_run
            self.run.progress = 0
            self.run.abort_flag = False

    def set_run_debug(self, debug: bool, start_step: int = 1):
        '''Enable/disable debug mode and set the first step it pauses at.'''
        with self._lock:
            self.run.debug = debug
            self.run.debug_start_step = max(1, int(start_step))

    def request_run_abort(self):
        """Signal the running test to stop at its next checkpoint."""
        with self._lock:
            self.run.abort_flag = True

    def should_abort_run(self) -> bool:
        """Return True once an abort has been requested for the current run."""
        with self._lock:
            return self.run.abort_flag

    def increment_run_progress(self, completed_steps: int, total_steps: int) -> float:
        """Update and return run progress as a percentage clamped to 100."""
        with self._lock:
            if total_steps <= 0:
                self.run.progress = 100
            else:
                self.run.progress = min(100.0, completed_steps / total_steps * 100)
            return self.run.progress

    def get_run_progress(self) -> float:
        """Return the current run progress percentage."""
        with self._lock:
            return self.run.progress

    def is_run_active(self) -> bool:
        """Return True while a test run is in progress."""
        with self._lock:
            return self.run.active

    def finish_run(self):
        """Clear the active flag and detach the finished run object."""
        with self._lock:
            self.run.active = False
            self.run.current_run = None

    def set_config(self, test_steps: List[TestStep], limits: Dict[str, Limit], config_name: str):
        """Store the active configuration's steps, limits and config name."""
        with self._lock:
            self.config.test_steps = list(test_steps)
            self.config.limits = dict(limits)
            self.config.current_config_name = config_name

    def get_config_snapshot(self) -> tuple[Optional[str], List[TestStep], Dict[str, Limit]]:
        """Return a copy of (config name, steps, limits) safe to iterate outside the lock."""
        with self._lock:
            return (
                self.config.current_config_name,
                list(self.config.test_steps),
                dict(self.config.limits),
            )

    def get_limits_copy(self) -> Dict[str, Limit]:
        """Return a shallow copy of the active named limits."""
        with self._lock:
            return dict(self.config.limits)

    def get_connection_snapshot(self) -> tuple[Dict[str, dict], Dict[str, dict]]:
        """Return shallow copies of (available ports, connected devices)."""
        with self._lock:
            return dict(self.connection.available_ports), dict(self.connection.connected_devices)

    def get_connected_devices_snapshot(self) -> Dict[str, dict]:
        """Return a shallow copy of the currently connected devices."""
        with self._lock:
            return dict(self.connection.connected_devices)

    def set_available_ports(self, ports_info: Dict[str, dict]):
        """Set the available ports in the connection state, replacing any existing port information."""

        # Set the available ports in the connection state with thread-safe access
        with self._lock:
            self.connection.available_ports = dict(ports_info)

    def get_available_port_info(self, port: str) -> Optional[dict]:
        """Return the stored descriptor for an available port, or None when it is not free."""
        with self._lock:
            info = self.connection.available_ports.get(port)
            return dict(info) if info else None

    def connect_device_state(self, device_slot: str, port: Optional[str], info: Optional[dict] = None, params: Optional[dict] = None) -> Optional[dict]:
        """Move a port from available_ports to connected_devices under the given device slot.

        Returns None when a port is supplied but is no longer listed as available,
        signalling a racing refresh or double-connect.
        """
        with self._lock:
            if port is not None:
                port_info = self.connection.available_ports.pop(port, None)
                if port_info is None:
                    return None
                if info is None:
                    info = port_info
            else:
                info = info or {}
            device_info = {"port": port, "info": info, "params": params or {}}
            self.connection.connected_devices[device_slot] = device_info
            return device_info

    def disconnect_device_state(self, device_slot: str) -> Optional[dict]:
        """Remove a connected device and return its port to the available port list."""
        with self._lock:
            disconnected_device = self.connection.connected_devices.pop(device_slot, None)
            if disconnected_device is None:
                return None
            port = disconnected_device["port"]
            if port is not None:
                self.connection.available_ports[port] = disconnected_device["info"]
            return disconnected_device