"""Attribute a real-world reason to each out-of-tolerance period or data gap.

dewkAnalysis says *what* happened and *when* ("Temp OOT, 10:00-10:25, worst
29.9 C"). This module says *why*, which is what the deviation-chart paperwork
actually asks for. Three sources, in decreasing order of authority:

    manual       a technician typed it. Nothing overrides a human.
    correlation  derived from the data itself. Currently: a gap that overlaps a
                 "No sensor" run on the same instrument channel was a sensor
                 being unplugged, not the logger failing.
    ai           an answer pasted back from an external AI assistant.
    rule         a CauseRule from cause_rules.json matched.

Rules are deliberately dumb and declarative -- a list of conditions on one
event -- so a technician can read, reorder and edit them in the JSON file
without touching code. First match wins, so the file reads specific-to-general.

Pure module: no Qt, no DB, no network. The GUI owns the dialogs, dewkdb owns
the stored overrides, and the AI exchange is plain JSON in and plain JSON out
(see to_ai_payload / parse_ai_response), which keeps a future direct API call a
drop-in rather than a rewrite.
"""
import json
from dataclasses import dataclass, asdict, field
from datetime import datetime
from collections import Counter
from statistics import median
from pathlib import Path

RULES_FILE = "cause_rules.json"

# Where an attributed cause came from, most authoritative first. annotate()
# never lets a weaker source overwrite a stronger one.
SOURCE_PRECEDENCE = ("manual", "correlation", "ai", "rule")

_TS_FORMAT = "%Y-%m-%d %H:%M:%S"

HOUR = 3600


@dataclass
class CauseRule:
    """One declarative rule: conditions on a single event -> a cause label.

    Every condition left as None is ignored, so a rule with only `event_types`
    matches every event of that type. All set conditions must hold (AND).
    """
    name: str
    explanation: str = ""
    event_types: list = field(default_factory=list)   # [] = any type
    direction: str | None = None                      # "high" / "low"
    min_duration_s: float | None = None               # inclusive
    max_duration_s: float | None = None               # inclusive
    start_hour_from: int | None = None                # window on the start hour,
    start_hour_to: int | None = None                  # wraps midnight if from > to
    weekdays: list | None = None                      # 0=Mon .. 6=Sun
    months: list | None = None                        # 1..12
    serial_contains: str | None = None

    def matches(self, event):
        if self.event_types and event.get("type") not in self.event_types:
            return False
        if self.direction and event.get("direction") != self.direction:
            return False

        duration = event.get("duration_s", 0) or 0
        if self.min_duration_s is not None and duration < self.min_duration_s:
            return False
        if self.max_duration_s is not None and duration > self.max_duration_s:
            return False

        start = event.get("start")
        if isinstance(start, datetime):
            if not self._hour_matches(start.hour):
                return False
            if self.weekdays and start.weekday() not in self.weekdays:
                return False
            if self.months and start.month not in self.months:
                return False

        if self.serial_contains:
            serial = str(event.get("serial") or "")
            if self.serial_contains.casefold() not in serial.casefold():
                return False
        return True

    def _hour_matches(self, hour):
        low, high = self.start_hour_from, self.start_hour_to
        if low is None and high is None:
            return True
        low = 0 if low is None else low
        high = 24 if high is None else high
        if low <= high:
            return low <= hour < high
        # Wrapped window such as 18:00-06:00: outside the daytime gap.
        return hour >= low or hour < high

    def validate(self):
        """Raise ValueError if the rule could never be used as written."""
        if not str(self.name).strip():
            raise ValueError("Every cause rule needs a name.")
        if self.direction not in (None, "", "high", "low"):
            raise ValueError(
                f"Rule '{self.name}': direction must be 'high', 'low' or null.")
        if (self.min_duration_s is not None and self.max_duration_s is not None
                and self.min_duration_s > self.max_duration_s):
            raise ValueError(
                f"Rule '{self.name}': min_duration_s is greater than max_duration_s, "
                "so it can never match.")
        for label, values, allowed in (
            ("weekdays", self.weekdays, range(0, 7)),
            ("months", self.months, range(1, 13)),
        ):
            if values is None:
                continue
            for v in values:
                if v not in allowed:
                    raise ValueError(
                        f"Rule '{self.name}': {label} value {v!r} is out of range.")
        for label, hour in (("start_hour_from", self.start_hour_from),
                            ("start_hour_to", self.start_hour_to)):
            if hour is not None and not 0 <= hour <= 24:
                raise ValueError(
                    f"Rule '{self.name}': {label} must be between 0 and 24.")


