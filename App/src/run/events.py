"""Match declared completed events to measured activities without guessing ties."""

import csv
from dataclasses import dataclass, asdict
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
from math import isfinite, radians, sin, cos, asin, sqrt
from pathlib import Path


@dataclass(frozen=True)
class Event:
    date: str
    type: str
    distance_km: float
    name: str
    activity_id: str = ""

    @property
    def key(self):
        return sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()


def load_events(root):
    path = Path(root) / "user/events.csv"
    if not path.exists():
        return []
    result = []
    seen = set()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"date", "type", "distance_km", "name"}
        if (
            not reader.fieldnames
            or len(reader.fieldnames) != len(set(reader.fieldnames))
            or not required <= set(reader.fieldnames)
            or set(reader.fieldnames) - required - {"activity_id"}
        ):
            raise ValueError(
                "Invalid events.csv columns: date,type,distance_km,name and optional activity_id."
            )
        for line, row in enumerate(reader, 2):
            try:
                if None in row:
                    raise ValueError()
                day = date.fromisoformat(row["date"].strip()).isoformat()
                kind = row["type"].strip()
                distance = float(row["distance_km"])
                name = row["name"].strip()
                aid = (row.get("activity_id") or "").strip()
                if (
                    kind not in ("race", "test")
                    or not isfinite(distance)
                    or distance <= 0
                    or not name
                    or (aid and not aid.isdigit())
                ):
                    raise ValueError()
                event = Event(day, kind, distance, name, aid)
                if event in seen:
                    raise ValueError()
                seen.add(event)
                result.append(event)
            except (ValueError, TypeError, AttributeError):
                raise ValueError(
                    f"Invalid or duplicate event at events.csv line {line}."
                ) from None
    return result


def event_names(root):
    """Read current CSV names using only previously verified event associations."""
    events = load_events(root)
    path = Path(root) / "categorized/manifest.json"
    if not path.exists():
        return {}
    classification = json.loads(path.read_text(encoding="utf-8"))
    result = {}
    for row in classification.get("activities", []):
        match = row.get("event")
        if not match or match.get("status") != "matched":
            continue
        original = match["event"]
        compatible = [
            e
            for e in events
            if e.date == original["date"]
            and e.type == original["type"]
            and e.distance_km == original["distance_km"]
            and (not e.activity_id or e.activity_id == match["activity_id"])
        ]
        exact = [e for e in compatible if e.key == match["key"]]
        selected = exact or compatible
        if len(selected) == 1:
            result[row["source"].split("/")[0]] = selected[0].name
    return result


def event_effort(description, event, best_continuous):
    target = event.distance_km * 1000
    if event.type == "race":
        if abs(description["distance_m"] / target - 1) <= 0.05:
            return dict(
                distance=description["distance_m"],
                seconds=description["timer_seconds"],
                start_s=0,
                end_s=description["elapsed_seconds"],
                source="activity",
            )
        return None
    pattern = description.get("recorded_workout") or description.get("pattern", {})
    efforts = pattern.get("efforts", [])
    matching = [b for b in efforts if abs(b["distance"] / target - 1) <= 0.03]
    if len(matching) == 1:
        b = matching[0]
        return dict(
            distance=b["distance"],
            seconds=b["seconds"],
            start_s=b["start"],
            end_s=b["end"],
            source="workout_step",
        )
    if len(matching) > 1:
        return None  # A repeated workout is not unambiguously one declared test.
    if not efforts and abs(description["distance_m"] / target - 1) <= 0.03:
        return dict(
            distance=description["distance_m"],
            seconds=description["timer_seconds"],
            start_s=0,
            end_s=description["elapsed_seconds"],
            source="activity",
        )
    best = best_continuous(description["identity"], target)
    if best:
        return dict(
            distance=best["distance_m"],
            seconds=best["duration_s"],
            start_s=best["start_s"],
            end_s=best["end_s"],
            source="continuous_segment",
        )
    return None


