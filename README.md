# Dewk

Desktop app to pull temperature/humidity logs off a **Fluke / Hart Scientific DewK 1620**
thermo-hygrometer over a serial (USB-to-RS232) link, decode the instrument's proprietary
compressed binary log format, store the readings in SQLite, and view/manage them in a PyQt6 GUI.

## Data flow

```
[DewK 1620]   --serial-->  dewkQuery.py (Query)          dump raw bytes to <timestamp>.loo
                                  |
                                  v
                           dewkDataDecompress.py (DecompressToDB)   verify checksum, read headers
                           dewkInterpreter.py    (Interpreter)      decode data -> readings
                                  |  (uses dewkConstants.py: marker bytes / intervals / options)
                                  v
                           dewkdb.py (DewkDB)             SQLite: Instrument / Sensor /
                                  |                       settings_snapshot / Records
                                  v
                           dewkGUI.py (MainWindow)        PyQt6 window
                                  |
                                  v
                           tableModel.py (TableModel)     renders rows in the table view
```

## Modules

| File | Role |
|------|------|
| `dewkGUI.py` | PyQt6 GUI + app entry point (`python dewkGUI.py`) |
| `dewkQuery.py` | Serial communication with the DewK 1620; dumps `.loo` files; device settings read/write |
| `dewkConstants.py` | Protocol spec: marker bytes, sampling intervals, recording options |
| `dewkDataDecompress.py` | Base class: open dump, checksum, header parsing, base values |
| `dewkInterpreter.py` | Decodes the compressed byte stream into reading series |
| `dewkdb.py` | SQLite schema + insert/query helpers; backup + purge maintenance |
| `dewkMeta.py` | App version, authorship, credits and legal text (About dialog) |
| `dewkFilters.py` | Named out-of-tolerance filter profiles (load/save JSON) |
| `dewkExport.py` | Excel (`.xlsx`) export: current view + blank log form |
| `tableModel.py` | Qt table model for the data view |
| `USBSerialResetter.py` | Optional Windows utility to find/reset a USB serial adapter |

## Menu features

- **File** — Choose database (path is remembered), Back up database (consistent
  SQLite snapshot), Restore (switch to a backup), Export ▸ current view to Excel
  or a blank printable log form.
- **Settings** — Preferences (serial port, units, data retention), Device
  settings (read/change sensor IDs, logging interval, clock on the DewK), Reset
  serial port, Purge old data now.
- **Filters** — Manage named OOT profiles; each profile is also a one-click
  button above the table that flags out-of-tolerance periods and gaps.
- **View** — Known sensors: roster of every sensor with reading counts and
  first/last-seen timestamps.
- **About** — version, author, resources used and legal disclaimer.

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate      # Windows
pip install -r requirements.txt
```

Copy/create a `config.ini` for your machine (it is git-ignored because serial settings differ
per system). Example:

```ini
[default]
port = COM7
baud = 9600
parity = N
biteSize = 8
stopBits = 1
timeOut = 10
xOnOff = 0
rtscts = 0
type = ASCII
error = replace
tempUnit = F        ; F or C — default display unit
dbPath = dewkDefaultDB.db   ; SQLite database file the app uses
purgeDays = 0       ; auto-delete readings older than N days on startup (0 = keep all)
shopId =            ; OOT chart header; blank prints <SHOP_ID>
limitsReference =   ; document the tolerances follow; blank prints <LIMITS_REFERENCE>
```

> The **Preferences** dialog (Settings menu) edits these values from within the
> app — no need to hand-edit `config.ini`.

## Run

```bash
python dewkGUI.py
```

## Status / roadmap

- **Phase 0** — cleanup, consolidation, project hygiene ✅
- **Phase 1** — fix the decode core (`get_base()`, zero-option guard)
- **Phase 2** — map interpreted data into the DB schema (the missing bridge)
- **Phase 3** — harden the serial layer (don't `exit()` on failure, real timeouts)
- **Phase 4** — GUI polish (threaded retrieve, progress bar, remove debug prints)
- **Phase 5** — tests (decode fixture + expected values)