# Shipped defaults: a starting point a technician is expected to edit. Ordered
# specific-to-general because the first match wins.
DEFAULT_RULES = [
    CauseRule(
        name="Sensor unplugged",
        explanation="No sensor connected",
        event_types=["No sensor"],
    ),
    CauseRule(
        name="Instrument powered down or logging stopped",
        explanation="A gap longer than half a shift — the logger was off, "
                    "reset, or its memory was cleared.",
        event_types=["Gap"], min_duration_s=4 * HOUR,
    ),
    CauseRule(
        name="Brief logging dropout",
        explanation="A short run of missing readings — power blip, cable "
                    "disturbance, or a settings change on the instrument.",
        event_types=["Gap"], max_duration_s=4 * HOUR,
    ),
    CauseRule(
        name="Weekend ECU setback",
        explanation="Climate control runs back on weekends; the space drifts "
                    "outside the working-hours band.",
        event_types=["Temp OOT"], weekdays=[5, 6],
    ),
    CauseRule(
        name="Overnight ECU setback",
        explanation="Climate control is set back outside working hours.",
        event_types=["Temp OOT"], start_hour_from=18, start_hour_to=6,
    ),
    CauseRule(
        name="Short excursion — door open or local heat source",
        explanation="Brief daytime excursion consistent with a door left open, "
                    "traffic through the area, or equipment near the sensor.",
        event_types=["Temp OOT"], max_duration_s=1800,
    ),
    CauseRule(
        name="Extended ECU fault",
        explanation="A long working-hours excursion — climate control was not "
                    "holding the space.",
        event_types=["Temp OOT"], min_duration_s=4 * HOUR,
    ),
    CauseRule(
        name="Seasonal dry air",
        explanation="Low humidity through the heating season.",
        event_types=["Humidity OOT"], direction="low", months=[11, 12, 1, 2, 3],
    ),
    CauseRule(
        name="Humid weather",
        explanation="High humidity through the warm, wet months.",
        event_types=["Humidity OOT"], direction="high", months=[6, 7, 8, 9],
    ),
]


# ---- persistence -------------------------------------------------------------
def _coerce_int_list(value, label):
    if value is None:
        return None
    if not isinstance(value, list):
        raise ValueError(f"{label} must be a list of numbers.")
    return [int(v) for v in value]


def rule_from_dict(data):
    """Build a CauseRule from a plain dict (tolerant of missing keys)."""
    if not isinstance(data, dict):
        raise ValueError("Each cause rule must be a JSON object.")
    def number(key):
        v = data.get(key)
        return None if v is None or v == "" else float(v)
    def hour(key):
        v = data.get(key)
        return None if v is None or v == "" else int(v)

    rule = CauseRule(
        name=str(data.get("name", "")).strip(),
        explanation=str(data.get("explanation", "")).strip(),
        event_types=list(data.get("event_types") or []),
        direction=(data.get("direction") or None),
        min_duration_s=number("min_duration_s"),
        max_duration_s=number("max_duration_s"),
        start_hour_from=hour("start_hour_from"),
        start_hour_to=hour("start_hour_to"),
        weekdays=_coerce_int_list(data.get("weekdays"), "weekdays"),
        months=_coerce_int_list(data.get("months"), "months"),
        serial_contains=(data.get("serial_contains") or None),
    )
    rule.validate()
    return rule


def load_rules(path=RULES_FILE):
    """Load the rule list, falling back to DEFAULT_RULES when there is no file.

    Returning the defaults rather than [] means causes work out of the box; the
    tech only edits the file once they disagree with them. A malformed file
    raises ValueError so the caller can report it instead of silently reverting
    to defaults and hiding their edits.
    """
    p = Path(path)
    if not p.is_file():
        return list(DEFAULT_RULES)
    text = p.read_text(encoding="utf-8").strip()
    if not text:
        return list(DEFAULT_RULES)
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"Could not read {path}: {e}")
    if not isinstance(raw, list):
        raise ValueError(f"{path} is not a list of cause rules.")
    return [rule_from_dict(item) for item in raw]


def save_rules(rules, path=RULES_FILE):
    """Write the rule list to JSON (pretty-printed)."""
    data = [asdict(r) for r in rules]
    Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False),
                          encoding="utf-8")


def rules_to_json(rules):
    """Rules as the pretty JSON text shown in the editor dialog."""
    return json.dumps([asdict(r) for r in rules], indent=2, ensure_ascii=False)


def rules_from_json(text):
    """Parse editor text back into rules, raising ValueError on any problem."""
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"That isn't valid JSON: {e}")
    if not isinstance(raw, list):
        raise ValueError("The rules file must be a list of rule objects.")
    return [rule_from_dict(item) for item in raw]


