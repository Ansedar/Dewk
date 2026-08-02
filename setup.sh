#!/usr/bin/env bash
# Set up this project on a fresh Linux/macOS machine.
#
#   ./setup.sh            install runtime dependencies and verify
#   ./setup.sh --dev      also install the build extras (PyInstaller)
#   ./setup.sh --skip-tests
#
# Creates .venv next to this script, installs the pinned dependencies, seeds a
# config.ini if there isn't one, and runs the test suite to prove the
# environment works. Safe to re-run: an existing .venv is reused.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$root"

dev=0
skip_tests=0
for arg in "$@"; do
    case "$arg" in
        --dev) dev=1 ;;
        --skip-tests) skip_tests=1 ;;
        *) echo "Unknown option: $arg" >&2; exit 2 ;;
    esac
done

venv="$root/.venv"
python="$venv/bin/python"

if [ ! -x "$python" ]; then
    echo "Creating virtual environment in .venv ..."
    # Prefer a specific modern interpreter; fall back to plain python3.
    for candidate in python3.14 python3.13 python3.12 python3.11 python3; do
        if command -v "$candidate" >/dev/null 2>&1; then
            "$candidate" -m venv "$venv"
            break
        fi
    done
    [ -x "$python" ] || { echo "Could not create the virtual environment at $venv" >&2; exit 1; }
else
    echo "Reusing the existing .venv"
fi

version="$("$python" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
echo "Interpreter: $python (Python $version)"
"$python" - <<'PY'
import sys
if sys.version_info < (3, 11):
    sys.exit(f"Python 3.11 or newer is required; this venv is "
             f"{sys.version_info.major}.{sys.version_info.minor}.")
PY

echo "Installing dependencies ..."
"$python" -m pip install --upgrade pip
if [ "$dev" -eq 1 ]; then
    "$python" -m pip install -r requirements-dev.txt
else
    "$python" -m pip install -r requirements.txt
fi

if [ ! -f config.ini ] && [ -f config.example.ini ]; then
    cp config.example.ini config.ini
    echo "Created config.ini from config.example.ini - set the serial port before retrieving."
fi

if [ "$skip_tests" -eq 0 ]; then
    echo "Verifying the environment ..."
    "$python" tests/run_all.py
fi

cat <<EOF

Done. Run the app with:
    .venv/bin/python dewkGUI.py

On Linux the serial port is a device node (/dev/ttyUSB0, /dev/ttyACM0) rather
than COM7, and your user needs to be in the 'dialout' group to open it:
    sudo usermod -aG dialout "\$USER"     # log out and back in afterwards
EOF
