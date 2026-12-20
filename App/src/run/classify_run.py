from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict
from hashlib import sha256
import json
from math import isfinite
import os
from shutil import copyfile
from time import sleep, monotonic

from .checksums import file_sha256
from .classification import Category, classify, easy_references, make_session
from .pipeline import code_hash
from .specific import infer_specific, performance_history
from .events import match_events, nearby_warmups, load_events
from .preparation import infer_preparation
from .classification import Decision
from .managed_files import remove_tree


def fit_inventory(root):
    source = root / "uncategorized"
    return {
        file.relative_to(source).as_posix(): file
        for file in sorted(source.rglob("*.fit"))
    }


def build_classification(root, sources):
    descriptions = json.loads(
        (root / "descriptions/manifest.json").read_text(encoding="utf-8")
    )
    history = (
        json.loads((root / "user/training_context.json").read_text(encoding="utf-8"))
        if (root / "user/training_context.json").exists()
        else {}
    )
    entries = {a["identity"]: a for a in descriptions["activities"]}
    if (
        not sources
        or len(entries) != len(descriptions["activities"])
        or entries.keys() != sources.keys()
    ):
        raise ValueError(
            "Description inventory differs from activities. Run Sync activities first."
        )
    if any(
        a["status"] != "ok"
        or not all(
            isinstance(a.get(field), (int, float))
            and isfinite(a[field])
            and a[field] > 0
            for field in ("timer_seconds", "distance_m")
        )
        for a in entries.values()
    ):
        raise ValueError("Descriptions contain invalid or incomplete sessions.")

    context = {}
    synced_path = root / ".run/garmin-sync.json"
    if synced_path.exists():
        for aid, a in (
            json.loads(synced_path.read_text(encoding="utf-8"))
            .get("activities", {})
            .items()
        ):
            context[a["file"]] = dict(
                name=a.get("title"), activity_id=int(aid), date=a.get("date", "")
            )
    race_ids = set(history.get("race_activity_ids", []))
    goals = history.get("confirmed_goals", [])
    confirmed_races = {goal["folder"] for goal in goals}
    sessions = [
        make_session(entries[key], context.get(key, {})) for key in sorted(entries)
    ]
    events = load_events(root)
    event_matches, event_resolutions = match_events(root, entries, context, events)
    warmups = nearby_warmups(sessions, event_matches, context, root)
    race_identities = {
        s.identity
        for s in sessions
        if s.identity.split("/")[0] in confirmed_races
        or context.get(s.identity, {}).get("activity_id") in race_ids
    }
    performances = performance_history(sessions, race_identities, event_matches)
    easy_paces, prior_easy_paces = easy_references(sessions)
    excluded = race_identities | event_matches.keys()
    results = []
    for session in sessions:
        key = session.identity
        description = entries[key]
        preparation = infer_preparation(
            session,
            sessions,
            events,
            prior_easy_paces,
            excluded=excluded,
        )
        specific_match = infer_specific(session, performances)
        decision = classify(
            session,
            easy_paces[key],
            specific_match=specific_match,
            race=key in race_identities,
            preparation_match=preparation,
        )
        matched = event_matches.get(key)
        if matched:
            decision = Decision(
                Category.RACE if matched["event"]["type"] == "race" else Category.TEST,
                "declared_event",
                "event_and_measurements",
            )
        elif key in warmups:
            decision = Decision(
                Category.WARM_UP,
                "nearby_event_warm_up",
                "time_location_and_measurements",
            )
        results.append(
            {
                "source": key,
                "destination": f"{decision.category}/{key}",
                "source_sha256": description["sha256"],
                "source_size": description["size"],
                "title": context.get(key, {}).get("name"),
                **asdict(decision),
                "event": matched,
                "warm_up_for": warmups.get(key),
                "specific_evidence": asdict(specific_match)
                if decision.rule == "historical_race_pace"
                else asdict(preparation)
                if decision.rule == "preparation_race_pace"
                else None,
                **{
                    field: description[field]
                    for field in ("session_label", "structure_label", "recovery_label")
                },
            }
        )
    counts = Counter(item["category"] for item in results)
    summary = {str(category): counts[category] for category in Category}
    manifest = {
        "schema_version": 2,
        "description_run_id": descriptions["run_id"],
        "code_sha256": code_hash("classification"),
        "summary": summary,
        "activities": results,
        "events": event_resolutions,
    }
    manifest["run_id"] = sha256(
        json.dumps(manifest, sort_keys=True).encode()
    ).hexdigest()
    return manifest