# ---- attribution -------------------------------------------------------------
def event_key(event):
    """Stable identity for an event, used to store and look up its cause.

    Built from the sensor and the window rather than a row number, so a cause
    typed today still attaches to the same event when the report is re-run
    tomorrow over a different date range.
    """
    start, end = event.get("start"), event.get("end")
    start = start.strftime(_TS_FORMAT) if isinstance(start, datetime) else str(start)
    end = end.strftime(_TS_FORMAT) if isinstance(end, datetime) else str(end)
    return "|".join((
        str(event.get("instrument") or ""),
        str(event.get("serial") or ""),
        str(event.get("channel") or ""),
        str(event.get("type") or ""),
        start, end,
    ))


def classify(event, rules):
    """First rule that matches this event, or None."""
    for rule in rules:
        if rule.matches(event):
            return rule
    return None


def _overlaps(a_start, a_end, b_start, b_end):
    return a_start <= b_end and b_start <= a_end


def correlate_gaps(events):
    """Explain gaps that coincide with a disconnected sensor.

    A channel logging its no-sensor sentinel means the *other* sensor on that
    instrument shows a plain gap over the same window. Only the pair tells you
    what happened, and no single-event rule can see it — so this runs before the
    rules and outranks them.

    Returns {event_key: cause} for the gaps it can explain.
    """
    disconnects = [e for e in events if e.get("type") == "No sensor"]
    if not disconnects:
        return {}
    found = {}
    for event in events:
        if event.get("type") != "Gap":
            continue
        for d in disconnects:
            if (str(d.get("instrument")) == str(event.get("instrument"))
                    and _overlaps(event["start"], event["end"],
                                  d["start"], d["end"])):
                found[event_key(event)] = "Sensor disconnected during this period"
                break
    return found


def annotate(events, rules=None, overrides=None):
    """Attach `cause` / `cause_source` to each event, in place, and return them.

    overrides : {event_key: (cause, source)} or {event_key: cause} — stored
                manual/AI answers, which outrank the rules.
    """
    rules = list(DEFAULT_RULES) if rules is None else rules
    stored = _normalize_overrides(overrides)
    correlated = correlate_gaps(events)

    for event in events:
        key = event_key(event)
        cause, source = None, None

        if key in stored:
            cause, source = stored[key]
        elif key in correlated:
            cause, source = correlated[key], "correlation"
        else:
            rule = classify(event, rules)
            if rule is not None:
                cause, source = rule.name, "rule"
                event["cause_explanation"] = rule.explanation

        event["cause"] = cause
        event["cause_source"] = source
    return events


def _normalize_overrides(overrides):
    """Accept {key: cause} or {key: (cause, source)} and normalise to the pair."""
    out = {}
    for key, value in (overrides or {}).items():
        if isinstance(value, (tuple, list)) and len(value) == 2:
            cause, source = value
        else:
            cause, source = value, "manual"
        if cause:
            out[key] = (str(cause), str(source or "manual"))
    return out


def unexplained(events):
    """Events that nothing has managed to attribute a cause to yet."""
    return [e for e in events if not e.get("cause")]


# ---- pattern detection ------------------------------------------------------
# Instruments move less than sensors, so patterns are sought per instrument
# serial first (most stable identity), then by event type within each.
# Sensor serials are secondary; sensor IDs (nicknames) are excluded because they
# are user-editable and sensors can be swapped between instruments.

_DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday",
              "Friday", "Saturday", "Sunday"]
_MONTH_NAMES = ["January", "February", "March", "April", "May", "June",
                "July", "August", "September", "October", "November", "December"]


def _inter_event_gaps(group):
    """Days between consecutive event starts (excludes same-day duplicates)."""
    gaps = []
    for i in range(1, len(group)):
        delta = (group[i]["start"] - group[i - 1]["start"]).total_seconds()
        days = delta / 86400
        if days > 0.5:
            gaps.append(days)
    return gaps


def _gap_stats(gaps):
    """Median and spread of inter-event gaps, or (None, None)."""
    if not gaps:
        return None, None
    med = median(gaps)
    spread = max(gaps) - min(gaps) if len(gaps) > 1 else 0
    return med, spread


