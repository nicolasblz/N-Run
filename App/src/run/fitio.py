from datetime import datetime
from hashlib import sha256
from itertools import pairwise
from math import isfinite
from pathlib import Path

from garmin_fit_sdk import Decoder, Stream

from .models import Sample, Settings
from .program import extract_program
from .recorded import extract_laps


def numeric(value):
    return isinstance(value, (int, float)) and isfinite(value)


def chronological_records(records):
    previous = None
    for record in records:
        timestamp = record.get("timestamp")
        if isinstance(timestamp, datetime) and (
            previous is None or timestamp > previous
        ):
            previous = timestamp
            yield record


def measurements(messages, settings=Settings()):
    sessions = messages.get("session_mesgs", [])
    if len(sessions) != 1 or sessions[0].get("sport") != "running":
        raise ValueError("Expected one running session")
    session = sessions[0]
    records = messages.get("record_mesgs", [])
    origin = session.get("start_time")
    if not isinstance(origin, datetime):
        raise ValueError("Missing start timestamp")
    events = [
        (e["timestamp"], e.get("event_type", ""))
        for e in messages.get("event_mesgs", [])
        if e.get("event") == "timer" and isinstance(e.get("timestamp"), datetime)
    ]
    events.sort(key=lambda event: event[0])
    samples, interruptions = [], []
    chain, event_index, running = 0, 0, True
    for a, b in pairwise(chronological_records(records)):
        t0, t1 = a["timestamp"], b["timestamp"]
        while event_index < len(events) and events[event_index][0] <= t0:
            kind = events[event_index][1]
            if kind == "start":
                running = True
            elif kind.startswith("stop"):
                running = False
            event_index += 1
        dt = (t1 - t0).total_seconds()
        d0, d1 = a.get("distance"), b.get("distance")
        dd = d1 - d0 if numeric(d0) and numeric(d1) else None
        crossed = event_index < len(events) and events[event_index][0] < t1
        valid = (
            running
            and not crossed
            and dt <= settings.max_record_gap
            and dd is not None
            and 0 <= dd / dt <= 12
        )
        start, end = (t0 - origin).total_seconds(), (t1 - origin).total_seconds()
        if not valid:
            interruptions.append(
                {
                    "start": start,
                    "end": end,
                    "reason": "pause"
                    if not running or crossed
                    else "missing_or_invalid_data",
                }
            )
            chain += 1
            continue
        speed = b.get("enhanced_speed", b.get("speed"))
        if not numeric(speed) or not 0 <= speed <= 12:
            speed = dd / dt
        samples.append(Sample(start, end, dd, speed, chain))
    if not samples:
        raise ValueError("No usable timestamped running measurements")
    return samples, {
        "timer_seconds": session.get("total_timer_time"),
        "elapsed_seconds": session.get("total_elapsed_time"),
        "distance_m": session.get("total_distance"),
        "interruptions": interruptions,
    }


def read_fit(path: Path, settings=Settings(), *, include_laps=False):
    payload = path.read_bytes()
    messages, errors = Decoder(Stream.from_byte_array(bytearray(payload))).read()
    if errors:
        raise ValueError("FIT decoding errors: " + "; ".join(map(str, errors)))
    samples, metadata = measurements(messages, settings)
    metadata.update(
        sha256=sha256(payload).hexdigest(),
        size=len(payload),
        program=extract_program(messages),
    )
    if include_laps:
        metadata["recorded_laps"] = extract_laps(messages)
    return samples, metadata
