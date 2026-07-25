# 📋 Project Roadmap & Platform Task List

This document tracks system-specific tasks, platform compatibility adjustments, and feature implementations for **Windows** and **Linux** environments.

---

## 🏷️ Importance Levels

- 🔴 **Essential**: Critical for functionality. Covers breaking bugs, platform incompatibility, and features required to run the core program.
- 🟡 **Important**: Enhancements and features that significantly improve usability, platform abstraction, and workflow efficiency.
- 🟢 **Optional**: Non-critical improvements, aesthetic updates, driver optimizations, or low-risk enhancements.

---

## 🐧 Linux Operating System Tasks

### 🔴 Essential
- [ ] **Replace `wmi` dependency in `USBSerialResetter.py`**
  - **Context**: `wmi` is Windows-exclusive and causes crash/import errors on Linux.
  - **Action**: Refactor USB device query logic using `pyusb` directly or reading from `/sys/bus/usb/devices/` under a `sys.platform != "win32"` guard.
- [ ] **Configure `libusb` setup & USB device permissions (`udev`)**
  - **Context**: `pyusb` requires `libusb` installed and non-root permissions for USB hardware access.
  - **Action**: Add setup documentation for installing `libusb-1.0-0` and create standard `udev` rule guidelines (e.g., in `/etc/udev/rules.d/`) to grant non-root device access.

### 🟡 Important
- [ ] **Implement dynamic port discovery with `serial.tools.list_ports`**
  - **Context**: Linux uses device nodes (`/dev/ttyUSB0`, `/dev/ttyACM0`) instead of `COM` ports.
  - **Action**: Integrate `serial.tools.list_ports.comports()` into the PyQt6 GUI dropdown to dynamically detect available ports and present clean human-readable labels.

### 🟢 Optional
- [ ] **USB adapter latency & driver optimization**
  - **Context**: Default serial buffer latency settings on Linux can occasionally introduce tiny delays.
  - **Action**: Document or script tuning of FTDI/USB-serial latency timers via `/sys/bus/usb-serial/devices/ttyUSB*/latency_timer` (e.g., lowering from 16ms to 1ms).

---

## 🪟 Windows Operating System Tasks

### 🔴 Essential
- [ ] **Guarded `wmi` import & OS-specific execution**
  - **Context**: Codebase must remain cross-platform without breaking on non-Windows machines.
  - **Action**: Ensure `wmi` import and calls in `USBSerialResetter.py` are strictly enclosed in `if sys.platform == "win32":` blocks.

### 🟡 Important
- [ ] **Implement dynamic port discovery with `serial.tools.list_ports`**
  - **Context**: Users shouldn't need to manually check Device Manager for `COM` port numbers.
  - **Action**: Use `serial.tools.list_ports.comports()` to query `COM1`, `COM3`, etc., alongside Windows device descriptions in the PyQt6 port selector.

### 🟢 Optional
- [ ] **USB adapter driver optimization**
  - **Context**: Advanced settings in Device Manager can optimize high-frequency serial polling.
  - **Action**: Add optional documentation on adjusting Advanced COM Port properties (e.g. FTDI Latency Timer down to 1ms).

---

## 🔄 Cross-Platform & UI Tasks

### 🟡 Important
- [ ] **Serial communication wrapper & error handling**
  - **Context**: Platform differences shouldn't leak into core business logic.
  - **Action**: Encapsulate `pyserial` connection logic into a unified service class handling connection dropouts gracefully across OS boundaries.

### 🟢 Optional
- [ ] **PyQt6 UI styling & theme consistency**
  - **Context**: Native Qt widget appearance varies across desktop environments (Windows vs. GNOME/KDE).
  - **Action**: Apply QSS stylesheets to maintain visual consistency across all operating systems.