def _check_weekly(instrument, event_type, group):
    """Detect weekly recurrence: same weekday clustering or ~7-day gaps."""
    patterns = []
    total = len(group)
    if total < 2:
        return patterns
    weekday_counts = Counter(e["start"].weekday() for e in group)
    top_day, top_count = weekday_counts.most_common(1)[0]
    if top_count >= 3 and top_count / total >= 0.4:
        confidence = round(min(top_count / total + 0.15, 0.95), 2)
        patterns.append({
            "instrument": instrument,
            "event_type": event_type,
            "periodicity": "weekly",
            "description": (f"{event_type} on instrument {instrument or '(unknown)'} "
                           f"tends to occur on {_DAY_NAMES[top_day]}s "
                           f"({top_count}/{total} occurrences)"),
            "event_count": top_count,
            "confidence": confidence,
        })
    gaps = _inter_event_gaps(group)
    med, spread = _gap_stats(gaps)
    if med is not None and 6 <= med <= 8:
        conf = 0.75 if (spread is None or spread <= 2) else 0.55
        patterns.append({
            "instrument": instrument,
            "event_type": event_type,
            "periodicity": "weekly",
            "description": (f"{event_type} on instrument {instrument or '(unknown)'} "
                           f"recurs approximately weekly (median gap {med:.1f} days, "
                           f"{len(group)} occurrences)"),
            "event_count": len(group),
            "confidence": conf,
        })
    return patterns


def _check_monthly(instrument, event_type, group):
    """Detect monthly recurrence: same day-of-month or ~28-31 day gaps."""
    patterns = []
    total = len(group)
    if total < 2:
        return patterns
    dom_counts = Counter(e["start"].day for e in group)
    top_dom, top_count = dom_counts.most_common(1)[0]
    if top_count >= 2 and top_count / total >= 0.35:
        confidence = round(min(top_count / total + 0.1, 0.85), 2)
        patterns.append({
            "instrument": instrument,
            "event_type": event_type,
            "periodicity": "monthly",
            "description": (f"{event_type} on instrument {instrument or '(unknown)'} "
                           f"tends to occur around day {top_dom} of the month "
                           f"({top_count}/{total} occurrences)"),
            "event_count": top_count,
            "confidence": confidence,
        })
    gaps = _inter_event_gaps(group)
    med, spread = _gap_stats(gaps)
    if med is not None and 27 <= med <= 33:
        conf = 0.7 if (spread is None or spread <= 4) else 0.5
        patterns.append({
            "instrument": instrument,
            "event_type": event_type,
            "periodicity": "monthly",
            "description": (f"{event_type} on instrument {instrument or '(unknown)'} "
                           f"recurs approximately monthly (median gap {med:.1f} days, "
                           f"{len(group)} occurrences)"),
            "event_count": len(group),
            "confidence": conf,
        })
    return patterns


def _check_semiannual(instrument, event_type, group):
    """Detect ~180-day recurrence."""
    patterns = []
    total = len(group)
    if total < 2:
        return patterns
    gaps = _inter_event_gaps(group)
    med, spread = _gap_stats(gaps)
    if med is not None and 170 <= med <= 190:
        conf = 0.7 if (spread is None or spread <= 20) else 0.5
        patterns.append({
            "instrument": instrument,
            "event_type": event_type,
            "periodicity": "semiannual (~180 days)",
            "description": (f"{event_type} on instrument {instrument or '(unknown)'} "
                           f"recurs approximately every 6 months (median gap "
                           f"{med:.1f} days, {len(group)} occurrences)"),
            "event_count": len(group),
            "confidence": conf,
        })
    months_present = sorted({e["start"].month for e in group})
    if len(months_present) >= 2:
        found_semi = False
        for m1 in months_present:
            for m2 in months_present:
                if m2 <= m1 or found_semi:
                    continue
                if abs(m2 - m1) in (5, 6, 7):
                    count = sum(1 for e in group if e["start"].month in (m1, m2))
                    if count >= 2:
                        patterns.append({
                            "instrument": instrument,
                            "event_type": event_type,
                            "periodicity": "semiannual (~180 days)",
                            "description": (f"{event_type} on instrument "
                                           f"{instrument or '(unknown)'} appears in "
                                           f"both {_MONTH_NAMES[m1 - 1]} and "
                                           f"{_MONTH_NAMES[m2 - 1]}, suggesting a "
                                           f"semiannual pattern ({count} occurrences)"),
                            "event_count": count,
                            "confidence": 0.6,
                        })
                        found_semi = True
    return patterns


