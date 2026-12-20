"""User-owned training intentions, independent of analytical activity data."""

import calendar
import csv
import io
import os
import tempfile
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo

from .classification import Category
from .classify_run import publication_lock
from .config import load_config

FIELDS = ("id", "date", "category", "title")


class PlanningConflict(ValueError):
    pass


def bounds(root):
    today = datetime.now(ZoneInfo(load_config(root).timezone)).date()
    month = today.year * 12 + today.month - 1 + 6
    year, month = divmod(month, 12)
    return today, date(year, month + 1, calendar.monthrange(year, month + 1)[1])


def validate(row):
    if not isinstance(row, dict) or set(row) != set(FIELDS):
        raise ValueError("Expected id, date, category and title.")
    if not all(isinstance(v, str) for v in row.values()):
        raise ValueError("Planning fields must be text.")
    try:
        UUID(row["id"])
        day = date.fromisoformat(row["date"])
    except ValueError:
        raise ValueError("Invalid planning identifier or date.") from None
    if day.isoformat() != row["date"] or row["category"] not in set(Category):
        raise ValueError("Invalid date or category.")
    title = row["title"].strip()
    if not title or len(title) > 240 or any(ord(c) < 32 for c in title):
        raise ValueError("Title must contain 1 to 240 characters on one line.")
    return dict(row, title=title)


def read(root):
    path = Path(root) / "user/planned_sessions.csv"
    if path.is_symlink() or path.parent.is_symlink() or path.parent.is_junction():
        raise ValueError("Planning storage must be a local file.")
    payload = path.read_bytes() if path.exists() else b""
    rows = []
    if payload:
        try:
            reader = csv.DictReader(
                io.StringIO(payload.decode("utf-8-sig")), strict=True
            )
            if reader.fieldnames != list(FIELDS):
                raise ValueError("Invalid planning CSV columns.")
            for row in reader:
                rows.append(validate(row))
        except (UnicodeError, csv.Error, TypeError) as error:
            raise ValueError("Invalid planned_sessions.csv.") from error
        if len({r["id"] for r in rows}) != len(rows):
            raise ValueError("Duplicate planning identifiers.")
    elif path.exists():
        raise ValueError("Invalid empty planned_sessions.csv.")
    today, end = bounds(root)
    return dict(
        sessions=rows,
        revision=sha256(payload).hexdigest(),
        today=today.isoformat(),
        last_date=end.isoformat(),
        categories=[str(c) for c in Category],
    )


def mutate(root, payload):
    action = payload.get("action") if isinstance(payload, dict) else None
    if action not in ("save", "delete", "delete_through_today", "delete_all"):
        raise ValueError("Invalid planning action.")
    root = Path(root)
    workspace = root / ".run"
    workspace.mkdir(exist_ok=True)
    with publication_lock(workspace / "planning.lock", timeout=5):
        state = read(root)
        if action not in ("delete_through_today", "delete_all"):
            row = validate(payload.get("session"))
            old = next((r for r in state["sessions"] if r["id"] == row["id"]), None)
        if payload.get("revision") != state["revision"]:
            if action == "save" and old == row:
                return state
            raise PlanningConflict(
                "Planning changed in another window. Reload and retry."
            )
        if action == "delete_all":
            if not state["sessions"]:
                return state
            rows = []
        elif action == "delete_through_today":
            if payload.get("through_date") != state["today"]:
                raise PlanningConflict("The planning date changed. Reload and retry.")
            rows = [r for r in state["sessions"] if r["date"] > state["today"]]
            if len(rows) == len(state["sessions"]):
                return state
        else:
            if old and old["date"] < state["today"]:
                raise ValueError("Past planned sessions are read-only.")
            if not state["today"] <= row["date"] <= state["last_date"]:
                raise ValueError("Choose today or a date within the next six months.")
            if action == "delete" and old is None:
                raise ValueError("Planned session not found.")
            rows = [r for r in state["sessions"] if r["id"] != row["id"]]
            if action == "save":
                rows.append(row)
        rows.sort(key=lambda r: (r["date"], r["id"]))
        directory = root / "user"
        directory.mkdir(exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=directory, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, directory / "planned_sessions.csv")
        finally:
            Path(temporary).unlink(missing_ok=True)
        return read(root)
