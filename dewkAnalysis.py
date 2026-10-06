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
      cadence -- i.e. missing readings.
    - "No sensor": a contiguous run of readings the DewK logged while nothing
      was plugged into that channel. The instrument records a constant sentinel
      (e.g. 1.27 C / 12.7 %) in that case; those rows are kept at import time
      (DewkDB.store_blocks) precisely so an unplugged period can be reported as
      itself instead of surfacing later as an unexplained gap.
"""
from datetime import datetime

# Indices into a reading row (see module docstring / DewkDB.READING_COLUMNS).
TS, INSTRUMENT, CHANNEL, NICKNAME, SERIAL, TEMPERATURE, HUMIDITY, INTERVAL = range(8)

# Event type names (also the values rules in dewkCauses match on).
EVENT_TEMP_OOT = "Temp OOT"
EVENT_HUM_OOT = "Humidity OOT"
EVENT_GAP = "Gap"
EVENT_NO_SENSOR = "No sensor"
EVENT_TEMP_HUM_OOT = "Temp & Humidity OOT"

# Compact display labels for the Event column / report (T, H, H&T).
_EVENT_DISPLAY = {
    EVENT_TEMP_OOT: "T",
    EVENT_HUM_OOT: "H",
    EVENT_TEMP_HUM_OOT: "H&T",
    EVENT_GAP: "Gap",
    EVENT_NO_SENSOR: "No sensor",
}

# Column order of the rows produced by events_to_rows(), for the GUI table.
EVENT_COLUMNS = (
    "Sensor ID", "Serial", "Ch", "Event", "Start", "End", "Duration", "Cause",
    "Detail",
)

# OOT reason codes for the deviation-chart report (match dewkXLSXFormatter).
REASON_HIGH_TEMP = "HIGH_TEMP"
REASON_LOW_TEMP = "LOW_TEMP"
REASON_HIGH_HUM = "HIGH_HUM"
REASON_LOW_HUM = "LOW_HUM"

# Column order of the rows produced by oot_readings() / the export report.
OOT_COLUMNS = ("Serial", "Date", "Time", "Temperature", "Humidity", "Reason")

def _oot_label(reasons):
    """Compact T / H / H&T label for a row's OOT reason codes."""
    has_temp = any(r in (REASON_HIGH_TEMP, REASON_LOW_TEMP) for r in reasons)
    has_hum = any(r in (REASON_HIGH_HUM, REASON_LOW_HUM) for r in reasons)
    if has_temp and has_hum:
        return "H&T"
    if has_temp:
        return "T"
    if has_hum:
        return "H"
    return ""


def _merge_oot_events(events):
    """Merge overlapping Temp OOT and Humidity OOT events for the same sensor.

    When both temperature and humidity are out of tolerance at the same time,
    produce a single combined event (displayed "H&T") instead of two
    overlapping rows. Non-OOT events (gaps, no-sensor) pass through unchanged.
    Used only for the events *report*; the internal event list (cause
    management, AI annotation) keeps the original separate events.
    """
    temp_events = [e for e in events if e["type"] == EVENT_TEMP_OOT]
    hum_events = [e for e in events if e["type"] == EVENT_HUM_OOT]
    others = [e for e in events if e["type"] not in (EVENT_TEMP_OOT, EVENT_HUM_OOT)]

    if not temp_events or not hum_events:
        return list(events)  # nothing to merge

    merged = []
    used_hum = set()

    for te in temp_events:
        key = (te["serial"], te["channel"])
        best_i = None
        best_he = None
        for i, he in enumerate(hum_events):
            if i in used_hum:
                continue
            if (he["serial"], he["channel"]) != key:
                continue
            # Overlap check: [start, end] windows intersect
            if max(te["start"], he["start"]) <= min(te["end"], he["end"]):
                best_i = i
                best_he = he
                break

        if best_i is not None:
            used_hum.add(best_i)
            start = min(te["start"], best_he["start"])
            end = max(te["end"], best_he["end"])
            merged.append({
                "nickname": te["nickname"],
                "serial": te["serial"],
                "channel": te["channel"],
                "instrument": te["instrument"],
                "type": EVENT_TEMP_HUM_OOT,
                "direction": None,
                "start": start,
                "end": end,
                "duration_s": (end - start).total_seconds(),
                "detail": f"{te['detail']} | {best_he['detail']}",
                "cause": te.get("cause") or best_he.get("cause") or "",
                "cause_source": te.get("cause_source") or best_he.get("cause_source"),
            })
        else:
            merged.append(te)

    # Add unmatched humidity events
    for i, he in enumerate(hum_events):
        if i not in used_hum:
            merged.append(he)

    all_events = merged + others
    all_events.sort(key=lambda e: (e["start"], e["serial"]))
    return all_events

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


def is_disconnected(row):
    """True if this reading was logged with no sensor attached to the channel.

    Such rows are stored with a blank sensor serial (see DewkDB.store_blocks);
    their temperature/humidity are the instrument's constant sentinel, not a
    measurement, so they must never be compared against a tolerance band.
    """
    return not str(row[SERIAL] or "").strip()