def _check_yearly(instrument, event_type, group):
    """Detect yearly/seasonal recurrence."""
    patterns = []
    total = len(group)
    if total < 2:
        return patterns
    month_counts = Counter(e["start"].month for e in group)
    top_month, top_count = month_counts.most_common(1)[0]
    if top_count >= 2 and top_count / total >= 0.5:
        confidence = round(min(top_count / total + 0.1, 0.85), 2)
        patterns.append({
            "instrument": instrument,
            "event_type": event_type,
            "periodicity": "yearly/seasonal",
            "description": (f"{event_type} on instrument {instrument or '(unknown)'} "
                           f"tends to occur in {_MONTH_NAMES[top_month - 1]} "
                           f"({top_count}/{total} occurrences)"),
            "event_count": top_count,
            "confidence": confidence,
        })
    gaps = _inter_event_gaps(group)
    med, spread = _gap_stats(gaps)
    if med is not None and 350 <= med <= 380:
        conf = 0.7 if (spread is None or spread <= 30) else 0.5
        patterns.append({
            "instrument": instrument,
            "event_type": event_type,
            "periodicity": "yearly/seasonal",
            "description": (f"{event_type} on instrument {instrument or '(unknown)'} "
                           f"recurs approximately yearly (median gap {med:.1f} days, "
                           f"{len(group)} occurrences)"),
            "event_count": len(group),
            "confidence": conf,
        })
    return patterns


def detect_patterns(events):
    """Find recurring temporal patterns, grouped by instrument serial.

    Instruments move less than sensors, so patterns are sought per instrument
    first (most stable identity). Within each instrument, events are
    sub-grouped by type, and each group is checked for weekly, monthly,
    semiannual (~180-day), and yearly periodicity.
    """
    by_instrument = {}
    for e in events:
        if not isinstance(e.get("start"), datetime):
            continue
        inst = str(e.get("instrument") or "")
        by_instrument.setdefault(inst, {}).setdefault(
            e.get("type") or "Unknown", []).append(e)
    patterns = []
    for inst, by_type in by_instrument.items():
        for event_type, group in by_type.items():
            if len(group) < 2:
                continue
            group.sort(key=lambda e: e["start"])
            patterns.extend(_check_weekly(inst, event_type, group))
            patterns.extend(_check_monthly(inst, event_type, group))
            patterns.extend(_check_semiannual(inst, event_type, group))
            patterns.extend(_check_yearly(inst, event_type, group))
    patterns.sort(key=lambda p: p.get("confidence", 0), reverse=True)
    return patterns


def _flag_combined_events(events):
    """Mark Temp/Humidity OOT events that overlap the other type on the same sensor."""
    temp_events = [e for e in events if e.get("type") == "Temp OOT"]
    hum_events = [e for e in events if e.get("type") == "Humidity OOT"]
    if not temp_events or not hum_events:
        return
    for te in temp_events:
        for he in hum_events:
            if (str(te.get("serial") or "") == str(he.get("serial") or "")
                    and str(te.get("serial") or "")
                    and _overlaps(te["start"], te["end"], he["start"], he["end"])):
                te["combined_oot"] = True
                he["combined_oot"] = True
                break


# Which event type explains an individual reading flagged with this OOT code.
_REASON_EVENT_TYPE = {
    "HIGH_TEMP": "Temp OOT",
    "LOW_TEMP": "Temp OOT",
    "HIGH_HUM": "Humidity OOT",
    "LOW_HUM": "Humidity OOT",
}


def attach_causes_to_oot(oot_rows, events, report_attr="serial"):
    """Copy each event's cause onto the individual readings inside its window.

    dewkAnalysis.oot_readings() lists one row per offending reading, while a
    cause is attributed to the contiguous run (the event) those readings form.
    The deviation chart needs the reason on every row, so this walks each row
    back to its event. Rows with no matching event are left alone.

    Mutates and returns `oot_rows`.
    `report_attr` is the event-dict field whose value matches the
    "serial" field in the OOT rows (default "serial"; use "instrument" or
    "nickname" when the report is grouped by those).
    """
    by_sensor = {}
    for event in events:
        if not event.get("cause"):
            continue
        key = (str(event.get(report_attr) or ""), event.get("type"))
        by_sensor.setdefault(key, []).append(
            (event["start"], event["end"], event["cause"]))
    if not by_sensor:
        return oot_rows
    for windows in by_sensor.values():
        windows.sort()

    for row in oot_rows:
        try:
            when = datetime.strptime(f"{row['date']} {row['time']}", _TS_FORMAT)
        except (KeyError, TypeError, ValueError):
            continue
        serial = str(row.get("serial") or "")
        for reason in row.get("reasons", []):
            windows = by_sensor.get((serial, _REASON_EVENT_TYPE.get(reason)))
            if not windows:
                continue
            cause = _cause_at(windows, when)
            if cause:
                row["cause"] = cause
                break
    return oot_rows


