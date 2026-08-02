"""Attribute a real-world reason to each out-of-tolerance period or data gap.

dewkAnalysis says *what* happened and *when* ("Temp OOT, 10:00-10:25, worst
29.9 C"). This module says *why*, which is what the SHOP <SHOP_ID> paperwork actually
asks for. Three sources, in decreasing order of authority:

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
        explanation="No sensor was connected to this channel; the instrument "
                    "logged its sentinel value.",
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
        name="Weekend HVAC setback",
        explanation="Climate control runs back on weekends; the space drifts "
                    "outside the working-hours band.",
        event_types=["Temp OOT"], weekdays=[5, 6],
    ),
    CauseRule(
        name="Overnight HVAC setback",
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
        name="Extended HVAC fault",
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


# Which event type explains an individual reading flagged with this OOT code.
_REASON_EVENT_TYPE = {
    "HIGH_TEMP": "Temp OOT",
    "LOW_TEMP": "Temp OOT",
    "HIGH_HUM": "Humidity OOT",
    "LOW_HUM": "Humidity OOT",
}


def attach_causes_to_oot(oot_rows, events):
    """Copy each event's cause onto the individual readings inside its window.

    dewkAnalysis.oot_readings() lists one row per offending reading, while a
    cause is attributed to the contiguous run (the event) those readings form.
    The deviation chart needs the reason on every row, so this walks each row
    back to its event. Rows with no matching event are left alone.

    Mutates and returns `oot_rows`.
    """
    by_sensor = {}
    for event in events:
        if not event.get("cause"):
            continue
        key = (str(event.get("serial") or ""), event.get("type"))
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
    "paperwork. Each group below describes one recurring pattern of "
    "out-of-tolerance readings or missing data from a DewK 1620 "
    "thermohygrometer logging a workshop/lab area. For each group, give the "
    "single most likely real-world cause as a short phrase (under 60 "
    "characters) suitable for a deviation-chart 'Reason' cell — for example "
    "'Overnight HVAC setback' or 'Sensor cable disconnected'. Reply with ONLY a "
    "JSON object mapping each group id to its cause, e.g. "
    '{"g1": "Overnight HVAC setback", "g2": "Logger powered down"}. '
    "No prose, no markdown fences."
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


def to_ai_payload(events, context=None):
    """Build the compact request for an external AI, plus the group index.

    Returns (payload, index) where payload is a JSON-ready dict and index maps
    each group id to the list of event_keys it covers, so a one-line-per-group
    reply can be fanned back out to every event locally.

    Only unexplained events are included — there is no point paying to
    re-derive what the rules already answered.
    """
    todo = unexplained(events)
    groups = {}
    for event in todo:
        signature = (
            event.get("type"),
            event.get("direction"),
            _duration_bucket(event.get("duration_s")),
            _hour_bucket(event.get("start")),
            _day_bucket(event.get("start")),
        )
        groups.setdefault(signature, []).append(event)

    payload_groups, index = [], {}
    for i, (signature, members) in enumerate(sorted(groups.items(), key=str), start=1):
        gid = f"g{i}"
        event_type, direction, duration_bucket, hour_bucket, day_bucket = signature
        sample = members[0]
        durations = [m.get("duration_s") or 0 for m in members]
        entry = {
            "id": gid,
            "event": event_type,
            "occurrences": len(members),
            "when": f"{day_bucket}, {hour_bucket}",
            "typical_duration": duration_bucket,
            "duration_range": f"{_format_duration(min(durations))}"
                              f"–{_format_duration(max(durations))}",
            "sensors": sorted({str(m.get("nickname") or m.get("serial") or "?")
                               for m in members}),
            "example": sample.get("detail", ""),
        }
        if direction:
            entry["direction"] = direction
        payload_groups.append(entry)
        index[gid] = [event_key(m) for m in members]

    payload = {
        "schema": "dewk-cause-request/1",
        "instructions": AI_INSTRUCTIONS,
        "context": context or {},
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


def apply_ai_response(response, index):
    """Fan a per-group AI reply out to {event_key: cause} for every member.

    Unknown ids are ignored rather than fatal: a model that invents an extra
    group shouldn't cost the tech the answers it got right. Keys that are
    already event_keys (not group ids) pass straight through, so a reply that
    addressed individual events still works.
    """
    causes = {}
    known_keys = {k for keys in index.values() for k in keys}
    for gid, cause in response.items():
        if gid in index:
            for key in index[gid]:
                causes[key] = cause
        elif gid in known_keys:
            causes[gid] = cause
    return causes
