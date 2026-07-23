"""Event analysis over decoded DewK readings.

Pure functions (no Qt, no DB) so they are easy to test. The input is the list
of reading rows produced by DewkDB.get_readings() / get_all_data_lines(), whose
column order is DewkDB.READING_COLUMNS:

    (reading_ts, instrument, channel, nickname, serial, temperature, humidity,
     interval)

detect_events() turns those readings into a list of report-ready events that
tell a technician *when* conditions were unsuitable for work:

    - "Temp OOT" / "Humidity OOT": a contiguous run of readings outside the
      technician-entered tolerance band.
    - "Gap": a jump between consecutive timestamps larger than the sensor's own
      cadence -- i.e. missing readings, which also covers periods when the
      sensor was unplugged (those no-sensor blocks are dropped at import time).
"""
from datetime import datetime

# Indices into a reading row (see module docstring / DewkDB.READING_COLUMNS).
TS, INSTRUMENT, CHANNEL, NICKNAME, SERIAL, TEMPERATURE, HUMIDITY, INTERVAL = range(8)

# Column order of the rows produced by events_to_rows(), for the GUI table.
EVENT_COLUMNS = (
    "Sensor ID", "Serial", "Ch", "Event", "Start", "End", "Duration", "Detail",
)

# OOT reason codes for the deviation-chart report (match dewkXLSXFormatter).
REASON_HIGH_TEMP = "HIGH_TEMP"
REASON_LOW_TEMP = "LOW_TEMP"
REASON_HIGH_HUM = "HIGH_HUM"
REASON_LOW_HUM = "LOW_HUM"

# Column order of the rows produced by oot_readings() / the export report.
OOT_COLUMNS = ("Serial", "Date", "Time", "Temperature", "Humidity", "Reason")

_TS_FORMAT = "%Y-%m-%d %H:%M:%S"


def c_to_f(celsius):
    """Convert degrees Celsius to Fahrenheit."""
    return celsius * 9 / 5 + 32


def f_to_c(fahrenheit):
    """Convert degrees Fahrenheit to Celsius."""
    return (fahrenheit - 32) * 5 / 9


def _parse_ts(value):
    if isinstance(value, datetime):
        return value
    return datetime.strptime(value, _TS_FORMAT)