def check_existing(directory, *, complete=False):
    if directory.is_symlink() or directory.is_junction():
        raise ValueError("The classified directory must not be a link.")
    if not directory.exists():
        return
    if not directory.is_dir():
        raise ValueError("The classified path must be a directory.")
    manifest = directory / "manifest.json"
    if not complete and not manifest.exists() and not any(directory.iterdir()):
        return
    if not manifest.is_file() or manifest.is_symlink():
        raise ValueError("The existing classified directory has no managed manifest.")
    entries = json.loads(manifest.read_text(encoding="utf-8"))["activities"]
    expected = {
        row["destination"].replace("\\", "/"): row["source_sha256"] for row in entries
    }
    actual = set()
    known = {str(category) for category in Category} | {
        "long_run/steady",
        "long_run/intervals",
        "long_run/progressive",
    }
    managed = known | expected.keys()
    for path in directory.rglob("*"):
        if path.is_symlink() or path.is_junction():
            raise ValueError("The classified directory contains a link.")
        key = path.relative_to(directory).as_posix()
        if path.is_dir():
            if not any(item == key or item.startswith(key + "/") for item in managed):
                raise ValueError(f"Unexpected directory in classified: {key}")
        elif path != manifest:
            if key not in expected or file_sha256(path) != expected[key]:
                raise ValueError(f"Unexpected or modified file in classified: {key}")
            actual.add(key)
    if complete and (actual != expected.keys() or len(expected) != len(entries)):
        raise ValueError("The published classification is incomplete.")


@contextmanager
def publication_lock(path, *, timeout=0):
    if path.is_symlink():
        raise ValueError("The classification lock must not be a link.")
    with path.open("a+b") as handle:
        deadline = monotonic() + timeout
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as error:
                if monotonic() >= deadline:
                    raise ValueError("The publication lock is unavailable.") from error
                sleep(min(0.1, max(0, deadline - monotonic())))
        yield


def rename_directory(source, target):
    delays = (0.05, 0.1, 0.2, 0.4)
    for delay in (*delays, None):
        try:
            source.rename(target)
            return
        except OSError as error:
            if delay is None or getattr(error, "winerror", None) not in (5, 32, 33):
                raise
            sleep(delay)


def recover_publication(output, staged, backup, workspace):
    if backup.is_symlink() or backup.is_junction():
        raise ValueError("The classification backup must not be a link.")
    if backup.exists():
        if output.exists():
            check_existing(output, complete=True)
            remove_tree(backup, workspace)
        else:
            check_existing(backup)
            rename_directory(backup, output)
    remove_tree(staged, workspace)


def publish_classification(root, manifest, sources):
    root = root.resolve()
    output = root / "categorized"
    workspace = root / ".run"
    if (
        workspace.is_symlink()
        or workspace.is_junction()
        or workspace.resolve() != workspace
    ):
        raise ValueError("The classification workspace must be inside the project.")
    workspace.mkdir(exist_ok=True)
    staged = workspace / "classified-next"
    backup = workspace / "classified-previous"
    entries = manifest["activities"]
    if (
        len(entries) != len(sources)
        or {item["source"] for item in entries} != sources.keys()
    ):
        raise ValueError("Classification must include each source exactly once.")
    for item in entries:
        category = Category(item["category"])
        destination = item["destination"]
        if destination != f"{category}/{item['source']}" or not (
            staged / destination
        ).resolve().is_relative_to(staged):
            raise ValueError("Invalid classified destination.")

    with publication_lock(workspace / "classification.lock"):
        if output.is_symlink() or output.is_junction():
            raise ValueError("The classified directory must not be a link.")
        recover_publication(output, staged, backup, workspace)
        check_existing(output)
        try:
            write_classification(root, staged, manifest, sources)
            if output.exists():
                rename_directory(output, backup)
            try:
                rename_directory(staged, output)
            except BaseException:
                if backup.exists() and not output.exists():
                    rename_directory(backup, output)
                raise
            remove_tree(backup, workspace)
        finally:
            remove_tree(staged, workspace)


def write_classification(root, staged, manifest, sources):
    for category in Category:
        (staged / category).mkdir(parents=True, exist_ok=True)
    for item in manifest["activities"]:
        target = staged / item["destination"]
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(sources[item["source"]], target)
        if (
            target.stat().st_size != item["source_size"]
            or file_sha256(target) != item["source_sha256"]
        ):
            raise ValueError(
                "A FIT source differs from its description. Run Sync activities first."
            )
    if fit_inventory(root).keys() != sources.keys():
        raise ValueError("Activity inventory changed during classification.")
    if any(
        file_sha256(sources[row["source"]]) != row["source_sha256"]
        for row in manifest["activities"]
    ):
        raise ValueError("FIT sources changed during classification.")
    description_run = manifest.get("description_run_id")
    if description_run:
        current = json.loads(
            (root / "descriptions/manifest.json").read_text(encoding="utf-8")
        )
        if current["run_id"] != description_run:
            raise ValueError(
                "Descriptions changed during classification. Run Sync activities again."
            )
    (staged / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def run_classification(root, *, notify=lambda **kw: None):
    notify(completed=0, total=2)
    sources = fit_inventory(root)
    manifest = build_classification(root, sources)
    notify(completed=1, total=2)
    publish_classification(root, manifest, sources)
    notify(completed=2, total=2)
    return manifest