def _expected_interval(before, after, fallback):
    """Cadence governing the spacing between two consecutive readings.

    The coarser of the two configured intervals wins, so a legitimate interval
    change (5 min -> 15 min) doesn't make the boundary reading look missing.
    """
    intervals = [v for v in (before[INTERVAL], after[INTERVAL]) if v]
    return max(intervals) if intervals else fallback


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
    # Which side of the band the worst reading fell on, before any unit
    # conversion (the comparison and the label must agree). Cause rules key off
    # this, so it is set on every event -- None where the idea doesn't apply.
    direction = "high" if worst > high else "low"
    if display is not None:
        worst, low, high = display(worst), display(low), display(high)
    return {
        "nickname": start_row[NICKNAME],
        "serial": start_row[SERIAL],
        "channel": start_row[CHANNEL],
        "instrument": start_row[INSTRUMENT],
        "type": event_type,
        "direction": direction,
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
        expected = _expected_interval(before, after, delta)
        if expected <= 0 or delta <= expected * gap_factor:
            continue
        missing = max(int(round(delta / expected)) - 1, 1)
        events.append({
            "nickname": before[NICKNAME],
            "serial": before[SERIAL],
            "channel": before[CHANNEL],
            "instrument": before[INSTRUMENT],
            "type": EVENT_GAP,
            "direction": None,
            "start": times[i - 1],
            "end": times[i],
            "duration_s": delta,
            "detail": f"~{missing} reading(s) missing (expected every {_format_duration(expected)})",
        })
    return events


def _no_sensor_events(group, gap_factor):
    """Collapse a disconnected channel's readings into contiguous runs.

    Every row in `group` was logged with nothing plugged into the channel. A run
    ends wherever the readings stop arriving at the configured cadence, so an
    unplug/replug/unplug sequence reports as two events rather than one long one.
    """
    if not group:
        return []
    times = [_parse_ts(r[TS]) for r in group]

    events = []
    run_start = 0
    for i in range(1, len(group) + 1):
        at_end = i == len(group)
        if not at_end:
            expected = _expected_interval(group[i - 1], group[i],
                                          (times[i] - times[i - 1]).total_seconds())
            contiguous = (expected <= 0
                          or (times[i] - times[i - 1]).total_seconds() <= expected * gap_factor)
            if contiguous:
                continue
        first, last = group[run_start], group[i - 1]
        start, end = times[run_start], times[i - 1]
        events.append({
            "nickname": first[NICKNAME],
            "serial": first[SERIAL],
            "channel": first[CHANNEL],
            "instrument": first[INSTRUMENT],
            "type": EVENT_NO_SENSOR,
            "direction": None,
            "start": start,
            "end": end,
            "duration_s": (end - start).total_seconds(),
            "detail": f"{i - run_start} reading(s) logged with no sensor attached",
        })
        run_start = i
    return events


def detect_events(rows, temp_limits=None, hum_limits=None, gap_factor=1.5,
                  detect_gaps=True, temp_unit="C", detect_no_sensor=True):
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
    detect_no_sensor : set False to ignore readings logged with no sensor
                  attached instead of reporting them as "No sensor" events.

    Readings from a disconnected channel hold the instrument's sentinel value,
    not a measurement, so they are never compared against a tolerance band.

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
        if is_disconnected(group[0]):
            # Sentinel readings, not measurements: report the disconnection
            # itself and skip every tolerance/gap check for this group.
            if detect_no_sensor:
                events += _no_sensor_events(group, gap_factor)
            continue
        if temp_c_limits is not None:
            events += _threshold_runs(group, TEMPERATURE, temp_c_limits[0],
                                      temp_c_limits[1], EVENT_TEMP_OOT,
                                      temp_unit_label, temp_display)
        if hum_limits is not None:
            events += _threshold_runs(group, HUMIDITY, hum_limits[0],
                                      hum_limits[1], EVENT_HUM_OOT, "%")
        if detect_gaps:
            events += _gap_events(group, gap_factor)

    events.sort(key=lambda e: (e["start"], e["serial"]))
    return events


def oot_runs(rows, temp_limits=None, hum_limits=None, temp_unit="C"):
    """Contiguous out-of-tolerance runs per sensor, temperature and humidity merged.

    A run starts at the first reading outside either band and ends at the
    first reading back inside both (the "end" reading). This backs the
    compact table view: one row per OOT condition instead of one per reading.

    temp_limits are in `temp_unit`; readings are stored in °C. Disconnected
    channels are skipped (their values are sentinels, not measurements).

    Each run is a dict: instrument, serial, channel, start, end (timestamps),
    first_temp / first_hum (the out-of-band values at the start, else None),
    end_temp / end_hum (the values that came back in, for the parameters that
    were out, else None), ended (False if still OOT at the end of the data),
    temp_oot / hum_oot, avg_temp / avg_hum (over the OOT readings, °C / %),
    and rows (indices into `rows`). Sorted by start, then serial.
    """
    if temp_limits is not None and temp_unit == "F":
        temp_limits = (f_to_c(temp_limits[0]), f_to_c(temp_limits[1]))
    if temp_limits is None and hum_limits is None:
        return []

    def out(value, limits):
        return (limits is not None and value is not None
                and not limits[0] <= value <= limits[1])

    groups = {}
    for i, row in enumerate(rows):
        if not is_disconnected(row):
            groups.setdefault((row[SERIAL], row[CHANNEL]), []).append(i)

    runs = []
    for indices in groups.values():
        indices.sort(key=lambda i: str(rows[i][TS]))
        run = None
        for i in indices:
            row = rows[i]
            t_out = out(row[TEMPERATURE], temp_limits)
            h_out = out(row[HUMIDITY], hum_limits)
            if t_out or h_out:
                if run is None:
                    run = {
                        "instrument": row[INSTRUMENT], "serial": row[SERIAL],
                        "channel": row[CHANNEL], "start": row[TS],
                        "first_temp": row[TEMPERATURE] if t_out else None,
                        "first_hum": row[HUMIDITY] if h_out else None,
                        "temp_oot": False, "hum_oot": False, "rows": [],
                    }
                run["temp_oot"] |= t_out
                run["hum_oot"] |= h_out
                run["rows"].append(i)
            elif run is not None:
                runs.append(_close_oot_run(run, rows, row))
                run = None
        if run is not None:
            runs.append(_close_oot_run(run, rows, None))
    runs.sort(key=lambda r: (str(r["start"]), str(r["serial"])))
    return runs


def _close_oot_run(run, rows, end_row):
    members = [rows[i] for i in run["rows"]]
    run["ended"] = end_row is not None
    run["end"] = end_row[TS] if end_row is not None else members[-1][TS]
    run["end_temp"] = (end_row[TEMPERATURE]
                       if end_row is not None and run["temp_oot"] else None)
    run["end_hum"] = (end_row[HUMIDITY]
                      if end_row is not None and run["hum_oot"] else None)
    temps = [r[TEMPERATURE] for r in members if r[TEMPERATURE] is not None]
    hums = [r[HUMIDITY] for r in members if r[HUMIDITY] is not None]
    run["avg_temp"] = sum(temps) / len(temps) if temps else None
    run["avg_hum"] = sum(hums) / len(hums) if hums else None
    return run


def events_to_rows(events):
    """Flatten event dicts into rows matching EVENT_COLUMNS for the report.

    Overlapping Temp OOT and Humidity OOT events are merged into a single
    "H&T" row; standalone events show "T" or "H". Gaps and no-sensor events
    keep their labels. "Cause" is whatever dewkCauses.annotate() attributed,
    blank when nothing has explained it yet.
    """
    events = _merge_oot_events(events)
    rows = []
    for e in events:
        rows.append([
            e["nickname"],
            e["serial"],
            e["channel"],
            _EVENT_DISPLAY.get(e["type"], e["type"]),
            e["start"].strftime(_TS_FORMAT),
            e["end"].strftime(_TS_FORMAT),
            _format_duration(e["duration_s"]),
            e.get("cause") or "",
            e["detail"],
        ])
    return rows

def events_sort_keys(events):
    """Sortable values parallel to events_to_rows(), for the table's sort role.

    Only the columns whose display text doesn't sort correctly need real values:
    Duration reads "1h 02m 03s", and Start/End sort better as datetimes than as
    strings. The rest reuse their displayed text.
    """
    keys = []
    for e in events:
        keys.append([
            e["nickname"],
            e["serial"],
            e["channel"],
            e["type"],
            e["start"],
            e["end"],
            e["duration_s"],
            e.get("cause") or "",
            e["detail"],
        ])
    return keys


def oot_readings(rows, temp_limits=None, hum_limits=None, temp_unit="C", report_column=SERIAL):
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

    Readings logged with no sensor attached are skipped: their values are the
    instrument's sentinel, and reporting them would fill the deviation chart
    with excursions that never physically happened.

    Each returned row is a dict:
        {serial, date, time, temperature, humidity, reasons}
    with temperature in temp_unit, humidity in %, and reasons a list of
    HIGH_TEMP / LOW_TEMP / HIGH_HUM / LOW_HUM. Rows are sorted by
    (serial, timestamp).
    """
    to_display = c_to_f if temp_unit == "F" else (lambda c: c)

    out = []
    for row in sorted(rows, key=lambda r: (str(r[report_column]), _parse_ts(r[TS]))):
        if is_disconnected(row):
            continue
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
            "serial": row[report_column],
            "date": ts.strftime("%Y-%m-%d"),
            "time": ts.strftime("%H:%M:%S"),
            "temperature": temp,
            "humidity": hum,
            "reasons": reasons,
        })
    return out