def resolve_events(events, descriptions, context, best_continuous, previous=None):
    """Explicit IDs, then persistent IDs, then a unique compatible activity."""
    previous = previous or {}
    resolutions = []
    for event in events:
        candidates = []
        for identity, description in descriptions.items():
            info = context.get(identity, {})
            if info.get("date", "")[:10] != event.date:
                continue
            if event.activity_id and str(info.get("activity_id")) != event.activity_id:
                continue
            # Very large unrelated runs cannot become short tests merely by containing that distance.
            if event.type == "test" and description["distance_m"] > max(
                20000, event.distance_km * 5000
            ):
                continue
            effort = event_effort(description, event, best_continuous)
            if effort:
                candidates.append(
                    dict(
                        identity=identity,
                        activity_id=str(info.get("activity_id", "")),
                        effort=effort,
                    )
                )
        if not event.activity_id and any(
            c["effort"]["source"] != "continuous_segment" for c in candidates
        ):
            candidates = [
                c for c in candidates if c["effort"]["source"] != "continuous_segment"
            ]
        prior = previous.get(event.key, {})
        bound = [c for c in candidates if c["activity_id"] == prior.get("activity_id")]
        chosen = (
            bound[0]
            if len(bound) == 1
            else candidates[0]
            if len(candidates) == 1
            else None
        )
        resolutions.append(
            dict(
                event=asdict(event),
                key=event.key,
                status="matched"
                if chosen
                else "ambiguous"
                if candidates
                else "unmatched",
                candidates=candidates,
                **(chosen or {}),
            )
        )
    identities = [r["identity"] for r in resolutions if r["status"] == "matched"]
    for r in resolutions:
        if r["status"] == "matched" and identities.count(r["identity"]) > 1:
            r["status"] = "conflict"
            r.pop("identity", None)
            r.pop("effort", None)
    return resolutions


def match_events(root, descriptions, context, events):
    from .managed_files import atomic_json

    cache_path = Path(root) / ".run/event-matches.json"
    try:
        previous = json.loads(cache_path.read_text(encoding="utf-8")).get("matches", {})
    except (OSError, ValueError):
        previous = {}
    tracks = {}

    def best_continuous(identity, target):
        if identity not in tracks:
            from garmin_fit_sdk import Decoder, Stream
            from .export_data import sample_rows

            path = Path(root) / "uncategorized" / identity
            messages, errors = Decoder(
                Stream.from_byte_array(bytearray(path.read_bytes()))
            ).read()
            if errors:
                raise ValueError("Unable to read event candidate FIT.")
            _, tracks[identity], _ = sample_rows(messages, path.parent.name)
        candidates = [t.best("distance", target) for t in tracks[identity]]
        return min(
            (c for c in candidates if c), key=lambda c: c["duration_s"], default=None
        )

    resolutions = resolve_events(
        events, descriptions, context, best_continuous, previous
    )
    matches = {r["identity"]: r for r in resolutions if r["status"] == "matched"}
    # Only persist successful bindings; ambiguity remains visible in the classification manifest.
    atomic_json(
        cache_path,
        dict(
            matches={
                r["key"]: dict(activity_id=r["activity_id"]) for r in matches.values()
            }
        ),
    )
    return matches, resolutions


def nearby_warmups(sessions, matches, context, root, position_reader=None):
    from .classification import WARM_UP

    associations = {}
    locations = {}

    def position(identity, last=False):
        if position_reader is not None:
            return position_reader(identity, last)
        if identity not in locations:
            from garmin_fit_sdk import Decoder, Stream

            path = Path(root) / "uncategorized" / identity
            messages, errors = Decoder(
                Stream.from_byte_array(bytearray(path.read_bytes()))
            ).read()
            points = [
                p
                for p in messages.get("record_mesgs", [])
                if p.get("position_lat") is not None
                and p.get("position_long") is not None
            ]
            locations[identity] = points if not errors else []
        points = locations[identity]
        if not points:
            return None
        p = points[-1] if last else points[0]
        return radians(p["position_lat"] * 180 / 2**31), radians(
            p["position_long"] * 180 / 2**31
        )

    by_id = {s.identity: s for s in sessions}
    for identity, match in matches.items():
        main = by_id[identity]
        start = datetime.fromisoformat(context[identity]["date"])
        for s in sessions:
            if (
                s.identity in matches
                or s.day != main.day
                or s.recorded
                or s.work
                or s.minutes > 35
                or s.km > 5
            ):
                continue
            info = context.get(s.identity, {})
            if not info.get("date"):
                continue
            end = datetime.fromisoformat(info["date"]) + timedelta(minutes=s.minutes)
            gap = (start - end).total_seconds()
            race_pace = match["effort"]["seconds"] * 1000 / match["effort"]["distance"]
            if not 0 <= gap <= 5400 or s.pace < 1.1 * race_pace:
                continue
            a, b = position(s.identity, True), position(identity)
            close = False
            if a and b:
                d = (
                    sin((a[0] - b[0]) / 2) ** 2
                    + cos(a[0]) * cos(b[0]) * sin((a[1] - b[1]) / 2) ** 2
                )
                close = 2 * 6371000 * asin(min(1, sqrt(d))) <= 1500
            if close or (not a or not b) and WARM_UP.search(s.title):
                associations.setdefault(s.identity, []).append(identity)
    return {
        identity: mains[0]
        for identity, mains in associations.items()
        if len(mains) == 1
    }
