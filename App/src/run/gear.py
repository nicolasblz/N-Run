"""User-owned shoes and exclusive Garmin activity assignments."""

import csv
import json
import math
from hashlib import sha256
from pathlib import Path, PurePosixPath
from uuid import UUID

from .classify_run import publication_lock
from .classification import Category
from .managed_files import atomic_json


class GearConflict(ValueError):
    pass


def shoe(row):
    required = {
        "id",
        "brand",
        "model",
        "initial_km",
    }
    if (
        not isinstance(row, dict)
        or not required <= row.keys()
        or row.keys() - required - {"limit_km"}
    ):
        raise ValueError("Invalid shoe fields.")
    row = dict(row, limit_km=row.get("limit_km", 1000))
    if not isinstance(row["id"], str):
        raise ValueError("Invalid shoe identifier.")
    UUID(row["id"])
    for key in ("brand", "model"):
        value = row[key]
        if (
            not isinstance(value, str)
            or len(value) > 120
            or any(ord(c) < 32 for c in value)
        ):
            raise ValueError(
                "Shoe names must fit on one line (120 characters maximum)."
            )
        row = dict(row, **{key: value.strip()})
    if not row["brand"] or not row["model"]:
        raise ValueError("Brand and model are required.")
    value = row["initial_km"]
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("Initial mileage must be a finite, non-negative number.")
    limit = row["limit_km"]
    if type(limit) not in (int, float) or not math.isfinite(limit) or limit <= 0:
        raise ValueError("Mileage limit must be a finite, positive number.")
    return row


def stored(root):
    path = Path(root) / "user/gear.json"
    if path.is_symlink() or path.parent.is_symlink() or path.parent.is_junction():
        raise ValueError("Gear storage must be a local file.")
    raw = path.read_bytes() if path.exists() else b""
    state = (
        json.loads(raw) if path.exists() else dict(version=2, shoes=[], assignments={})
    )
    if (
        not isinstance(state, dict)
        or state.get("version") not in (1, 2)
        or not isinstance(state.get("shoes"), list)
        or not isinstance(state.get("assignments"), dict)
    ):
        raise ValueError("Invalid gear.json.")
    if state["version"] == 1:
        state["shoes"] = [
            {k: v for k, v in s.items() if k not in ("name", "archived")}
            for s in state["shoes"]
        ]
        state["version"] = 2
    state["shoes"] = [shoe(s) for s in state["shoes"]]
    ids = {s["id"] for s in state["shoes"]}
    if len(ids) != len(state["shoes"]) or any(
        not aid.isascii() or not aid.isdecimal() or int(aid) <= 0 or sid not in ids
        for aid, sid in state["assignments"].items()
    ):
        raise ValueError("Invalid gear assignments.")
    references = state.setdefault("references", {})
    processed = state.setdefault("processed_activity_ids", [])
    available = {s["id"] for s in state["shoes"]}
    if not isinstance(references, dict) or any(
        c not in set(Category) or sid not in available for c, sid in references.items()
    ):
        raise ValueError("Invalid reference shoes.")
    if not isinstance(processed, list) or any(
        not isinstance(a, str) or not a.isascii() or not a.isdecimal()
        for a in processed
    ):
        raise ValueError("Invalid processed activity identifiers.")
    lap_assignments = state.setdefault("lap_assignments", {})
    if not isinstance(lap_assignments, dict) or any(
        not aid.isascii()
        or not aid.isdecimal()
        or not isinstance(laps, dict)
        or not laps
        or any(
            not index.isascii()
            or not index.isdecimal()
            or int(index) <= 0
            or not isinstance(lap, dict)
            or set(lap) != {"shoe_id", "distance_m"}
            or (lap["shoe_id"] is not None and lap["shoe_id"] not in available)
            or type(lap["distance_m"]) not in (int, float)
            or not math.isfinite(lap["distance_m"])
            or lap["distance_m"] <= 0
            for index, lap in laps.items()
        )
        for aid, laps in lap_assignments.items()
    ):
        raise ValueError("Invalid lap shoe assignments.")
    return state, sha256(raw).hexdigest()