def _cause_at(windows, when):
    """Cause of the (start, end, cause) window containing `when`, if any.

    Windows for one sensor and event type never overlap -- they are contiguous
    runs -- so the last one starting at or before `when` is the only candidate.
    """
    import bisect
    i = bisect.bisect_right(windows, (when, datetime.max, "")) - 1
    if i < 0:
        return None
    start, end, cause = windows[i]
    return cause if start <= when <= end else None

# ---- external AI exchange ----------------------------------------------------
# The expensive part of asking an AI is sending one line per event: a year of
# overnight setbacks is thousands of near-identical rows that all get the same
# answer. So events are bucketed into a handful of groups first and only the
# groups are sent. The reply is one cause per group, fanned back out to every
# member locally.

_DURATION_BUCKETS = (
    (300, "under 5 minutes"),
    (1800, "5-30 minutes"),
    (2 * HOUR, "30 minutes - 2 hours"),
    (8 * HOUR, "2-8 hours"),
    (float("inf"), "over 8 hours"),
)

_HOUR_BUCKETS = (
    (6, "overnight (22:00-06:00)"),
    (12, "morning (06:00-12:00)"),
    (18, "afternoon (12:00-18:00)"),
    (22, "evening (18:00-22:00)"),
    (24, "overnight (22:00-06:00)"),
)

AI_INSTRUCTIONS = (
    "You are helping a metrology technician close out environmental monitoring "
    "paperwork for a DewK 1620 thermohygrometer logging a workshop/lab area. "
    "Your task has two parts:\n"
    "\n"
    "1. PATTERN DETECTION — Analyze the event_timeline for recurring temporal "
    "patterns the local detector may have missed: weekly, monthly, seasonal, "
    "instrument-specific clustering, correlations between event types (e.g. "
    "gaps always following OOT excursions), or any other non-obvious cyclical "
    "behavior. Each pattern you find should include the instrument, event type, "
    "periodicity, a human-readable description, a confidence score (0-1), and "
    "the number of events it covers. Also review the detected_patterns already "
    "provided by the local detector — confirm, refine, or supplement them.\n"
    "\n"
    "2. CAUSE ATTRIBUTION — For each event group below, provide the most likely "
    "real-world cause as a concise but specific phrase (up to 120 characters) "
    "suitable for a deviation-chart Reason cell. Consider the event timeline, "
    "detected patterns, local weather data, and whether both temperature and "
    "humidity were simultaneously out of tolerance — simultaneous T+H "
    "excursions often indicate a shared root cause (storm, power event, ECU "
    "failure) rather than independent issues. When weather data is provided, "
    "correlate extreme weather events (cold fronts, storms, heat waves) with "
    "the OOT readings. When patterns are detected (weekly, monthly, seasonal), "
    "mention the cyclical nature in the cause.\n"
    "\n"
    "Reply with ONLY a JSON object with exactly two keys:\n"
    "  \"patterns\": a list of objects, each with {instrument, event_type, "
    "periodicity, description, confidence, event_count}. Use an empty list if "
    "no additional patterns are found beyond what the local detector already "
    "reported.\n"
    "  \"groups\": an object mapping each group id to its cause string, e.g. "
    "{\"g1\": \"Overnight ECU setback during cold snap\", \"g2\": "
    "\"Dehumidifier service missed — weekly pattern on Tuesdays\"}.\n"
    "No prose, no markdown fences, no text outside the JSON object."
)


def _bucket(value, buckets):
    for limit, label in buckets:
        if value < limit:
            return label
    return buckets[-1][1]


def _duration_bucket(seconds):
    return _bucket(seconds or 0, _DURATION_BUCKETS)


def _hour_bucket(dt):
    if not isinstance(dt, datetime):
        return "unknown time"
    if dt.hour >= 22:
        return "overnight (22:00-06:00)"
    return _bucket(dt.hour, _HOUR_BUCKETS)


def _day_bucket(dt):
    if not isinstance(dt, datetime):
        return "unknown day"
    return "weekend" if dt.weekday() >= 5 else "weekday"


