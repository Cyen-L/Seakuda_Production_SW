# ./app/services/mcp_service.py
'''Initialize MCP2221 and manage I2C communication with the MCP2221 device.'''

# import libraries
import EasyMCP2221
from EasyMCP2221 import NotAckError
import time
import threading
from typing import Iterable

# Import modules
from app.events import EventBus
from app.services import expression_evaluator as expr

class MCPService:
    """Own the MCP2221 handle, its background reconnect monitor and cached I2C slave handles."""
    CONNECT_RETRIES = 3
    CONNECT_COOLDOWN_SEC = 3.0
    AUTO_RECONNECT_INTERVAL_SEC = 3.0
    TARGET_ADDRESSES = (0x55, 0x08)

    def __init__(self, state, event_bus):
        """Create an idle MCP service (nothing is opened until enable() is called)."""
        self.state = state
        self.event_bus = event_bus
        self.mcp = None
        self.mcp_slaves = {}
        self._connect_failed_popup_shown = False
        self._next_connect_attempt_at = 0.0
        self._cooldown_skip_logged = False
        self._connect_lock = threading.RLock()
        self._auto_reconnect_stop = threading.Event()
        self._auto_reconnect_thread = None
        self._enabled = False
        self._status = "Disconnected"
        self._i2c_speed = 100000
        self._reg_bytes = 1
        self._target_presence = {address: False for address in self.TARGET_ADDRESSES}

    def is_enabled(self) -> bool:
        """Return True once the service has been enabled (monitor allowed to run)."""
        with self._connect_lock:
            return self._enabled

    def is_connected(self) -> bool:
        """Return True when enabled and an MCP2221 handle is currently open."""
        with self._connect_lock:
            return self._enabled and self.mcp is not None

    def get_status(self) -> str:
        """Return the UI-facing connection status string (Disconnected/Scanning/Connected)."""
        with self._connect_lock:
            return self._status

    def get_target_presence(self) -> dict[int, bool]:
        """Return a copy of the last probe result per known I2C target address."""
        with self._connect_lock:
            return dict(self._target_presence)

    def check_connection(self, unit: int) -> bool:
        """Check whether the I2C target at 'unit' is present (connected).

        Creates a fresh I2C_Slave with force=False; a missing target raises
        RuntimeError('No device found at address ...') which is treated as not
        connected.
        """
        if not self._ensure_connected():
            return False
        try:
            with self._connect_lock:
                if not self._enabled or self.mcp is None:
                    return False
                self.mcp.I2C_Slave(unit, reg_bytes=1)
            return True
        except Exception:
            return False

    def set_gpio(self, pin: str, function: str, value=None):
        """Configure an MCP2221 GPIO pin function and write (output) or read (input).

        Returns:
            - GPIO_OUT: True on success, False on failure.
            - GPIO_IN: the read value (0/1) or None on failure.
            - other functions: True on success, False on failure.
        """
        pin_index = {"gp0": 0, "gp1": 1, "gp2": 2, "gp3": 3}.get(pin)
        if pin_index is None:
            raise ValueError(f"Invalid GPIO pin: {pin}")
        if not self._ensure_connected():
            return None
        try:
            with self._connect_lock:
                if not self._enabled or self.mcp is None:
                    return None
                self.mcp.set_pin_function(**{pin: function})
                if function == "GPIO_OUT":
                    if value is not None:
                        self.mcp.GPIO_write(**{pin: bool(value)})
                    return True
                if function == "GPIO_IN":
                    readback = self.mcp.GPIO_read()
                    return readback[pin_index]
                return True
        except Exception as e:
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[MCPService] GPIO failed: pin={pin}, function={function}, error={e}", "ERROR")
            return None

    def _set_status(self, status: str):
        """Update the status string and emit MCP_STATUS_CHANGED only on an actual change."""
        with self._connect_lock:
            if self._status == status:
                return
            self._status = status
        self.event_bus.emit(EventBus.MCP_STATUS_CHANGED, status)

    def enable(self, interval_sec: float = AUTO_RECONNECT_INTERVAL_SEC, i2c_speed: int = 100000, reg_bytes: int = 1) -> bool:
        """Enable MCP detection and start its background connection monitor."""
        with self._connect_lock:
            self._enabled = True
            self._i2c_speed = int(i2c_speed)
            self._reg_bytes = int(reg_bytes)
            existing = self._auto_reconnect_thread
            if existing and existing.is_alive():
                return False

            self._auto_reconnect_stop.clear()
            worker = threading.Thread(
                target=self._monitor_connection,
                args=(interval_sec,),
                name="MCPMonitor",
                daemon=True,
            )
            self._auto_reconnect_thread = worker

        self._set_status("Scanning")
        worker.start()
        self.event_bus.emit(
            EventBus.LOG_MESSAGE,
            f"[MCPService] Monitoring enabled: interval={interval_sec:.1f}s",
            "INFO",
        )
        return True

    def disable(self):
        """Stop MCP detection and close any active MCP2221 connection."""
        with self._connect_lock:
            was_enabled = self._enabled
            self._enabled = False
            self._auto_reconnect_stop.set()
            worker = self._auto_reconnect_thread

        if worker and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=1.0)

        with self._connect_lock:
            if self._auto_reconnect_thread is worker:
                self._auto_reconnect_thread = None
            self._reset_connection()
            self._target_presence = {address: False for address in self.TARGET_ADDRESSES}

        self._set_status("Disconnected")
        if was_enabled:
            self.event_bus.emit(EventBus.LOG_MESSAGE, "[MCPService] Monitoring disabled", "INFO")

    def connect(self, force: bool = False):
        '''Connect to the MCP2221 device.'''
        with self._connect_lock:
            if not self._enabled:
                return False
            if self.mcp is not None:
                return True

            now = time.monotonic()
            if not force and self.mcp is None and now < self._next_connect_attempt_at:
                if not self._cooldown_skip_logged:
                    remaining = self._next_connect_attempt_at - now
                    self.event_bus.emit(
                        EventBus.LOG_MESSAGE,
                        f"[MCPService] Connect skipped: reason=cooldown, remaining={remaining:.1f}s",
                        "WARNING"
                    )
                    self._cooldown_skip_logged = True
                return False

            self._cooldown_skip_logged = False
            self.mcp = None
            self.mcp_slaves.clear()
            last_error = None
            for attempt in range(1, self.CONNECT_RETRIES + 1):
                try:
                    self.mcp = EasyMCP2221.Device()
                    self.mcp.I2C_speed(self._i2c_speed)
                    self._connect_failed_popup_shown = False
                    self._next_connect_attempt_at = 0.0
                    self.event_bus.emit(EventBus.LOG_MESSAGE, "[MCPService] Connect completed: chip=MCP2221", "INFO")
                    return True
                except Exception as e:
                    last_error = e
                    self.mcp = None
                    self.event_bus.emit(EventBus.LOG_MESSAGE, f"[MCPService] Connect retry: attempt={attempt}, error={e}", "WARNING")
                    if attempt < self.CONNECT_RETRIES:
                        time.sleep(0.2 * attempt)

            self._next_connect_attempt_at = time.monotonic() + self.CONNECT_COOLDOWN_SEC
            show_popup = not self._connect_failed_popup_shown
            self._connect_failed_popup_shown = True
            self.event_bus.emit(
                EventBus.LOG_MESSAGE,
                f"[MCPService] Connect failed: retries={self.CONNECT_RETRIES}, error={last_error}",
                "ERROR",
                popup=show_popup,
            )
            return False

    def start_auto_reconnect(self, interval_sec: float = AUTO_RECONNECT_INTERVAL_SEC):
        """Backward-compatible alias for enabling MCP background monitoring."""
        return self.enable(interval_sec)

    def _monitor_connection(self, interval_sec: float):
        """Background loop: keep the MCP2221 connected and probe targets between test runs.

        Skips hardware I/O while a test run is active so the monitor does not
        contend with steps using the same bus.
        """
        try:
            while not self._auto_reconnect_stop.is_set():
                if not self.is_enabled():
                    break

                is_run_active = getattr(self.state, "is_run_active", None)
                if callable(is_run_active) and is_run_active():
                    if self._auto_reconnect_stop.wait(interval_sec):
                        break
                    continue

                if not self.is_connected():
                    self._set_status("Scanning")
                    self.connect(force=True)

                if self.is_connected():
                    if self._verify_connection():
                        self._set_status("Connected")
                        self._probe_targets()
                    else:
                        self._set_status("Scanning")

                if self._auto_reconnect_stop.wait(interval_sec):
                    break
        finally:
            with self._connect_lock:
                if self._auto_reconnect_thread is threading.current_thread():
                    self._auto_reconnect_thread = None

    def _verify_connection(self) -> bool:
        """Check that the MCP2221 HID handle is still responsive."""
        with self._connect_lock:
            if not self._enabled or self.mcp is None:
                return False

            try:
                self.mcp.I2C_speed(self._i2c_speed)
            except Exception as exc:
                self.event_bus.emit(
                    EventBus.LOG_MESSAGE,
                    f"[MCPService] Connection check failed: error={exc}",
                    "WARNING",
                )
                self._reset_connection()
                return False

        return True

    def _probe_targets(self):
        """Probe the known I2C targets without changing MCP connection status."""
        with self._connect_lock:
            if not self._enabled or self.mcp is None:
                return

            presence = {}
            for address in self.TARGET_ADDRESSES:
                try:
                    self.mcp.I2C_read(address, size=1)
                    presence[address] = True
                except Exception:
                    presence[address] = False

            changed = presence != self._target_presence
            self._target_presence = presence

        if changed:
            targets = ", ".join(
                f"0x{address:02X}={'present' if present else 'missing'}"
                for address, present in presence.items()
            )
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[MCPService] I2C targets: {targets}", "INFO")

    def _ensure_connected(self) -> bool:
        """Return True if the chip is open, trying one (cooldown-respecting) connect if not."""
        if not self.is_enabled():
            return False
        return self.is_connected() or self.connect(force=False)

    def _reset_connection(self):
        """Reset active MCP handles after runtime I/O failure without stopping auto reconnect."""
        self.close_all_slaves()
        if self.mcp:
            close_fn = getattr(self.mcp, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass
            self.mcp = None

    def reset_connection(self):
        """Public reset hook for callers that need MCP handle reinitialization."""
        with self._connect_lock:
            self._reset_connection()
            enabled = self._enabled
        if enabled:
            self._set_status("Scanning")

    def _get_or_create_slave(self, unit: int, reg_bytes: int = 1, reg_byteorder: str = "little"):
        """Return a cached slave configured for the requested register address format."""
        reg_bytes = int(reg_bytes)
        if reg_bytes <= 0:
            raise ValueError("reg_bytes must be greater than zero")

        reg_byteorder = str(reg_byteorder).lower()
        if reg_byteorder not in ("little", "big"):
            raise ValueError(f"Unsupported register byte order: {reg_byteorder}")

        key = (int(unit), reg_bytes, reg_byteorder)
        slave = self.mcp_slaves.get(key)
        if slave is not None:
            return slave

        slave = self.mcp.I2C_Slave(unit, force=True, reg_bytes=reg_bytes, reg_byteorder=reg_byteorder)
        self.mcp_slaves[key] = slave

        # force=True skips the constructor's presence check so a run can start
        # with only the MCP2221 present; still log a hint when the target is missing.
        try:
            present = slave.is_present()
        except Exception:
            present = False
        if not present:
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"No device found at address 0x{unit:02X}", "WARNING")

        self.event_bus.emit(
            EventBus.LOG_MESSAGE,
            f"[MCPService] Slave created: addr=0x{unit:02X}, reg_bytes={reg_bytes}, reg_byte_order={reg_byteorder}",
            "INFO"
        )
        return slave

    def prepare_slaves_from_steps(self, steps: Iterable):
        """Pre-create MCP slaves from step Device column values like MCP:0x05."""
        if not self._ensure_connected():
            self.event_bus.emit(EventBus.LOG_MESSAGE, "[MCPService] Slave preload skipped: reason=not_connected", "ERROR")
            return False

        addresses = set()
        for step in steps or []:
            device_name = getattr(step, "device", "")
            addr = expr.parse_mcp_device_address(device_name)
            if addr is not None:
                addresses.add(addr)

        for addr in sorted(addresses):
            try:
                self._get_or_create_slave(addr)
            except Exception as e:
                self.event_bus.emit(
                    EventBus.LOG_MESSAGE,
                    f"[MCPService] Slave preload failed: addr=0x{addr:02X}, error={e}",
                    "ERROR"
                )
                self._reset_connection()
                return False

        if addresses:
            self.event_bus.emit(
                EventBus.LOG_MESSAGE,
                f"[MCPService] Slave preload completed: count={len(addresses)}",
                "INFO"
            )
        return True

    def close_all_slaves(self):
        """Close and clear all cached MCP slave handles."""
        with self._connect_lock:
            for unit, slave in list(self.mcp_slaves.items()):
                try:
                    close_fn = getattr(slave, "close", None)
                    if callable(close_fn):
                        close_fn()
                except Exception:
                    pass
                finally:
                    self.mcp_slaves.pop(unit, None)

        self.event_bus.emit(EventBus.LOG_MESSAGE, "[MCPService] Slave cache cleared", "INFO")

    def read_register(self, unit, register, length, reg_bytes=None, byte_order='little') -> int:
        """Read an unsigned raw value using the requested register address format."""
        if reg_bytes is None:
            reg_bytes = self._reg_bytes
        if not self._ensure_connected():
            return None
        try:
            with self._connect_lock:
                if not self._enabled or self.mcp is None:
                    return None
                slave = self._get_or_create_slave(unit, reg_bytes)
                data = slave.read_register(register, length)
            return int.from_bytes(data, byteorder=byte_order, signed=False)
        except Exception as e:
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[MCPService] Read failed: unit={unit}, register={register}, length={length}, error={e}", "ERROR")
            self._reset_connection()
            return None

    def write_register(self, unit, register, data, reg_bytes=None, byte_order='little') -> bool:
        """Write a byte value using the requested register address format."""
        if reg_bytes is None:
            reg_bytes = self._reg_bytes
        if not self._ensure_connected():
            self.event_bus.emit(EventBus.LOG_MESSAGE, "[MCPService] Write rejected: reason=not_connected", "ERROR")
            return False
        try:
            if not isinstance(data, int) or not 0 <= data <= 0xFF:
                raise ValueError(f"MCP write data must be a byte (0-255), got {data!r}")
            with self._connect_lock:
                if not self._enabled or self.mcp is None:
                    return False
                slave = self._get_or_create_slave(unit, reg_bytes)
                slave.write_register(register, data)
            return True
        except Exception as e:
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[MCPService] Write failed: unit={unit}, register={register}, error={e}", "ERROR")
            self._reset_connection()
            return False

    def write_subcommand(self, unit, subcommand) -> bool:
        """Write a 16-bit subcommand to 0x3E (low byte) and 0x3F (high byte) in a
        single I2C transaction so the target treats them as one subcommand."""
        if not self._ensure_connected():
            self.event_bus.emit(EventBus.LOG_MESSAGE, "[MCPService] Write rejected: reason=not_connected", "ERROR")
            return False
        if not isinstance(subcommand, int) or not 0 <= subcommand <= 0xFFFF:
            raise ValueError(f"MCP subcommand must be 0-0xFFFF, got {subcommand!r}")
        low = subcommand & 0xFF
        high = (subcommand >> 8) & 0xFF
        try:
            with self._connect_lock:
                if not self._enabled or self.mcp is None:
                    return False
                slave = self._get_or_create_slave(unit)
                slave.write_register(0x3E, bytes([low, high]))
            return True
        except Exception as e:
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[MCPService] Subcommand write failed: unit={unit}, subcommand=0x{subcommand:04X}, error={e}", "ERROR")
            self._reset_connection()
            return False

    def read_bytes(self, unit, register, length, reg_bytes=1):
        """Read raw bytes; None when the chip does not acknowledge.

        A chip that is writing its flash NACKs its own registers for a while, so a
        refused read is reported to the caller (which polls) instead of tearing the
        MCP2221 handle down and reconnecting.
        """
        if not self._ensure_connected():
            return None
        try:
            with self._connect_lock:
                if not self._enabled or self.mcp is None:
                    return None
                slave = self._get_or_create_slave(unit, reg_bytes)
                return bytes(slave.read_register(register, length))
        except Exception as e:
            if 'not ack' in str(e).lower() or 'nack' in type(e).__name__.lower():
                return None
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[MCPService] Read failed: unit={unit}, register={register}, length={length}, error={e}", "ERROR")
            self._reset_connection()
            return None

    def write_bytes(self, unit, register, data) -> bool:
        """Write register + data in one transaction; False when the chip refuses it."""
        if not self._ensure_connected():
            self.event_bus.emit(EventBus.LOG_MESSAGE, "[MCPService] Write rejected: reason=not_connected", "ERROR")
            return False
        payload = bytes(data)
        if not payload:
            raise ValueError("MCP write needs at least one data byte")
        try:
            with self._connect_lock:
                if not self._enabled or self.mcp is None:
                    return False
                slave = self._get_or_create_slave(unit)
                slave.write_register(register, payload)
            return True
        except Exception as e:
            if 'not ack' in str(e).lower() or 'nack' in type(e).__name__.lower():
                return False
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[MCPService] Write failed: unit={unit}, register={register}, error={e}", "ERROR")
            self._reset_connection()
            return False

    def write_register_with_fallback(self, unit, register, data, fallback_unit=0x0B) -> bool:
        """Write a byte, retrying once at fallback_unit on NotAckError (BQ34110 ROM)."""
        if not self._ensure_connected():
            self.event_bus.emit(EventBus.LOG_MESSAGE, "[MCPService] Write rejected: reason=not_connected", "ERROR")
            return False
        if not isinstance(data, int) or not 0 <= data <= 0xFF:
            raise ValueError(f"MCP write data must be a byte (0-255), got {data!r}")
        for addr in (unit, fallback_unit):
            try:
                with self._connect_lock:
                    if not self._enabled or self.mcp is None:
                        return False
                    slave = self._get_or_create_slave(addr)
                    slave.write_register(register, data)
                return True
            except NotAckError:
                continue
        return False

    def read_register_with_fallback(self, unit, register, length, fallback_unit=0x0B):
        """Read bytes, retrying once at fallback_unit on NotAckError (BQ34110 ROM)."""
        if not self._ensure_connected():
            return None
        for addr in (unit, fallback_unit):
            try:
                with self._connect_lock:
                    if not self._enabled or self.mcp is None:
                        return None
                    slave = self._get_or_create_slave(addr)
                    data = slave.read_register(register, length)
                return int.from_bytes(data, byteorder='little', signed=False)
            except NotAckError:
                continue
        return None

    def get_adapter(self):
        '''Return an adapter object that provides a unified interface for I2C communication, abstracting away the MCP2221 specifics.'''
        return self
    
    def shutdown(self):
        '''Shutdown the MCP2221 device.'''
        self.disable()
        self.event_bus.emit(EventBus.LOG_MESSAGE, "[MCPService] Connection closed", "INFO")
    

    