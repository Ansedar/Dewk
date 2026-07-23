"""Recover a wedged Windows COM port without physically replugging it.

The DewK talks over a USB-serial adapter (a CH340 on the shop's cable). When
that adapter's driver faults, Windows returns PermissionError 13 / error 31
("A device attached to the system is not functioning") and the port can't be
opened again until the device is *re-enumerated* -- normally done by unplugging
and replugging the USB cable.

This module does that re-enumeration in software via ``pnputil /restart-device``,
which restarts the PnP device (the exact software equivalent of the replug).
That operation requires administrator rights, so the reset is launched elevated
through ``Start-Process -Verb RunAs`` and Windows shows a single UAC prompt.
"""
import subprocess
import sys

# Hide the transient PowerShell console window (0 on non-Windows so imports work).
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class SerialResetError(Exception):
    """Raised when the port could not be reset (device missing, UAC declined...)."""


def _run_powershell(script, timeout):
    """Run a PowerShell snippet non-elevated and return the CompletedProcess."""
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive",
         "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True, text=True, timeout=timeout, creationflags=_NO_WINDOW,
    )


def find_instance_id(port):
    """Return the PnP InstanceId backing a COM port, or None if not found.

    Read-only; needs no elevation. Matches on the device friendly name, which
    Windows formats as e.g. "USB-SERIAL CH340 (COM12)".
    """
    safe_port = port.replace("'", "''")  # PowerShell single-quote escaping
    script = (
        "$ErrorActionPreference='SilentlyContinue';"
        "Get-PnpDevice -Class Ports | "
        f"Where-Object {{ $_.FriendlyName -like '*({safe_port})*' }} | "
        "Select-Object -First 1 -ExpandProperty InstanceId"
    )
    try:
        proc = _run_powershell(script, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        raise SerialResetError(f"Could not query devices for {port}: {e}")
    return (proc.stdout or "").strip() or None


def reset_port(port, timeout=120):
    """Re-enumerate the USB-serial device behind ``port`` (software replug).

    Shows a Windows UAC prompt (needs admin). Returns a human-readable success
    message; raises SerialResetError on any failure (device missing, UAC
    declined, pnputil error, or a non-Windows platform).
    """
    if sys.platform != "win32":
        raise SerialResetError("Serial port reset is only supported on Windows.")

    instance_id = find_instance_id(port)
    if not instance_id:
        raise SerialResetError(
            f"Couldn't find a device for {port}. Check that the adapter is "
            f"plugged in and that {port} is the right port. (Even a faulted "
            f"adapter normally still appears in Device Manager.)"
        )

    # Launch pnputil elevated. -Verb RunAs triggers UAC; -Wait -PassThru lets us
    # read the child's exit code. -RedirectStandardOutput can't be combined with
    # -Verb RunAs, so we go by exit code only. If the user declines UAC,
    # Start-Process throws and we map that to ERROR_CANCELLED (1223).
    safe_id = instance_id.replace("'", "''")
    launcher = (
        f"$id = '{safe_id}';"
        "try {"
        "  $p = Start-Process -FilePath 'pnputil.exe' -Verb RunAs -Wait -PassThru "
        "       -WindowStyle Hidden -ArgumentList '/restart-device', $id;"
        "  exit $p.ExitCode"
        "} catch { exit 1223 }"
    )
    try:
        proc = _run_powershell(launcher, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise SerialResetError(
            "Timed out waiting for the reset. If a Windows admin prompt is open, "
            "answer it and try again."
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise SerialResetError(f"Could not run the reset for {port}: {e}")

    code = proc.returncode
    if code in (0, 3010):  # 0 = ok, 3010 = success but a reboot is suggested
        return (
            f"Reset {port} ({instance_id}).\n\n"
            "Give it a few seconds to come back, then use Test connection "
            "or Retrieve again."
        )
    if code == 1223:  # ERROR_CANCELLED -- UAC declined
        raise SerialResetError(
            "The reset needs administrator approval, but the Windows prompt was "
            "cancelled. Try again and choose Yes."
        )
    raise SerialResetError(
        f"Resetting {port} failed (pnputil exit code {code}). You may need to "
        f"unplug and replug the adapter manually."
    )


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "COM12"
    print(f"Instance for {target}: {find_instance_id(target)}")