def _format_duration(seconds):
    seconds = int(round(seconds or 0))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def build_event_timeline(events):
    """Build a compact per-instrument event timeline for AI pattern analysis.

    Unlike the grouped payload (which collapses similar events into one entry),
    this preserves individual event timestamps so an AI can spot temporal
    patterns the local statistical detector misses: event-type correlations
    (e.g. gaps always following OOT excursions), clustering around specific
    times/days, or cascading failures across instruments.

    Returns a list of {"instrument": ..., "events": [...]} sorted by
    instrument name, with each event list sorted chronologically.
    """
    by_instrument = {}
    for e in events:
        if not isinstance(e.get("start"), datetime):
            continue
        inst = str(e.get("instrument") or "(unknown)")
        end = e.get("end")
        by_instrument.setdefault(inst, []).append({
            "type": e.get("type") or "Unknown",
            "start": e["start"].strftime("%Y-%m-%d %H:%M"),
            "end": end.strftime("%Y-%m-%d %H:%M") if isinstance(end, datetime) else "",
            "direction": e.get("direction"),
            "duration": _format_duration(e.get("duration_s", 0)),
            "serial": str(e.get("serial") or ""),
            "nickname": str(e.get("nickname") or ""),
            "detail": e.get("detail", ""),
        })
    timeline = []
    for inst in sorted(by_instrument):
        evts = by_instrument[inst]
        evts.sort(key=lambda x: x["start"])
        timeline.append({"instrument": inst, "events": evts})
    return timeline


def to_ai_payload(events, context=None, patterns=None, weather=None):
    """Build the compact request for an external AI, plus the group index.

    Returns (payload, index) where payload is a JSON-ready dict and index maps
    each group id to the list of event_keys it covers.

    Only unexplained events are included. ``patterns`` (from detect_patterns)
    and ``weather`` (a per-day weather dict) are included in the payload when
    provided so the AI can correlate environmental conditions with the events.

    An ``event_timeline`` is also included: a per-instrument chronological list
    of all unexplained events with individual timestamps, so the AI can detect
    temporal patterns the local statistical detector may miss.
    """
    todo = unexplained(events)
    _flag_combined_events(todo)
    groups = {}
    for event in todo:
        signature = (
            event.get("type"),
            event.get("direction"),
            _duration_bucket(event.get("duration_s")),
            _hour_bucket(event.get("start")),
            _day_bucket(event.get("start")),
            bool(event.get("combined_oot")),
        )
        groups.setdefault(signature, []).append(event)

    payload_groups, index = [], {}
    for i, (signature, members) in enumerate(sorted(groups.items(), key=str), start=1):
        gid = f"g{i}"
        event_type, direction, duration_bucket, hour_bucket, day_bucket, combined = signature
        sample = members[0]
        durations = [m.get("duration_s") or 0 for m in members]
        entry = {
            "id": gid,
            "event": event_type,
            "occurrences": len(members),
            "when": f"{day_bucket}, {hour_bucket}",
            "typical_duration": duration_bucket,
            "duration_range": f"{_format_duration(min(durations))}"
                              f"\u2013{_format_duration(max(durations))}",
            "sensors": sorted({str(m.get("nickname") or m.get("serial") or "?")
                               for m in members}),
            "instruments": sorted({str(m.get("instrument") or "?")
                                  for m in members}),
            "example": sample.get("detail", ""),
        }
        if direction:
            entry["direction"] = direction
        if combined:
            entry["simultaneous_oot"] = ("Both temperature and humidity were out "
                                         "of tolerance at the same time for these "
                                         "events — consider a shared root cause "
                                         "such as a storm, power event, or ECU "
                                         "failure.")
        # Per-day weather for the dates these events span
        if weather:
            dates = sorted({m["start"].strftime("%Y-%m-%d")
                           for m in members if isinstance(m.get("start"), datetime)})
            day_weather = [weather[d] for d in dates if d in weather]
            if day_weather:
                entry["weather_during_events"] = day_weather
        payload_groups.append(entry)
        index[gid] = [event_key(m) for m in members]

    payload = {
        "schema": "dewk-cause-request/3",
        "instructions": AI_INSTRUCTIONS,
        "context": context or {},
        "detected_patterns": patterns or [],
        "event_timeline": build_event_timeline(todo),
        "groups": payload_groups,
    }
    return payload, index

def payload_to_text(payload):
    """The payload as the text a tech copies into an AI chat."""
    return json.dumps(payload, indent=2, ensure_ascii=False)


def parse_ai_response(text):
    """Parse an AI reply into {group_id_or_event_key: cause}.

    Tolerates the markdown code fences assistants habitually add, and any
    leading/trailing prose, by taking the outermost JSON object. Raises
    ValueError with something a technician can act on when it can't.
    """
    if not text or not text.strip():
        raise ValueError("Nothing to read — paste the AI's reply first.")
    body = text.strip()
    if body.startswith("```"):
        body = body.split("```")[1]
        if body.lstrip().startswith("json"):
            body = body.lstrip()[4:]
    start, end = body.find("{"), body.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("Couldn't find a JSON object in that reply.")
    try:
        raw = json.loads(body[start:end + 1])
    except json.JSONDecodeError as e:
        raise ValueError(f"That reply isn't valid JSON: {e}")
    if not isinstance(raw, dict):
        raise ValueError("Expected a JSON object mapping group ids to causes.")
    out = {}
    for key, value in raw.items():
        if isinstance(value, str) and value.strip():
            out[str(key)] = value.strip()
    if not out:
        raise ValueError("That reply contained no causes.")
    return out