def activities(root):
    root = Path(root)
    registry = root / ".run/garmin-sync.json"
    entries = (
        json.loads(registry.read_bytes()).get("activities", {})
        if registry.exists()
        else {}
    )
    by_session = {}
    for aid, entry in entries.items():
        parts = PurePosixPath(entry.get("file", "")).parts
        if len(parts) >= 2:
            sid = parts[0]
            if sid in by_session:
                raise ValueError("Ambiguous Garmin activity identity.")
            by_session[sid] = aid
    path = root / "data/sessions.csv"
    with publication_lock(root / ".run/data.lock"):
        if not path.exists():
            return {}
        with path.open(encoding="utf-8-sig", newline="") as stream:
            return {
                r["session_id"]: dict(
                    activity_id=by_session[r["session_id"]],
                    distance_m=float(r["distance_m"] or 0),
                    category=r.get("category", "other"),
                    status=r.get("status", "ok"),
                    date=r.get("date"),
                )
                for r in csv.DictReader(stream)
                if r["session_id"] in by_session
            }


def read(root):
    state, revision = stored(root)
    runs = activities(root)
    totals = {s["id"]: [] for s in state["shoes"]}
    first_runs = {}
    for run in runs.values():
        aid = run["activity_id"]
        session_distance = run["distance_m"]
        distances = {}
        laps = state["lap_assignments"].get(aid, {}).values()
        lap_total = math.fsum(lap["distance_m"] for lap in laps)
        scale = min(1, session_distance / lap_total) if lap_total else 1
        for lap in laps:
            sid = lap["shoe_id"]
            distances[sid] = distances.get(sid, 0) + lap["distance_m"] * scale
        default = state["assignments"].get(aid)
        leftover = max(0, session_distance - lap_total * scale)
        distances[default] = distances.get(default, 0) + leftover
        for sid, distance in distances.items():
            if sid is None or (lap_total and distance <= 0.001):
                continue
            totals[sid].append(distance / 1000)
            day = run["date"]
            if day and (sid not in first_runs or day < first_runs[sid]):
                first_runs[sid] = day
    return dict(
        state,
        revision=revision,
        activity_ids={sid: r["activity_id"] for sid, r in runs.items()},
        categories=[str(c) for c in Category],
        shoes=[
            dict(
                s,
                logged_km=math.fsum(totals[s["id"]]),
                activity_count=len(totals[s["id"]]),
                first_run_date=first_runs.get(s["id"]),
            )
            for s in state["shoes"]
        ],
    )


def assign_laps(root, state, payload):
    from .session_detail import lap_distances

    aid = payload.get("activity_id")
    choices = payload.get("laps")
    default = payload.get("default_shoe_id")
    shoes = {s["id"] for s in state["shoes"]}
    if (
        not isinstance(choices, dict)
        or len(choices) > 10000
        or (default is not None and default not in shoes)
    ):
        raise ValueError("Invalid lap shoe selection.")
    activity = next(
        (run for run in activities(root).values() if run["activity_id"] == aid),
        None,
    )
    if activity is None:
        raise ValueError("Choose an existing activity.")
    overrides = {}
    if choices:
        registry = json.loads((root / ".run/garmin-sync.json").read_bytes())
        sources = (root / "uncategorized").resolve()
        source = (sources / registry["activities"][aid]["file"]).resolve()
        if not source.is_relative_to(sources):
            raise ValueError("Invalid activity source.")
        distances = lap_distances(source)
        total = math.fsum(distances.values())
        if not total:
            raise ValueError("No recorded lap distances are available.")
        run_distance = activity["distance_m"]
        if not math.isfinite(run_distance) or run_distance <= 0:
            raise ValueError("No session distance is available.")
        # Reconcile small discrepancies between FIT lap sums and the session total.
        scale = min(1, run_distance / total)
        for index, sid in choices.items():
            if distances.get(index, 0) <= 0 or (sid is not None and sid not in shoes):
                raise ValueError("Choose a recorded lap and an existing shoe.")
            if sid != default:
                overrides[index] = dict(
                    shoe_id=sid, distance_m=distances[index] * scale
                )
    if overrides:
        state["lap_assignments"][aid] = overrides
    else:
        state["lap_assignments"].pop(aid, None)
    if default is None:
        state["assignments"].pop(aid, None)
    else:
        state["assignments"][aid] = default
    state["processed_activity_ids"] = sorted(
        set(state["processed_activity_ids"]) | {aid}
    )