def _format_duration(seconds):
    seconds = int(round(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {secs:02d}s"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def _group_by_sensor(rows):
    """Group rows by (serial, channel), each group sorted by timestamp."""
    groups = {}
    for row in rows:
        groups.setdefault((row[SERIAL], row[CHANNEL]), []).append(row)
    for group in groups.values():
        group.sort(key=lambda r: _parse_ts(r[TS]))
    return groups


def _threshold_runs(group, value_index, low, high, event_type, unit, display=None):
    """Find contiguous runs of readings whose value is outside [low, high].

    Comparisons always use the stored value/limits (temperature in °C). `display`
    optionally converts value + limits for the human-readable detail string only.
    """
    events = []
    run = None  # (start_row, end_row, worst_value)
    for row in group:
        value = row[value_index]
        oot = value is not None and (value < low or value > high)
        if oot:
            if run is None:
                run = [row, row, value]
            else:
                run[1] = row
                # Track the reading that strayed furthest from the band.
                center = (low + high) / 2
                if abs(value - center) > abs(run[2] - center):
                    run[2] = value
        elif run is not None:
            events.append(_make_threshold_event(run, event_type, low, high, unit, display))
            run = None
    if run is not None:
        events.append(_make_threshold_event(run, event_type, low, high, unit, display))
    return events


def _make_threshold_event(run, event_type, low, high, unit, display=None):
    start_row, end_row, worst = run
    start, end = _parse_ts(start_row[TS]), _parse_ts(end_row[TS])
    if display is not None:
        worst, low, high = display(worst), display(low), display(high)
    return {
        "nickname": start_row[NICKNAME],
        "serial": start_row[SERIAL],
        "channel": start_row[CHANNEL],
        "instrument": start_row[INSTRUMENT],
        "type": event_type,
        "start": start,
        "end": end,
        "duration_s": (end - start).total_seconds(),
        "detail": f"worst {worst:.2f}{unit} (limit {low:g}–{high:g}{unit})",
    }


def _gap_events(group, gap_factor):
    """Flag jumps between consecutive timestamps larger than the *configured*
    cadence at that time.

    The expected spacing is the interval stored with the readings, so a
    legitimate interval change (e.g. 5 min -> 15 min) is NOT reported as a gap.
    At a transition between two intervals the coarser of the two governs, so the
    boundary reading isn't mistaken for a missing one.
    """
    if len(group) < 2:
        return []
    times = [_parse_ts(r[TS]) for r in group]

    events = []
    for i in range(1, len(group)):
        before, after = group[i - 1], group[i]
        delta = (times[i] - times[i - 1]).total_seconds()
        # Expected cadence across this pair; fall back if an interval is missing.
        intervals = [v for v in (before[INTERVAL], after[INTERVAL]) if v]
        expected = max(intervals) if intervals else delta
        if expected <= 0 or delta <= expected * gap_factor:
            continue
        missing = max(int(round(delta / expected)) - 1, 1)
        events.append({
            "nickname": before[NICKNAME],
            "serial": before[SERIAL],
            "channel": before[CHANNEL],
            "instrument": before[INSTRUMENT],
            "type": "Gap",
            "start": times[i - 1],
            "end": times[i],
            "duration_s": delta,
            "detail": f"~{missing} reading(s) missing (expected every {_format_duration(expected)})",
        })
    return events


def detect_events(rows, temp_limits=None, hum_limits=None, gap_factor=1.5,
                  detect_gaps=True, temp_unit="C"):
    """Return report-ready events for the given readings.

    rows        : reading rows in DewkDB.READING_COLUMNS order.
    temp_limits : (low, high) to flag temperature OOT, or None to skip. These are
                  interpreted in `temp_unit` (readings are stored in °C).
    hum_limits  : (low, high) to flag humidity OOT, or None to skip.
    gap_factor  : a gap is flagged when a timestamp jump exceeds
                  gap_factor x the sensor's configured cadence.
    detect_gaps : set False to skip gap detection.
    temp_unit   : "C" or "F" -- the unit temp_limits are given in and that
                  temperature events are reported in.

    Events are returned sorted by start time, then sensor serial.
    """
    if temp_unit == "F":
        temp_unit_label = "°F"
        temp_display = c_to_f
        temp_c_limits = ((f_to_c(temp_limits[0]), f_to_c(temp_limits[1]))
                         if temp_limits is not None else None)
    else:
        temp_unit_label = "°C"
        temp_display = None
        temp_c_limits = temp_limits

    events = []
    for group in _group_by_sensor(rows).values():
        if temp_c_limits is not None:
            events += _threshold_runs(group, TEMPERATURE, temp_c_limits[0],
                                      temp_c_limits[1], "Temp OOT",
                                      temp_unit_label, temp_display)
        if hum_limits is not None:
            events += _threshold_runs(group, HUMIDITY, hum_limits[0],
                                      hum_limits[1], "Humidity OOT", "%")
        if detect_gaps:
            events += _gap_events(group, gap_factor)

    events.sort(key=lambda e: (e["start"], e["serial"]))
    return events


def events_to_rows(events):
    """Flatten event dicts into rows matching EVENT_COLUMNS for the table view."""
    rows = []
    for e in events:
        rows.append([
            e["nickname"],
            e["serial"],
            e["channel"],
            e["type"],
            e["start"].strftime(_TS_FORMAT),
            e["end"].strftime(_TS_FORMAT),
            _format_duration(e["duration_s"]),
            e["detail"],
        ])
    return rows


def oot_readings(rows, temp_limits=None, hum_limits=None, temp_unit="C"):
    """Return one report row per reading that is out of tolerance.

    Unlike detect_events (which groups OOT readings into contiguous runs), this
    lists every offending reading individually -- the form SHOP <SHOP_ID>'s deviation
    chart expects (see dewkXLSXFormatter.getOOTRows).

    rows        : reading rows in DewkDB.READING_COLUMNS order.
    temp_limits : (low, high) temperature tolerance in `temp_unit`, or None to
                  skip temperature checks.
    hum_limits  : (low, high) humidity tolerance in %, or None to skip.
    temp_unit   : "C" or "F" -- the unit temp_limits are given in and that the
                  reported temperature values are shown in (readings are stored
                  in °C).

    Each returned row is a dict:
        {serial, date, time, temperature, humidity, reasons}
    with temperature in temp_unit, humidity in %, and reasons a list of
    HIGH_TEMP / LOW_TEMP / HIGH_HUM / LOW_HUM. Rows are sorted by
    (serial, timestamp).
    """
    to_display = c_to_f if temp_unit == "F" else (lambda c: c)

    out = []
    for row in sorted(rows, key=lambda r: (r[SERIAL], _parse_ts(r[TS]))):
        temp = to_display(row[TEMPERATURE]) if row[TEMPERATURE] is not None else None
        hum = row[HUMIDITY]

        reasons = []
        if temp_limits is not None and temp is not None:
            if temp > temp_limits[1]:
                reasons.append(REASON_HIGH_TEMP)
            elif temp < temp_limits[0]:
                reasons.append(REASON_LOW_TEMP)
        if hum_limits is not None and hum is not None:
            if hum > hum_limits[1]:
                reasons.append(REASON_HIGH_HUM)
            elif hum < hum_limits[0]:
                reasons.append(REASON_LOW_HUM)

        if not reasons:
            continue

        ts = _parse_ts(row[TS])
        out.append({
            "serial": row[SERIAL],
            "date": ts.strftime("%Y-%m-%d"),
            "time": ts.strftime("%H:%M:%S"),
            "temperature": temp,
            "humidity": hum,
            "reasons": reasons,
        })
    return out