def parse_ai_analysis(text):
    """Parse a combined AI response containing both patterns and causes.

    The Ollama integration asks the AI for two things in one call: temporal
    patterns it detected in the event timeline, and a cause for each event
    group. The expected response format is::

        {
          "patterns": [
            {"instrument": "...", "event_type": "...", "periodicity": "...",
             "description": "...", "confidence": 0.8, "event_count": 5},
            ...
          ],
          "groups": {"g1": "Overnight ECU setback", "g2": "..."}
        }

    This function splits that into (patterns, causes) where *patterns* is a
    list of normalised pattern dicts (same shape as detect_patterns output,
    with an extra ``"source": "ai"`` field) and *causes* is a
    {group_id_or_event_key: cause} dict ready for apply_ai_response.

    Backward-compatible: if the reply is a flat {group_id: cause} object
    with no "patterns" or "groups" keys, it is treated as causes-only and
    ([], causes) is returned — so the manual paste path still works.

    Tolerates markdown fences and surrounding prose (same logic as
    parse_ai_response). Raises ValueError with an actionable message when
    the text can't be parsed.
    """
    if not text or not text.strip():
        raise ValueError("Nothing to read — paste the AI's reply first.")
    body = text.strip()
    if body.startswith("```"):
        body = body.split("```")[1]
        if body.lstrip().startswith("json"):
            body = body.lstrip()[4:]
    start, end = body.find("{"), body.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("Couldn't find a JSON object in that reply.")
    try:
        raw = json.loads(body[start:end + 1])
    except json.JSONDecodeError as e:
        raise ValueError(f"That reply isn't valid JSON: {e}")
    if not isinstance(raw, dict):
        raise ValueError("Expected a JSON object, not a list or scalar.")

    # --- patterns ---
    patterns = []
    raw_patterns = raw.get("patterns")
    if isinstance(raw_patterns, list):
        for p in raw_patterns:
            if not isinstance(p, dict) or not p.get("description"):
                continue
            try:
                confidence = float(p.get("confidence", 0.5))
            except (TypeError, ValueError):
                confidence = 0.5
            patterns.append({
                "instrument": str(p.get("instrument") or ""),
                "event_type": str(p.get("event_type") or ""),
                "periodicity": str(p.get("periodicity") or "unknown"),
                "description": str(p["description"]).strip(),
                "confidence": max(0.0, min(1.0, confidence)),
                "event_count": int(p.get("event_count", 0) or 0),
                "source": "ai",
            })

    # --- causes ---
    # If the response has a "groups" key, use that; otherwise treat the
    # whole object as a flat {group_id: cause} mapping (backward compat).
    raw_groups = raw.get("groups", raw)
    if raw_groups is raw and ("patterns" in raw or "groups" in raw):
        # The response had patterns/groups keys but groups was empty/missing.
        raw_groups = raw.get("groups") or {}
    causes = {}
    if isinstance(raw_groups, dict):
        for key, value in raw_groups.items():
            if isinstance(value, dict):
                cause = str(value.get("cause")
                            or value.get("reason") or "").strip()
            elif isinstance(value, str):
                cause = value.strip()
            else:
                continue
            if cause:
                causes[str(key)] = cause

    if not patterns and not causes:
        raise ValueError("That reply contained neither patterns nor causes.")
    return patterns, causes


def apply_ai_response(response, index):
    """Fan a per-group AI reply out to {event_key: cause} for every member.

    Handles two response formats:
    - Simple: {"g1": "Overnight ECU setback", ...}
    - Detailed: {"g1": {"cause": "...", "explanation": "..."}, ...}
    In the detailed format, the "cause" field is extracted as the cause string.
    Unknown ids are ignored; keys that are already event_keys pass through.
    """
    causes = {}
    known_keys = {k for keys in index.values() for k in keys}
    for gid, value in response.items():
        # Extract cause string from either flat or nested format
        if isinstance(value, dict):
            cause = str(value.get("cause") or value.get("reason") or "").strip()
        elif isinstance(value, str):
            cause = value.strip()
        else:
            continue
        if not cause:
            continue
        if gid in index:
            for key in index[gid]:
                causes[key] = cause
        elif gid in known_keys:
            causes[gid] = cause
    return causes