def mutate(root, payload):
    if not isinstance(payload, dict):
        raise ValueError("Invalid gear request.")
    root = Path(root)
    (root / ".run").mkdir(exist_ok=True)
    with publication_lock(root / ".run/gear.lock", timeout=5):
        state, revision = stored(root)
        if payload.get("revision") != revision:
            raise GearConflict("Gear changed in another window. Reload and retry.")
        action = payload.get("action")
        if action == "save":
            candidate = payload.get("shoe")
            if isinstance(candidate, dict) and "limit_km" not in candidate:
                existing = next(
                    (s for s in state["shoes"] if s["id"] == candidate.get("id")), {}
                )
                candidate = dict(candidate, limit_km=existing.get("limit_km", 1000))
            row = shoe(candidate)
            state["shoes"] = [s for s in state["shoes"] if s["id"] != row["id"]] + [row]
        elif action == "delete":
            sid = payload.get("id")
            if (
                sid not in {s["id"] for s in state["shoes"]}
                or payload.get("confirmed") is not True
            ):
                raise ValueError("Confirm deletion of an existing shoe.")
            state["shoes"] = [s for s in state["shoes"] if s["id"] != sid]
            state["assignments"] = {
                a: s for a, s in state["assignments"].items() if s != sid
            }
            state["references"] = {
                c: s for c, s in state["references"].items() if s != sid
            }
            for laps in state["lap_assignments"].values():
                for lap in laps.values():
                    if lap["shoe_id"] == sid:
                        lap["shoe_id"] = None
        elif action == "references":
            references = payload.get("references")
            available = {s["id"] for s in state["shoes"]}
            if not isinstance(references, dict) or any(
                c not in set(Category) or sid not in available
                for c, sid in references.items()
            ):
                raise ValueError("Choose an shoe for each training subtype.")
            state["references"] = references
            # A changed rule starts now; it never backfills the existing history.
            registry = root / ".run/garmin-sync.json"
            existing = (
                json.loads(registry.read_bytes()).get("activities", {})
                if registry.exists()
                else {}
            )
            state["processed_activity_ids"] = sorted(
                set(state["processed_activity_ids"]) | set(existing)
            )
        elif action == "assign":
            changes = payload.get("changes")
            if not isinstance(changes, dict) or len(changes) > 10000:
                raise ValueError("Invalid activity selection.")
            known = {r["activity_id"] for r in activities(root).values()}
            shoes = {s["id"]: s for s in state["shoes"]}
            for aid, sid in changes.items():
                if aid not in known or (sid is not None and sid not in shoes):
                    raise ValueError("Choose an existing activity and an shoe.")
                if sid is None:
                    if aid in state["lap_assignments"]:
                        raise ValueError(
                            "Assign a shoe or edit the custom assignment from the session page."
                        )
                    state["assignments"].pop(aid, None)
                else:
                    state["assignments"][aid] = sid
                    state["lap_assignments"].pop(aid, None)
            state["processed_activity_ids"] = sorted(
                set(state["processed_activity_ids"]) | set(changes)
            )
        elif action == "assign_laps":
            assign_laps(root, state, payload)
        else:
            raise ValueError("Invalid gear action.")
        (root / "user").mkdir(exist_ok=True)
        atomic_json(root / "user/gear.json", state)
        return read(root)


def apply_references(root):
    """Assign newly classified imports once, including safe retries after failure."""
    root = Path(root)
    if not (root / "user/gear.json").exists():
        return 0
    with publication_lock(root / ".run/gear.lock", timeout=5):
        state, _ = stored(root)
        if not state["references"]:
            return 0
        seen = set(state["processed_activity_ids"])
        count = 0
        for run in activities(root).values():
            aid = run["activity_id"]
            if aid in seen or run["status"] != "ok":
                continue
            target = state["references"].get(run["category"])
            if (
                target
                and aid not in state["assignments"]
                and aid not in state["lap_assignments"]
            ):
                state["assignments"][aid] = target
                count += 1
            seen.add(aid)
        if seen != set(state["processed_activity_ids"]):
            state["processed_activity_ids"] = sorted(seen)
            atomic_json(root / "user/gear.json", state)
        return count
