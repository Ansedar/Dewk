"""Application metadata: version, authorship, credits and legal text.

Single source of truth for the About dialog and the main window title so the
version and author details are defined in exactly one place. Kept free of Qt and
any project imports so it can be read from anywhere (GUI, tests, packaging).

Edit AUTHOR / ORG / CONTACT / COPYRIGHT_YEAR to match your deployment.
"""

APP_NAME = "The Dewk's Data Base Manager"

# Semantic version (MAJOR.MINOR.PATCH). Bump on each release.
__version__ = "1.0.0"

# --- Authorship (edit to taste) --------------------------------------------
AUTHOR = "Ansedar"
ORG = ""                       # organization / lab name, if any
CONTACT = "Ansedar331@gmail.com"
COPYRIGHT_YEAR = "2026"


def window_title():
    """Title for the main window, e.g. 'The Dewk's Data Base Manager 1.0.0'."""
    return f"{APP_NAME} {__version__}"


def copyright_line():
    holder = ORG or AUTHOR
    return f"© {COPYRIGHT_YEAR} {holder}".strip()


# --- Third-party resources used --------------------------------------------
# (name, what it is, license) — surfaced in About so the usage policy is
# accurate about what the program is built on.
CREDITS = [
    ("Python", "Language runtime", "PSF License"),
    ("PyQt6", "Qt 6 GUI bindings (Riverbank)", "GPL v3 / commercial"),
    ("pyserial", "RS-232 serial communication", "BSD-3-Clause"),
    ("openpyxl", "Excel (.xlsx) read/write", "MIT"),
    ("SQLite", "Embedded database engine", "Public domain"),
]

# --- Usage policy & legal disclaimer ---------------------------------------
# Plain text (with simple line breaks) so it renders cleanly in a read-only
# text area and copies to the clipboard intact.
USAGE_POLICY = (
    "Intended use\n"
    "This application is an internal tool for calibration-lab technicians to "
    "retrieve, store and review temperature/humidity logs from a Fluke / Hart "
    "Scientific DewK 1620 thermo-hygrometer. It is not a substitute for a "
    "calibrated, controlled measurement process: verify critical readings "
    "against the instrument itself before relying on them for compliance or "
    "certification.\n\n"
    "Data handling\n"
    "Readings are stored locally in a SQLite database. Backups, exports and the "
    "data-retention (purge) setting are the operator's responsibility. Purging "
    "old data is permanent — back up first."
)

DISCLAIMER = (
    "This software is provided \"as is\", without warranty of any kind, express "
    "or implied, including but not limited to the warranties of merchantability, "
    "fitness for a particular purpose and non-infringement. In no event shall "
    "the author be liable for any claim, damages or other liability arising from "
    "the use of this software or the data it produces.\n\n"
    "\"DewK\", \"Fluke\" and \"Hart Scientific\" are trademarks of their "
    "respective owners. This is an independent tool and is not affiliated with, "
    "endorsed by, or supported by those companies."
)


def credits_text():
    """CREDITS formatted as aligned 'name — description (license)' lines."""
    return "\n".join(f"• {name} — {desc} ({lic})" for name, desc, lic in CREDITS)
